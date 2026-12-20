# Changelog

## 0.2.6 (2026-12-20)

- Safety fix: when two urgent obstacles appeared together, only the first was announced. The second
  was dropped until Frigate next sent news of it, which may be never for something that stays put.
  An urgent warning that can't be spoken is now kept, and spoken when the voice is free if it's still
  true. It waits while the user is giving a command, and is forgotten if the obstacle goes, warnings
  are turned off or the camera is lost.
- The log records these warnings with their real delay from the camera frame, so `--report` can
  show more warnings over 1.5 s than before.
- Less urgent warnings are still dropped when the voice is busy.
- Tests: 125 (11 new).

## 0.2.5 (2026-12-20)

- Safety fix: questions about the scene no longer get a reassuring answer while the app can't see.
  With the camera or Frigate offline, "Is the path clear?" said "Nothing I can detect is in your
  path." It now says "I can't see right now. The camera is offline." The same goes for "What's
  ahead?", "Describe the room", "Who's there?", sides, objects and counts, and before the camera
  is ready. "Where is Jordan?" says it first, then when Jordan was last seen.
- Tests: 114 (25 new).

## 0.2.4 (2026-12-20)

- When `sounddevice` can't load, `numpy` stays available. Before, both were imported together, so
  losing sound also lost `numpy`, and three audio player tests failed on GitHub's machines.
- Added GitHub Actions: lint, tests and the demo replay on every push and pull request.

## 0.2.3 (2026-12-19)

- The demo replay (`--replay ... --dry-run`) works straight after cloning: with no `config.yaml`,
  a replay uses `config.example.yaml`, so it knows the example names. Before, "where is Jordan"
  got "Sorry, I didn't catch that." A normal run still uses the built-in defaults and warns, and
  a file named with `-c` is never swapped for the example.
- Tests: 89 (1 new).

## 0.2.2 (2026-12-07)

Fix for the app aborting with "double free or corruption (out)" during the first live run.

- Sound is played through one `AudioPlayer` that is safe to use from any thread. Before, the speaker,
  the push-to-talk key, voice input and urgent MQTT warnings all called sounddevice's global
  `sd.play` / `sd.stop` / `sd.wait`, which share one stream and are not thread-safe. Pressing F9 while
  warnings were arriving could free that stream twice (crash) or hang the audio. Reproduced on the
  my laptop with silent audio: 1 crash and 2 hangs in 3 runs before, 5 clean runs of 15 s after.
- Each sound now has its own stream; starting, stopping and closing streams hold one lock, and a
  stream is closed exactly once. A blocking sound gives up after its length plus 2 s if the device stalls.
- New tests (fake sound card): a play is cut off by stop from another thread, and 4 threads playing
  and stopping for 1 s close every stream exactly once.
- New `pytest.ini` (`pythonpath = .`): plain `pytest` now finds the `frigate_voice` package from the
  project folder, not only `python -m pytest`.
- Tests: 88 (3 new). From 84 in 0.2.0: 1 added in 0.2.1, 3 in 0.2.2.

## 0.2.1 (2026-12-07)

Fix for voice input crashing on my laptop (Debian 13, Python 3.13).

- Voice input no longer stops after the first phrase with "'_thread._ThreadHandle' object is not
  callable". Python 3.13 gives every thread a `_handle` attribute, which hid the listener's own
  `_handle` method; the method is now `_handle_text`. Found in the first push-to-talk test.
- New test checks that no thread class method is hidden by Python's own thread attributes.
- `--check` and the README say `config.yaml` as well as `config.yml` for Frigate's config file.
- Tests: 85 (1 new).

## 0.2.0 (2026-12-07)

Describes the whole room, answers navigation questions, and records the evidence for the live tests.

- **"Describe the room"** / "Tell me everything": everything in view, side by side (ahead, left, right),
  closest first, with counts ("Two chairs, close.") and "Nothing on your right." for empty sides.
- **"What's on my left / right / straight ahead?"**, and a side on object and people questions
  ("Is there a chair on my left?", "Is anyone on my right?").
- **"Is the path clear?"** / "Is anything in my way?": what is close or near ahead, and which side has
  nothing near. Never says the way is safe.
- **Household objects**: bed, toilet, sink, fridge, oven, TV, handbag, umbrella (obstacles, warned about),
  and microwave, laptop, phone, remote, cup, bottle, bowl, book, clock, vase, teddy bear (items: found and
  described on request, never a warning). Spoken words: fridge, television, mug, purse, computer, ...
- **Furniture already in view** is loaded from Frigate's API (`/api/events?in_progress=1`) at start-up and
  when the camera or Frigate comes back. Before, a chair that never moved was missing until it changed zone.
- **`frigate.mirror`** swaps left and right for a camera that faces the user.
- **Test evidence**: the log records when each message started playing and its latency from the camera
  frame or the command, the laptop's CPU every 10 s, session start/end, and warnings/errors.
  New `--report` summarizes it with PASS/FAIL against the performance targets and a row for a test run log.
  New `--version`. `--check` also checks the objects-in-view API.
- `frigate-config-snippet.yml` now matches the intended setup (detect 896x512 at 5 fps; it said 1280x720 at 10 fps)
  and has the same object list as `deploy/frigate-phase5-additions.yml`.
- Tests: 84 (33 new), including one that keeps the Frigate config files, object list and spoken words in step.

## 0.1.1 (2026-12-07)

Fixes for "Voice input isn't available" and "Waiting for camera" on my laptop.

- Speech model, Piper voice and log paths are found from any folder (next to `config.yaml` or the
  project), not only the folder the app was started from. `config.yaml` is also found from any folder.
- Voice input says the exact reason it can't start: model missing, package missing, no microphone.
- Microphones that can't record at 16 kHz now work (opens at the device's own rate).
- "Navigation ready." no longer needs an object in view: Frigate's retained `detect/state` message
  or the API's camera frame rate is enough.
- After 30 s without the camera, the app says why: no broker, MQTT off in Frigate, wrong camera
  name, detection off, or no video.
- New `--check` (full setup diagnosis with fixes) and `--list-devices`.
- New `install.sh`, `run.sh`, and `deploy/` (Mosquitto config, docker-compose example, Frigate Phase 5).
- Defaults now match my setup: camera `front_door`, detect 896×512.
- No false "connection lost" message on normal shutdown.
- Tests: 51 (6 new).

## 0.1.0 (2026-12-06)

First release: voice commands, prioritised spoken warnings, face names, status messages, sign
reading, replay and dry-run modes, 45 tests.
