# Design

How Frigate Voice works inside, why it's built this way, and where it falls short. For what it
does and how to run it, see the [README](../README.md). This describes version 0.2.6.

## Goals

Tell a blind or low-vision person what is around them, in speech, soon enough to be useful.

| Goal | Target | Measured (README) |
| --- | --- | --- |
| Warnings arrive in time | Within 1.5 s of the camera frame, 9 of 10 | 99 of 99, max 1.18 s |
| Answers feel immediate | Within 2 s of recognizing the question | 37 of 37, max 0.80 s |
| Runs on an ordinary laptop | Average CPU at or below 80% | 14–28% average per run |
| Private | No video, faces or speech leave the local network | Every model runs on the laptop |

Both latencies cover speech that was actually played. A warning about a frame more than 2 s old is
dropped rather than spoken, so it isn't in the first figure. Answer time starts when recognition
finishes, not when the user stops talking.

**Not goals:** replacing a cane or guide dog, declaring a path safe, or measuring exact distance.

## Where it came from: NavAssist

Frigate Voice is a rewrite. My first application, NavAssist, showed that Frigate's events could drive
an assistive app, but it had a problem that defeated its purpose: when the user gave it an
instruction, it gave no audio feedback. Someone who can't see the screen couldn't tell whether they
had been heard.

I decided to start again rather than patch it, and designed the new app around that feedback:

| Part | What the redesign does | Why |
| --- | --- | --- |
| Speech out | One speaker thread with a priority queue; every reply goes through one `say()` | One tested path, so a command gets an audible answer |
| Speech in | Offline recognition, a push-to-talk key, and tones when listening starts and stops | The user always knows when the app is listening |
| Self-hearing | The microphone is ignored while the app speaks | It can't answer its own voice |
| Testing | Logic kept apart from hardware, with replay and dry-run modes | Problems show up before a live run |

The rewrite took time I hadn't planned for, and some live tests went unfinished because of it. It was
still the right choice: the fault was in the design, not in one function. The lesson I took from it
is to build the user's feedback loop first.

## Overview

```mermaid
flowchart LR
    cam[Camera] -->|RTSP| frigate[Frigate NVR + Coral]
    frigate -->|MQTT events| world[World model]
    frigate -->|HTTP: objects already in view| world
    world --> alerts[Alert policy]
    world --> responder[Responder]
    mic[Microphone] --> vosk[Vosk] --> intents[Intent parser] --> responder
    frigate -->|HTTP: one frame| ocr[Tesseract] --> responder
    alerts --> speaker[Speaker: priority queue]
    responder --> speaker
    speaker --> phones[Headphones]
```

Frigate does the seeing: detection, tracking and face recognition. Frigate Voice decides what is
worth saying, when, and in what words. They are separate programs joined by MQTT and HTTP, and
Frigate is used unmodified.

### A warning, step by step

1. Frigate publishes an object to `frigate/events` when it appears, changes zone or leaves.
2. `WorldModel` updates that object's direction, range and recent history.
3. `AlertPolicy` gives it a priority, then applies the age limit, cooldown and rate limit.
4. `Speaker` plays it, interrupts something less important, or drops it. A dropped urgent warning is
   checked again when the voice is free.
5. The log records the time from the camera frame to the first sound.

### Threads

| Thread | Work |
| --- | --- |
| Main | Once a second: expire old objects, load objects already in view, sample CPU |
| MQTT client | Receives messages, updates the world model, decides on warnings |
| Voice input | Recognizes speech, then builds the answer |
| Key listener | Opens the listening window when the push-to-talk key is pressed |
| Speaker | Synthesizes and plays one message at a time |

`WorldModel`, `Speaker`, `AudioPlayer` and the log file each guard their state with a lock.
`Speaker.say()` only adds to a queue, so a message handler never waits for speech to finish.

## Decisions

### Run everything locally

A navigation aid has to work without internet, respond quickly and keep what the camera sees
private. The cost is smaller models: an 8-bit detector on the Coral and a 40 MB speech model.

### Build on Frigate

Frigate already handles video capture, tracking, zones, faces and recording on local hardware.
Using it leaves this project to focus on what to say. The cost is depending on when Frigate chooses
to publish, which shapes the next two decisions.

### Use zones for direction and range

Frigate doesn't publish every frame. A 3×3 grid of zones (left, ahead, right × close, near, far)
makes it send an update whenever someone crosses a line, and maps directly to spoken words. If an
object is in no zone, its box gives the direction and a rough distance from typical object height.
The cost is calibration: the lines must be set for each camera position.

### Load objects already in view over HTTP

A chair that never moves sends no new messages, so it would be missing after a restart. At start-up,
and when the camera or Frigate comes back, the app asks Frigate's API what it is already tracking.
These objects can be described and found, but aren't announced as new warnings.

### Interrupt by priority, and recheck rather than queue

| Priority | Examples |
| --- | --- |
| Status | Camera lost or back |
| Urgent | In the path and close, or in the path and approaching |
| Answer | A reply to the user |
| Important | Approaching from the side, ahead and near, or a known person arriving |
| Background | Everything else, only when asked |

A more important message cuts off a less important one. A warning that isn't more important than
what is playing is dropped, because a late warning describes a scene that has changed. Answers and
status messages wait their turn.

Urgent warnings are the exception. The app remembers which object was missed, not the words, and when
the voice is free it checks that object again and describes it as it is then. Until 0.2.6 they were
simply dropped, so the second of two obstacles could go unspoken.

### Parse commands with rules

The command set is small, so rules are fast, predictable and easy to test. The phrase list also
restricts the speech recognizer to words the app understands. The cost is that unusual phrasings
aren't understood.

### Word answers cautiously

The app never says a path is safe. "Nothing I can detect is in your path" is a statement about the
detector, which can't see stairs, curbs or anything else it wasn't trained on.

When the camera or Frigate is offline, questions about the scene get "I can't see right now" and the
reason. Until 0.2.5 they were answered from an empty world model, so a lost camera sounded like a
clear path.

## The hardest bug: audio crashes

In the first live run, pressing push-to-talk while warnings were arriving could crash the app with
`double free or corruption`, or hang the sound. Several threads were using sounddevice's global
play and stop functions, which share one stream and aren't thread-safe.

With silent audio, three runs gave one crash and two hangs. The fix gives each sound its own stream
and puts opening, stopping and closing behind one lock, so each stream is closed exactly once. After
it, five 15-second runs were clean. A test now has four threads playing and stopping at once.

The automated tests had never caught this. It took real hardware, with warnings and the key playing
sound at the same moment.

## When things fail

| Failure | Behaviour |
| --- | --- |
| Camera, Frigate or MQTT connection lost | Says so, clears the world model, stops warning, and answers "I can't see right now" |
| Not ready after 30 s | Says the most specific cause it can find |
| No push-to-talk key | Switches to the wake word |
| Speech model or microphone missing | Says which; warnings continue without voice commands |
| Piper unavailable | Tries espeak-ng, then the system voice, then prints |
| Audio device stalls | Gives up after the sound's length plus 2 s |

## Privacy and security

- MQTT, Frigate's API and the frame server are published only to `127.0.0.1` in the example setup.
  They have no login, so other programs on the same laptop can read them.
- Daily logs are plain text. They hold recognized commands and the names of people seen, and the app
  never deletes them.

## Testing

125 automated tests cover the logic with simulated Frigate messages and a fake sound card. A replay
runs the whole app on recorded-style messages. GitHub Actions runs both on Python 3.11 and 3.13.
Real cameras, microphones and speakers are tested by hand; `--check` diagnoses a setup and
`--report` measures a live run against the targets.

## Known limits

The first two were confirmed by feeding simulated messages to version 0.2.4, and haven't changed since.

1. **"Resume" doesn't review the scene.** An obstacle that arrived while warnings were off is
   announced only after its next update.
2. **A still object can linger.** Objects marked stationary never expire, so if Frigate's "left"
   message is missed, they stay until the connection or camera resets.
3. **Speech recognition misses commands.** In the December 2026 live runs, 9 of 37 commands (24%)
   were not understood, against a target of under 20%. The small offline model and fixed phrase list keep speech private and fast, at the cost
   of accuracy in a real room.
4. **Sign reading is unreliable.** It rarely worked in live tests. It needs better cropping and light,
   and larger text.
5. **Range is an estimate** from zones and typical heights, not a measurement.
6. **One fixed camera.** It covers one space and doesn't move with the user. Left and right are the
   camera's, or mirrored if it faces the user.
7. **Voice can't interrupt speech.** The microphone is ignored while the app talks, so cutting it off
   needs the push-to-talk key. That key also silences an urgent warning.
8. **Not yet tested with people who are blind or have low vision.**

## Next steps

1. Check what is in view on "resume", and announce anything urgent.
2. Recheck long-lived stationary objects against Frigate's API.
3. Try a larger speech model, and crop signs before reading them.
4. Test with people who are blind or have low vision, and let that decide what comes next.
5. Move to a wearable camera and smaller hardware, and detect stairs, curbs and doors.
