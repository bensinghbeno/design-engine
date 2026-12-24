#!/usr/bin/env bash
set -eu
cd -- "$(dirname -- "$0")"
uno=${1:?Uno serial port required}
cli=${ARDUINO_CLI:-arduino-cli}
if ! command -v "$cli" >/dev/null && [[ -z ${ARDUINO_CLI:-} ]]; then
    for bundled in "$HOME"/tools/arduino-ide_*/resources/app/lib/backend/resources/arduino-cli; do
        [[ ! -x $bundled ]] || cli=$bundled
    done
fi
command -v "$cli" >/dev/null || { echo 'Arduino CLI not found; set ARDUINO_CLI to its executable.' >&2; exit 1; }
[[ -c $uno ]] || { echo "Uno serial device not found: $uno" >&2; exit 1; }
command -v fuser >/dev/null || { echo 'Missing fuser for Uno port check.' >&2; exit 1; }
if fuser "$uno"; then echo "Uno port busy: $uno" >&2; exit 1; fi
echo "Flashing and verifying local Uno pot firmware on $uno…"
exec "$cli" compile --fqbn arduino:avr:uno --upload --verify --port "$uno" uno-master