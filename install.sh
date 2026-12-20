#!/usr/bin/env bash
# Frigate Voice installer for Debian. Run from the frigate-voice folder:  ./install.sh
set -euo pipefail
cd "$(dirname "$0")"

echo "== 1/5 System packages (asks for your password)"
sudo apt update
sudo apt install -y python3 python3-venv python3-pip libportaudio2 espeak-ng \
  tesseract-ocr mosquitto-clients unzip wget

echo "== 2/5 Python virtual environment"
[ -d .venv ] || python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

echo "== 3/5 Offline speech model (about 40 MB, one time)"
MODEL=vosk-model-small-en-us-0.15
mkdir -p models
if [ ! -d "models/$MODEL" ]; then
  wget -q --show-progress -O "models/$MODEL.zip" "https://alphacephei.com/vosk/models/$MODEL.zip"
  unzip -q "models/$MODEL.zip" -d models && rm "models/$MODEL.zip"
fi

echo "== 4/5 Settings"
if [ ! -f config.yaml ]; then
  cp config.example.yaml config.yaml
  echo "Created config.yaml (camera front_door, detect 896x512). Edit it if your names differ."
else
  echo "config.yaml already exists; left unchanged."
fi

echo "== 5/5 Tests"
python -m pytest -q

echo
echo "Done. Next:  source .venv/bin/activate && python -m frigate_voice --check"
