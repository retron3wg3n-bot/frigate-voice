# About Frigate

## What Frigate is

Frigate NVR is an open-source network video recorder (NVR) with real-time AI object
detection, created by Blake Blackshear and the Frigate contributors and released under the MIT
License. An NVR records and manages video from IP cameras. Frigate adds AI: rather than
recording everything and leaving a person to watch it, it works out what is in each frame (a
person, a chair, a dog), follows each object as it moves, and records and reports only what
matters.

Frigate runs entirely on local hardware. Video, detections, faces and recordings stay on the
machine. No cloud account or internet connection is needed. That is why this project uses it:
a navigation aid for a blind or low-vision user has to work offline, respond quickly and keep
what the camera sees private.

This project runs Frigate **0.18.3** in Docker (`ghcr.io/blakeblackshear/frigate:stable`) on
Debian Linux on a Lenovo ThinkPad T490s.

## How it works

1. **Capture.** Frigate pulls video from the camera over RTSP. It uses two streams: the
   low-resolution *sub stream* (896×512 at 5 fps) for detection, and the high-quality *main
   stream* for recording.
2. **Motion detection.** Frigate checks each frame for motion on the CPU, which is cheap. Only
   the regions that changed go on to the AI model, which keeps the load low.
3. **Object detection.** The changed regions go to the detector, here a Google Coral USB TPU.
   The detector returns a label, a confidence score and a bounding box for each object.
4. **Tracking.** Frigate gives each object a persistent ID and follows it from frame to frame.
   It filters out false positives and records when the object appears, moves, stops and leaves.
5. **Zones.** Each object is placed in named regions of the image. This project uses a 3×3
   grid (left/ahead/right × far/near/close), which gives Frigate Voice direction and distance.
6. **Enrichment.** Known faces are recognized, and each tracked object is indexed for semantic
   search.
7. **Output.** Events are published over MQTT, the full history is available through an HTTP
   API, and everything can be viewed in the web interface.

## Features

**Used in this project**

| Feature | What it does | How Frigate Voice uses it |
|---|---|---|
| Object detection and tracking | Finds and follows people and objects, each with a persistent ID | The source of every warning and answer |
| Object filters | Limits detection to chosen labels (31 here) | Household obstacles and items |
| Zones | Named regions of the image, with inertia to stop flicker | Spoken direction and distance ("Chair, ahead, close.") |
| Face recognition | Matches faces against a local Face Library | "Jordan is on your left." |
| Semantic search | Finds past objects by description, using a local vision–language model | Turned on; searched from the web UI |
| Recording | Motion and alert recording from the main stream, with pre/post capture | Review and evidence for testing |
| Review (alerts and detections) | Groups activity into items you can step through | Operator review in the web UI |
| PTZ control (ONVIF) | Pan, tilt and presets from the web UI | Moves the camera to its navigation preset |
| Live view and restreaming (go2rtc) | Low-latency live video, and still frames on request | Frames for sign reading (Tesseract) |
| MQTT | Real-time messages for each object, face and camera status | Frigate Voice's live feed |
| HTTP API | Events, snapshots, faces and configuration | Loads what is already in view at start-up |

**Also available, not used here**

- **Audio detection:** recognizes sounds such as speech, barking, alarms or glass breaking
  with a small audio model.
- **License plate recognition** and **bird / custom object classification.**
- **Generative AI descriptions:** sends snapshots to a vision language model (a local one
  through Ollama, or a cloud provider) to write a text description of each event. Not used,
  because a cloud provider would break the project's no-cloud rule.
- **Motion and object masks:** regions to ignore, such as a TV screen or a timestamp.
- **Birdseye:** a combined live view of several cameras.
- **PTZ autotracking:** the camera follows a moving object. It is turned off here because
  turning the camera would change the meaning of "left" and "right".
- **Other detectors:** OpenVINO (Intel CPU/GPU), NVIDIA TensorRT/ONNX, AMD ROCm, Hailo and
  others, as alternatives to the Coral.

## Components

| Component | Role |
|---|---|
| Reolink E1 Pro camera (`reolink1`) | Pan/tilt IP camera; RTSP video and ONVIF control |
| Frigate NVR 0.18.3 (Docker) | Detection, tracking, zones, faces, recording, web UI, API |
| Google Coral USB Accelerator | Runs the detection model (about 35 ms per inference here) |
| go2rtc (inside Frigate) | Camera restreaming for live view and frames |
| Mosquitto 2 (Docker) | MQTT message broker between Frigate and Frigate Voice |
| Frigate Voice (Python) | Speech in, a model of what is in view, alerts and speech out |
| Debian Linux on a ThinkPad T490s | Host for everything above |

## The AI that powers it

All of the models below run on the laptop. None of them sends data to the internet.

**Inside Frigate**

- **Object detection: SSDLite MobileDet on the Coral Edge TPU.** Frigate's built-in Edge TPU
  model is a compact single-shot detector, quantized to 8 bits so the Coral can run it. It was
  trained on the COCO dataset, whose labels cover everyday things (people, vehicles, animals,
  furniture, kitchen items, electronics). This is where the project's 31 tracked labels come
  from, and why it cannot see things COCO does not label, such as stairs or curbs. Frigate can
  instead run custom models, YOLO family included, on the Coral or other detectors through its
  `model:` settings.
- **Face recognition** (`model_size: small`): Frigate first detects faces on tracked people,
  then turns each face into an embedding, a numeric fingerprint. It compares that embedding
  with the faces in the Face Library. The small model is built to run on a CPU.
- **Semantic search:** a CLIP-style vision–language model (Jina AI) turns each object's
  snapshot into an embedding, so searches like "person holding a bag" find matching events.

**Inside Frigate Voice**

- **Speech recognition: Vosk** (`vosk-model-small-en-us-0.15`), an offline speech-to-text
  model, small enough to run in real time on the CPU.
- **Speech output: espeak-ng**, a lightweight rule-based synthesizer. **Piper**, an
  offline neural text-to-speech model, is an option if a voice model is installed.
- **Sign reading: Tesseract OCR**, which reads text on a frame fetched from go2rtc.

## Limits

- The detector only knows COCO's objects. It does not see stairs, curbs, steps, wet floors or
  small obstacles.
- At 896×512, faces must be fairly close to the camera to be recognized.
- Detection reports where something is in the image, not how far away it really is. The
  near/far zones are an estimate based on the camera's position.

## Credit

Frigate NVR is created by Blake Blackshear and the Frigate contributors and is used unmodified
under the MIT License. Documentation: https://docs.frigate.video
