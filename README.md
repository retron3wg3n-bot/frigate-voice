# Frigate Voice

[![CI](https://github.com/retron3wg3n-bot/frigate-voice/actions/workflows/ci.yml/badge.svg)](https://github.com/retron3wg3n-bot/frigate-voice/actions/workflows/ci.yml)

By Donald Parchment

I built Frigate Voice as a voice assistant for people who are blind or have low vision. It
watches the room through a camera and tells you, out loud, what's around you: obstacles in your
path, people coming toward you, and who they are. It runs completely locally, so no video, faces
or personal data leave your own network.

Detection, tracking and face recognition are done by [Frigate NVR](https://github.com/blakeblackshear/frigate)
(by Blake Blackshear and the Frigate contributors, MIT License) running on a Google Coral USB
accelerator. My Python app listens to Frigate over MQTT, keeps track of what's in view, and
handles the speech: offline voice commands, spoken answers, and prioritized warnings panned
to the side the object is on.

This began as a two-person software engineering capstone (December 2026). I designed and wrote the
application, its tests and its documentation, and set up the hardware and Frigate. My teammate set
up the first object detection model in Frigate and took part in the live tests.

![Frigate Voice demo: spoken warnings, a room description and answers to questions, replayed from recorded Frigate messages](docs/images/demo.gif)

*The built-in demo replay (`--replay samples/demo_replay.jsonl --dry-run`): what the app says, and which side it plays on, with no camera or microphone needed.*

## Quick start

1. Set up Debian, Docker, the camera and Frigate NVR: follow
   [`docs/SETUP-FRIGATE-NVR.md`](docs/SETUP-FRIGATE-NVR.md). Hardware and versions are in
   [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md).
2. Install Frigate Voice: `./install.sh`
3. Check the setup: `./run.sh --check` (expect 0 failures)
4. Start: `./run.sh`, press **F9** and say "Describe the room".

## Results on my test setup (December 2026)

| Measure | Target | Result |
| --- | --- | --- |
| Warning latency | ≤ 1.5 s, 9 of 10 | 99 of 99 within 1.5 s (max 1.18 s) |
| Answer latency | ≤ 2 s | 37 of 37 within 2 s (max 0.80 s after recognition) |
| Commands not understood | below 20% | 9 of 37 (24%): **target missed** |
| Detection rate | 5 fps | 5.0 fps |
| CPU use | average ≤ 80% | 14–28% average per run |
| Automated tests | all pass | 125 of 125 |

## Credits

Frigate NVR by Blake Blackshear and the Frigate contributors (MIT License) does all video
capture, detection, tracking, face recognition and recording; Frigate Voice uses it unmodified.
Also used: Eclipse Mosquitto, paho-mqtt, Vosk, espeak-ng, Piper, Tesseract OCR and the Python
packages in `requirements.txt`, each under its own open-source license.

## License

Frigate Voice is released under the [MIT License](LICENSE).

---

## How it works

Ask Frigate NVR what it sees, and hear the answer. Frigate does the detection, tracking and face
recognition; this Python app listens for spoken questions, answers them out loud, and speaks
automatic warnings about obstacles and approaching people, panned to the side they're on.

```
 you speak ──► microphone ──► Vosk (offline speech recognition) ──► command
                                                                       │
 camera ──► Frigate (Coral detection, tracking, face recognition)      ▼
              │  MQTT: frigate/events, tracked_object_update ──► world model ──► answers
              │  HTTP: face list, camera frame (sign reading)                      and warnings
              ▼                                                                    │
                                                         speech (Piper / espeak) ◄─┘ ──► headphones
```

Everything runs offline on your own computer.

## What you can say

Press the push-to-talk key (**F9**, or **Page Down** on a presentation clicker), hear the rising
tone, then speak. Or set `mode: wake_word` and start with "assistant", e.g. "assistant, who's there?"

| Say | You hear (examples) |
| --- | --- |
| "What's ahead?" / "What do you see?" | "Chair, ahead, close. Jordan, right, far." (the four most urgent) |
| "Describe the room" / "Tell me everything" | "Ahead: Two chairs, close. Table, far. On your left: Jordan, near. Nothing on your right." |
| "What's on my left?" / "What's to the right?" / "What's straight ahead?" | "On your left: Couch, near. Plant, far." |
| "Is the path clear?" / "Is anything in my way?" | "Not clear. Ahead: Chair, close. Nothing near on your right." or "Nothing I can detect is in your path." |
| "Who's there?" / "Is anyone on my right?" | "Jordan, ahead, near. One person I don't recognize, left, far." |
| "Where is Jordan?" / "Is Jordan here?" | "Yes, Jordan is left, near." or "I don't see Jordan now. Last seen 2 minutes ago, ahead." |
| "Is there a chair?" / "Where is my phone?" / "Is there a cup on my left?" | "Chair, left, close." or "I don't see a phone." |
| "How many people?" | "There are two people." |
| "Read the sign" (experimental: rarely worked in live tests) | "Reading. Room 204." |
| "Repeat" | The last answer again |
| "Quiet" / "Resume" | Turns automatic warnings off / on |
| "Louder" / "Softer" / "Faster" / "Slower" | Adjusts the voice |
| "Status" | "Camera online. Tracking three objects. Alerts on." |
| "Stop" | Stops talking |
| "Help" | Lists the commands |

Names come from Frigate's Face Library, so any face you train there can be asked about by name.

**Objects it knows** (Frigate must track them; `deploy/frigate-phase5-additions.yml` lists them all):

| Kind | Labels | Automatic warnings |
| --- | --- | --- |
| Moving | person, dog, cat, bicycle, car | Yes, including "approaching" |
| Obstacles | chair, couch, bed, table, bench, toilet, sink, fridge, oven, TV, plant, backpack, suitcase, handbag, umbrella | Yes, when in your path |
| Items | microwave, laptop, phone, remote, cup, bottle, bowl, book, clock, vase, teddy bear | No: only when you ask, or in "describe the room" |

It can't see stairs, steps, doors or anything the model wasn't trained on, and "Is the path clear?" never
says the way is *safe*, only that nothing it can detect is there.

**Furniture after start-up.** Frigate sends nothing new about an object that stays put, so on start-up,
and whenever the camera or Frigate comes back, the app asks Frigate's API for everything it is already
tracking (`frigate.seed_from_api`). These objects can be described and found straight away; they are not
announced as new warnings.

**Left and right.** Directions are from the camera's point of view. If the camera faces the user, set
`frigate.mirror: true` so "left" means the user's left (and plays in the left ear).

## Automatic warnings

| Priority | When | Example |
| --- | --- | --- |
| Status (interrupts everything) | Camera or Frigate lost or back | "Camera lost. Warnings are off." |
| Urgent | Something in your path that is close, or approaching in your path | "Chair, ahead, close." / "Jordan approaching, ahead, near." |
| Your answers | Replies to what you asked | (interrupt important warnings, but not urgent ones) |
| Important | Approaching from the side, or ahead and near; a known person arriving | "Person approaching, left, far." / "Jordan is here, right." |
| Background | Everything else | Only on "What's ahead?" |

Each object is announced at most once every 6 seconds unless it starts approaching or changes
direction. A warning about an old frame is dropped, not spoken late. If an urgent warning can't be spoken
because another one is playing, it's checked again and spoken as soon as the voice is free.

## Quick setup (Debian laptop with Frigate in Docker)

The full guide is [`docs/SETUP-FRIGATE-NVR.md`](docs/SETUP-FRIGATE-NVR.md). In short:

1. **Mosquitto:** copy `deploy/mosquitto/` to `~/frigate/mosquitto/` and add the `mosquitto`
   service and the `127.0.0.1:5000` / `127.0.0.1:1984` ports from `deploy/docker-compose.example.yml`
   to `~/frigate/docker-compose.yml`.
2. **Frigate Phase 5:** add `deploy/frigate-phase5-additions.yml` to `~/frigate/config/config.yml`
   (or `config.yaml`: edit whichever one exists, never create both)
   (MQTT on, face recognition, 3×3 zones), then `docker compose up -d`.
3. **This app:** `./install.sh` (system packages, virtual environment, speech model, `config.yaml`, tests).
4. **Check:** `./run.sh --check` and fix every FAIL.
5. **Run:** `./run.sh`. You hear "Starting." then "Navigation ready."

`config.yaml` is set for a camera called `front_door` with Frigate's detect size 896×512. Both must
match Frigate. Relative paths (`models/`, `logs/`) are found from any folder.

**Why zones:** Frigate publishes an object when it appears, changes zone, gets a better snapshot or
leaves, not every frame. The zone grid makes Frigate send an update each time someone moves
left/right or closer. **Calibrate** the 0.62 and 0.82 lines so an object 1.5 m away sits on the
near/close line and one 3 m away on the far/near line. **Faces:** Frigate UI, **Face Library →
Add Face**, 1–5 clear photos to start, more from the **Train** tab.

## Run

```bash
./run.sh                 # voice commands + automatic warnings
./run.sh --check         # test microphone, speech, MQTT, Frigate; shows the fix for each problem
./run.sh --list-devices  # microphones and speakers, for speech_in.input_device
./run.sh --text          # type commands instead of speaking
./run.sh -v              # verbose logging
./run.sh --report        # summarize today's log: latency, CPU, crashes (latency, CPU, crashes)
./run.sh --version
```

Every warning, command, status change and error is logged to `logs/YYYY-MM-DD.jsonl`, along with when
each message actually started playing (and how long after the camera frame or the command), and the
laptop's CPU use every 10 seconds.

## Performance report

Run the app, stop it with Ctrl+C, then:

```bash
./run.sh --report                       # today's log
./run.sh --report logs/2026-12-08.jsonl # a given day
```

For each run it prints warning latency (camera frame to speech; target 1.5 s in 9 of 10),
answer latency (target 2 s), commands not understood, the status messages in order, average and maximum
CPU (target at or below 80%), whether it stopped cleanly, PASS/FAIL for each limit, and a summary row.

## Test without a camera or microphone

```bash
python -m frigate_voice --replay samples/demo_replay.jsonl --dry-run
pytest
```

The replay feeds recorded-style Frigate messages and scripted questions (including "describe the room"
and "is the path clear"); `--dry-run` prints speech instead of playing it. You can record your own replay file by saving real MQTT messages
(`mosquitto_sub -t 'frigate/#' -v`) into the same format.

## Troubleshooting

Run `./run.sh --check` first: it tests each link and prints the fix. The app also speaks the reason:

| The app says | Cause and fix |
| --- | --- |
| "The speech model is missing." | Run `./install.sh`, or unzip `vosk-model-small-en-us-0.15` into `models/`. |
| "Speech recognition isn't installed." / "The audio library isn't installed." | `source .venv/bin/activate && pip install -r requirements.txt`; `sudo apt install libportaudio2`. |
| "No microphone found." | Unmute/select the input in Settings > Sound; `./run.sh --list-devices`; set `speech_in.input_device`. |
| "Push to talk isn't available." | No desktop session, or Wayland. Choose "GNOME on Xorg" at login, or `speech_in.mode: wake_word`. |
| "Can't reach the message broker." | Mosquitto not running: `cd ~/frigate && docker compose up -d mosquitto`. |
| "Connected, but Frigate isn't sending messages." | `mqtt: enabled: true`, `host: mosquitto` in Frigate's config.yml; restart Frigate. |
| "Frigate has no camera called …" | Set `frigate.camera` in `config.yaml` to Frigate's camera name. |
| "Detection is turned off for …" | `detect: enabled: true` in Frigate (Phase 2). |
| "Waiting for camera. Check the camera feed in Frigate." | Frigate has no video: check the RTSP URL, camera IP and password. |
| No direction or range | Zones missing or named differently; see `deploy/frigate-phase5-additions.yml`. |
| Names never spoken | Face recognition off, too few training photos, or faces too far away at 896×512. |
| Warnings never spoken | Frigate on another computer with a different clock: set `alerts.max_age_s: 0`. |

## Files

| File | Purpose |
| --- | --- |
| `frigate_voice/app.py` | Wires everything together; command-line options |
| `frigate_voice/frigate.py` | MQTT subscription and Frigate's HTTP API |
| `frigate_voice/world.py` | What's in view: objects, zones, direction, range, names |
| `frigate_voice/alerts.py` | Which objects to warn about, in what words |
| `frigate_voice/intents.py` | Spoken sentence → command |
| `frigate_voice/responder.py` | Command → spoken answer |
| `frigate_voice/speech_in.py` | Microphone, push-to-talk and wake word (Vosk) |
| `frigate_voice/speech_out.py` | Speech with priorities, interrupts and stereo panning |
| `frigate_voice/sign_reader.py` | Text reading with Tesseract |
| `frigate_voice/doctor.py` | `--check` setup diagnosis |
| `frigate_voice/report.py` | `--report` performance summary from the logs |
| [`docs/DESIGN.md`](docs/DESIGN.md) | Architecture, design decisions and known limits |
| `docs/SETUP-FRIGATE-NVR.md`, `docs/REQUIREMENTS.md`, `docs/ABOUT-FRIGATE.md` | Setup guide, requirements, background on Frigate |
| `deploy/` | Mosquitto config, docker-compose example, Frigate Phase 5 additions |
| `install.sh`, `run.sh` | Installer and launcher |
| `frigate-config-snippet.yml` | The Frigate settings this app expects |

## Safety

This is a prototype. Test it with a sighted guide, and always alongside a cane or guide dog.
It warns only about object types Frigate's model knows (it can't see stairs or curbs), and
says so out loud whenever the camera or Frigate stops working.
