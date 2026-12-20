# Requirements

Everything the system needs, with the exact versions I tested with.

## Hardware

| Item | My model | Notes |
| --- | --- | --- |
| Computer | Lenovo ThinkPad T490s | Any x86-64 laptop with a USB 3 port and 8 GB RAM or more should work. Face recognition (`model_size: small`) needs a CPU with AVX2 |
| AI accelerator | Google Coral USB Accelerator (Edge TPU) | On a USB 3 port; about 35 ms per detection on my laptop |
| Camera | Reolink E1 Pro (Wi-Fi, pan/tilt) | Must support RTSP (port 554); ONVIF (port 8000) for pan/tilt |
| Microphone | Laptop microphone or a headset | Voice commands |
| Headphones | Wired stereo headphones (3.5 mm) | Spoken answers and warnings, panned left/right |
| Clicker (optional) | Any presentation clicker that sends **Page Down** | Push-to-talk button |
| Phone | Any phone with the Reolink app | Used once, to join the camera to Wi-Fi and turn on RTSP/ONVIF |
| Network | Wi-Fi router | The camera and the laptop on the same local network. No internet needed after installation |

## Software

| Software | Version used | Purpose |
| --- | --- | --- |
| Debian Linux | Official Debian image (64-bit) | Operating system, with a desktop session (needed for the push-to-talk key) |
| Docker Engine + Docker Compose plugin | From Docker's Debian repository | Runs Frigate and Mosquitto |
| Frigate NVR | 0.18.3 (`ghcr.io/blakeblackshear/frigate:0.18.3`; 0.16 or newer is required for face recognition) | Video, detection, tracking, faces, recording, web UI |
| Eclipse Mosquitto | `eclipse-mosquitto:2` | MQTT broker between Frigate and Frigate Voice |
| Python | 3.10 or newer, in a virtual environment | Frigate Voice |
| Frigate Voice | 0.2.2 (this repository) | Voice commands and spoken warnings |
| Vosk model | `vosk-model-small-en-us-0.15` (about 40 MB, downloaded by `install.sh`) | Offline speech recognition |
| espeak-ng | Debian package | Text-to-speech (Piper is optional) |
| Tesseract OCR | Debian package `tesseract-ocr` | Sign reading |
| ffmpeg | Debian package | Testing the camera streams |
| mosquitto-clients | Debian package | `mosquitto_sub` for checking Frigate's messages |

### Python packages (`requirements.txt`, installed by `install.sh`)

paho-mqtt ≥ 1.6, PyYAML ≥ 6.0, requests ≥ 2.28, numpy ≥ 1.24, sounddevice ≥ 0.4.6, vosk ≥ 0.3.45,
pynput ≥ 1.7, pyttsx3 ≥ 2.90 (optional), pytesseract ≥ 0.3.10 (optional), Pillow ≥ 10.0, pytest ≥ 7.

### Debian packages (installed by `install.sh`)

`python3 python3-venv python3-pip libportaudio2 espeak-ng tesseract-ocr mosquitto-clients unzip wget`

## Network ports

| Port | Service | Reachable from |
| --- | --- | --- |
| 554 | Camera RTSP | Local network (camera) |
| 8000 | Camera ONVIF (pan/tilt) | Local network (camera) |
| 8971 | Frigate web UI (HTTPS, login) | Local network |
| 5000 | Frigate API (no login) | This laptop only (`127.0.0.1`) |
| 1984 | go2rtc frames | This laptop only (`127.0.0.1`) |
| 1883 | Mosquitto MQTT | This laptop only (`127.0.0.1`) |

## Frigate settings Frigate Voice depends on

| Setting | Value |
| --- | --- |
| Camera name | `reolink1` (must equal `frigate.camera` in Frigate Voice's `config.yaml`) |
| Detect stream | Camera sub stream, 896×512, 5 fps (must equal `detect_width`/`detect_height`) |
| MQTT | Enabled, host `mosquitto`, port 1883, topic prefix `frigate` |
| Zones | Nine zones: `left_far` … `right_close` (3×3 grid) |
| Objects | The household object list in `deploy/frigate/config.example.yml` |
| Face recognition | Enabled, `model_size: small`; faces added in the Face Library |
