# Setting Up Frigate NVR and Frigate Voice

These steps reproduce my setup: Frigate NVR 0.18.3 in Docker on Debian, a
Google Coral USB Accelerator, a Reolink E1 Pro camera named `reolink1`, Mosquitto, and Frigate
Voice 0.2.2. The hardware and software list is in [`REQUIREMENTS.md`](REQUIREMENTS.md).

Frigate is configured in five phases, each checked before the next.
If you only want the finished result, do steps 1–6, copy the final configuration in step 7.6, and
continue from step 8.

Files used below:

| File in this repository | Copy to |
| --- | --- |
| `deploy/frigate/docker-compose.example.yml` | `~/frigate/docker-compose.yml` |
| `deploy/mosquitto/config/mosquitto.conf` | `~/frigate/mosquitto/config/mosquitto.conf` |
| `deploy/frigate/config.example.yml` | `~/frigate/config/config.yml` |
| `config.example.yaml` | `config.yaml` in the Frigate Voice folder (the installer does this) |

my own live files, with passwords removed, are in `deploy/frigate/` as `config.yml`,
`docker-compose.yml`, `mosquitto.conf` and `frigate-voice-config.yaml`.

---

## 1. Install Debian

1. Download the official 64-bit Debian image from debian.org and write it to a USB stick.
2. Install Debian on the laptop with a desktop environment (Frigate Voice reads the push-to-talk
   key through the desktop session).
3. Update the system:

   ```bash
   sudo apt update && sudo apt full-upgrade -y
   ```

4. Find the laptop's IP address (you will open Frigate's web UI at it):

   ```bash
   hostname -I
   ```

## 2. Install Docker

Install Docker Engine and the Compose plugin from Docker's Debian repository:

```bash
sudo apt install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER
```

Log out and back in, then check: `docker run --rm hello-world`.

Also install the tools used for checking:

```bash
sudo apt install -y ffmpeg mosquitto-clients git
```

## 3. Create the Frigate folders

```bash
mkdir -p ~/frigate/config ~/frigate/storage ~/frigate/mosquitto/config
```

| Folder | Holds |
| --- | --- |
| `~/frigate/config` | Frigate's `config.yml` and its database |
| `~/frigate/storage` | Recordings, clips and snapshots |
| `~/frigate/mosquitto/config` | `mosquitto.conf` |

## 4. Set up the camera (Reolink E1 Pro)

The E1 Pro has no web page for first setup, so the Reolink phone app is used once:

1. Power on the camera, open the Reolink app and add the camera (Bluetooth and Wi-Fi). Join it to
   the same Wi-Fi network as the laptop and set a strong camera password.
2. In the camera's settings in the app, turn on **RTSP** (port 554) and **ONVIF** (port 8000).
   On recent app versions these are under the network settings, in advanced or server settings.
3. Note the camera's IP address (shown in the app, or in your router's device list). Reserving it in
   the router keeps it from changing.
4. Check both streams from the laptop (replace the password and IP):

   ```bash
   ffprobe -rtsp_transport tcp "rtsp://admin:PASSWORD@CAMERA_IP:554/h265Preview_01_main"
   ffprobe -rtsp_transport tcp "rtsp://admin:PASSWORD@CAMERA_IP:554/h265Preview_01_sub"
   ```

   Each should print an H.265 (hevc) video stream. The sub stream is used for detection, the main
   stream for recording.

After this the camera is reached only over the local network; the app is not needed again.

## 5. Connect the Coral USB Accelerator

Plug the Coral into a **USB 3** port. Nothing has to be installed on Debian: Frigate's image has
the Edge TPU runtime, and `docker-compose.yml` passes `/dev/bus/usb` into the container. Check that
Debian sees it:

```bash
lsusb | grep -Ei "global unichip|google"
```

It shows as "Global Unichip" before first use and "Google Inc." once Frigate has started it.

## 6. Create docker-compose.yml and Mosquitto's configuration

```bash
cp deploy/frigate/docker-compose.example.yml ~/frigate/docker-compose.yml
cp deploy/mosquitto/config/mosquitto.conf ~/frigate/mosquitto/config/mosquitto.conf
nano ~/frigate/docker-compose.yml
```

Set `FRIGATE_RTSP_PASSWORD` to the camera's password. The file:

- runs `ghcr.io/blakeblackshear/frigate:0.18.3` (the version I tested) and `eclipse-mosquitto:2`;
- passes the Coral (`/dev/bus/usb`) and maps `~/frigate/config` and `~/frigate/storage`;
- publishes the web UI on 8971 to the network, and Frigate's API (5000), go2rtc (1984) and MQTT
  (1883) to `127.0.0.1` only, so nothing without a login is reachable from other machines.

`mosquitto.conf` listens on 1883 with anonymous access, which is safe because Docker publishes the
port to the laptop only.

## 7. Configure Frigate in five phases

Frigate reads `~/frigate/config/config.yml`. In every phase, replace `CAMERA_IP` with your camera's
address. The password is written as `{FRIGATE_RTSP_PASSWORD}`; Frigate fills it in from
`docker-compose.yml`, so it never appears in `config.yml`.

Start Frigate the first time:

```bash
cd ~/frigate && docker compose up -d
docker logs frigate 2>&1 | grep -i password
```

On first start Frigate creates the `admin` user and prints its password in the log. Open
`https://LAPTOP_IP:8971`, accept the browser's certificate warning (Frigate uses a self-signed
certificate) and log in. Change the password under Settings.

After each phase, either edit `config.yml` and run `docker compose restart frigate`, or use the
Frigate UI's **Config Editor** and click **Save & Restart**.

### 7.1 Phase 1: stream verification

```yaml
mqtt:
  enabled: false

ffmpeg:
  input_args: preset-rtsp-generic

cameras:
  reolink1:
    ffmpeg:
      inputs:
        - path: rtsp://admin:{FRIGATE_RTSP_PASSWORD}@CAMERA_IP:554/h265Preview_01_sub
          roles:
            - detect
    detect:
      enabled: false
      width: 896
      height: 512
      fps: 5

version: 0.18-0
```

**Check:** the live camera view appears in the Frigate UI.

### 7.2 Phase 2: AI detection

Add the Coral detector and the object list, and turn detection on:

```yaml
detectors:
  coral:
    type: edgetpu
    device: usb

cameras:
  reolink1:
    detect:
      enabled: true      # was false
    objects:
      track:
        - person
        - car
        - dog
        - cat
```

**Check:** boxes appear around people in the live view, and the System page shows the `coral`
detector with an inference speed (about 35 ms on my laptop).

### 7.3 Phase 3: recording (dual stream)

Add the main stream for recording and the retention settings:

```yaml
record:
  enabled: true
  continuous:
    days: 0
  motion:
    days: 7
  alerts:
    retain:
      days: 14
    pre_capture: 5
    post_capture: 5

cameras:
  reolink1:
    ffmpeg:
      inputs:
        - path: rtsp://admin:{FRIGATE_RTSP_PASSWORD}@CAMERA_IP:554/h265Preview_01_main
          roles:
            - record
        - path: rtsp://admin:{FRIGATE_RTSP_PASSWORD}@CAMERA_IP:554/h265Preview_01_sub
          roles:
            - detect
```

**Check:** recordings appear in the **Review** tab after motion or a person in view.

### 7.4 Phase 4: PTZ control (ONVIF)

```yaml
cameras:
  reolink1:
    onvif:
      host: CAMERA_IP
      port: 8000
      user: admin
      password: "{FRIGATE_RTSP_PASSWORD}"
```

**Check:** the pan/tilt controls appear in the camera view and move the camera.

Then point the camera at the area the user will walk in and save it as a **preset** in the camera
view; this is the navigation view. Keep auto-tracking **off**: the zones in Phase 5 are correct only
when the camera is at this preset.

### 7.5 Phase 5: Frigate Voice (MQTT, household objects, zones, face recognition)

1. Turn MQTT on:

   ```yaml
   mqtt:
     enabled: true
     host: mosquitto      # the container name from docker-compose.yml
     port: 1883
     topic_prefix: frigate
   ```

2. Replace the camera's `objects.track` list with the household list (person, car, dog, cat,
   bicycle, chair, couch, bed, dining table, bench, toilet, sink, refrigerator, oven, tv, potted
   plant, backpack, suitcase, handbag, umbrella, microwave, laptop, cell phone, remote, cup, bottle,
   bowl, book, clock, vase, teddy bear). Copy it from `deploy/frigate/config.example.yml`.
   Multi-word labels are written with a space. Only labels the detection model was trained on (the
   COCO set) can be detected.

3. Add the nine zones under `cameras.reolink1` (a 3×3 grid: left/ahead/right × far/near/close):

   ```yaml
       zones:
         left_far:    { coordinates: "0,0,0.35,0,0.35,0.62,0,0.62", inertia: 2 }
         left_near:   { coordinates: "0,0.62,0.35,0.62,0.35,0.82,0,0.82", inertia: 2 }
         left_close:  { coordinates: "0,0.82,0.35,0.82,0.35,1,0,1", inertia: 2 }
         ahead_far:   { coordinates: "0.35,0,0.65,0,0.65,0.62,0.35,0.62", inertia: 2 }
         ahead_near:  { coordinates: "0.35,0.62,0.65,0.62,0.65,0.82,0.35,0.82", inertia: 2 }
         ahead_close: { coordinates: "0.35,0.82,0.65,0.82,0.65,1,0.35,1", inertia: 2 }
         right_far:   { coordinates: "0.65,0,1,0,1,0.62,0.65,0.62", inertia: 2 }
         right_near:  { coordinates: "0.65,0.62,1,0.62,1,0.82,0.65,0.82", inertia: 2 }
         right_close: { coordinates: "0.65,0.82,1,0.82,1,1,0.65,1", inertia: 2 }
   ```

   Frigate places an object by the bottom centre of its box, so lower in the picture is closer. On
   your test course, an object 1.5 m away should sit on the near/close line (0.82) and one 3 m away
   on the far/near line (0.62); move the lines if needed.

4. Turn on face recognition and semantic search:

   ```yaml
   semantic_search:
     enabled: true

   face_recognition:
     enabled: true
     model_size: small
   ```

**Check:**

```bash
mosquitto_sub -h 127.0.0.1 -t 'frigate/events' -v
```

Walk across the room about 3 m from the camera: the messages show `"current_zones": ["left_far"]`,
then `ahead_far`, then `right_far`. Also check that `frigate/reolink1/status/detect online` appears
with `mosquitto_sub -h 127.0.0.1 -t 'frigate/#' -v`.

### 7.6 The complete configuration

`deploy/frigate/config.example.yml` is the result of all five phases. To set up in one step:

```bash
cp deploy/frigate/config.example.yml ~/frigate/config/config.yml
sed -i "s/CAMERA_IP/192.168.1.50/g" ~/frigate/config/config.yml   # your camera's IP
cd ~/frigate && docker compose up -d && docker compose restart frigate
```

My exact live file is `deploy/frigate/config.yml` (camera IP kept, passwords replaced by
`{FRIGATE_RTSP_PASSWORD}`).

## 8. Add faces

In the Frigate UI, open **Face Library**, create a face for each person (for example `Jordan`
and `Morgan`) and upload 1 to 5 clear, front-facing photos each, or assign recent recognitions to a
name. At the 896×512 detect size, faces must be fairly close to the camera to be recognized.
Frigate Voice reads the names from the Face Library every 5 minutes.

## 9. Install Frigate Voice

```bash
cd ~
git clone <this repository's URL> frigate-voice
cd frigate-voice
./install.sh
```

The installer installs the Debian packages, creates the Python virtual environment, downloads the
offline speech model, creates `config.yaml` and runs the 88 automated tests (expect `88 passed`).

Edit `config.yaml` so it matches Frigate:

```yaml
frigate:
  camera: reolink1          # the camera name in Frigate's config.yml
  detect_width: 896
  detect_height: 512
```

My complete settings file is `deploy/frigate/frigate-voice-config.yaml`; you can copy it
over `config.yaml`.

## 10. Check, run and test

1. Plug in the headphones and microphone (and the clicker, if used).
2. Run the setup check:

   ```bash
   ./run.sh --check
   ```

   Expect **0 failures**. It checks the speech model, microphone level, push-to-talk keys, voice,
   MQTT (it listens for Frigate's messages for 6 s), Frigate's API and version, the camera's frame
   rate, the Face Library, the objects already in view, a frame for sign reading and Tesseract.
   Each failure prints how to fix it.
3. Start navigation:

   ```bash
   ./run.sh
   ```

   Wait for "Navigation ready.", press **F9** (or the clicker's **Page Down**), wait for the rising
   tone and say "Describe the room", "Is the path clear?", "Who's there?" or "Help".
4. Stop with **Ctrl+C** once, and wait for "Navigation off."
5. Summarize the day's runs (latency, CPU, crashes):

   ```bash
   ./run.sh --report
   ```

To try it without the camera or microphone:

```bash
./run.sh --replay samples/demo_replay.jsonl --dry-run
./run.sh --text
```

## 11. Every-day start-up

1. Power on the camera and the laptop, and plug in the Coral, headphones and microphone.
2. `cd ~/frigate && docker compose up -d` (Frigate and Mosquitto also start by themselves after a
   reboot, because of `restart: unless-stopped`).
3. Check the camera is at its navigation preset.
4. `~/frigate-voice/run.sh`

## 12. Troubleshooting

| Problem | Fix |
| --- | --- |
| No live view | Check the RTSP URL with `ffprobe` (step 4); check `FRIGATE_RTSP_PASSWORD` in `docker-compose.yml`; `docker logs frigate` |
| Coral not found | Use a USB 3 port; check `lsusb`; restart Frigate after plugging it in |
| Frigate rejects the config | The Config Editor shows the line; check indentation (two spaces) and that each label is one the model knows |
| No MQTT messages | `mqtt.enabled: true` and `host: mosquitto`; `docker ps` shows the `mosquitto` container |
| Frigate Voice keeps saying it is waiting | It says the reason: no broker, no messages, wrong camera name or detection off. Compare `frigate.camera` with Frigate's camera name |
| Directions wrong | Move the camera to its navigation preset; turn auto-tracking off; if the camera faces the user set `mirror: true` |
| Push-to-talk key does nothing | Start from a desktop session; or set `speech_in.mode: wake_word` and say "assistant" first |
| `pytest` collection errors | Run from the project folder; `pytest.ini` sets `pythonpath = .` (or use `python -m pytest`) |

## Versions tested

Frigate NVR 0.18.3 · Mosquitto 2 · Frigate Voice 0.2.2 · Vosk model `vosk-model-small-en-us-0.15`
· espeak-ng · Debian on a Lenovo ThinkPad T490s · Google Coral USB Accelerator · Reolink E1 Pro.
