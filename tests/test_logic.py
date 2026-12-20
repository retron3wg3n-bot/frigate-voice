# FILE: test_logic.py - automated tests for the app's main logic (commands, memory, warnings, answers).
# Run them with "pytest". Each "assert" line must be true or the test fails.
"""Tests for the parts that don't need a camera, microphone or speakers."""
# For making pretend Frigate messages.
import json

# The testing framework.
import pytest

# The warning rules.
from frigate_voice.alerts import P_IMPORTANT, P_URGENT, AlertPolicy
# The whole app.
from frigate_voice.app import App
# The settings.
from frigate_voice.config import Config, load_config
# The command understander.
from frigate_voice.intents import IntentParser
# The answer writer.
from frigate_voice.responder import Responder, State
# The memory of what's in view.
from frigate_voice.world import WorldModel


# Makes a pretend Frigate object message.
def event(obj_id, label, zones=(), box=None, typ="update", sub_label=None, score=0.9,
          stationary=False, frame_time=100.0):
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


# ------------------------------------------------------------------ intents

# Run the test below once per row: what's said, the expected intent, the expected details.
@pytest.mark.parametrize("text,intent,slots", [
    ("What's ahead?", "whats_ahead", {}),
    ("what do you see", "whats_ahead", {}),
    ("who's there", "who", {}),
    ("is anyone there", "who", {}),
    ("where is Jordan", "find_person", {"name": "Jordan"}),
    ("is jordn here", "find_person", {"name": "Jordan"}),
    ("can you see morgan", "find_person", {"name": "Morgan"}),
    ("where is the table", "find_object", {"label": "dining table"}),
    ("is there a chair", "find_object", {"label": "chair"}),
    ("how many people", "count", {"label": "person"}),
    ("how many chairs are there", "count", {"label": "chair"}),
    ("read the sign", "read_sign", {}),
    ("what does it say", "read_sign", {}),
    ("be quiet", "mute", {}),
    ("resume", "unmute", {}),
    ("louder", "volume", {"change": 1}),
    ("quieter", "volume", {"change": -1}),
    ("slower", "rate", {"change": -1}),
    ("repeat", "repeat", {}),
    ("status", "status", {}),
    ("help", "help", {}),
    ("stop", "stop_speaking", {}),
    ("assistant who's there", "who", {}),
    ("banana pancakes", "unknown", {}),
])
# Each sentence must be understood correctly.
def test_intents(text, intent, slots):
    # Create the understander.
    p = IntentParser(["Jordan", "Morgan"], wake_word="assistant")
    # Give it the sentence.
    got = p.parse(text)
    # The intent must match.
    assert got.name == intent, text
    # The details must match.
    assert got.slots == slots


# The speech recogniser must be told about names and objects.
def test_vocabulary_includes_names_and_objects():
    # Get its word list.
    v = IntentParser(["Jordan"], "assistant").vocabulary()
    # These must all be in it.
    assert "jordan" in v and "chair" in v and "assistant" in v and "who is there" in v


# ------------------------------------------------------------------ world model

# A zone's name must give the direction and distance.
def test_zone_gives_direction_and_range(cfg):
    # Create the memory.
    w = WorldModel(cfg)
    # Add a chair in the left_close zone.
    o = w.apply_event(event("a", "chair", zones=["left_close"]), now=100)
    # It must be on the left and close.
    assert (o.direction, o.range) == ("left", "close")


# If an object is in two zones, the nearer one must be used.
def test_closest_zone_wins(cfg):
    # Create the memory.
    w = WorldModel(cfg)
    # Add a chair in two zones.
    o = w.apply_event(event("a", "chair", zones=["ahead_far", "ahead_near"]), now=100)
    # It must be near, not far.
    assert o.range == "near"


# With no zone, the position in the picture must be used.
def test_box_fallback_when_no_zone(cfg):
    # Set the picture size.
    cfg.frigate.detect_width, cfg.frigate.detect_height = 1280, 720
    # Create the memory.
    w = WorldModel(cfg)
    # 1280x720 detect; box centre x = 0.1 -> left; height 0.5 of frame -> ~2 m for a person
    # Add a person near the left edge.
    o = w.apply_event(event("a", "person", box=[100, 200, 160, 560]), now=100)
    # They must be on the left.
    assert o.direction == "left"
    # They must be near.
    assert o.range == "near"


# When a person leaves, the app must remember them.
def test_end_removes_and_remembers_name(cfg):
    # Create the memory.
    w = WorldModel(cfg)
    # Jordan appears on the right.
    w.apply_event(event("p", "person", zones=["right_far"], sub_label=["Jordan", 0.95]), now=100)
    # Jordan must be in view.
    assert "Jordan" in w.known_names_visible(100)
    # Jordan leaves.
    w.apply_event(event("p", "person", typ="end", sub_label=["Jordan", 0.95]), now=110)
    # Nothing must be in view.
    assert w.visible(110) == []
    # The app must remember where Jordan was.
    assert w.last_seen["Jordan"].direction == "right"


# A face message must name the person, if it's sure enough.
def test_face_update_names_person(cfg):
    # Create the memory.
    w = WorldModel(cfg)
    # Add an unknown person.
    w.apply_event(event("p", "person", zones=["ahead_far"]), now=100)
    # They're recognized as Morgan, with confidence.
    w.apply_face({"type": "face", "id": "p", "name": "Morgan", "score": 0.85}, now=101)
    # They must now be Morgan.
    assert w.get("p").name(cfg.faces.min_score) == "Morgan"
    # They're recognized as Jordan, without confidence.
    w.apply_face({"type": "face", "id": "p", "name": "Jordan", "score": 0.5}, now=102)
    # They must now be unknown.
    assert w.get("p").name(cfg.faces.min_score) is None  # too unsure


# Moving objects must be forgotten after a while, but not furniture.
def test_stale_moving_objects_expire(cfg):
    # Create the memory.
    w = WorldModel(cfg)
    # Add a person.
    w.apply_event(event("p", "person", zones=["ahead_far"]), now=100)
    # Add a chair that isn't moving.
    w.apply_event(event("c", "chair", zones=["left_near"], stationary=True), now=100)
    # Look again after the time limit.
    left = w.visible(now=100 + cfg.frigate.stale_s + 1)
    # Only the chair must remain.
    assert [o.id for o in left] == ["c"]


# ------------------------------------------------------------------ alerts

# Each situation must have the right urgency.
def test_priorities(cfg):
    # Create the memory and the rules.
    w, pol = WorldModel(cfg), AlertPolicy(cfg)
    # A chair ahead and close.
    close = w.apply_event(event("a", "chair", zones=["ahead_close"]), now=100)
    # A chair ahead and near.
    near = w.apply_event(event("b", "chair", zones=["ahead_near"]), now=100)
    # A chair to the left.
    side = w.apply_event(event("c", "chair", zones=["left_near"]), now=100)
    # The first must be urgent.
    assert pol.priority(close, 100) == P_URGENT
    # The second must be important.
    assert pol.priority(near, 100) == P_IMPORTANT
    # The third must be for information only (3.0).
    assert pol.priority(side, 100) == 3.0


# A known person approaching must be urgent and named.
def test_approaching_person_is_urgent_and_named(cfg):
    # Create the memory and the rules.
    w, pol = WorldModel(cfg), AlertPolicy(cfg)
    # Jordan is far away.
    w.apply_event(event("p", "person", zones=["ahead_far"], sub_label=["Jordan", 0.9]), now=100)
    # A second later, Jordan is near.
    o = w.apply_event(event("p", "person", zones=["ahead_near"], sub_label=["Jordan", 0.9],
                            frame_time=101), now=101)
    # Get the warning.
    alert = pol.evaluate(o, 101)
    # It must be urgent.
    assert alert.priority == P_URGENT
    # It must have the right wording.
    assert alert.text == "Jordan approaching, ahead, near."


# The same warning mustn't be repeated too soon.
def test_cooldown_and_escalation(cfg):
    # Create the memory and the rules.
    w, pol = WorldModel(cfg), AlertPolicy(cfg)
    # A chair ahead and close.
    o = w.apply_event(event("a", "chair", zones=["ahead_close"], frame_time=100), now=100)
    # Get the warning.
    a = pol.evaluate(o, 100)
    # It must have the right wording.
    assert a.text == "Chair, ahead, close."
    # Mark it as spoken.
    pol.mark_spoken(a, o, 100)
    # 2 seconds later, it's still there.
    o = w.apply_event(event("a", "chair", zones=["ahead_close"], frame_time=102), now=102)
    # There must be no warning.
    assert pol.evaluate(o, 102) is None            # within 6 s
    # 7 seconds later, it's still there.
    o = w.apply_event(event("a", "chair", zones=["ahead_close"], frame_time=107), now=107)
    # There must be a warning again.
    assert pol.evaluate(o, 107) is not None        # cooldown over


# Old camera frames mustn't cause warnings.
def test_stale_frames_dropped(cfg):
    # Create the memory and the rules.
    w, pol = WorldModel(cfg), AlertPolicy(cfg)
    # A message about a frame from 10 seconds ago.
    o = w.apply_event(event("a", "chair", zones=["ahead_close"], frame_time=90), now=100)
    # There must be no warning.
    assert pol.evaluate(o, 100) is None


# Small items and uncertain detections mustn't cause warnings.
def test_unknown_labels_and_low_scores_ignored(cfg):
    # Create the memory and the rules.
    w, pol = WorldModel(cfg), AlertPolicy(cfg)
    # A cup, which is a small item.
    cup = w.apply_event(event("a", "cup", zones=["ahead_close"]), now=100)
    # A chair that Frigate isn't sure about.
    weak = w.apply_event(event("b", "chair", zones=["ahead_close"], score=0.3), now=100)
    # Neither must cause a warning.
    assert pol.evaluate(cup, 100) is None and pol.evaluate(weak, 100) is None


# An arrival must be announced only once.
def test_arrival_once(cfg):
    # Create the memory and the rules.
    w, pol = WorldModel(cfg), AlertPolicy(cfg)
    # Jordan appears.
    o = w.apply_event(event("p", "person", zones=["left_far"], sub_label=["Jordan", 0.9]), now=100)
    # It must be announced.
    assert pol.arrival(o, 100).text == "Jordan is here, left."
    # It mustn't be announced again.
    assert pol.arrival(o, 101) is None


# ------------------------------------------------------------------ responder

# A pretend voice that remembers what it's told.
class FakeSpeaker:
    # Set up.
    def __init__(self):
        # Nothing so far.
        self.volume_steps, self.said = [], []

    # Remember a volume change.
    def change_volume(self, s): self.volume_steps.append(s)
    # Ignore a speed change.
    def change_rate(self, s): pass
    # Ignore a stop.
    def stop(self): pass
    # Remember what was said.
    def say(self, text, **kw): self.said.append(text); return True


# Prepares an answer writer, with the clock fixed at "now".
def make_responder(cfg, now=100):
    # Create the memory.
    w = WorldModel(cfg)
    # The camera is working.
    st = State(camera_online=True)
    # Return the memory and the answer writer.
    return w, Responder(cfg, w, AlertPolicy(cfg), st, FakeSpeaker(), clock=lambda: now)


# Asks a question and returns the answer.
def ask(r, text, names=("Jordan", "Morgan")):
    # Understand it, then answer it.
    return r.handle(IntentParser(list(names)).parse(text)).text


# "Who's there" must cover known and unknown people.
def test_who_mixes_known_and_unknown(cfg):
    # Prepare.
    w, r = make_responder(cfg)
    # Jordan is ahead.
    w.apply_event(event("p1", "person", zones=["ahead_near"], sub_label=["Jordan", 0.9]), now=100)
    # A stranger is on the left.
    w.apply_event(event("p2", "person", zones=["left_far"]), now=100)
    # The answer must mention both.
    assert ask(r, "who's there") == "Jordan, ahead, near. One person I don't recognize, left, far."


# The most urgent object must be mentioned first.
def test_whats_ahead_sorted_by_urgency(cfg):
    # Prepare.
    w, r = make_responder(cfg)
    # A table far away.
    w.apply_event(event("t", "dining table", zones=["right_far"]), now=100)
    # A chair close by.
    w.apply_event(event("c", "chair", zones=["ahead_close"]), now=100)
    # The chair must come first.
    assert ask(r, "what's ahead") == "Chair, ahead, close. Table, right, far."


# The app must say when a person was last seen.
def test_find_person_last_seen(cfg):
    # Prepare, at time 200.
    w, r = make_responder(cfg, now=200)
    # Morgan was seen at time 100...
    w.apply_event(event("p", "person", zones=["left_near"], sub_label=["Morgan", 0.9]), now=100)
    # ...and left at 110.
    w.apply_event(event("p", "person", typ="end", sub_label=["Morgan", 0.9]), now=110)
    # It must say how long ago, and where.
    assert ask(r, "where is Morgan") == "I don't see Morgan now. Last seen a minute ago, left."
    # Jordan was never seen.
    assert ask(r, "where is Jordan") == "I don't see Jordan."


# Counts and empty views must be worded correctly.
def test_counts_and_nothing(cfg):
    # Prepare.
    w, r = make_responder(cfg)
    # Nothing in view.
    assert ask(r, "what's ahead") == "Nothing detected."
    # Nobody to count.
    assert ask(r, "how many people") == "There are no people."
    # Add a person.
    w.apply_event(event("p", "person", zones=["left_far"]), now=100)
    # The count must be one.
    assert ask(r, "how many people") == "There is one person."
    # There's no dog.
    assert ask(r, "is there a dog") == "I don't see a dog."


# Turning warnings off must work and show in the status.
def test_mute_and_status(cfg):
    # Prepare.
    w, r = make_responder(cfg)
    # The app must confirm it.
    assert ask(r, "quiet").startswith("Alerts off")
    # Warnings must be off.
    assert r.state.muted
    # The status must say so.
    assert ask(r, "status") == "Camera online. Tracking no objects. Alerts off."


# ------------------------------------------------------------------ speech queue

# Urgent messages must interrupt less urgent ones.
def test_speech_priorities():
    # For timing.
    import time
    # The voice settings.
    from frigate_voice.config import SpeechOutCfg
    # The pretend and real voices.
    from frigate_voice.speech_out import PrintBackend, Speaker

    # Create a voice that prints slowly.
    s = Speaker(SpeechOutCfg(earcons=False), PrintBackend(delay_per_word=0.1))
    # Turn it on.
    s.start()
    # Say something.
    assert s.say("Table, ahead, near.", 2.0)
    # Wait until it's speaking.
    time.sleep(0.05)
    assert not s.say("Chair, left, near.", 2.0)                      # equal priority: dropped
    assert s.say("Person approaching, ahead, close.", 1.0)           # more urgent: interrupts
    assert s.say("Camera back.", 0.0, queue_if_busy=True)            # status: must not drop the P1
    # Wait for it to finish.
    s.wait_idle()
    # Turn it off.
    s.close()
    # What was spoken, in order.
    spoken = [t for t, _ in s.backend.spoken]
    # It must be in this order.
    assert spoken == ["Table, ahead, near.", "Camera back.", "Person approaching, ahead, close."]


# ------------------------------------------------------------------ app end to end (no hardware)

# The whole app must work together, without any hardware.
def test_app_flow_with_print_speech(tmp_path, cfg):
    # Keep the logs in a temporary folder.
    cfg.log_dir = str(tmp_path)
    # Don't contact Frigate.
    cfg.frigate.api_url = ""
    # No sign reading.
    cfg.sign_reading.enabled = False
    # Create the app.
    app = App(cfg, dry_run=True, listen="none", use_mqtt=False)
    # Turn on the pretend voice.
    app.speaker.start()
    # What it says.
    spoken = app.speaker.backend.spoken
    # A shortcut for making messages.
    msg = lambda d: json.dumps(d).encode()  # noqa: E731
    # The camera comes online.
    app.on_mqtt("frigate/front_door/status/detect", b"online")
    # Wait for the speech.
    app.speaker.wait_idle()
    # For the current time.
    import time
    # The time now.
    now = time.time()
    # A chair appears.
    app.on_mqtt("frigate/events", msg(event("c", "chair", zones=["ahead_close"], frame_time=now)))
    # Wait for the speech.
    app.speaker.wait_idle()
    # The user asks a question.
    app.on_text("who's there")
    # Wait for the speech.
    app.speaker.wait_idle()
    # The camera goes offline.
    app.on_mqtt("frigate/front_door/status/detect", b"offline")
    # Wait for the speech.
    app.speaker.wait_idle()
    # Turn off the voice.
    app.speaker.close()
    # What was said, in order.
    texts = [t for t, _ in spoken]
    # It must be exactly this.
    assert texts == ["Navigation ready.", "Chair, ahead, close.", "I don't see anyone.",
                     "Camera lost. Warnings are off."]
    # Find the log file.
    log_lines = (tmp_path).glob("*.jsonl")
    # The command must be in it.
    assert any(json.loads(l)["kind"] == "command" for f in log_lines for l in f.read_text().splitlines())


# The example settings file must load.
def test_example_config_loads():
    # Load it.
    c = load_config("config.example.yaml")
    # It must have the right camera and names.
    assert c.frigate.camera == "front_door" and c.faces.known_names == ["Jordan", "Morgan"]
    # It must have the right zones.
    assert c.zones["left_close"] == ("left", "close")


# ---------------------------------------------------------------- v0.1.1: setup diagnosis

# Prepares an app that doesn't make any sound.
def _quiet_app(tmp_path, cfg):
    # Keep the logs in a temporary folder.
    cfg.log_dir = str(tmp_path)
    # Don't contact Frigate.
    cfg.frigate.api_url = ""
    # No sign reading.
    cfg.sign_reading.enabled = False
    # Create the app.
    return App(cfg, dry_run=True, listen="none", use_mqtt=True)


# The app must be ready once detection is on, even with nothing in view.
def test_retained_detect_state_makes_ready_without_objects(tmp_path, cfg):
    # Prepare the app.
    app = _quiet_app(tmp_path, cfg)
    # Turn on the voice.
    app.speaker.start()
    # Connect.
    app.on_mqtt_connection(True)
    # Frigate is online.
    app.on_mqtt("frigate/available", b"online")
    # Detection is on.
    app.on_mqtt("frigate/front_door/detect/state", b"ON")
    # Wait for the speech.
    app.speaker.wait_idle()
    # Turn off the voice.
    app.speaker.close()
    # It must have said that it's ready.
    assert [t for t, _ in app.speaker.backend.spoken] == ["Navigation ready."]


# The app must explain why it isn't ready.
def test_waiting_reason_names_the_problem(tmp_path, cfg):
    # Prepare the app.
    app = _quiet_app(tmp_path, cfg)
    assert "broker" in app.waiting_reason()                     # MQTT not connected
    # Connect.
    app.on_mqtt_connection(True)
    assert "Turn on MQTT" in app.waiting_reason()               # connected, Frigate silent
    app.on_mqtt("frigate/garage/detect/state", b"ON")           # another camera name
    assert "no camera called front_door" in app.waiting_reason()
    # Detection is turned off.
    app.on_mqtt("frigate/front_door/detect/state", b"OFF")
    # It must say so.
    assert "Detection is turned off" in app.waiting_reason()
    # Turn off the voice.
    app.speaker.close()


# Other cameras must be ignored.
def test_other_camera_status_is_ignored(tmp_path, cfg):
    # Prepare the app.
    app = _quiet_app(tmp_path, cfg)
    # Turn on the voice.
    app.speaker.start()
    # A different camera goes offline.
    app.on_mqtt("frigate/garage/status/detect", b"offline")
    # Wait for any speech.
    app.speaker.wait_idle()
    # Turn off the voice.
    app.speaker.close()
    # Nothing must have changed or been said.
    assert app.state.camera_online is None and app.speaker.backend.spoken == []


# Files must be found no matter where the app is started from.
def test_relative_paths_found_from_any_folder(tmp_path, monkeypatch):
    # The settings loader.
    from frigate_voice.config import load_config
    # Make a pretend speech model.
    (tmp_path / "models" / "m" / "conf").mkdir(parents=True)
    # Make a settings file...
    cfgfile = tmp_path / "config.yaml"
    # ...that refers to it.
    cfgfile.write_text("speech_in:\n  vosk_model: models/m\n")
    # A different folder.
    elsewhere = tmp_path / "elsewhere"
    # Make it.
    elsewhere.mkdir()
    # Go to it.
    monkeypatch.chdir(elsewhere)
    # Load the settings from there.
    c = load_config(cfgfile)
    # The model must be found.
    assert c.speech_in.vosk_model == str((tmp_path / "models" / "m").resolve())


# A missing speech model must be explained to the user.
def test_missing_model_gives_spoken_reason(tmp_path):
    # The testing framework.
    import pytest
    # Skip this test if Vosk isn't installed.
    pytest.importorskip("vosk")
    # The class being tested.
    from frigate_voice.speech_in import VoiceSetupError, VoskListener
    # The voice input settings.
    from frigate_voice.config import SpeechInCfg
    # This must fail...
    with pytest.raises(VoiceSetupError) as e:
        # ...because the model doesn't exist.
        VoskListener(SpeechInCfg(vosk_model=str(tmp_path / "nope")), list, print, None, print)
    # The explanation must be right.
    assert e.value.spoken == "The speech model is missing."


# The example settings must match my camera setup.
def test_example_config_matches_my_setup():
    # The project folder and settings loader.
    from frigate_voice.config import PROJECT_DIR, load_config
    # Load the example settings.
    c = load_config(PROJECT_DIR / "config.example.yaml")
    # The camera name and picture size must match.
    assert (c.frigate.camera, c.frigate.detect_width, c.frigate.detect_height) == ("front_door", 896, 512)
