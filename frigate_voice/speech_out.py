# FILE: speech_out.py - the app's voice. It turns text into speech and plays it on the correct side.
"""Speech output with priorities: one message at a time, urgent ones interrupt.

Engines:
  piper   - natural offline voice (needs the piper program and a voice model)
  espeak  - espeak-ng, small and fast, available on most Linux systems
  pyttsx3 - uses the system voice (Windows SAPI, macOS, espeak on Linux); no stereo panning
  print   - writes to the terminal instead of speaking (testing)
"""
# Allow newer type hints on all supported Python versions.
from __future__ import annotations

# Lets sound bytes in memory be opened like a file.
import io
# Used for counting messages.
import itertools
# For writing log messages.
import logging
# Finds installed programs.
import shutil
# Runs the speech programs.
import subprocess
# Makes temporary files.
import tempfile
# Threads and locks.
import threading
# The current time.
import time
# Reads WAV sound files.
import wave
# For building simple data classes.
from dataclasses import dataclass, field
# Handles file and folder locations.
from pathlib import Path
# Type hint for "a function".
from typing import Callable

# The voice settings.
from .config import SpeechOutCfg

# This file's logger.
log = logging.getLogger(__name__)

try:
    # Fast number handling, for sound.
    import numpy as np
# If it's missing...
except Exception:  # noqa: BLE001
    # ...carry on without it.
    np = None

try:  # optional: audio playback with panning and earcons
    # Plays sound. Kept apart from numpy: this also fails when the PortAudio library won't load.
    import sounddevice as sd
# If it's missing...
except Exception:  # noqa: BLE001
    # ...carry on without sound playback.
    sd = None
# Playback needs both.
if np is None:
    sd = None


# Plays sounds through the speakers.
class AudioPlayer:
    """Plays one sound at a time, safely from any thread.

    sounddevice's sd.play / sd.stop / sd.wait share one global stream and are not thread-safe.
    The speaker thread, the push-to-talk key, voice input and MQTT warnings all play or stop
    sound, and together they crashed PortAudio ("double free or corruption") or hung it.
    Here every sound gets its own stream, and opening, stopping and closing streams all hold
    one lock, so a stream is closed exactly once.
    """

    # Set up with nothing playing.
    def __init__(self):
        # The lock described above.
        self._lock = threading.Lock()
        # The sound being played.
        self._stream = None
        # The signal that it has finished.
        self._done: threading.Event | None = None

    # Play a sound. blocking: wait until it ends.
    def play(self, frames, rate: int, device=None, blocking: bool = True) -> None:
        """Play float32 frames (samples x channels). Starting a sound stops the one playing."""
        # Put the sound into the form the sound card needs.
        frames = np.ascontiguousarray(frames, dtype=np.float32)
        # If it's a plain list...
        if frames.ndim == 1:
            # ...make it a single column (mono).
            frames = frames[:, None]
        # The signal that this sound has finished.
        done = threading.Event()
        # How far through the sound we are.
        pos = 0

        # Called by the sound card whenever it needs more sound.
        def callback(outdata, n, _time, _status):
            # Allow changing "pos" above.
            nonlocal pos
            # The next part of the sound.
            chunk = frames[pos:pos + n]
            # Give it to the sound card.
            outdata[:len(chunk)] = chunk
            # Move along.
            pos += len(chunk)
            # If the sound has ended:
            if len(chunk) < n:
                # Fill the rest with silence.
                outdata[len(chunk):] = 0
                # Tell the sound card to stop.
                raise sd.CallbackStop

        # One thread at a time.
        with self._lock:
            # Stop whatever is playing.
            self._close_locked()
            # Open the speakers.
            stream = sd.OutputStream(samplerate=rate, channels=frames.shape[1], dtype="float32",
                                     device=device, callback=callback, finished_callback=done.set)
            # Remember it, so it can be stopped.
            self._stream, self._done = stream, done
            # Start playing.
            stream.start()
        # If asked to wait:
        if blocking:
            done.wait(timeout=len(frames) / rate + 2.0)  # never hang if the device stalls
            # One thread at a time.
            with self._lock:
                # If it's still our sound...
                if self._stream is stream:
                    # ...close it.
                    self._close_locked()

    # Stop the sound.
    def stop(self) -> None:
        # One thread at a time.
        with self._lock:
            # Close it.
            self._close_locked()

    # Close the current sound. The lock must already be held.
    def _close_locked(self) -> None:
        # Get the current sound.
        stream, done = self._stream, self._done
        # Mark nothing as playing (so it can't be closed twice).
        self._stream = self._done = None
        # If there was one:
        if stream is not None:
            # Closing may fail.
            try:
                # Stop it at once.
                stream.abort(ignore_errors=True)
                # Release the speakers.
                stream.close(ignore_errors=True)
            # If that failed...
            except Exception as e:  # noqa: BLE001
                # ...note it and carry on.
                log.debug("closing audio stream failed: %s", e)
        # If something is waiting for it...
        if done is not None:
            done.set()  # wake a blocking play() that was cut off


# The one player shared by the whole app.
_PLAYER = AudioPlayer()


# Compare messages by their fields in order: priority, then seq.
@dataclass(order=True)
# A message waiting to be spoken.
class _Item:
    # How urgent it is (lower = more urgent).
    priority: float
    # Its number, so that equal priorities are spoken in order.
    seq: int
    # What to say (not used in comparing).
    text: str = field(compare=False)
    # Which side to say it on.
    pan: str | None = field(compare=False, default=None)
    meta: dict | None = field(compare=False, default=None)   # passed back to on_start (timing logs)


# The pattern that all speech engines follow.
class _Backend:
    # Whether it can play sound on one side.
    pans = False
    reports_start = False   # True: the backend calls speaker.started() itself, when audio begins

    # Speak some text.
    def speak(self, text: str, pan: str | None, speaker: "Speaker") -> None: ...
    # Stop speaking.
    def stop(self) -> None: ...


# Prints to the terminal instead of speaking.
class PrintBackend(_Backend):
    # delay_per_word: pretends to take time (for tests).
    def __init__(self, delay_per_word: float = 0.0):
        # Keep the delay.
        self.delay = delay_per_word
        # Everything "spoken" so far, for tests to check.
        self.spoken: list[tuple[str, str | None]] = []

    # "Speak" the text.
    def speak(self, text, pan, speaker):
        # Remember it.
        self.spoken.append((text, pan))
        # Print it.
        print(f"  [speak{':' + pan if pan else ''}] {text}", flush=True)
        # If there's a delay...
        if self.delay:
            # ...wait in proportion to the number of words.
            time.sleep(self.delay * len(text.split()))


# Uses the computer's own voice.
class Pyttsx3Backend(_Backend):
    # Set up.
    def __init__(self, cfg: SpeechOutCfg):
        # Check that the library is installed.
        import pyttsx3  # noqa: F401  (fail early if missing)
        # Keep the settings.
        self.cfg = cfg
        # The engine; made later.
        self._engine = None

    # Speak the text.
    def speak(self, text, pan, speaker):
        # Load the library.
        import pyttsx3
        if self._engine is None:  # must be created on the thread that uses it
            # Create the engine.
            self._engine = pyttsx3.init()
        # Set the speed.
        self._engine.setProperty("rate", speaker.rate_wpm)
        # Set the volume.
        self._engine.setProperty("volume", speaker.volume)
        # Give it the text.
        self._engine.say(text)
        # Speak, and wait until done.
        self._engine.runAndWait()

    # Stop speaking.
    def stop(self):
        # If it was ever started:
        if self._engine is not None:
            # This may fail.
            try:
                # Stop it.
                self._engine.stop()
            # If that failed...
            except Exception:  # noqa: BLE001
                # ...ignore it.
                pass


# Shared by the engines that produce a sound file (espeak and Piper).
class _WavBackend(_Backend):
    """Synthesizes to WAV, then plays it with stereo panning through sounddevice."""
    # These can play sound on one side.
    pans = True
    reports_start = True     # synthesis takes time; speech starts when playback does

    # Set up.
    def __init__(self, cfg: SpeechOutCfg):
        # If sound can't be played...
        if sd is None:
            # ...this engine can't be used.
            raise RuntimeError("sounddevice and numpy are needed for this engine")
        # Keep the settings.
        self.cfg = cfg

    # Turn text into a WAV sound.
    def synth(self, text: str, speaker: "Speaker") -> bytes:
        # Each engine must provide its own version.
        raise NotImplementedError

    # Speak the text.
    def speak(self, text, pan, speaker):
        # Create the sound and decode it.
        audio, rate = _wav_to_float(self.synth(text, speaker))
        # Report that speech is starting.
        speaker.started()
        # Play it, and wait until done.
        play_stereo(audio, rate, pan, speaker, blocking=True)

    # Stop speaking.
    def stop(self):
        # Stop the player.
        _PLAYER.stop()


# Speaks with espeak-ng.
class EspeakBackend(_WavBackend):
    # Set up.
    def __init__(self, cfg):
        # Do the shared setup.
        super().__init__(cfg)
        # Find the program.
        self.exe = shutil.which("espeak-ng") or shutil.which("espeak")
        # If it isn't installed...
        if not self.exe:
            # ...this engine can't be used.
            raise RuntimeError("espeak-ng not found")

    # Turn text into a WAV sound.
    def synth(self, text, speaker):
        # Run espeak and collect the sound it produces.
        return subprocess.run(
            # The program, the speed, "send the sound to us", and the text.
            [self.exe, "-s", str(speaker.rate_wpm), "--stdout", text],
            # Capture the output, report failures, and wait no more than 10 seconds.
            capture_output=True, check=True, timeout=10,
        ).stdout


# Speaks with Piper, which sounds more natural.
class PiperBackend(_WavBackend):
    # Set up.
    def __init__(self, cfg):
        # Do the shared setup.
        super().__init__(cfg)
        # If there's no voice file...
        if not cfg.piper_model or not Path(cfg.piper_model).exists():
            # ...this engine can't be used.
            raise RuntimeError("speech_out.piper_model is not set or not found")
        # If the program isn't installed...
        if not shutil.which(cfg.piper_binary):
            # ...this engine can't be used.
            raise RuntimeError(f"{cfg.piper_binary} not found")

    # Turn text into a WAV sound.
    def synth(self, text, speaker):
        # Piper's length scale: >1 slower, <1 faster. 175 wpm ~ 1.0.
        # Convert words per minute into that scale, between 0.5 and 2.
        length = max(0.5, min(2.0, 175 / max(speaker.rate_wpm, 60)))
        # Make a temporary file...
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            # ...and remember its name.
            out = f.name
        # Make sure it gets deleted.
        try:
            # Run Piper, giving it the text.
            subprocess.run(
                [self.cfg.piper_binary, "--model", self.cfg.piper_model,
                 "--length_scale", f"{length:.2f}", "--output_file", out],
                input=text.encode("utf-8"), capture_output=True, check=True, timeout=20,
            )
            # Return the sound.
            return Path(out).read_bytes()
        # Whatever happens...
        finally:
            # ...delete the temporary file.
            Path(out).unlink(missing_ok=True)


# Decode a WAV sound into numbers.
def _wav_to_float(data: bytes):
    # Open it.
    with wave.open(io.BytesIO(data)) as w:
        # Get the sample rate, the bytes per sample and the number of channels.
        rate, width, channels = w.getframerate(), w.getsampwidth(), w.getnchannels()
        # Read all the sound.
        frames = w.readframes(w.getnframes())
    # Choose the number type that matches.
    dtype = {1: np.uint8, 2: np.int16, 4: np.int32}[width]
    # Convert the bytes into numbers.
    audio = np.frombuffer(frames, dtype=dtype).astype(np.float32)
    # 8-bit sound:
    if width == 1:
        # Scale it to between -1 and 1.
        audio = (audio - 128) / 128
    # All other sound:
    else:
        # Scale it to between -1 and 1.
        audio /= float(2 ** (8 * width - 1))
    # If there's more than one channel...
    if channels > 1:
        # ...average them into one.
        audio = audio.reshape(-1, channels).mean(axis=1)
    # Return the sound and its sample rate.
    return audio, rate


# Play sound on the left, the right or both.
def play_stereo(mono, rate, pan, speaker: "Speaker", blocking=True):
    # Both ears start at full volume.
    left = right = speaker.volume
    # If it's on the left...
    if speaker.cfg.pan and pan == "left":
        # ...make the right ear quieter.
        right *= speaker.cfg.far_ear_gain
    # If it's on the right...
    elif speaker.cfg.pan and pan == "right":
        # ...make the left ear quieter.
        left *= speaker.cfg.far_ear_gain
    # Build the two-ear sound.
    stereo = np.stack([mono * left, mono * right], axis=1).astype(np.float32)
    # Play it.
    _PLAYER.play(stereo, rate, device=speaker.cfg.output_device, blocking=blocking)


# Choose a speech engine.
def make_backend(cfg: SpeechOutCfg) -> _Backend:
    # Use the one in the settings, or try each from best to worst.
    order = [cfg.engine] if cfg.engine != "auto" else ["piper", "espeak", "pyttsx3", "print"]
    # Go through them.
    for name in order:
        # It may not be available.
        try:
            # Piper?
            if name == "piper":
                # Try it.
                return PiperBackend(cfg)
            # espeak?
            if name == "espeak":
                # Try it.
                return EspeakBackend(cfg)
            # The system voice?
            if name == "pyttsx3":
                # Try it.
                return Pyttsx3Backend(cfg)
            # Printing?
            if name == "print":
                # Use it.
                return PrintBackend()
        # If it wasn't available...
        except Exception as e:  # noqa: BLE001
            # ...log why and try the next.
            log.info("Speech engine %s unavailable: %s", name, e)
    # None worked.
    log.warning("No speech engine available; printing instead")
    # Print instead.
    return PrintBackend()


# Manages everything the app says.
class Speaker:
    """Thread-safe speech queue. say() never blocks."""

    # Most messages allowed to wait.
    MAX_QUEUE = 3

    # Set up the voice.
    def __init__(self, cfg: SpeechOutCfg, backend: _Backend | None = None):
        # Keep the settings.
        self.cfg = cfg
        # The speech engine.
        self.backend = backend or make_backend(cfg)
        # The current speed.
        self.rate_wpm = cfg.rate_wpm
        # The current volume.
        self.volume = cfg.volume
        # A lock that can also wake up a waiting thread.
        self._cv = threading.Condition()
        # Messages waiting.
        self._queue: list[_Item] = []
        # The message being spoken.
        self._current: _Item | None = None
        # Numbers the messages 0, 1, 2...
        self._seq = itertools.count()
        # The microphone is ignored until this time.
        self._busy_until = 0.0
        # Whether the voice is on.
        self._running = False
        # The thread that does the speaking.
        self._thread: threading.Thread | None = None
        # Called on the speaker thread as each message starts playing: on_start(text, meta).
        # The app uses it to log when speech really began (warning and answer latency).
        # Not set yet.
        self.on_start: Callable[[str, dict | None], None] | None = None
        # Whether it has been called for this message.
        self._start_fired = False
        # Called on the speaker thread each time it runs out of things to say. Not set yet.
        self.on_idle: Callable[[], None] | None = None
        # Log which engine is in use.
        log.info("Speech engine: %s", type(self.backend).__name__)

    # ------------------------------------------------------------------ public

    # Turn the voice on.
    def start(self) -> None:
        # Mark it as on.
        self._running = True
        # Create the speaking thread...
        self._thread = threading.Thread(target=self._run, name="speaker", daemon=True)
        # ...and start it.
        self._thread.start()

    # Turn the voice off.
    def close(self) -> None:
        # Mark it as off.
        self._running = False
        # Stop talking.
        self.stop()
        # Take the lock.
        with self._cv:
            # Wake the thread so it can finish.
            self._cv.notify_all()

    # Ask for something to be spoken.
    def say(self, text: str, priority: float = 2.0, pan: str | None = None,
            queue_if_busy: bool = False, meta: dict | None = None) -> bool:
        """Speak text. Returns False if it was dropped because something as urgent is playing."""
        # If there's nothing to say...
        if not text:
            # ...don't.
            return False
        # Create the message.
        item = _Item(priority, next(self._seq), text, pan, meta)
        # Take the lock.
        with self._cv:
            # What's being said now?
            cur = self._current
            # If the new message is more urgent:
            if cur is not None and priority < cur.priority:
                # More urgent: interrupt, and drop queued messages no more urgent than the one
                # being cut off (they'd be stale). Keep anything more urgent than that.
                # Remove the waiting messages that matter less.
                self._queue = [q for q in self._queue if q.priority < cur.priority]
                # Cut off the current speech.
                self.backend.stop()
            # Otherwise, if busy and it isn't allowed to wait:
            elif (cur is not None or self._queue) and not queue_if_busy:
                # How urgent is the most urgent message ahead of it?
                busiest = min([q.priority for q in self._queue] + ([cur.priority] if cur else []))
                # If the new one is no more urgent...
                if priority >= busiest:
                    return False  # a stale hazard warning is worse than none
            # Add it to the queue.
            self._queue.append(item)
            # Put the most urgent first.
            self._queue.sort()
            # Remove any beyond the limit.
            del self._queue[self.MAX_QUEUE:]
            # Wake the speaking thread.
            self._cv.notify()
            # Return whether it made it into the queue.
            return item in self._queue

    # Stop talking and forget everything waiting.
    def stop(self) -> None:
        # Take the lock.
        with self._cv:
            # Empty the queue.
            self._queue.clear()
        # Stop the current speech.
        self.backend.stop()

    # Is the app talking?
    def is_busy(self) -> bool:
        """True while speaking and for a moment after (so the microphone ignores our own voice)."""
        # Take the lock.
        with self._cv:
            # Yes if speaking, about to speak, or just finished.
            return self._current is not None or bool(self._queue) or time.time() < self._busy_until

    # Wait until there's nothing left to say.
    def wait_idle(self, timeout: float = 10.0) -> None:
        # When to give up.
        end = time.time() + timeout
        # Until then:
        while time.time() < end:
            # Take the lock.
            with self._cv:
                # If nothing is being said or waiting...
                if self._current is None and not self._queue:
                    # ...we're done.
                    return
            # Wait a moment before checking again.
            time.sleep(0.02)

    # Change the volume.
    def change_volume(self, step: int) -> None:
        # By 20% per step, between 20% and 100%.
        self.volume = min(1.0, max(0.2, self.volume + 0.2 * step))

    # Change the speed.
    def change_rate(self, step: int) -> None:
        # By 25 words per minute per step, between 100 and 300.
        self.rate_wpm = min(300, max(100, self.rate_wpm + 25 * step))

    # Play a beep.
    def beep(self, kind: str = "start") -> None:
        """Short tone: rising when listening starts, falling when it stops."""
        # If beeps are turned off...
        if not self.cfg.earcons:
            # ...don't.
            return
        # If there's no sound:
        if isinstance(self.backend, PrintBackend) or sd is None:
            # Print it instead.
            print(f"  [beep:{kind}]", flush=True)
            # Done.
            return
        # Playing it may fail.
        try:
            # Samples per second.
            rate = 22050
            # The times of each sample in a 0.12 second beep.
            t = np.linspace(0, 0.12, int(rate * 0.12), endpoint=False)
            # The starting and ending pitch.
            f0, f1 = (660, 990) if kind == "start" else (880, 520)
            # Create the tone, sliding from one pitch to the other.
            tone = 0.3 * np.sin(2 * np.pi * np.linspace(f0, f1, t.size) * t)
            tone *= np.minimum(1, np.minimum(t, t[::-1]) / 0.01)  # soft edges
            # Play it in both ears without waiting.
            _PLAYER.play(np.stack([tone, tone], axis=1).astype(np.float32) * self.volume, rate,
                         device=self.cfg.output_device, blocking=False)
        # If that failed...
        except Exception as e:  # noqa: BLE001
            # ...note it and carry on.
            log.debug("beep failed: %s", e)

    # Report that speech has started.
    def started(self) -> None:
        """Audio for the current message is starting now (called once per message)."""
        # The current message.
        item = self._current
        # If there's none, it's been reported, or no one is interested...
        if item is None or self._start_fired or self.on_start is None:
            # ...do nothing.
            return
        # Mark it as reported.
        self._start_fired = True
        # The function may fail.
        try:
            # Call it (App._on_speech_start).
            self.on_start(item.text, item.meta)
        # If it failed...
        except Exception:  # noqa: BLE001
            # ...log it and carry on.
            log.exception("on_start callback failed")

    # ------------------------------------------------------------------ worker

    # What the speaking thread does.
    def _run(self) -> None:
        # Repeat until turned off.
        while self._running:
            # Take the lock.
            with self._cv:
                # While there's nothing to say...
                while self._running and not self._queue:
                    # ...wait.
                    self._cv.wait(0.5)
                # If turned off...
                if not self._running:
                    # ...finish.
                    return
                # Take the most urgent message.
                self._current = self._queue.pop(0)
                # Keep hold of it.
                item = self._current
            # It hasn't been reported as started yet.
            self._start_fired = False
            # If the engine doesn't report its own start...
            if not self.backend.reports_start:
                # ...do it now.
                self.started()
            # Speaking may fail.
            try:
                # Speak it.
                self.backend.speak(item.text, item.pan, self)
            # If it failed...
            except Exception as e:  # noqa: BLE001
                # ...log it and carry on.
                log.error("Speech failed (%s): %s", type(self.backend).__name__, e)
            # Either way:
            finally:
                # Take the lock.
                with self._cv:
                    # Nothing is being spoken now.
                    self._current = None
                    # Ignore the microphone a little longer, so echoes aren't heard as commands.
                    self._busy_until = time.time() + 0.4
                    # Is there nothing left to say?
                    idle = not self._queue
            # If so, and the app wants to know (the lock is free, so it may call say)...
            if idle and self.on_idle is not None:
                # This may fail.
                try:
                    # ...tell it.
                    self.on_idle()
                # If it failed...
                except Exception:  # noqa: BLE001
                    # ...log it and carry on.
                    log.exception("on_idle callback failed")
