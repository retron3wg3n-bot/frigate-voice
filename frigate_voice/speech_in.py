# FILE: speech_in.py - listens for the user's commands, from the microphone or the keyboard.
"""Voice input.

VoskListener - offline speech recognition from the microphone (Vosk). Two modes:
    push_to_talk: press a key (F9, or Page Down on a presentation clicker), then speak.
    wake_word:    say the wake word ("assistant"), then the command, e.g. "assistant, who's there".
TextListener  - type commands in the terminal (testing, or users who prefer a keyboard).

While the app is speaking, the microphone is ignored so it doesn't hear itself.
"""
# Allow newer type hints on all supported Python versions.
from __future__ import annotations

# Vosk gives its results as JSON.
import json
# For writing log messages.
import logging
# A queue passes sound safely between threads.
import queue
# Keyboard input from the terminal.
import sys
# Listening runs on its own thread.
import threading
# The current time.
import time
# Handles file and folder locations.
from pathlib import Path
# Type hint for "a function".
from typing import Callable

# This file's logger.
log = logging.getLogger(__name__)


# Typed commands (the --text option), on a background thread.
class TextListener(threading.Thread):
    # on_text: called with each command. on_quit: called to close the app.
    def __init__(self, on_text: Callable[[str], None], on_quit: Callable[[], None]):
        # Set up the thread; "daemon" means it won't keep the app open.
        super().__init__(name="text-input", daemon=True)
        # Keep the command function.
        self.on_text = on_text
        # Keep the quit function.
        self.on_quit = on_quit

    # What the thread does.
    def run(self) -> None:
        # Show instructions.
        print("Type a command (e.g. \"who's there\"), or \"quit\".", flush=True)
        # Wait for each line typed.
        for line in sys.stdin:
            # Trim the spaces.
            line = line.strip()
            # If the user wants to leave...
            if line.lower() in ("quit", "exit"):
                # ...stop reading.
                break
            # If it isn't blank...
            if line:
                # ...handle it as a command.
                self.on_text(line)
        # Close the app.
        self.on_quit()


# The error used when voice input can't start.
class VoiceSetupError(RuntimeError):
    """Voice input can't start. `spoken` is a short sentence for the user; str(e) is the detail for the log."""

    # spoken: a short version for the user. detail: a full version for the log.
    def __init__(self, spoken: str, detail: str):
        # Store the full version.
        super().__init__(detail)
        # Store the short version.
        self.spoken = spoken


# Spoken commands, on a background thread.
class VoskListener(threading.Thread):
    # Sound samples per second that Vosk prefers.
    SAMPLE_RATE = 16000

    # phrases: gives the words to listen for. on_text: called with each command. on_notice: speaks a message.
    def __init__(self, cfg, phrases: Callable[[], list[str]], on_text: Callable[[str], None],
                 speaker, on_notice: Callable[[str], None]):
        # Set up the thread.
        super().__init__(name="voice-input", daemon=True)
        # Keep the settings.
        self.cfg = cfg
        # Keep the word list function.
        self.phrases = phrases
        # Keep the command function.
        self.on_text = on_text
        # Keep the voice, to know when the app is talking.
        self.speaker = speaker
        # Keep the message function.
        self.on_notice = on_notice
        # push_to_talk or wake_word.
        self.mode = cfg.mode
        self._active_until = 0.0       # push-to-talk / after wake word: listening window
        # Sound waiting to be recognized (at most 50 pieces).
        self._audio: queue.Queue[bytes] = queue.Queue(maxsize=50)
        # Set to False to stop listening.
        self._running = True
        # Signals that the list of words has changed.
        self._grammar_dirty = threading.Event()

        # Start with the preferred sample rate.
        self.sample_rate = self.SAMPLE_RATE
        # Vosk may not be installed.
        try:
            # Load the speech recognition library.
            import vosk
        # If that failed...
        except Exception as e:  # noqa: BLE001
            # ...explain how to fix it.
            raise VoiceSetupError("Speech recognition isn't installed.",
                                  f"Python package 'vosk' not importable ({e}). Run: pip install vosk") from e
        # Where the speech model should be.
        model_path = Path(cfg.vosk_model)
        # If it isn't there...
        if not (model_path / "am").exists() and not (model_path / "conf").exists():
            # ...explain how to get it.
            raise VoiceSetupError(
                "The speech model is missing.",
                f"Vosk model not found at {model_path}. Run ./install.sh, or download "
                "vosk-model-small-en-us-0.15 from https://alphacephei.com/vosk/models and unzip it into "
                f"{model_path.parent}")
        # The audio library may not be installed.
        try:
            # Load it.
            import sounddevice  # noqa: F401
        # If that failed...
        except Exception as e:  # noqa: BLE001
            # ...explain how to fix it.
            raise VoiceSetupError("The audio library isn't installed.",
                                  f"sounddevice not usable ({e}). Run: sudo apt install libportaudio2 "
                                  "&& pip install sounddevice") from e
        # Hide Vosk's own messages.
        vosk.SetLogLevel(-1)
        # Load the speech model.
        self._model = vosk.Model(str(model_path))

    # Ask for the word list to be updated.
    def refresh_grammar(self) -> None:
        """Call when the list of known names changes."""
        # Set the signal.
        self._grammar_dirty.set()

    # Stop listening.
    def stop(self) -> None:
        # The loop in run() watches this.
        self._running = False

    # ------------------------------------------------------------------ push-to-talk keys

    # Watch for the push-to-talk keys. Returns whether it worked.
    def _start_keys(self) -> bool:
        # The keyboard library may not be usable.
        try:
            # Load it.
            from pynput import keyboard
        # If that failed...
        except Exception as e:  # noqa: BLE001
            # ...log why...
            log.warning("Push-to-talk keys unavailable (%s)", e)
            # ...and report failure.
            return False
        # The set of keys to watch for.
        wanted = set()
        # Go through each key in the settings.
        for name in self.cfg.ptt_keys:
            # Is it a special key, such as F9?
            key = getattr(keyboard.Key, name, None)
            # Add it, or an ordinary character key.
            wanted.add(key if key is not None else keyboard.KeyCode.from_char(name))

        # Called for every key pressed.
        def on_press(key):
            # If it's one of ours...
            if key in wanted:
                # ...start listening.
                self.listen_now()

        # Watching may not be allowed.
        try:
            # Create the key watcher.
            listener = keyboard.Listener(on_press=on_press)
            # Don't let it keep the app open.
            listener.daemon = True
            # Start it.
            listener.start()
            # Success.
            return True
        # If that failed...
        except Exception as e:  # noqa: BLE001  (e.g. no display on Linux)
            # ...log why...
            log.warning("Push-to-talk keys unavailable (%s)", e)
            # ...and report failure.
            return False

    # Whether the user is giving a command right now.
    @property
    def listening(self) -> bool:
        # True until the listening window closes.
        return time.time() < self._active_until

    # Start listening for a command.
    def listen_now(self) -> None:
        """Open a listening window (key press or wake word)."""
        # Accept speech for the next few seconds. Set first, so nothing new is said once speech stops.
        self._active_until = time.time() + self.cfg.listen_seconds
        self.speaker.stop()  # pressing the key also cuts off whatever is being said
        # Beep so the user knows to speak.
        self.speaker.beep("start")

    # ------------------------------------------------------------------ main loop

    # Create the speech recogniser.
    def _recognizer(self):
        # Load the speech recognition library.
        import vosk
        # The words to listen for; "[unk]" stands for anything else.
        grammar = json.dumps(self.phrases() + ["[unk]"])
        # Create it with those words.
        rec = vosk.KaldiRecognizer(self._model, self.sample_rate, grammar)
        # We don't need the details of each word.
        rec.SetWords(False)
        # Return it.
        return rec

    # What the thread does.
    def run(self) -> None:
        # Load the audio library.
        import sounddevice as sd

        # If push-to-talk was wanted but doesn't work...
        if self.mode == "push_to_talk" and not self._start_keys():
            # ...use the wake word instead...
            self.mode = "wake_word"
            # ...and tell the user.
            self.on_notice(f"Push to talk isn't available. Say {self.cfg.wake_word}, then your question.")

        # Called by the audio system for each piece of sound.
        def callback(indata, frames, t, status):
            # The queue may be full.
            try:
                # Add the sound to the queue.
                self._audio.put_nowait(bytes(indata))
            # If it's full...
            except queue.Full:
                # ...drop this piece.
                pass

        # There may be no microphone.
        try:
            # Open it.
            stream = open_input_stream(sd, self.cfg.input_device, callback)
        # If that failed:
        except Exception as e:  # noqa: BLE001
            # Log why.
            log.error("Microphone unavailable: %s. List devices with: python -m frigate_voice --list-devices", e)
            # Tell the user.
            self.on_notice("No microphone found. Voice commands are off.")
            # Give up listening.
            return
        # The sample rate actually being used.
        self.sample_rate = int(stream.samplerate)
        # Create the recogniser.
        rec = self._recognizer()
        # Turn the microphone on (and off again at the end).
        with stream:
            # Log that we're listening.
            log.info("Listening (%s mode, %d Hz, device %s)", self.mode, self.sample_rate,
                     self.cfg.input_device if self.cfg.input_device is not None else "default")
            # Whether we were listening last time around.
            was_active = False
            # Repeat until stopped.
            while self._running:
                # There may be no sound yet.
                try:
                    # Wait up to half a second for some.
                    data = self._audio.get(timeout=0.5)
                # If there isn't any...
                except queue.Empty:
                    # ...try again.
                    continue
                # If the word list has changed:
                if self._grammar_dirty.is_set():
                    # Clear the signal.
                    self._grammar_dirty.clear()
                    # Make a new recogniser with the new words.
                    rec = self._recognizer()
                # If the app is talking:
                if self.speaker.is_busy():
                    rec.Reset()  # don't recognise our own voice
                    # Ignore this sound.
                    continue
                # Are we within the listening time?
                active = time.time() < self._active_until
                # If the key hasn't been pressed:
                if self.mode == "push_to_talk" and not active:
                    if was_active:  # window ran out with nothing heard
                        # Beep to say that listening has ended.
                        self.speaker.beep("stop")
                    # We're no longer listening.
                    was_active = False
                    # Forget any sound so far.
                    rec.Reset()
                    # Ignore this sound.
                    continue
                # Remember for next time.
                was_active = active
                # Give Vosk the sound; True means a phrase has finished.
                if rec.AcceptWaveform(data):
                    # Get the words, without any unknown ones.
                    text = json.loads(rec.Result()).get("text", "").replace("[unk]", "").strip()
                    # If there are any...
                    if text:
                        # ...handle them.
                        self._handle_text(text, active)

    # Handle a recognized phrase. (Not named _handle: see tests/test_threads.py.)
    def _handle_text(self, text: str, active: bool) -> None:
        # The wake word in lowercase.
        wake = self.cfg.wake_word.lower()
        # If the wake word is needed:
        if self.mode == "wake_word" and not active:
            # If it wasn't said...
            if not text.startswith(wake):
                # ...ignore the phrase.
                return
            # Remove it from the phrase.
            text = text[len(wake):].strip()
            if not text:            # just the wake word: listen for the command
                # Start listening.
                self.listen_now()
                # Wait for the command.
                return
        # Stop listening.
        self._active_until = 0.0
        # Beep to confirm.
        self.speaker.beep("stop")
        # Log what was heard.
        log.info("Heard: %s", text)
        # Handle the command (App.on_text).
        self.on_text(text)


# Turn on the microphone.
def open_input_stream(sd, device, callback):
    """Open the microphone at 16 kHz, or at the device's own rate if it can't do 16 kHz
    (Vosk resamples internally). Raises if no input device works."""
    # First choice: 16 kHz.
    rates = [VoskListener.SAMPLE_RATE]
    # The microphone may not be found.
    try:
        # Ask about the microphone.
        info = sd.query_devices(device, "input")
        # Second choice: its own rate.
        rates.append(int(info["default_samplerate"]))
    # If that failed...
    except Exception:  # noqa: BLE001
        # ...just try the first choice.
        pass
    # The last error seen.
    last = None
    # Try each rate (without repeats).
    for rate in dict.fromkeys(rates):
        # It may not work.
        try:
            # Open the microphone: one channel, 16-bit sound, in quarter-second pieces.
            return sd.RawInputStream(samplerate=rate, blocksize=int(rate / 4), dtype="int16",
                                     channels=1, callback=callback, device=device)
        # If that failed...
        except Exception as e:  # noqa: BLE001
            # ...remember why.
            last = e
    # Nothing worked, so report the error.
    raise last if last else RuntimeError("no input device")
