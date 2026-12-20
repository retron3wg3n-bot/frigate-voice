# FILE: test_v020.py - automated tests for the features added in version 0.2.0.
"""Tests for v0.2.0: full scene description, side and path questions, household objects,
mirrored cameras, objects already in view (seeding), speech timing, and the test-run report."""
# For reading logs and making messages.
import json
# For timing.
import time

# The testing framework.
import pytest

# The warning rules.
from frigate_voice.alerts import P_INFO, AlertPolicy
# The app and the CPU meter.
from frigate_voice.app import App, CpuMeter
# The settings.
from frigate_voice.config import Config
# The command understander.
from frigate_voice.intents import IntentParser
# The report writer.
from frigate_voice.report import read_sessions, summarize
# The answer writer.
from frigate_voice.responder import Responder, State
# The memory of what's in view.
from frigate_voice.world import WorldModel


# Makes a pretend Frigate object message.
def event(obj_id, label, zones=(), box=None, typ="update", sub_label=None, score=0.9,
          stationary=True, frame_time=100.0):
    # In the same layout that Frigate uses.
    return {"type": typ, "after": {
        "id": obj_id, "camera": "front_door", "label": label, "score": score, "box": box,
        "current_zones": list(zones), "stationary": stationary, "sub_label": sub_label,
        "frame_time": frame_time}}


# A fixture prepares something that tests ask for by name.
@pytest.fixture
# Prepares the settings.
def cfg():
    # Start with the defaults.
    c = Config()
    # Add two known people.
    c.faces.known_names = ["Jordan", "Morgan"]
    # Return them.
    return c


# Prepares an answer writer, with the clock fixed at "now".
def responder(cfg, now=100):
    # Create the memory.
    w = WorldModel(cfg)
    # Create the answer writer, with no voice.
    r = Responder(cfg, w, AlertPolicy(cfg), State(camera_online=True), None, clock=lambda: now)
    # Return both.
    return w, r


# Asks a question and returns the answer.
def ask(r, text):
    # Understand it, then answer it.
    return r.handle(IntentParser(["Jordan", "Morgan"]).parse(text)).text


# ------------------------------------------------------------------ intents

# Run the test below once per row: what's said, the expected intent, the expected details.
@pytest.mark.parametrize("text,intent,slots", [
    ("describe the room", "describe_scene", {}),
    ("tell me everything", "describe_scene", {}),
    ("what's on my left", "describe_side", {"side": "left"}),
    ("what is to the right", "describe_side", {"side": "right"}),
    ("what's straight ahead", "describe_side", {"side": "ahead"}),
    ("is the path clear", "path_clear", {}),
    ("is anything in my way", "path_clear", {}),
    ("can I walk forward", "path_clear", {}),
    ("is there a chair on my left", "find_object", {"label": "chair", "side": "left"}),
    ("is anyone on my right", "who", {"side": "right"}),
    ("where is my phone", "find_object", {"label": "cell phone"}),
    ("find the fridge", "find_object", {"label": "refrigerator"}),
    ("where is the bed", "find_object", {"label": "bed"}),
    ("how many cups", "count", {"label": "cup"}),
    ("is Jordan in the room", "find_person", {"name": "Jordan"}),
    ("who is in the room", "who", {}),
])
# Each new sentence must be understood correctly.
def test_new_intents(text, intent, slots):
    # Understand the sentence.
    got = IntentParser(["Jordan", "Morgan"]).parse(text)
    # The intent and details must match.
    assert (got.name, got.slots) == (intent, slots), text


# The speech recogniser must be told about the new words.
def test_vocabulary_has_new_words():
    # Get its word list.
    v = IntentParser([]).vocabulary()
    # For each of these...
    for w in ("describe the room", "is the path clear", "what is on my left", "bed", "fridge", "phone"):
        # ...it must be in the list.
        assert w in v


# ------------------------------------------------------------------ answers

# "Describe the room" must go through each side.
def test_describe_scene_groups_by_side(cfg):
    # Prepare.
    w, r = responder(cfg)
    # A chair ahead.
    w.apply_event(event("c1", "chair", ["ahead_close"]), now=100)
    # Another chair ahead.
    w.apply_event(event("c2", "chair", ["ahead_close"]), now=100)
    # A table far ahead.
    w.apply_event(event("t", "dining table", ["ahead_far"]), now=100)
    # Jordan on the left.
    w.apply_event(event("p", "person", ["left_near"], sub_label=["Jordan", 0.9], stationary=False), now=100)
    # A stranger on the left.
    w.apply_event(event("u", "person", ["left_far"], stationary=False), now=100)
    # The answer must be exactly this, with the chairs combined.
    assert ask(r, "describe the room") == (
        "Ahead: Two chairs, close. Table, far. "
        "On your left: Jordan, near. One person I don't recognize, far. "
        "Nothing on your right.")


# With nothing in view, it must say so.
def test_describe_scene_nothing(cfg):
    # Prepare.
    _, r = responder(cfg)
    # Check the answer.
    assert ask(r, "describe the room") == "Nothing detected."


# Asking about one side must describe only that side.
def test_describe_side(cfg):
    # Prepare.
    w, r = responder(cfg)
    # A bed on the right.
    w.apply_event(event("b", "bed", ["right_near"]), now=100)
    # A cup on the right.
    w.apply_event(event("k", "cup", ["right_close"]), now=100)
    # Both must be mentioned, nearest first.
    assert ask(r, "what's on my right") == "On your right: Cup, close. Bed, near."
    # The left must be empty.
    assert ask(r, "what's on my left") == "Nothing on your left."


# "Is the path clear" must work in each situation.
def test_path_clear_variants(cfg):
    # Prepare.
    w, r = responder(cfg)
    # Nothing in view.
    assert ask(r, "is the path clear") == "Nothing I can detect is in your path."
    # A table far ahead.
    w.apply_event(event("t", "dining table", ["ahead_far"]), now=100)
    # The path is clear for now.
    assert ask(r, "is the path clear") == "Nothing I can detect close ahead. Further on: Table, ahead, far."
    w.apply_event(event("k", "cup", ["ahead_close"]), now=100)       # items don't block the path
    # It must still be clear.
    assert ask(r, "is the path clear").startswith("Nothing I can detect close ahead")
    # A chair close ahead.
    w.apply_event(event("c", "chair", ["ahead_close"]), now=100)
    # A couch on the left.
    w.apply_event(event("s", "couch", ["left_near"]), now=100)
    # It mustn't be clear, and the right must be free.
    assert ask(r, "is the path clear") == "Not clear. Ahead: Chair, close. Nothing near on your right."


# The app must be able to look for objects on one side.
def test_find_object_on_a_side(cfg):
    # Prepare.
    w, r = responder(cfg)
    # A chair on the right.
    w.apply_event(event("c", "chair", ["right_near"]), now=100)
    # There must be none on the left.
    assert ask(r, "is there a chair on my left") == "I don't see a chair on your left."
    # There must be one on the right.
    assert ask(r, "is there a chair on my right") == "Chair, right, near."


# ------------------------------------------------------------------ household objects and mirror

# Small items must never cause warnings.
def test_items_are_never_warnings(cfg):
    # Create the memory and the rules.
    w, pol = WorldModel(cfg), AlertPolicy(cfg)
    # A cup.
    cup = w.apply_event(event("k", "cup", ["ahead_close"]), now=100)
    # A bed.
    bed = w.apply_event(event("b", "bed", ["ahead_close"]), now=100)
    # The cup mustn't cause a warning.
    assert pol.priority(cup, 100) == P_INFO and pol.evaluate(cup, 100) is None
    # The bed must.
    assert pol.evaluate(bed, 100).text == "Bed, ahead, close."


# The mirror setting must swap left and right.
def test_mirror_swaps_left_and_right(cfg):
    # Turn it on.
    cfg.frigate.mirror = True
    # Create the memory.
    w = WorldModel(cfg)
    # Left must become right.
    assert w.apply_event(event("a", "chair", ["left_close"]), now=100).direction == "right"
    # Ahead must stay ahead.
    assert w.apply_event(event("b", "chair", ["ahead_near"]), now=100).direction == "ahead"
    # Set the picture size.
    cfg.frigate.detect_width, cfg.frigate.detect_height = 1000, 1000
    # A person on the right of the picture must be on the left.
    assert w.apply_event(event("c", "person", box=[850, 200, 950, 700]), now=100).direction == "left"


# ------------------------------------------------------------------ objects already in view

# Pretend answers from Frigate about what's in view.
API_EVENTS = [
    # A chair (should be added).
    {"id": "1-chair", "camera": "front_door", "label": "chair", "zones": ["ahead_close"],
     "start_time": 50.0, "end_time": None, "sub_label": None, "data": {"box": [0.4, 0.6, 0.15, 0.38], "score": 0.8}},
    # A person (should be added).
    {"id": "2-person", "camera": "front_door", "label": "person", "zones": ["ahead_close", "left_far"],
     "start_time": 90.0, "end_time": None, "sub_label": ["Morgan", 0.92],
     "data": {"box": [0.05, 0.2, 0.1, 0.5], "score": 0.9}},
    # On a different camera (should be skipped).
    {"id": "3-other", "camera": "garage", "label": "car", "zones": [], "start_time": 10.0,
     "end_time": None, "data": {"box": [0.1, 0.1, 0.2, 0.2]}},
    # Already gone (should be skipped).
    {"id": "4-done", "camera": "front_door", "label": "chair", "zones": [], "start_time": 10.0,
     "end_time": 20.0, "data": {}},
]


# Objects already in view must be loaded.
def test_seed_adds_objects_already_in_view(cfg):
    # Create the memory and the rules.
    w, pol = WorldModel(cfg), AlertPolicy(cfg)
    # Two must be added.
    assert w.seed(API_EVENTS, now=100) == 2
    # Get them.
    chair, person = w.get("1-chair"), w.get("2-person")
    # The chair must be in the right place.
    assert (chair.direction, chair.range, chair.stationary) == ("ahead", "close", True)
    # A person's "zones" are all zones they ever entered, so they are placed by their box instead.
    # The person must be placed by their position in the picture.
    assert (person.direction, person.zones, person.name(0.8)) == ("left", [], "Morgan")
    assert pol.evaluate(chair, 100) is None                       # old frame: not a fresh warning
    assert w.seed(API_EVENTS, now=101) == 0                       # already known: left alone
    assert [o.id for o in w.visible(100 + cfg.frigate.stale_s + 1)] == ["1-chair"]  # furniture stays


# A pretend Frigate web interface.
class FakeHTTP:
    # events: what it should answer.
    def __init__(self, events):
        # Keep them, and count the requests.
        self.events, self.calls = events, 0

    # The objects in view.
    def in_progress_events(self):
        # Count the request.
        self.calls += 1
        # Return them.
        return self.events

    # The known faces.
    def face_names(self):
        # There are none.
        return []

    # The frame rate.
    def camera_fps(self):
        # It isn't known.
        return None


# Prepares an app that uses the pretend Frigate.
def _app(tmp_path, cfg, events):
    # Keep the logs in a temporary folder.
    cfg.log_dir = str(tmp_path)
    # No sign reading.
    cfg.sign_reading.enabled = False
    # Don't contact Frigate during setup.
    cfg.frigate.api_url = ""
    # Create the app.
    app = App(cfg, dry_run=True, listen="none", use_mqtt=True)
    # Swap in the pretend Frigate.
    app.http = FakeHTTP(events)
    # Give it an address, so that it gets used.
    app.cfg.frigate.api_url = "http://test"
    # Ask for what's in view.
    app._want_seed()
    # Return the app.
    return app


# Objects must be loaded at the start, and when the camera comes back.
def test_app_seeds_on_start_and_after_camera_returns(tmp_path, cfg):
    # Prepare the app.
    app = _app(tmp_path, cfg, API_EVENTS)
    # Load them.
    app.seed_from_frigate(now=100)
    # The chair must be there, after one request.
    assert app.world.get("1-chair") is not None and app.http.calls == 1
    # Try again.
    app.seed_from_frigate(now=200)
    assert app.http.calls == 1                                    # only when wanted
    # Turn on the voice.
    app.speaker.start()
    # The camera comes online.
    app.on_mqtt("frigate/front_door/status/detect", b"online")
    app.on_mqtt("frigate/front_door/status/detect", b"offline")   # clears the world
    # Nothing must be in view.
    assert app.world.visible(100) == []
    # Try to load while the camera is offline.
    app.seed_from_frigate(now=300)
    assert app.http.calls == 1                                    # not while the camera is off
    app.on_mqtt("frigate/front_door/status/detect", b"online")    # "Camera back." -> reload
    # Load them again.
    app.seed_from_frigate(now=301)
    # Wait for the speech.
    app.speaker.wait_idle()
    # Turn off the voice.
    app.speaker.close()
    # There must have been a second request, and the chair must be back.
    assert app.http.calls == 2 and app.world.get("1-chair") is not None
    # Read the kinds of entry in the log.
    logged = [json.loads(line)["kind"] for f in tmp_path.glob("*.jsonl") for line in f.read_text().splitlines()]
    # Both loads must be there.
    assert logged.count("seeded") == 2


# If Frigate doesn't answer, the app must try again.
def test_seed_retries_when_api_unavailable(tmp_path, cfg):
    # Prepare an app where Frigate doesn't answer.
    app = _app(tmp_path, cfg, None)
    # Try.
    app.seed_from_frigate(now=100)
    # Try again 5 seconds later.
    app.seed_from_frigate(now=105)
    assert app.http.calls == 1                                    # waits 10 s between tries
    # Now Frigate answers.
    app.http.events = API_EVENTS
    # Try again after 11 seconds.
    app.seed_from_frigate(now=111)
    # It must have worked.
    assert app.http.calls == 2 and app.world.get("1-chair") is not None


# ------------------------------------------------------------------ speech timing

# The voice must report when sound really starts.
def test_speaker_reports_when_audio_starts():
    # The voice settings.
    from frigate_voice.config import SpeechOutCfg
    # The pretend and real voices.
    from frigate_voice.speech_out import PrintBackend, Speaker

    # A pretend voice that takes a while to prepare.
    class SlowSynth(PrintBackend):
        # It reports its own start.
        reports_start = True

        # "Speak" the text.
        def speak(self, text, pan, speaker):
            time.sleep(0.2)          # synthesis
            # Report the start.
            speaker.started()
            # Then print it.
            super().speak(text, pan, speaker)

    # Create a voice that uses it.
    s = Speaker(SpeechOutCfg(earcons=False), SlowSynth())
    # The starts reported.
    started = []
    # Record the text and the delay.
    s.on_start = lambda text, meta: started.append((text, time.time() - meta["origin"]))
    # Turn it on.
    s.start()
    # Say something.
    s.say("Chair, ahead, close.", 1.0, meta={"origin": time.time()})
    # Wait for it to finish.
    s.wait_idle()
    # Turn it off.
    s.close()
    # The delay must include the preparation time.
    assert started[0][0] == "Chair, ahead, close." and started[0][1] >= 0.2


# The log must show how quickly a question was answered.
def test_app_logs_answer_latency(tmp_path, cfg):
    # Keep the logs in a temporary folder.
    cfg.log_dir = str(tmp_path)
    # Don't contact Frigate.
    cfg.frigate.api_url = ""
    # No sign reading.
    cfg.sign_reading.enabled = False
    # Create the app.
    app = App(cfg, dry_run=True, listen="none", use_mqtt=False)
    # Turn on the voice.
    app.speaker.start()
    # Ask a question.
    app.on_text("what's ahead")
    # Wait for the answer.
    app.speaker.wait_idle()
    # Turn off the voice.
    app.speaker.close()
    # Read the log.
    records = [json.loads(line) for f in tmp_path.glob("*.jsonl") for line in f.read_text().splitlines()]
    # Find where speech started.
    started = [r for r in records if r["kind"] == "started"]
    # It must be a reply, within a second.
    assert started[0]["of"] == "reply" and 0 <= started[0]["latency_s"] < 1


# ------------------------------------------------------------------ report and CPU

# Writes a pretend log file.
def _write_log(path, records):
    # One line for each record.
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")


# A good 30-minute run must pass.
def test_report_passes_a_good_30_minute_run(tmp_path):
    # A made-up start time.
    t0 = 1_800_000_000.0
    # The session starts.
    recs = [{"t": t0, "kind": "session_start", "version": "0.2.0", "camera": "front_door"}]
    # Ten warnings, all quick enough.
    recs += [{"t": t0 + 10 + i, "kind": "started", "of": "warning", "latency_s": 0.8 + i * 0.05} for i in range(10)]
    # Two commands (one not understood) and their answers.
    recs += [{"t": t0 + 60, "kind": "command", "intent": "who"},
             {"t": t0 + 61, "kind": "started", "of": "reply", "latency_s": 0.6},
             {"t": t0 + 62, "kind": "command", "intent": "unknown"},
             {"t": t0 + 63, "kind": "started", "of": "reply", "latency_s": 0.5}]
    # Five CPU measurements.
    recs += [{"t": t0 + 10 * i, "kind": "cpu", "percent": 50.0} for i in range(1, 6)]
    # A status message and a proper ending.
    recs += [{"t": t0 + 5, "kind": "status", "text": "Navigation ready."},
             {"t": t0 + 1900, "kind": "session_end", "seconds": 1900}]
    # Write the log.
    _write_log(tmp_path / "a.jsonl", recs)
    # Read it back: there must be one session.
    (s,) = read_sessions([str(tmp_path / "a.jsonl")])
    # Write its report.
    text, row = summarize(s, 1)
    # The counts must be right.
    assert s.commands == 2 and s.not_understood == 1 and s.clean
    # The warnings must pass.
    assert "[PASS] Warning within 1.5 s, 9 of 10" in text
    # The long run must pass.
    assert "[PASS] 30-minute run without a crash" in text
    # The overall result must be a pass.
    assert "| Passed |" in row and "Frigate Voice 0.2.0" in row


# A slow run that crashed must fail.
def test_report_fails_slow_warnings_and_crash(tmp_path):
    # A made-up start time.
    t0 = 1_800_000_000.0
    # The session starts.
    recs = [{"t": t0, "kind": "session_start", "version": "0.2.0"}]
    # Ten warnings, of which three are too slow.
    recs += [{"t": t0 + i, "kind": "started", "of": "warning", "latency_s": 2.0 if i < 3 else 1.0} for i in range(10)]
    recs += [{"t": t0 + 1850, "kind": "status", "text": "Chair"}]  # log just stops: no session_end
    # Write the log.
    _write_log(tmp_path / "b.jsonl", recs)
    # Write its report.
    text, row = summarize(read_sessions([str(tmp_path / "b.jsonl")])[0], 1)
    # The warnings must fail.
    assert "[FAIL] Warning within 1.5 s, 9 of 10" in text
    # The long run must fail, and so must the overall result.
    assert "[FAIL] 30-minute run without a crash" in text and "| Failed |" in row


# CPU use must be worked out correctly.
def test_cpu_meter(tmp_path):
    # A pretend statistics file.
    stat = tmp_path / "stat"
    # Its first reading.
    stat.write_text("cpu  100 0 100 800 0 0 0 0 0 0\n")
    # Create the meter.
    m = CpuMeter(str(stat))
    stat.write_text("cpu  200 0 200 1000 0 0 0 0 0 0\n")   # +200 busy, +200 idle
    # Half busy and half idle must give 50%.
    assert m.sample() == 50.0
    # A missing file must not cause a crash.
    assert CpuMeter("/no/such/file").sample() is None


# ------------------------------------------------------------------ the config files agree with the code

# The Frigate configuration files must match the app.
def test_frigate_config_files_match_the_app():
    # For reading them.
    import yaml
    # The app's object table.
    from frigate_voice.config import DEFAULT_OBJECTS, PROJECT_DIR
    # The app's object words.
    from frigate_voice.intents import OBJECT_WORDS
    # For each file:
    for name in ("frigate-config-snippet.yml", "deploy/frigate-phase5-additions.yml"):
        # Read its camera section.
        cam = yaml.safe_load((PROJECT_DIR / name).read_text())["cameras"]["front_door"]
        # It must track the same objects as the app.
        assert set(cam["objects"]["track"]) == set(DEFAULT_OBJECTS), name
        # It must have the same zones as the app.
        assert set(cam["zones"]) == {f"{d}_{r}" for d in ("left", "ahead", "right")
                                     for r in ("close", "near", "far")}, name
    # Read one of them.
    snippet = yaml.safe_load((PROJECT_DIR / "frigate-config-snippet.yml").read_text())
    # Get its picture size.
    detect = snippet["cameras"]["front_door"]["detect"]
    # The app's default settings.
    c = Config()
    # The picture sizes must match.
    assert (detect["width"], detect["height"]) == (c.frigate.detect_width, c.frigate.detect_height)
    # Every object the user can ask for must be one the app knows.
    assert set(OBJECT_WORDS.values()) <= set(DEFAULT_OBJECTS)


# ------------------------------------------------------------------ demo replay settings

# A demo replay with no config.yaml uses the example settings; a normal run doesn't.
def test_replay_without_config_uses_example_settings(tmp_path, monkeypatch):
    # The function under test.
    from frigate_voice.app import choose_config
    # A project folder holding only the example settings.
    project = tmp_path / "project"
    project.mkdir()
    (project / "config.example.yaml").write_text("frigate:\n  camera: front_door\n")
    # Point the app at that folder, and run from an empty folder.
    monkeypatch.setattr("frigate_voice.config.PROJECT_DIR", project)
    monkeypatch.chdir(tmp_path)
    # A replay falls back to the example.
    assert choose_config("config.yaml", replay=True) == project / "config.example.yaml"
    # A normal run keeps the built-in defaults (and warns).
    assert choose_config("config.yaml", replay=False) is None
    # A file named with -c is never swapped for the example.
    assert choose_config("mine.yaml", replay=True) is None
    # Once config.yaml exists, it wins.
    (project / "config.yaml").write_text("frigate:\n  camera: porch\n")
    assert choose_config("config.yaml", replay=True) == project / "config.yaml"
