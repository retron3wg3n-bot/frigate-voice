# FILE: test_audio_player.py - automated tests for the sound player in speech_out.py.
"""AudioPlayer must be safe to call from several threads at once.

0.2.1 used sounddevice's global sd.play/sd.stop/sd.wait from the speaker, push-to-talk, voice
and MQTT threads, and PortAudio aborted with "double free or corruption". These tests use a fake
sounddevice, so they need no sound card.
"""
# For running several threads at once.
import threading
# For timing.
import time

# For making test sounds.
import numpy as np
# The testing framework.
import pytest

# The file being tested.
from frigate_voice import speech_out


# A pretend speaker.
class FakeStream:
    # Every pretend speaker created.
    instances: list["FakeStream"] = []
    # Protects that list.
    lock = threading.Lock()

    # Takes the same options as the real one.
    def __init__(self, samplerate, channels, dtype, device, callback, finished_callback):
        # Keep the functions it's given.
        self.callback, self.finished = callback, finished_callback
        # How many times it has been closed.
        self.closed = 0
        # How much sound it has played.
        self.played = 0
        # One thread at a time.
        with FakeStream.lock:
            # Add it to the list.
            FakeStream.instances.append(self)

    # Start playing.
    def start(self):
        def pump():  # stands in for PortAudio's audio thread
            # Space for the sound.
            out = np.zeros((256, 2), np.float32)
            # Until it's closed:
            while not self.closed:
                # The sound may end.
                try:
                    # Ask the player for more sound.
                    self.callback(out, 256, None, None)
                    # Count it.
                    self.played += 256
                # If the sound has ended...
                except FakeSd.CallbackStop:
                    # ...stop.
                    break
                # Pause briefly, as a real sound card would.
                time.sleep(0.001)
            # Report that it has finished.
            self.finished()
        # Run that in the background.
        threading.Thread(target=pump, daemon=True).start()

    # Stop playing.
    def abort(self, ignore_errors=True):
        # Nothing to do in the pretend version.
        pass

    # Close it.
    def close(self, ignore_errors=True):
        # Count it.
        self.closed += 1
        # If it was closed twice...
        if self.closed > 1:
            # ...fail: that's the bug that crashed the app.
            raise AssertionError("stream closed twice (double free)")


# A pretend sound library.
class FakeSd:
    # The signal that the sound has ended.
    class CallbackStop(Exception):
        # Needs nothing more.
        pass

    # Use the pretend speaker.
    OutputStream = FakeStream


# A fixture prepares something that tests ask for by name.
@pytest.fixture
# Prepares a sound player that uses the pretend speaker.
def player(monkeypatch):
    # Clear the list.
    FakeStream.instances = []
    # Swap the real sound library for the pretend one.
    monkeypatch.setattr(speech_out, "sd", FakeSd)
    # Create the player.
    return speech_out.AudioPlayer()


# A sound must play to the end and then be closed.
def test_blocking_play_plays_everything_then_closes(player):
    # Play 1000 samples of silence.
    player.play(np.zeros((1000, 2), np.float32), 22050)
    # Exactly one speaker must have been opened.
    (s,) = FakeStream.instances
    # It must have played (nearly) all of it, and been closed once.
    assert s.played >= 1000 - 256 and s.closed == 1


# Stopping must cut off a sound right away.
def test_stop_from_another_thread_cuts_off_blocking_play(player):
    long_sound = np.zeros((22050 * 5, 2), np.float32)  # 5 s
    # Stop it from another thread after 0.05 seconds.
    threading.Timer(0.05, player.stop).start()
    # Note the time.
    t0 = time.time()
    # Play it.
    player.play(long_sound, 22050)
    # It must have ended long before the 5 seconds are up.
    assert time.time() - t0 < 1.0
    # It must have been closed once.
    assert FakeStream.instances[0].closed == 1


# Many threads playing and stopping at once must be safe.
def test_concurrent_play_and_stop_close_each_stream_once(player):
    # A short silent sound.
    sound = np.zeros((300, 2), np.float32)
    # Run for 1 second.
    end = time.time() + 1.0
    # Any errors found.
    errors = []

    # Repeats one job.
    def run(fn):
        # It may fail.
        try:
            # Until the time is up...
            while time.time() < end:
                # ...do the job.
                fn()
        # If it failed...
        except Exception as e:  # noqa: BLE001
            # ...save the error.
            errors.append(e)

    # Four jobs that mimic the real app.
    jobs = [lambda: player.play(sound, 22050),                   # speaker thread
            lambda: player.play(sound, 22050, blocking=False),   # beep on F9
            player.stop, player.stop]                            # F9 / urgent MQTT warning
    # Create a thread for each.
    threads = [threading.Thread(target=run, args=(j,)) for j in jobs]
    # For each one...
    for t in threads:
        # ...start it.
        t.start()
    # For each one...
    for t in threads:
        # ...wait for it to finish.
        t.join()
    # Stop any remaining sound.
    player.stop()
    # There must be no errors.
    assert not errors, errors
    # Plenty of sounds must have been played.
    assert len(FakeStream.instances) > 10
    # Each must have been closed exactly once.
    assert all(s.closed == 1 for s in FakeStream.instances)
