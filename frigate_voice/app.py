# FILE: app.py - the heart of Frigate Voice. It connects all the other parts and runs the main loop:
# Frigate messages -> world memory -> warnings -> speech, and voice commands -> answers -> speech.
"""Wires everything together: Frigate in, voice in, speech out."""
# Allow newer type hints on all supported Python versions.
from __future__ import annotations

# Reads command-line options such as --check.
import argparse
# Reads and writes JSON, the format of Frigate's messages and our logs.
import json
# For writing log messages.
import logging
# Threads and locks, as several things happen at once.
import threading
# The current time.
import time
# Handles file and folder locations.
from pathlib import Path

# The app's version number.
from . import __version__
# Message priorities and the warning rules.
from .alerts import P_RESPONSE, P_STATUS, P_URGENT, AlertPolicy, sort_key
# The settings.
from .config import Config, load_config
# The connection to Frigate.
from .frigate import FrigateHTTP, FrigateMQTT
# Understands voice commands.
from .intents import IntentParser
# Answers voice commands.
from .responder import Responder, State
# Speaks out loud.
from .speech_out import PrintBackend, Speaker
# Remembers what the camera sees.
from .world import WorldModel

# The app's main logger.
log = logging.getLogger("frigate_voice")


# Measures how busy the computer is, as evidence for the project's CPU requirement.
class CpuMeter:
    """Whole-system CPU use from /proc/stat (Linux). sample() returns percent since the last call."""

    # path: the Linux file that holds CPU statistics.
    def __init__(self, path: str = "/proc/stat"):
        # Keep its location.
        self.path = path
        # Take a first reading to compare with later.
        self._last: tuple[int, int] | None = self._read()

    # Read the CPU counters.
    def _read(self) -> tuple[int, int] | None:
        # The file may not exist.
        try:
            # Open it.
            with open(self.path, encoding="ascii") as f:
                # Read the numbers from its first line (after the word "cpu").
                values = [int(v) for v in f.readline().split()[1:]]
        except Exception:  # noqa: BLE001  (not Linux)
            # No reading available.
            return None
        idle = values[3] + (values[4] if len(values) > 4 else 0)   # idle + iowait
        # Return the total time and the idle time.
        return sum(values), idle

    # Get the CPU use since the last call.
    def sample(self) -> float | None:
        # Take a new reading.
        now = self._read()
        # Swap it with the previous one.
        last, self._last = self._last, now
        # If they can't be compared...
        if now is None or last is None or now[0] <= last[0]:
            # ...there's no answer.
            return None
        # How much total and idle time has passed.
        total, idle = now[0] - last[0], now[1] - last[1]
        # The busy share, as a percentage.
        return round(100.0 * (1 - idle / total), 1)


# Saves the app's warnings and errors in its log file.
class _LogErrorsToFile(logging.Handler):
    """Copies warnings and errors into the day's JSON-lines log, so a test run's log is complete."""

    # app: whose log file to write to.
    def __init__(self, app: "App"):
        # Handle warnings and anything more serious.
        super().__init__(level=logging.WARNING)
        # Keep the app.
        self.app = app

    # Called automatically for each log message.
    def emit(self, record: logging.LogRecord) -> None:
        # Logging must never crash the app.
        try:
            # Write it as either an error or a warning.
            self.app.log_event("error" if record.levelno >= logging.ERROR else "log_warning",
                               source=record.name, text=record.getMessage())
        # If that failed...
        except Exception:  # noqa: BLE001
            # ...ignore it.
            pass


# The Frigate Voice application.
class App:
    # dry_run: print instead of speaking. listen: how commands are entered. use_mqtt: connect to Frigate.
    def __init__(self, cfg: Config, *, dry_run: bool = False, listen: str | None = None,
                 use_mqtt: bool = True):
        # Keep the settings.
        self.cfg = cfg
        # The app's condition (muted, camera online...).
        self.state = State()
        # The memory of what's in view.
        self.world = WorldModel(cfg)
        # The warning rules.
        self.policy = AlertPolicy(cfg)
        # The voice (or the screen in a dry run).
        self.speaker = Speaker(cfg.speech_out, PrintBackend() if dry_run else None)
        # For asking Frigate questions.
        self.http = FrigateHTTP(cfg.frigate)
        # The command understander, given the names of known people.
        self.parser = IntentParser(self._load_names(), cfg.speech_in.wake_word)
        # The sign reader, if available.
        self.sign_reader = self._make_sign_reader()
        # The part that answers commands.
        self.responder = Responder(cfg, self.world, self.policy, self.state, self.speaker,
                                   read_sign=self._read_sign if self.sign_reader else None)
        # How commands are entered: the option given, or the setting.
        self.listen = listen or cfg.speech_in.engine
        # Keep whether to connect.
        self.use_mqtt = use_mqtt
        # The live connection to Frigate, unless turned off.
        self.mqtt = FrigateMQTT(cfg.frigate, self.on_mqtt, self.on_mqtt_connection) if use_mqtt else None
        # The voice listener; made later.
        self.voice = None
        # A signal that tells the app to stop.
        self._stop = threading.Event()
        # Stops two threads writing to the log at once.
        self._lock = threading.Lock()
        # When the app started.
        self._started_at = time.time()
        # Whether "Navigation ready" has been said.
        self._announced_ready = False
        # Whether to ask Frigate what's already in view.
        self._seed_wanted = bool(use_mqtt and cfg.frigate.seed_from_api and cfg.frigate.api_url)
        # When that was last tried.
        self._seed_tried = 0.0
        # Have the voice tell us when it starts speaking, to measure delays.
        self.speaker.on_start = self._on_speech_start
        # Objects whose urgent warning couldn't be spoken because the voice was busy.
        self._missed: set[str] = set()
        # Stops two threads deciding on warnings at once.
        self._alert_lock = threading.Lock()
        # Have the voice tell us when it's free, to speak them.
        self.speaker.on_idle = self.speak_missed
        # Make the log folder if needed.
        Path(cfg.log_dir).mkdir(parents=True, exist_ok=True)
        # Open today's log file, adding to the end.
        self._log_file = open(Path(cfg.log_dir) / time.strftime("%Y-%m-%d.jsonl"), "a", encoding="utf-8")

    # ------------------------------------------------------------------ setup helpers

    # Get the names of known people.
    def _load_names(self) -> list[str]:
        # Ask Frigate, if its address is set.
        names = self.http.face_names() if self.cfg.frigate.api_url else None
        # Combine with the names in config.yaml, without repeats.
        return sorted(set((names or []) + list(self.cfg.faces.known_names)))

    # Prepare sign reading.
    def _make_sign_reader(self):
        # If it's turned off...
        if not self.cfg.sign_reading.enabled:
            # ...don't.
            return None
        # The OCR software may not be installed.
        try:
            # Load it only if needed.
            from .sign_reader import SignReader
            # Create the reader.
            return SignReader(self.cfg.sign_reading)
        # If that failed...
        except Exception as e:  # noqa: BLE001
            # ...log why...
            log.info("Sign reading unavailable: %s", e)
            # ...and carry on without it.
            return None

    # Take a picture and read the text in it.
    def _read_sign(self) -> str | None:
        # Get a picture from the camera.
        jpeg = self.http.frame_jpeg()
        # If there isn't one...
        if jpeg is None:
            # ...report failure.
            return None
        # Reading may fail.
        try:
            # Return the text.
            return self.sign_reader.read(jpeg)
        # If it failed...
        except Exception as e:  # noqa: BLE001
            # ...log why...
            log.warning("Sign reading failed: %s", e)
            # ...and return no text.
            return ""

    # ------------------------------------------------------------------ speech + logging

    # Say something out loud and record it in the log.
    def say(self, text: str, priority: float, pan: str | None = None, queue_if_busy: bool = False,
            kind: str = "message", object_id: str | None = None, origin: float | None = None) -> bool:
        """origin: when the thing being reported happened (the camera frame for a warning, the end of
        recognition for an answer). The log then records how long it took until speech began."""
        # Details to get back when the speech begins.
        meta = {"kind": kind, "origin": origin, "object_id": object_id}
        # Hand it to the voice; ok is False if it was dropped.
        ok = self.speaker.say(text, priority, pan, queue_if_busy, meta=meta)
        # Record it.
        self.log_event(kind, text=text, priority=priority, pan=pan, spoken=ok, object_id=object_id)
        # Return whether it will be spoken.
        return ok

    # Called when speech actually begins.
    def _on_speech_start(self, text: str, meta: dict | None) -> None:
        # Use an empty set of details if there are none.
        meta = meta or {}
        # When the thing being reported happened.
        origin = meta.get("origin")
        # The delay from then until now, in seconds.
        latency = round(time.time() - origin, 3) if origin else None
        # Record it; report.py uses this as test evidence.
        self.log_event("started", of=meta.get("kind"), text=text, latency_s=latency,
                       object_id=meta.get("object_id"))

    # Add one line to the log file.
    def log_event(self, kind: str, **data) -> None:
        # Build the record: time, kind and details.
        record = {"t": round(time.time(), 3), "kind": kind, **data}
        # One thread at a time.
        with self._lock:
            # Write it as a line of JSON.
            self._log_file.write(json.dumps(record) + "\n")
            # Save it right away, in case of a crash.
            self._log_file.flush()

    # ------------------------------------------------------------------ Frigate input

    # Called when the MQTT connection starts or ends.
    def on_mqtt_connection(self, ok: bool) -> None:
        # Remember the connection's condition.
        self.state.extras["mqtt_connected"] = ok
        # If connected...
        if ok:
            # ...remember that it has worked at least once.
            self.state.extras["mqtt_ever"] = True
        # If a working connection was lost:
        if not ok and self.state.extras.get("mqtt_ever"):
            # Frigate can't be reached.
            self.state.frigate_online = False
            # Forget what was in view, as it's out of date.
            self.world.clear()
            # Warn the user that they are no longer being protected.
            self.say("Connection to Frigate lost. Warnings are off.", P_STATUS, queue_if_busy=True,
                     kind="status")

    # Handles each message from Frigate.
    def on_mqtt(self, topic: str, payload: bytes, now: float | None = None) -> None:
        # Use the current time unless one was given.
        now = time.time() if now is None else now
        # The topic prefix.
        p = self.cfg.frigate.topic_prefix
        # Decode the message into text.
        text = payload.decode("utf-8", "replace").strip()
        # Frigate is definitely sending messages.
        self.state.extras["frigate_seen"] = True
        # Split the topic, e.g. "frigate/reolink1/detect/state".
        parts = topic.split("/")
        # Is it about a camera's condition?
        if len(parts) == 4 and parts[0] == p and parts[2:] in (["status", "detect"], ["detect", "state"]):
            # Which camera?
            camera = parts[1]
            # Remember the cameras that exist.
            self.state.extras.setdefault("cameras_seen", set()).add(camera)
            # If it isn't ours...
            if camera != self.cfg.frigate.camera:
                # ...ignore it.
                return
            # The video's condition:
            if parts[2] == "status":
                # Update whether the camera is online.
                self._set_camera(text == "online")
            else:  # detect/state ON|OFF (retained)
                # Remember whether detection is on.
                self.state.extras["detect_state"] = text.upper()
                # If it's on and Frigate is working...
                if text.upper() == "ON" and self.state.frigate_online is not False:
                    # ...the camera is ready.
                    self._camera_alive()
            # Done with this message.
            return
        # Is it about an object?
        if topic == f"{p}/events":
            # Update the memory.
            obj = self.world.apply_event(json.loads(text), now)
            # If the object is in view:
            if obj is not None:
                # The camera must be working.
                self._camera_alive()
                # Decide whether to warn.
                self._consider(obj, now)
        # Is it about a face?
        elif topic == f"{p}/tracked_object_update":
            # Decode it.
            data = json.loads(text)
            # Update the memory.
            obj = self.world.apply_face(data, now)
            # If we're tracking that person:
            if obj is not None:
                # Record it.
                self.log_event("face", id=obj.id, name=data.get("name"), score=data.get("score"))
                # Decide whether to announce them.
                self._consider(obj, now)
        # Is it about Frigate itself?
        elif topic == f"{p}/available":
            # Update whether Frigate is online.
            self._set_frigate(text == "online")

    # Decide whether to speak about an object.
    def _consider(self, obj, now: float) -> None:
        # One thread at a time.
        with self._alert_lock:
            # Decide.
            self._consider_locked(obj, now)

    # The same, with the lock held.
    def _consider_locked(self, obj, now: float) -> None:
        # If warnings are off or the camera is down...
        if self.state.muted or self.state.camera_online is False:
            # ...don't.
            return
        # Has a known person arrived?
        arrival = self.policy.arrival(obj, now)
        # Is a warning needed?
        alert = self.policy.evaluate(obj, now)
        # If there's a warning that matters more than any arrival:
        if alert and (arrival is None or alert.priority < arrival.priority):
            # Say it.
            self._warn(alert, obj, now)
        # Otherwise, if someone arrived:
        elif arrival:
            # Say it.
            if self.say(arrival.text, arrival.priority, arrival.pan, kind="arrival", object_id=obj.id,
                        origin=obj.frame_time):
                # If it was spoken, remember it.
                self.policy.mark_spoken(arrival, obj, now)

    # Speak a warning. If it's urgent and the voice is busy, keep it for later.
    def _warn(self, alert, obj, now: float) -> None:
        # Say it.
        if self.say(alert.text, alert.priority, alert.pan, kind="warning", object_id=obj.id,
                    origin=obj.frame_time):
            # If it was spoken, remember so as not to repeat it.
            self.policy.mark_spoken(alert, obj, now)
            # It's no longer missed.
            self._missed.discard(obj.id)
        # If it wasn't, and it's urgent...
        elif alert.priority <= P_URGENT:
            # ...keep it.
            self._missed.add(obj.id)

    # Speak the most urgent warning that was missed, if it's still true.
    def speak_missed(self) -> None:
        """Called when the voice is free, and every second. Frigate may send nothing more about an
        obstacle that stays put, so its warning can't wait for the next message. Each one is checked
        again against what is in view now, because the scene may have changed."""
        # One thread at a time.
        with self._alert_lock:
            # If nothing was missed...
            if not self._missed:
                # ...there's nothing to do.
                return
            # If warnings are off, the camera is down or the app is closing...
            if self.state.muted or self.state.camera_online is False or self._stop.is_set():
                # ...forget them.
                self._missed.clear()
                # Done.
                return
            # While the user is giving a command...
            if getattr(self.voice, "listening", False):
                # ...wait, or the microphone would miss it.
                return
            # The time now.
            now = time.time()
            # Those still in view.
            objs = [o for o in self.world.visible(now) if o.id in self._missed]
            # Forget the rest.
            self._missed = {o.id for o in objs}
            # Most urgent first:
            for obj in sorted(objs, key=lambda o: sort_key(o, self.policy, now)):
                # Does it still need a warning?
                alert = self.policy.evaluate(obj, now, check_age=False)
                # Forget it (_warn keeps it if it's urgent and the voice is busy again).
                self._missed.discard(obj.id)
                # If it does...
                if alert is not None:
                    # ...speak it. The others wait until it's finished.
                    self._warn(alert, obj, now)
                    # Done for now.
                    return

    # Frigate went online or offline.
    def _set_frigate(self, online: bool) -> None:
        # What it was before.
        was = self.state.frigate_online
        # Save the new condition.
        self.state.frigate_online = online
        # If it has just gone offline:
        if not online and was is not False:
            # Forget what was in view.
            self.world.clear()
            # Tell the user.
            self.say("Frigate is offline. Warnings are off.", P_STATUS, queue_if_busy=True, kind="status")
        # If it has just come back:
        elif online and was is False:
            # Tell the user.
            self.say("Frigate is back.", P_STATUS, queue_if_busy=True, kind="status")
            # Ask what's in view.
            self._want_seed()

    # The camera went online or offline.
    def _set_camera(self, online: bool) -> None:
        # What it was before.
        was = self.state.camera_online
        # Save the new condition.
        self.state.camera_online = online
        # If it has just gone offline:
        if not online and was is not False:
            # Forget what was in view.
            self.world.clear()
            # Tell the user.
            self.say("Camera lost. Warnings are off.", P_STATUS, queue_if_busy=True, kind="status")
        # If it's online:
        elif online:
            # And it was offline before:
            if was is False:
                # Tell the user.
                self.say("Camera back.", P_STATUS, queue_if_busy=True, kind="status")
                # Ask what's in view.
                self._want_seed()
            # Say "Navigation ready" if not yet said.
            self._ready()

    # There's evidence that the camera works.
    def _camera_alive(self) -> None:
        # If we didn't know yet:
        if self.state.camera_online is None:
            # Now we do.
            self.state.camera_online = True
            # Say "Navigation ready".
            self._ready()

    # Another way to check the camera.
    def _check_camera_by_http(self, now: float) -> None:
        """Every 10 s until ready: ask Frigate's API whether frames are arriving from our camera."""
        # If it was checked within 10 seconds...
        if now - self.state.extras.get("fps_checked", 0) < 10:
            # ...wait.
            return
        # Remember when it was checked.
        self.state.extras["fps_checked"] = now
        # Ask for the frame rate.
        fps = self.http.camera_fps()
        # If frames are arriving...
        if fps:
            # ...the camera works.
            self._camera_alive()

    # Request a list of what's in view.
    def _want_seed(self) -> None:
        # If that's possible and turned on:
        if self.use_mqtt and self.cfg.frigate.seed_from_api and self.cfg.frigate.api_url:
            # Mark it as wanted.
            self._seed_wanted = True
            # Allow it to happen right away.
            self._seed_tried = 0.0

    # Load what's already in view from Frigate.
    def seed_from_frigate(self, now: float) -> None:
        """Load objects Frigate is already tracking. Stationary furniture sends no MQTT messages while
        it stays put, so without this it would be missing after start-up or after the camera returns.
        Retries every 10 s until Frigate's API answers."""
        # If it isn't wanted or was tried recently...
        if not self._seed_wanted or now - self._seed_tried < 10:
            # ...do nothing.
            return
        # If the camera or Frigate is down...
        if self.state.camera_online is False or self.state.frigate_online is False:
            # ...do nothing.
            return
        # Remember when it was tried.
        self._seed_tried = now
        # Ask Frigate.
        events = self.http.in_progress_events()
        # If it didn't answer...
        if events is None:
            # ...try again later.
            return
        # It worked, so it's no longer wanted.
        self._seed_wanted = False
        # Add the objects to the memory.
        added = self.world.seed(events, now)
        # Record it.
        self.log_event("seeded", found=len(events), added=added)
        # If any were added...
        if added:
            # ...log how many.
            log.info("Loaded %d object(s) already in view from Frigate", added)

    # Work out why the app isn't ready, and how to fix it.
    def waiting_reason(self) -> str:
        """The most specific explanation for not being ready yet (spoken and logged)."""
        # Short name for the stored facts.
        x = self.state.extras
        # Short name for the Frigate settings.
        f = self.cfg.frigate
        # Our camera's name.
        cam = f.camera
        # The cameras Frigate has told us about.
        seen = sorted(x.get("cameras_seen", set()))
        # Problem 1: not connected to the MQTT broker.
        if not x.get("mqtt_connected"):
            # Log the details.
            log.error("Can't connect to the MQTT broker at %s:%s. Is Mosquitto running? "
                      "(docker ps | grep mosquitto)", f.mqtt_host, f.mqtt_port)
            # What to tell the user.
            return "Can't reach the message broker. Check that Mosquitto is running."
        # Problem 2: connected, but nothing from Frigate.
        if not x.get("frigate_seen"):
            # Log the details.
            log.error("Connected to MQTT but no messages from Frigate on '%s/#'. In Frigate's config.yml set "
                      "mqtt: enabled: true and host: mosquitto, then restart Frigate.", f.topic_prefix)
            # What to tell the user.
            return "Connected, but Frigate isn't sending messages. Turn on MQTT in Frigate's settings."
        # Problem 3: the camera's name is wrong.
        if seen and cam not in seen:
            # Log the details.
            log.error("Frigate reports cameras %s, but frigate.camera is '%s' in %s.", seen, cam,
                      self.cfg.source or "the defaults (no config.yaml found)")
            # What to tell the user.
            return f"Frigate has no camera called {cam}. Set the camera name in config dot yaml."
        # Problem 4: detection is turned off.
        if x.get("detect_state") == "OFF":
            # Log the details.
            log.error("Detection is OFF for %s. Set detect: enabled: true in Frigate.", cam)
            # What to tell the user.
            return f"Detection is turned off for {cam} in Frigate."
        # Problem 5: Frigate is offline.
        if self.state.frigate_online is False:
            # What to tell the user.
            return "Frigate is offline."
        # Problem 6: no video from the camera.
        log.warning("Frigate is connected but no frames from %s yet. Check the camera feed in the Frigate UI.", cam)
        # What to tell the user.
        return "Waiting for camera. Check the camera feed in Frigate."

    # Announce that the app is ready.
    def _ready(self) -> None:
        # Only if not already done:
        if not self._announced_ready:
            # Mark it as done.
            self._announced_ready = True
            # Say it.
            self.say("Navigation ready.", P_STATUS, queue_if_busy=True, kind="status")

    # ------------------------------------------------------------------ voice input

    # Handles each voice (or typed) command.
    def on_text(self, text: str) -> None:
        # The time, for measuring the delay.
        heard_at = time.time()
        # Work out what the user wants.
        intent = self.parser.parse(text)
        # Record it.
        self.log_event("command", heard=text, intent=intent.name, slots=intent.slots)
        # Get the answer.
        reply = self.responder.handle(intent)
        # If there isn't one...
        if reply is None:
            # ...there's nothing to say.
            return
        # Unless this was "repeat"...
        if intent.name != "repeat":
            # ...remember the answer for next time.
            self.state.last_reply = reply.text
        # Say the answer.
        self.say(reply.text, P_RESPONSE, reply.pan, queue_if_busy=True, kind="reply", origin=heard_at)

    # Say a status message.
    def _notice(self, text: str) -> None:
        # Speak it with the highest priority.
        self.say(text, P_STATUS, queue_if_busy=True, kind="status")

    # Start listening for commands.
    def _start_voice(self) -> None:
        # Typed commands:
        if self.listen == "text":
            # Load the keyboard listener.
            from .speech_in import TextListener
            # Create it...
            self.voice = TextListener(self.on_text, self.stop)
            # ...and start it.
            self.voice.start()
        # Spoken commands:
        elif self.listen == "vosk":
            # This may fail, e.g. with no speech model.
            try:
                # Load the voice listener.
                from .speech_in import VoskListener
                # Create it...
                self.voice = VoskListener(self.cfg.speech_in, self.parser.vocabulary, self.on_text,
                                          self.speaker, self._notice)
                # ...and start it.
                self.voice.start()
                # If a key is used to start listening:
                if self.cfg.speech_in.mode == "push_to_talk":
                    # Put the key names into words...
                    keys = " or ".join(k.replace("_", " ") for k in self.cfg.speech_in.ptt_keys)
                    # ...and show them.
                    log.info("Press %s, then speak", keys)
            # If it failed:
            except Exception as e:  # noqa: BLE001
                # Get the reason to say aloud.
                spoken = getattr(e, "spoken", "Voice input isn't available.")
                # Log the details.
                log.error("Voice input unavailable: %s", e)
                # Suggest the setup check.
                log.error("Run 'python -m frigate_voice --check' for a full diagnosis.")
                # Tell the user.
                self._notice(f"{spoken} Voice commands are off.")

    # ------------------------------------------------------------------ run

    # Run the app until it's stopped.
    def run(self, replay: str | None = None) -> None:
        # Create the handler that copies errors into our log...
        self._error_handler = _LogErrorsToFile(self)
        # ...and turn it on.
        log.addHandler(self._error_handler)
        # Record the start of the session.
        self.log_event("session_start", version=__version__, camera=self.cfg.frigate.camera,
                       listen=self.listen, replay=bool(replay), settings=self.cfg.source)
        # Start the voice.
        self.speaker.start()
        # Say that we're starting.
        self.say("Starting.", P_STATUS, queue_if_busy=True, kind="status")
        # If using MQTT...
        if self.mqtt is not None:
            # ...connect to Frigate.
            self.mqtt.start()
        # Start listening for commands.
        self._start_voice()
        # If replaying a recording...
        if replay:
            # ...play it on a background thread.
            threading.Thread(target=self._replay, args=(replay,), daemon=True).start()
        # Start the timers for the checks below.
        last_names = last_cpu = time.time()
        # Start measuring CPU use.
        cpu = CpuMeter()
        # The main loop:
        try:
            # Repeat every second until told to stop.
            while not self._stop.wait(1.0):
                # The time now.
                now = time.time()
                self.world.visible(now)  # expires stale objects
                # Load what's already in view, if wanted.
                self.seed_from_frigate(now)
                # Speak any urgent warning that had to wait.
                self.speak_missed()
                if now - last_cpu >= 10:  # evidence for "average CPU at or below 80%"
                    # Reset the timer.
                    last_cpu = now
                    # Measure CPU use.
                    pct = cpu.sample()
                    # If that worked...
                    if pct is not None:
                        # ...record it.
                        self.log_event("cpu", percent=pct, tracked=len(self.world.visible(now)))
                # If not ready yet:
                if self.use_mqtt and not self._announced_ready:
                    # Check the camera.
                    self._check_camera_by_http(now)
                    # If it has taken 30 seconds, and we haven't explained why:
                    if now - self._started_at > 30 and not self.state.extras.get("waiting_said"):
                        # Remember that we have.
                        self.state.extras["waiting_said"] = True
                        # Explain the problem aloud.
                        self._notice(self.waiting_reason())
                if now - last_names > 300:  # pick up faces added in Frigate's Face Library
                    # Reset the timer.
                    last_names = now
                    # Get the latest names.
                    names = self._load_names()
                    # If they've changed:
                    if names != self.parser.names:
                        # Update the command understander.
                        self.parser.set_names(names)
                        # If using voice...
                        if hasattr(self.voice, "refresh_grammar"):
                            # ...update the speech recogniser too.
                            self.voice.refresh_grammar()
        # The user pressed Ctrl+C...
        except KeyboardInterrupt:
            # ...which is a normal way to stop.
            pass
        # However it ended...
        finally:
            # ...shut down tidily.
            self.shutdown()

    # Play back a recording, for testing without a camera.
    def _replay(self, path: str) -> None:
        """Feed recorded MQTT messages, with their original timing ("t" = seconds from start)."""
        # When playback began.
        start = time.time()
        # Go through each line of the file.
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            # If it's blank or a comment...
            if not line.strip() or line.lstrip().startswith("#"):
                # ...skip it.
                continue
            # Decode it.
            rec = json.loads(line)
            # How long until it's due.
            delay = start + float(rec.get("t", 0)) - time.time()
            # If it isn't due yet...
            if delay > 0:
                # ...wait.
                time.sleep(delay)
            if "say" in rec:  # a scripted voice command
                # Show it.
                print(f"> {rec['say']}", flush=True)
                # Handle it as if it was spoken.
                self.on_text(rec["say"])
                # Go to the next line.
                continue
            # The recorded message.
            payload = rec["payload"]
            # If it's structured data:
            if isinstance(payload, dict):
                if "after" in payload:  # make recorded frames look fresh
                    # Give it the current time.
                    payload["after"]["frame_time"] = time.time()
                # Turn it back into JSON.
                payload = json.dumps(payload)
            # Handle it as if it came from Frigate.
            self.on_mqtt(rec["topic"], str(payload).encode())
        # Wait for the speech to finish.
        self.speaker.wait_idle()
        # Unless commands are being typed...
        if self.listen != "text":
            # ...stop the app.
            self.stop()

    # Ask the app to stop.
    def stop(self) -> None:
        # Set the signal that the main loop watches.
        self._stop.set()

    # Close everything tidily.
    def shutdown(self) -> None:
        # No more warnings (Ctrl+C gets here without calling stop).
        self._stop.set()
        # Say goodbye.
        self.say("Navigation off.", P_STATUS, queue_if_busy=True, kind="status")
        # Wait up to 5 seconds for it to be spoken.
        self.speaker.wait_idle(5)
        # If listening...
        if self.voice is not None and hasattr(self.voice, "stop"):
            # ...stop.
            self.voice.stop()
        # If connected to Frigate...
        if self.mqtt is not None:
            # ...disconnect.
            self.mqtt.stop()
        # Turn off the voice.
        self.speaker.close()
        # Record the end of the session (this shows that it didn't crash).
        self.log_event("session_end", seconds=round(time.time() - self._started_at, 1))
        # If errors were being copied into the log...
        if getattr(self, "_error_handler", None) is not None:
            # ...stop that.
            log.removeHandler(self._error_handler)
        # Close the log file.
        self._log_file.close()


# Find the settings file.
def find_config(name: str) -> Path | None:
    """The settings file: as given, else next to the project (so the app works from any folder)."""
    # The project's folder.
    from .config import PROJECT_DIR
    # Make it a Path, replacing "~" with the home folder.
    p = Path(name).expanduser()
    # Look in the current folder, then the project folder.
    for c in ([p] if p.is_absolute() else [Path.cwd() / p, PROJECT_DIR / p]):
        # If it's there...
        if c.exists():
            # ...return it.
            return c
    # Not found.
    return None


# Find the settings file, falling back to the example settings for a demo replay.
def choose_config(name: str, replay: bool) -> Path | None:
    """find_config, plus: a --replay run with no config.yaml uses config.example.yaml.

    The demo replay then knows the example names, so it works straight after cloning.
    A file named with -c is never swapped for the example.
    """
    # Look for the settings file asked for.
    path = find_config(name)
    # If it's missing, this is a replay, and no other file was named...
    if path is None and replay and name == "config.yaml":
        # ...use the example settings instead.
        path = find_config("config.example.yaml")
    # The file to use, or None for the built-in defaults.
    return path


# The program starts here (called from __main__.py).
def main(argv: list[str] | None = None) -> None:
    # Set up the command-line options.
    ap = argparse.ArgumentParser(prog="frigate-voice",
                                 description="Talk to Frigate NVR and hear what it sees.")
    # Which settings file to use.
    ap.add_argument("-c", "--config", default="config.yaml", help="settings file (default config.yaml)")
    # Type commands instead of speaking.
    ap.add_argument("--text", action="store_true", help="type commands instead of speaking them")
    # Print instead of speaking.
    ap.add_argument("--dry-run", action="store_true", help="print speech instead of playing it")
    # Play back a recording.
    ap.add_argument("--replay", help="feed recorded Frigate messages from a .jsonl file (no MQTT)")
    # Check the setup.
    ap.add_argument("--check", action="store_true", help="test microphone, speech, MQTT and Frigate, then exit")
    # Show the microphones and speakers.
    ap.add_argument("--list-devices", action="store_true", help="list audio devices, then exit")
    # Summarize the test logs.
    ap.add_argument("--report", nargs="*", metavar="LOG",
                    help="summarize test-run logs (default: today's) for the test log, then exit")
    # Show the version.
    ap.add_argument("--version", action="version", version=f"frigate-voice {__version__}")
    # Show more detail.
    ap.add_argument("-v", "--verbose", action="store_true")
    # Read the options the user gave.
    args = ap.parse_args(argv)

    # Set up the log messages shown in the terminal.
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # Find the settings file (a demo replay falls back to config.example.yaml).
    cfg_path = choose_config(args.config, replay=bool(args.replay))
    # Load it.
    cfg = load_config(cfg_path)
    # If there isn't one...
    if cfg_path is None:
        # ...warn that defaults are being used.
        log.warning("%s not found (looked in this folder and the project folder); using defaults: "
                    "camera '%s'. Copy config.example.yaml to config.yaml.", args.config, cfg.frigate.camera)
    # Otherwise...
    else:
        # ...show the main settings.
        log.info("Settings: %s (camera %s, detect %dx%d)", cfg_path, cfg.frigate.camera,
                 cfg.frigate.detect_width, cfg.frigate.detect_height)
    # If --list-devices was given:
    if args.list_devices:
        # Load that function.
        from .doctor import list_devices
        # Show the devices...
        list_devices()
        # ...and exit.
        return
    # If --report was given:
    if args.report is not None:
        # Load the report writer.
        from .report import main as report_main
        # Use the logs given, or today's.
        files = args.report or [str(Path(cfg.log_dir) / time.strftime("%Y-%m-%d.jsonl"))]
        # Write the report and exit.
        raise SystemExit(report_main(files))
    # If --check was given:
    if args.check:
        # Load the setup checker.
        from .doctor import run_checks
        # Run it and exit.
        raise SystemExit(run_checks(cfg))
    # How commands are entered: typed, not at all (replay), or as in the settings.
    listen = "text" if args.text else ("none" if args.replay else None)
    # Create the app.
    app = App(cfg, dry_run=args.dry_run, listen=listen, use_mqtt=not args.replay)
    # Run it.
    app.run(replay=args.replay)
