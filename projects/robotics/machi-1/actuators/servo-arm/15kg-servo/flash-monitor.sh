#!/usr/bin/env bash
set -euo pipefail

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
export SERVO_PORT=${1:-/dev/ttyACM0}
log="$here/logs/latest.log"

# An existing VS Code shell may predate the user's dialout membership.
if [[ -c $SERVO_PORT && ! -w $SERVO_PORT ]] &&
   [[ " $(id -nG) " != *' dialout '* && " $(id -nG "$(id -un)") " == *' dialout '* ]]; then
  export SERVO_RUNNER="$here/flash-monitor.sh"
  exec sg dialout -c 'exec bash "$SERVO_RUNNER" "$SERVO_PORT"'
fi

mkdir -p -- "$here/logs"
run() {
  printf 'Run: %s | Mega 2560 | %s | Log: %s\n' "$(date -Is)" "$SERVO_PORT" "$log"
  if [[ ! -c $SERVO_PORT || ! -r $SERVO_PORT || ! -w $SERVO_PORT ]]; then
    printf 'Serial port missing or inaccessible: %s\n' "$SERVO_PORT" >&2
    return 1
  fi
  command -v python3 >/dev/null || { echo 'Missing python3.' >&2; return 1; }
  arduino-cli compile --fqbn arduino:avr:mega:cpu=atmega2560 --upload --verify --port "$SERVO_PORT" "$here" || return $?
  python3 -u "$here/serial_monitor.py" "$SERVO_PORT"
}
run 2>&1 | tee "$log"