#!/usr/bin/env bash
# Start Frigate Voice from anywhere:  ~/frigate-voice/run.sh   (add --check, --text, -v ...)
cd "$(dirname "$(readlink -f "$0")")"
# shellcheck disable=SC1091
[ -d .venv ] && source .venv/bin/activate
exec python -m frigate_voice "$@"
