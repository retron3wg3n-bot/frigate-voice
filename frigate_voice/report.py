# FILE: report.py - turns the app's logs into test evidence, run with "./run.sh --report".
"""`python -m frigate_voice --report [LOG ...]`: turn a day's log into test evidence.

Reads logs/YYYY-MM-DD.jsonl and prints, for each run of the app (session):
  - how long it ran and whether it stopped cleanly (no crash)          -> reliability: a 30-minute run
  - warning latency: camera frame -> speech starts                      -> target: within 1.5 s, 9 of 10
  - answer latency: command recognized -> speech starts                 -> target: within 2 s
  - commands heard and how many were not understood
  - status messages in order (camera lost / back ...)
  - whole-laptop CPU use                                                -> target: average at or below 80%
and a ready-made row for a test run log.
"""
# Allow newer type hints on all supported Python versions.
from __future__ import annotations

# The logs are in JSON.
import json
# For showing dates and times.
import time
# For building simple data classes.
from dataclasses import dataclass, field
# Handles file and folder locations.
from pathlib import Path

# Warnings must be spoken within this many seconds...
WARNING_LIMIT_S = 1.5      # target
# ...at least this often (0.9 = 90%).
WARNING_SHARE = 0.9        # "in 9 of 10 trials"
# Answers must be spoken within this many seconds.
ANSWER_LIMIT_S = 2.0       # target
# Highest average CPU use allowed, in percent.
CPU_LIMIT = 80.0           # target
# How many minutes count as a long run.
LONG_RUN_MIN = 30.0        # target


# Automatic constructor for the class below.
@dataclass
# One run of the app, from start to finish.
class Session:
    # When it started.
    start: float
    # The app's version.
    version: str = "?"
    # The camera used.
    camera: str = "?"
    # When it ended (None = it never ended properly).
    end: float | None = None
    # The time of its last log entry.
    last_t: float = 0.0
    # Whether it ended properly.
    clean: bool = False
    # Whether it was a replay of a recording.
    replay: bool = False
    # The delay of each warning.
    warning_latency: list[float] = field(default_factory=list)
    # The delay of each answer.
    answer_latency: list[float] = field(default_factory=list)
    # How many arrivals were announced.
    arrivals: int = 0
    # How many commands were heard.
    commands: int = 0
    # How many weren't understood.
    not_understood: int = 0
    # How many warnings were dropped.
    dropped: int = 0
    # The status messages, with their times.
    status: list[tuple[float, str]] = field(default_factory=list)
    # The CPU measurements.
    cpu: list[float] = field(default_factory=list)
    # The errors.
    errors: list[str] = field(default_factory=list)
    # How many lesser problems were logged.
    warnings_logged: int = 0

    # Lets this be read like a value: session.minutes.
    @property
    # How long it ran.
    def minutes(self) -> float:
        # From the start to the end (or last entry), in minutes.
        return ((self.end or self.last_t) - self.start) / 60.0


# Find the value that a given share of the list is below (0.5 = the median).
def percentile(values: list[float], pct: float) -> float:
    # Sort the values.
    s = sorted(values)
    # If there are none...
    if not s:
        # ...return "not a number".
        return float("nan")
    # The position we want.
    k = (len(s) - 1) * pct
    # The positions on either side of it.
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    # Blend the two values there.
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


# Read the logs and split them into sessions.
def read_sessions(paths: list[str]) -> list[Session]:
    # The sessions found.
    sessions: list[Session] = []
    # The current one.
    cur: Session | None = None
    # For each file...
    for path in paths:
        # ...and each line in it:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            # It may be damaged.
            try:
                # Decode it.
                r = json.loads(line)
            # If that failed...
            except ValueError:
                # ...skip it.
                continue
            # Get its time and kind.
            t, kind = float(r.get("t", 0)), r.get("kind")
            # If it starts a session (or there isn't one yet):
            if kind == "session_start" or cur is None:
                # Create a session.
                cur = Session(start=t, version=r.get("version", "?"), camera=r.get("camera", "?"),
                              replay=bool(r.get("replay")))
                # Add it to the list.
                sessions.append(cur)
                # If this was a normal start...
                if kind == "session_start":
                    # ...go to the next line.
                    continue
            # Note the time of this entry.
            cur.last_t = t
            # The session ended:
            if kind == "session_end":
                # Record when, and that it ended properly.
                cur.end, cur.clean = t, True
            # Speech began:
            elif kind == "started" and r.get("latency_s") is not None:
                # If it was a warning...
                if r.get("of") == "warning":
                    # ...save its delay.
                    cur.warning_latency.append(float(r["latency_s"]))
                # If it was an answer...
                elif r.get("of") == "reply":
                    # ...save its delay.
                    cur.answer_latency.append(float(r["latency_s"]))
            # An arrival was announced:
            elif kind == "arrival" and r.get("spoken"):
                # Count it.
                cur.arrivals += 1
            # A warning was dropped:
            elif kind == "warning" and not r.get("spoken"):
                # Count it.
                cur.dropped += 1
            # A command was heard:
            elif kind == "command":
                # Count it.
                cur.commands += 1
                # If it wasn't understood...
                if r.get("intent") == "unknown":
                    # ...count that too.
                    cur.not_understood += 1
            # A status message:
            elif kind == "status":
                # Save it.
                cur.status.append((t, r.get("text", "")))
            # A CPU measurement:
            elif kind == "cpu" and r.get("percent") is not None:
                # Save it.
                cur.cpu.append(float(r["percent"]))
            # An error:
            elif kind == "error":
                # Save it.
                cur.errors.append(r.get("text", ""))
            # A lesser problem:
            elif kind == "log_warning":
                # Count it.
                cur.warnings_logged += 1
    # Return the sessions.
    return sessions


# Describe a list of delays.
def _latency_line(values: list[float], limit: float) -> tuple[str, float]:
    # If there are none...
    if not values:
        # ...say so.
        return "none recorded", float("nan")
    # How many were quick enough?
    within = sum(1 for v in values if v <= limit)
    # What share is that?
    share = within / len(values)
    # Return the description and the share.
    return (f"median {percentile(values, 0.5):.2f} s, 90th percentile {percentile(values, 0.9):.2f} s, "
            f"max {max(values):.2f} s; {within}/{len(values)} ({share:.0%}) within {limit:g} s"), share


# Write the results of one session.
def summarize(s: Session, index: int) -> tuple[str, str]:
    """Human summary and one test-log row."""
    # A shortcut for showing a time.
    clock = lambda t: time.strftime("%H:%M:%S", time.localtime(t))  # noqa: E731
    # The first line: when, how long, which version, and how it ended.
    lines = [f"Session {index}: {time.strftime('%Y-%m-%d', time.localtime(s.start))} "
             f"{clock(s.start)} to {clock(s.end or s.last_t)} ({s.minutes:.1f} min), "
             f"Frigate Voice {s.version}, camera {s.camera}"
             + (", replay" if s.replay else "")
             + (", stopped cleanly" if s.clean else ", NO clean stop (crash or killed)")]
    # Describe the warning delays.
    w_text, w_share = _latency_line(s.warning_latency, WARNING_LIMIT_S)
    # Describe the answer delays.
    a_text, a_share = _latency_line(s.answer_latency, ANSWER_LIMIT_S)
    # Add the warnings.
    lines.append(f"  Warnings spoken: {len(s.warning_latency):>4}   camera frame -> speech: {w_text}")
    # If any were dropped...
    if s.dropped:
        # ...add that.
        lines.append(f"  Warnings dropped (something as urgent was playing): {s.dropped}")
    # Add the answers.
    lines.append(f"  Answers spoken:  {len(s.answer_latency):>4}   command -> speech: {a_text}")
    # The share of commands that weren't understood.
    pct_unknown = f" ({s.not_understood / s.commands:.0%})" if s.commands else ""
    # Add the commands.
    lines.append(f"  Commands heard:  {s.commands:>4}   not understood: {s.not_understood}{pct_unknown}")
    # Add the arrivals.
    lines.append(f"  Arrivals spoken: {s.arrivals:>4}")
    # If CPU use was measured:
    if s.cpu:
        # Work out the average...
        avg = sum(s.cpu) / len(s.cpu)
        # ...and add it.
        lines.append(f"  CPU (whole laptop): average {avg:.0f}%, max {max(s.cpu):.0f}% "
                     f"({len(s.cpu)} samples, every 10 s)")
    # Otherwise:
    else:
        # There's no average.
        avg = float("nan")
        # Say so.
        lines.append("  CPU: not recorded (Linux only, sampled every 10 s)")
    # Add the errors.
    lines.append(f"  Errors: {len(s.errors)}" + (f"  first: {s.errors[0]}" if s.errors else ""))
    # If there were any status messages...
    if s.status:
        # ...add them.
        lines.append("  Status messages: " + "; ".join(f"{clock(t)} {txt}" for t, txt in s.status))

    # The requirements to check.
    checks = []
    # If there were warnings...
    if s.warning_latency:
        # ...check that they were quick enough.
        checks.append(("Warning within 1.5 s, 9 of 10", w_share >= WARNING_SHARE))
    # If there were answers...
    if s.answer_latency:
        # ...check that all were quick enough.
        checks.append(("Answer within 2 s", a_share == 1.0))
    # If CPU use was measured...
    if s.cpu:
        # ...check that it was low enough.
        checks.append(("Average CPU <= 80%", avg <= CPU_LIMIT))
    # If it was a long run...
    if s.minutes >= LONG_RUN_MIN:
        # ...check that it didn't crash.
        checks.append(("30-minute run without a crash", s.clean and not s.errors))
    # For each check...
    for name, ok in checks:
        # ...add whether it passed.
        lines.append(f"  [{'PASS' if ok else 'FAIL'}] {name}")

    # The overall result: "Recorded" if there was nothing to check.
    result = "Passed" if checks and all(ok for _, ok in checks) else ("Failed" if checks else "Recorded")
    # Notes for the table.
    notes = []
    # If there were warnings...
    if s.warning_latency:
        # ...add a note.
        notes.append(f"warnings {len(s.warning_latency)}, median {percentile(s.warning_latency, 0.5):.2f} s, "
                     f"{w_share:.0%} within 1.5 s")
    # If there were answers...
    if s.answer_latency:
        # ...add a note.
        notes.append(f"answers {len(s.answer_latency)}, max {max(s.answer_latency):.2f} s")
    # If CPU use was measured...
    if s.cpu:
        # ...add a note.
        notes.append(f"CPU avg {avg:.0f}%")
    # Add how long it ran and how it ended.
    notes.append(f"{s.minutes:.0f} min, {'clean stop' if s.clean else 'no clean stop'}")
    # Build the table row.
    row = (f"| {time.strftime('%m/%d/%y', time.localtime(s.start))} | Frigate Voice {s.version} | "
           f"{'Replay' if s.replay else 'Live run'} ({s.minutes:.0f} min) | {result} | {'; '.join(notes)} |")
    # Return the summary and the row.
    return "\n".join(lines), row


# Write the whole report. Called by app.py.
def main(paths: list[str]) -> int:
    # Are any of the files missing?
    missing = [p for p in paths if not Path(p).exists()]
    # If so:
    if missing:
        # Say which.
        print(f"Log not found: {', '.join(missing)}  (logs are in the log_dir from config.yaml)")
        # Report failure.
        return 1
    # Read the sessions.
    sessions = read_sessions(paths)
    # If there are none:
    if not sessions:
        # Say so.
        print("No entries in", ", ".join(paths))
        # Report failure.
        return 1
    # Print the title.
    print("Frigate Voice test-run report:", ", ".join(paths))
    # Explain how the delays are measured.
    print("(Answer latency is measured from the end of speech recognition; add about 0.3 s for Vosk "
          "to notice you stopped talking. Warning latency is from the camera frame Frigate reported.)\n")
    # The table rows.
    rows = []
    # For each session, counting from 1:
    for i, s in enumerate(sessions, 1):
        # Write its results.
        text, row = summarize(s, i)
        # Print them.
        print(text, "\n")
        # Save the row.
        rows.append(row)
    # Print the table's title.
    print("Rows for a test run log:")
    # Print its headings.
    print("| Date | Version | Tests | Result | Notes |")
    # Print the line under them.
    print("| --- | --- | --- | --- | --- |")
    # Print the rows.
    print("\n".join(rows))
    # Report success.
    return 0
