# FILE: test_missed_hazards.py - automated tests for urgent warnings that couldn't be spoken at once.
"""When two urgent obstacles appear together, only one can be spoken. The other used to be forgotten
until Frigate next sent news of it, which may be never for a chair. It must now be spoken as soon as
the voice is free, if it's still true."""
# For making pretend Frigate messages.
import json
# For waiting.
import time

# The testing framework.
import pytest

# The whole app.
from frigate_voice.app import App
# The settings.
from frigate_voice.config import Config
# A voice that prints instead of speaking.
from frigate_voice.speech_out import PrintBackend


# A fixture prepares something that tests ask for by name.
@pytest.fixture
# Prepares the app, with a pretend voice that takes time to speak.
def app(tmp_path):
    # Start with the default settings.
    cfg = Config()
    # Keep the logs in a temporary folder.
    cfg.log_dir = str(tmp_path)
    # Don't contact Frigate.
    cfg.frigate.api_url = ""
    # No sign reading.
    cfg.sign_reading.enabled = False
    # Create the app.
    a = App(cfg, dry_run=True, listen="none", use_mqtt=False)
    # "Chair, ahead, close." takes 0.3 seconds.
    a.speaker.backend = PrintBackend(0.1)
    # The camera is working.
    a.state.camera_online = True
    # Turn on the voice.
    a.speaker.start()
    # Give it to the test.
    yield a
    # Afterwards, turn off the voice.
    a.speaker.close()


# Sends a pretend Frigate object message.
def send(app, obj_id, label, zone, typ="update", age=0.0):
    # In the same layout that Frigate uses.
    app.on_mqtt("frigate/events", json.dumps({"type": typ, "after": {
        "id": obj_id, "camera": "front_door", "label": label, "score": 0.9,
        "current_zones": [zone], "frame_time": time.time() - age}}).encode())


# Waits until something is being spoken.
def wait_until_speaking(app):
    # Give up after 2 seconds.
    end = time.time() + 2
    # Until it speaks:
    while not app.speaker.backend.spoken:
        # It mustn't take too long.
        assert time.time() < end
        # Wait a moment.
        time.sleep(0.005)


# Waits for the voice to finish, including anything it goes on to say, and returns all that was said.
def all_spoken(app):
    # When it was last busy.
    quiet_since = time.time()
    # Until it has been quiet for 0.2 seconds:
    while time.time() - quiet_since < 0.2:
        # Wait for it to finish.
        app.speaker.wait_idle()
        # If it's speaking again...
        if app.speaker._current is not None or app.speaker._queue:
            # ...start again.
            quiet_since = time.time()
        # Wait a moment.
        time.sleep(0.01)
    # The words, without the sides.
    return [text for text, _ in app.speaker.backend.spoken]


# Both obstacles must be announced.
def test_second_hazard_is_spoken_after_the_first(app):
    # A chair appears.
    send(app, "1", "chair", "ahead_close")
    # While it's being announced...
    wait_until_speaking(app)
    # ...a couch appears.
    send(app, "2", "couch", "ahead_close")
    # Each must be spoken once.
    assert all_spoken(app) == ["Chair, ahead, close.", "Couch, ahead, close."]


# Every obstacle must be announced, however many there are.
def test_several_hazards_are_all_spoken_once(app):
    # A chair appears.
    send(app, "1", "chair", "ahead_close")
    # While it's being announced...
    wait_until_speaking(app)
    # ...three more things appear.
    for obj_id, label in (("2", "couch"), ("3", "bench"), ("4", "suitcase")):
        # Send each one.
        send(app, obj_id, label, "ahead_close")
    # What was said.
    said = all_spoken(app)
    # All four, with no repeats.
    assert sorted(said) == ["Bench, ahead, close.", "Chair, ahead, close.", "Couch, ahead, close.",
                            "Suitcase, ahead, close."]


# It must still be spoken when its camera frame is older than the age limit by then.
def test_missed_hazard_is_spoken_after_a_long_message(app):
    # Frames older than 0.2 seconds are too old for a new warning.
    app.cfg.alerts.max_age_s = 0.2
    # A chair appears.
    send(app, "1", "chair", "ahead_close")
    # While it's being announced, for 0.3 seconds...
    wait_until_speaking(app)
    # ...a couch appears.
    send(app, "2", "couch", "ahead_close")
    # The couch hasn't moved, so it must be spoken.
    assert all_spoken(app)[-1] == "Couch, ahead, close."


# An obstacle that has gone, or moved out of the way, must not be announced.
@pytest.mark.parametrize("typ, zone", [("end", "ahead_close"), ("update", "left_far")])
# Run once for each.
def test_missed_hazard_is_dropped_if_no_longer_true(app, typ, zone):
    # A chair appears.
    send(app, "1", "chair", "ahead_close")
    # While it's being announced...
    wait_until_speaking(app)
    # ...a person appears...
    send(app, "2", "person", "ahead_close")
    # ...and goes.
    send(app, "2", "person", zone, typ)
    # Only the chair may be spoken.
    assert all_spoken(app) == ["Chair, ahead, close."]


# A warning that was too old to begin with must stay dropped.
def test_old_frames_are_not_remembered(app):
    # A chair appears.
    send(app, "1", "chair", "ahead_close")
    # While it's being announced...
    wait_until_speaking(app)
    # ...an old message arrives.
    send(app, "2", "couch", "ahead_close", age=10)
    # Only the chair may be spoken.
    assert all_spoken(app) == ["Chair, ahead, close."]


# Nothing may be announced after the user asks for quiet, or the camera is lost.
@pytest.mark.parametrize("silence, said", [
    (lambda a: a.on_text("quiet"), "Alerts off. Say resume to turn them back on."),
    (lambda a: a.on_mqtt("frigate/front_door/status/detect", b"offline"), "Camera lost. Warnings are off."),
])
# Run once for each.
def test_missed_hazard_is_dropped_when_warnings_stop(app, silence, said):
    # A chair appears.
    send(app, "1", "chair", "ahead_close")
    # While it's being announced...
    wait_until_speaking(app)
    # ...a couch appears...
    send(app, "2", "couch", "ahead_close")
    # ...and warnings stop.
    silence(app)
    # The couch mustn't be spoken.
    assert all_spoken(app) == ["Chair, ahead, close.", said]


# While the user is giving a command, a missed hazard must wait, then be spoken.
def test_missed_hazard_waits_while_the_user_is_speaking(app):
    # A pretend microphone.
    class Voice:
        # The user is speaking.
        listening = True
    # Use it.
    app.voice = Voice()
    # A chair appears.
    send(app, "1", "chair", "ahead_close")
    # While it's being announced...
    wait_until_speaking(app)
    # ...a couch appears.
    send(app, "2", "couch", "ahead_close")
    # It must wait.
    assert all_spoken(app) == ["Chair, ahead, close."]
    # The user has finished.
    app.voice.listening = False
    # The main loop checks once a second.
    app.speak_missed()
    # It must now be spoken.
    assert all_spoken(app) == ["Chair, ahead, close.", "Couch, ahead, close."]


# Less urgent warnings are still dropped, so a busy scene doesn't become a long list.
def test_less_urgent_warnings_are_not_remembered(app):
    # A chair appears.
    send(app, "1", "chair", "ahead_close")
    # While it's being announced...
    wait_until_speaking(app)
    # ...a couch appears further away.
    send(app, "2", "couch", "ahead_near")
    # Only the chair may be spoken.
    assert all_spoken(app) == ["Chair, ahead, close."]


# Someone who walked into the path and stopped must still be announced.
def test_person_who_stops_in_the_path_is_still_spoken(app):
    # "Approaching" lasts only 0.1 seconds.
    app.cfg.alerts.approach_window_s = 0.1
    # A person is far ahead.
    send(app, "2", "person", "ahead_far")
    # A chair appears.
    send(app, "1", "chair", "ahead_close")
    # While it's being announced...
    wait_until_speaking(app)
    # ...the person comes nearer, which is urgent, then stops.
    send(app, "2", "person", "ahead_near")
    # The person must be announced, without "approaching".
    assert all_spoken(app) == ["Chair, ahead, close.", "Person, ahead, near."]
