# FILE: doctor.py - the setup checker, run with "./run.sh --check".
"""`python -m frigate_voice --check`: test every link between the microphone, Frigate and the speakers.

Each check prints PASS, WARN or FAIL with the exact fix. Nothing here changes any settings.
"""
# Allow newer type hints on all supported Python versions.
from __future__ import annotations

# Loads packages by name, to test whether they're installed.
import importlib
# Finds installed programs.
import shutil
# Used to wait for the MQTT connection.
import threading
# Used for pausing.
import time
# Handles file and folder locations.
from pathlib import Path

# The app's settings.
from .config import Config

# The three possible results.
OK, WARN, FAIL = "PASS", "WARN", "FAIL"


# Collects and prints the results.
class Report:
    # Set up.
    def __init__(self) -> None:
        # The results so far.
        self.rows: list[tuple[str, str, str, str]] = []

    # Add one result.
    def add(self, status: str, name: str, detail: str = "", fix: str = "") -> None:
        # Remember it.
        self.rows.append((status, name, detail, fix))
        # Choose the colour: green, yellow or red.
        mark = {"PASS": "\033[32mPASS\033[0m", "WARN": "\033[33mWARN\033[0m", "FAIL": "\033[31mFAIL\033[0m"}[status]
        # Print the result.
        print(f"[{mark}] {name}" + (f": {detail}" if detail else ""))
        # If there's a problem with a known fix:
        if fix and status != OK:
            # For each line of the fix...
            for line in fix.splitlines():
                # ...print it.
                print(f"        -> {line}")

    # Lets this be read like a value: report.failures.
    @property
    # How many checks failed.
    def failures(self) -> int:
        # Count them.
        return sum(1 for r in self.rows if r[0] == FAIL)


# Print a heading.
def section(title: str) -> None:
    # With a blank line above it.
    print(f"\n== {title} ==")


# Check the settings file.
def check_config(cfg: Config, r: Report) -> None:
    # Print the heading.
    section("Settings")
    # If a file was loaded...
    if cfg.source:
        # ...pass.
        r.add(OK, "Settings file", str(Path(cfg.source).resolve()))
    # Otherwise...
    else:
        # ...fail, and explain how to make one.
        r.add(FAIL, "Settings file", "config.yaml not found, using built-in defaults",
              "cp config.example.yaml config.yaml, then set frigate.camera, detect_width and detect_height\n"
              "or pass it explicitly: python -m frigate_voice -c /path/to/config.yaml")
    # Short name for the Frigate settings.
    f = cfg.frigate
    # Show the camera's name.
    r.add(OK, "Camera name", f.camera)
    # Show the detection size.
    r.add(OK, "Detect size", f"{f.detect_width}x{f.detect_height} (must equal Frigate's detect width/height)")


# Check the Python packages.
def check_packages(r: Report) -> None:
    # Print the heading.
    section("Python packages")
    # For each: the import name, the install name, and whether it's essential.
    for mod, pip, needed in [("paho.mqtt.client", "paho-mqtt", True), ("yaml", "PyYAML", True),
                             ("requests", "requests", True), ("numpy", "numpy", True),
                             ("vosk", "vosk", True), ("sounddevice", "sounddevice", True),
                             ("pynput", "pynput", False), ("pytesseract", "pytesseract", False),
                             ("PIL", "Pillow", False)]:
        # It may not be installed.
        try:
            # Try loading it.
            importlib.import_module(mod)
            # It worked.
            r.add(OK, pip)
        # If it didn't:
        except Exception as e:  # noqa: BLE001
            # How to install it.
            fix = f"source .venv/bin/activate && pip install {pip}"
            # The audio library...
            if mod == "sounddevice":
                # ...also needs a system package.
                fix = "sudo apt install libportaudio2, then: pip install sounddevice"
            # Fail if it's essential, otherwise just warn.
            r.add(FAIL if needed else WARN, pip, f"not usable ({e.__class__.__name__}: {e})", fix)


# Check the microphone and speech recognition.
def check_voice(cfg: Config, r: Report) -> None:
    # Print the heading.
    section("Voice input")
    # If voice isn't in use...
    if cfg.speech_in.engine != "vosk":
        # ...say so...
        r.add(WARN, "Speech engine", f"speech_in.engine is '{cfg.speech_in.engine}', voice commands off")
        # ...and skip the rest.
        return
    # Where the speech model should be.
    model = Path(cfg.speech_in.vosk_model)
    # If it's there...
    if (model / "am").exists() or (model / "conf").exists():
        # ...pass.
        r.add(OK, "Vosk speech model", str(model))
    # Otherwise...
    else:
        # ...fail, and explain how to get it.
        r.add(FAIL, "Vosk speech model", f"not found at {model}",
              "Run ./install.sh, or:\n"
              f"mkdir -p {model.parent} && cd {model.parent} && "
              "wget https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip && "
              "unzip vosk-model-small-en-us-0.15.zip")
    # The audio library may be missing.
    try:
        # Load it.
        import sounddevice as sd
    # If that failed...
    except Exception:  # noqa: BLE001
        # ...fail...
        r.add(FAIL, "Microphone", "sounddevice not installed (see above)")
        # ...and skip the rest.
        return
    # There may be no microphone.
    try:
        # Ask about it.
        dev = sd.query_devices(cfg.speech_in.input_device, "input")
        # Show its name.
        r.add(OK, "Microphone device", f"{dev['name']} ({int(dev['default_samplerate'])} Hz)")
    # If there isn't one...
    except Exception as e:  # noqa: BLE001
        # ...fail, and explain...
        r.add(FAIL, "Microphone device", str(e),
              "Plug in or unmute a microphone (Settings > Sound > Input), then list devices:\n"
              "python -m frigate_voice --list-devices   and set speech_in.input_device")
        # ...and skip the rest.
        return
    # Recording may fail.
    try:
        # For measuring loudness.
        import numpy as np
        # The same function the app uses.
        from .speech_in import open_input_stream
        # The sound recorded.
        chunks: list[bytes] = []
        # Open the microphone.
        stream = open_input_stream(sd, cfg.speech_in.input_device, lambda d, *a: chunks.append(bytes(d)))
        # Ask the user to speak.
        print("        Recording 3 seconds: say something now...")
        # Record...
        with stream:
            # ...for 3 seconds.
            time.sleep(3)
        # Convert the sound into numbers.
        audio = np.frombuffer(b"".join(chunks), dtype=np.int16).astype(float)
        # Work out its loudness (RMS: the typical size of the sound wave).
        level = float(np.sqrt(np.mean(audio ** 2))) if audio.size else 0.0
        # The sample rate used.
        rate = int(stream.samplerate)
        # If it's very quiet...
        if level < 30:
            # ...warn.
            r.add(WARN, "Microphone level", f"very quiet (RMS {level:.0f}) at {rate} Hz",
                  "Check the input is not muted and the right device is selected (Settings > Sound > Input)")
        # Otherwise...
        else:
            # ...pass.
            r.add(OK, "Microphone level", f"RMS {level:.0f} at {rate} Hz")
    # If recording failed...
    except Exception as e:  # noqa: BLE001
        # ...fail, and explain.
        r.add(FAIL, "Microphone recording", str(e),
              "Try speech_in.input_device: pulse  (or default), or pick a device from --list-devices")
    # If a key is used to start listening:
    if cfg.speech_in.mode == "push_to_talk":
        # For reading system settings.
        import os
        # The type of desktop: X11 or Wayland.
        session = os.environ.get("XDG_SESSION_TYPE", "")
        # If there's no desktop...
        if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            # ...warn, as keys can't be detected.
            r.add(WARN, "Push-to-talk keys", "no desktop session (SSH or console)",
                  "Run from a terminal on the laptop's desktop, or set speech_in.mode: wake_word")
        # If it's Wayland...
        elif session == "wayland":
            # ...warn, as it hides key presses from other apps.
            r.add(WARN, "Push-to-talk keys", "Wayland session: F9 may only work while a terminal has focus",
                  "Log out, click the gear icon and choose 'GNOME on Xorg', or set speech_in.mode: wake_word")
        # Otherwise...
        else:
            # ...pass.
            r.add(OK, "Push-to-talk keys", f"{session or 'X11'} session; keys {cfg.speech_in.ptt_keys}")


# Check the voice.
def check_speech_out(cfg: Config, r: Report) -> None:
    # Print the heading.
    section("Speech output")
    # The function that chooses an engine.
    from .speech_out import make_backend
    # Choose one, as the app would.
    backend = make_backend(cfg.speech_out)
    # Its name.
    name = type(backend).__name__
    # If it can only print...
    if name == "PrintBackend":
        # ...fail, and explain.
        r.add(FAIL, "Text-to-speech engine", "none found, speech will only be printed",
              "sudo apt install espeak-ng   (or install Piper and set speech_out.piper_model)")
    # Otherwise...
    else:
        # ...pass, and show which engine.
        r.add(OK, "Text-to-speech engine", name.replace("Backend", ""))


# Check the messages from Frigate. Returns the cameras found.
def check_mqtt(cfg: Config, r: Report, listen_s: float = 6.0) -> set[str]:
    # Print the heading.
    section("MQTT (Mosquitto) and Frigate messages")
    # Short name for the Frigate settings.
    f = cfg.frigate
    # The cameras found.
    cameras: set[str] = set()
    # The library may be missing.
    try:
        # Load it.
        import paho.mqtt.client as mqtt
    # If that failed...
    except Exception:  # noqa: BLE001
        # ...fail...
        r.add(FAIL, "MQTT client", "paho-mqtt not installed")
        # ...and skip the rest.
        return cameras
    # The signal that we've connected.
    connected = threading.Event()
    # What we've learned so far.
    result = {"rc": None, "available": None, "events": 0, "detect": {}, "any": 0}
    # Try the newer library's way.
    try:
        # Create a client.
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="frigate-voice-check")
    # Older library:
    except AttributeError:
        # Create it the original way.
        client = mqtt.Client(client_id="frigate-voice-check")
    # If there's a username...
    if f.mqtt_user:
        # ...log in.
        client.username_pw_set(f.mqtt_user, f.mqtt_password)

    # Called when the broker answers.
    def on_connect(c, u, flags, rc, *a):
        # Save its reply.
        result["rc"] = rc
        # Did it work?
        ok = (rc == 0) if isinstance(rc, int) else not getattr(rc, "is_failure", False)
        # If so:
        if ok:
            # Subscribe to everything from Frigate.
            c.subscribe(f"{f.topic_prefix}/#")
            # Signal that we're connected.
            connected.set()

    # Called for each message.
    def on_message(c, u, msg):
        # Count it.
        result["any"] += 1
        # Split up its topic.
        parts = msg.topic.split("/")
        # Decode it.
        text = msg.payload.decode("utf-8", "replace").strip()
        # Is it Frigate's condition?
        if msg.topic == f"{f.topic_prefix}/available":
            # Save it.
            result["available"] = text
        # Is it about an object?
        elif msg.topic == f"{f.topic_prefix}/events":
            # Count it.
            result["events"] += 1
        # Is it whether detection is on?
        elif len(parts) == 4 and parts[2:] == ["detect", "state"]:
            # Save it.
            result["detect"][parts[1]] = text
            # It also tells us a camera's name.
            cameras.add(parts[1])
        # Is it some other camera topic (not one of Frigate's general ones)?
        elif len(parts) >= 3 and parts[1] not in ("stats", "available", "events", "reviews",
                                                    "tracked_object_update", "camera_activity",
                                                    "notifications", "restart", "onConnect"):
            # If it's one that only cameras have...
            if parts[2] in ("status", "detect", "recordings", "snapshots", "motion", "ptz_autotracker",
                            "audio", "review_status", "birdseye", "enabled"):
                # ...we've found a camera's name.
                cameras.add(parts[1])

    # Register the connect function.
    client.on_connect = on_connect
    # Register the message function.
    client.on_message = on_message
    # The broker may not be running.
    try:
        # Connect.
        client.connect(f.mqtt_host, f.mqtt_port, keepalive=10)
    # If that failed...
    except Exception as e:  # noqa: BLE001
        # ...fail, and explain...
        r.add(FAIL, "Connect to broker", f"{f.mqtt_host}:{f.mqtt_port}: {e}",
              "Start Mosquitto: cd ~/frigate && docker compose up -d mosquitto\n"
              "Check it is listening: docker ps | grep mosquitto ; ss -ltn | grep 1883")
        # ...and skip the rest.
        return cameras
    # Start receiving on a background thread.
    client.loop_start()
    # If there's no connection within 5 seconds:
    if not connected.wait(5):
        # Stop.
        client.loop_stop()
        # Fail, and explain.
        r.add(FAIL, "Connect to broker", f"refused or timed out (code {result['rc']})",
              "Check frigate.mqtt_user / mqtt_password match Mosquitto, or allow anonymous on localhost")
        # Skip the rest.
        return cameras
    # Connected, so pass.
    r.add(OK, "Connect to broker", f"{f.mqtt_host}:{f.mqtt_port}")
    # Say what's happening.
    print(f"        Listening {listen_s:.0f} s to '{f.topic_prefix}/#'... (walk in front of the camera)")
    # Give the messages time to arrive.
    time.sleep(listen_s)
    # Stop receiving.
    client.loop_stop()
    # Disconnect.
    client.disconnect()
    # If nothing arrived...
    if result["any"] == 0:
        # ...fail, and explain...
        r.add(FAIL, "Messages from Frigate", "none",
              "In ~/frigate/config/config.yml (or config.yaml, whichever exists) set:\n  mqtt:\n    enabled: true\n    host: mosquitto\n"
              "then: docker compose restart frigate   and check: docker logs frigate | grep -i mqtt")
        # ...and skip the rest.
        return cameras
    # Frigate's condition.
    av = result["available"]
    # Pass only if it's online.
    r.add(OK if av == "online" else FAIL, "Frigate available", av or "no retained status",
          "Frigate is not running or not connected: docker compose ps ; docker logs frigate --tail 50")
    # If any cameras were found...
    if cameras:
        # ...check that ours is one of them.
        r.add(OK if f.camera in cameras else FAIL, "Camera names in Frigate", ", ".join(sorted(cameras)),
              f"Set frigate.camera: {sorted(cameras)[0]} in config.yaml" if f.camera not in cameras else "")
    # Is detection on for our camera?
    state = result["detect"].get(f.camera)
    # If we were told...
    if state:
        # ...pass only if it's on.
        r.add(OK if state.upper() == "ON" else FAIL, f"Detection for {f.camera}", state,
              "Set detect: enabled: true for this camera in Frigate (Phase 2)")
    # Pass if any objects were seen, otherwise warn.
    r.add(OK if result["events"] else WARN, "Object events", f"{result['events']} in {listen_s:.0f} s",
          "None is normal if nobody moved in view. Walk in front of the camera and run --check again.")
    # Return the cameras found.
    return cameras


# Check Frigate's web interface.
def check_http(cfg: Config, r: Report) -> None:
    # Print the heading.
    section("Frigate HTTP API")
    # For making web requests.
    import requests
    # Short name for the Frigate settings.
    f = cfg.frigate
    # Frigate may not be reachable.
    try:
        # Ask for its version.
        v = requests.get(f"{f.api_url}/api/version", timeout=3)
        # Raise an error if it answered with one.
        v.raise_for_status()
        # Pass, and show the version.
        r.add(OK, "Frigate API", f"{f.api_url} (Frigate {v.text.strip()})")
    # If that failed...
    except Exception as e:  # noqa: BLE001
        # ...warn, and explain...
        r.add(WARN, "Frigate API", f"{f.api_url}: {e.__class__.__name__}",
              "Publish the port to this laptop only: in docker-compose.yml under frigate ports add\n"
              "  - \"127.0.0.1:5000:5000\"   then: docker compose up -d\n"
              "(Needed for face names, the camera health check and sign reading.)")
        # ...and skip the rest.
        return
    # The class the app uses.
    from .frigate import FrigateHTTP
    # Create one.
    http = FrigateHTTP(f, timeout=3)
    # Ask for the camera's frame rate.
    fps = http.camera_fps()
    # If there isn't one...
    if fps is None:
        # ...fail: the camera isn't there.
        r.add(FAIL, f"Camera '{f.camera}' in Frigate stats", "not found",
              "The camera name in config.yaml must match Frigate's config.yml")
    # Otherwise...
    else:
        # ...pass if frames are arriving.
        r.add(OK if fps > 0 else FAIL, f"Frames from {f.camera}", f"{fps:.1f} fps",
              "Frigate gets no video: check the RTSP URL, camera IP and password (Phase 1)")
    # Ask for the known faces.
    names = http.face_names()
    # If that failed...
    if names is None:
        # ...warn.
        r.add(WARN, "Face Library", "couldn't read", "Enable face_recognition in Frigate 0.16+")
    # Otherwise...
    else:
        # ...pass if there are any.
        r.add(OK if names else WARN, "Face Library", ", ".join(names) or "no faces yet",
              "Add faces in the Frigate UI: Face Library > Add Face")
    # Ask what's in view.
    events = http.in_progress_events()
    # If that failed...
    if events is None:
        # ...warn.
        r.add(WARN, "Objects already in view", "couldn't read /api/events",
              "Without it, furniture that hasn't moved since start-up is missing until it changes zone")
    # Otherwise...
    else:
        # ...list the kinds of object...
        labels = sorted({str(e.get("label")) for e in events})
        # ...and pass.
        r.add(OK, "Objects already in view", f"{len(events)} tracked now" + (f": {', '.join(labels)}" if labels else ""))
    # Ask for a picture.
    jpeg = http.frame_jpeg()
    # Pass if we got one.
    r.add(OK if jpeg else WARN, "Camera frame for sign reading", f"{len(jpeg)} bytes" if jpeg else "unavailable",
          "Publish go2rtc to localhost (\"127.0.0.1:1984:1984\"); Frigate's latest.jpg is the fallback")
    # Look for the text recognition program.
    tess = cfg.sign_reading.tesseract_cmd or shutil.which("tesseract")
    # Pass if it's there.
    r.add(OK if tess else WARN, "Tesseract OCR", tess or "not installed", "sudo apt install tesseract-ocr")


# Run all the checks.
def run_checks(cfg: Config, voice: bool = True) -> int:
    # Print the title.
    print("Frigate Voice setup check\n(Nothing is changed; each FAIL shows its fix.)")
    # Create the report.
    r = Report()
    # Check the settings.
    check_config(cfg, r)
    # Check the packages.
    check_packages(r)
    # Unless told to skip it...
    if voice:
        # ...check the microphone.
        check_voice(cfg, r)
    # Check the voice.
    check_speech_out(cfg, r)
    # Check the messages from Frigate.
    check_mqtt(cfg, r)
    # Check Frigate's web interface.
    check_http(cfg, r)
    # Print the total.
    print(f"\n{r.failures} failure(s)." + ("  All required checks passed." if not r.failures else ""))
    # Return 1 if anything failed, or 0 if all is well.
    return 1 if r.failures else 0


# Show the microphones and speakers (--list-devices).
def list_devices() -> None:
    # Load the audio library.
    import sounddevice as sd
    # Print the list.
    print(sd.query_devices())
    # Explain how to use it.
    print("\nUse the number or name in config.yaml: speech_in.input_device / speech_out.output_device")
