# FILE: test_offline_answers.py - automated tests for answers given while the camera can't be used.
"""With the camera or Frigate offline, nothing is in view. An answer such as "Nothing I can detect is
in your path." would then sound like good news, so questions about the scene must say it can't see."""
# For making pretend Frigate messages.
import json
# For the current time.
import time

# The testing framework.
import pytest

# The warning rules.
from frigate_voice.alerts import AlertPolicy
# The whole app.
from frigate_voice.app import App
# The settings.
from frigate_voice.config import Config
# The command understander.
from frigate_voice.intents import IntentParser
# The answer writer.
from frigate_voice.responder import Responder, State
# The memory of what's in view.
from frigate_voice.world import SeenName, WorldModel

# Every kind of question about what's in view.
SCENE_QUESTIONS = ["is the path clear", "what's ahead", "describe the room", "what's on my left",
                   "who's there", "is there a chair", "how many people"]


# Asks a question with the camera and Frigate in a given state, and returns the answer.
def ask(text, state, last_seen=None):
    # Start with the default settings.
    cfg = Config()
    # Create the memory.
    world = WorldModel(cfg)
    # Add anyone seen earlier.
    world.last_seen.update(last_seen or {})
    # Create the answer writer, with the clock fixed.
    responder = Responder(cfg, world, AlertPolicy(cfg), state, None, clock=lambda: 100)
    # Ask.
    return responder.handle(IntentParser(["Jordan"]).parse(text)).text


# Run once for each question...
@pytest.mark.parametrize("question", SCENE_QUESTIONS)
# ...and each way of not being able to see.
@pytest.mark.parametrize("state, reason", [
    (State(camera_online=False), "The camera is offline."),
    (State(camera_online=True, frigate_online=False), "Frigate is offline."),
    (State(), "Waiting for the camera."),
])
# It must say that it can't see, and why.
def test_scene_questions_say_it_cannot_see(question, state, reason):
    # Nothing else may be said.
    assert ask(question, state) == f"I can't see right now. {reason}"


# Looking for a person must still say when they were last seen.
def test_find_person_keeps_last_seen_when_offline():
    # Jordan was seen 60 seconds ago.
    seen = {"Jordan": SeenName(40, "ahead", "near")}
    # Ask while the camera is offline.
    answer = ask("where is jordan", State(camera_online=False), seen)
    # It must say it can't see first.
    assert answer.startswith("I can't see right now. The camera is offline. ")
    # Then when Jordan was last seen.
    assert "Last seen" in answer


# Commands that aren't about the scene must work as usual.
def test_other_commands_work_when_offline():
    # Turn warnings off.
    assert ask("quiet", State(camera_online=False)).startswith("Alerts off.")
    # Ask for the status.
    assert ask("status", State(camera_online=False)).startswith("The camera is offline.")


# Run once for each way of losing the picture: the camera, then Frigate itself.
@pytest.mark.parametrize("topic", ["frigate/front_door/status/detect", "frigate/available"])
# The whole app must stop answering when the picture is lost, and start again when it returns.
def test_app_path_clear_through_an_outage(tmp_path, topic):
    # Start with the default settings.
    cfg = Config()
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

    # Asks the question and returns the answer.
    def path_clear():
        # Ask.
        app.on_text("is the path clear")
        # Wait for the speech.
        app.speaker.wait_idle()
        # The last thing said.
        return app.speaker.backend.spoken[-1][0]

    # Before the camera is ready.
    assert path_clear() == "I can't see right now. Waiting for the camera."
    # The camera comes online.
    app.on_mqtt("frigate/front_door/status/detect", b"online")
    # Nothing is in view.
    assert path_clear() == "Nothing I can detect is in your path."
    # A chair appears.
    app.on_mqtt("frigate/events", json.dumps({"type": "new", "after": {
        "id": "c", "camera": "front_door", "label": "chair", "score": 0.9,
        "current_zones": ["ahead_close"], "frame_time": time.time()}}).encode())
    # It must be in the answer.
    assert path_clear().startswith("Not clear.")
    # The picture is lost.
    app.on_mqtt(topic, b"offline")
    # It must say so.
    assert path_clear().startswith("I can't see right now.")
    # The picture returns.
    app.on_mqtt(topic, b"online")
    # It must answer as usual.
    assert path_clear() == "Nothing I can detect is in your path."
    # Turn off the voice.
    app.speaker.close()
