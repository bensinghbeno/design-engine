#!/usr/bin/env bash
# Run on the Uno/master PC, not the robot.
set -eu
cd -- "$(dirname -- "$0")"
host=192.168.0.113
uno=${UNO_PORT:-/dev/ttyACM0}
target=anafi@$host
limits='env -u RS00_MIN_DEG -u RS00_MAX_DEG'
case "$#:${1:-}" in
    0:) limits+=" -u RS00_SECURED_4A";;
    1:--confirm-secured-load-rs00) limits+=" RS00_SECURED_4A=1";;
    *) echo "Usage: $0 [--confirm-secured-load-rs00]" >&2; exit 2;;
esac
opts=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=5)
exec 9>"${XDG_RUNTIME_DIR:?}/machi-live-gui.lock"
flock -n 9 || { echo 'Live GUI launcher already running; close its window first.' >&2; exit 1; }

# Do not interrupt telemetry to a running motion controller.
ssh -n "${opts[@]}" "$target" 'if ss -H -lun "sport = :45715" | grep -q .; then echo "Robot receiver active; stop it before starting calibration." >&2; exit 1; fi; test -x /usr/bin/fuser && test -c /dev/ttyACM0 && ! fuser /dev/ttyACM0' 9>&-

# Replace only this user's Uno reader for this device. Verify the script and
# arguments rather than killing arbitrary Python processes or serial owners.
for pid in $(pgrep -u "$UID" -f 'uno_udp[.]py' || true); do
    proc=/proc/$pid
    mapfile -d '' -t argv < "$proc/cmdline" || continue
    [[ ${argv[0]##*/} == python* ]] || continue
    for ((i=1; i<${#argv[@]}; i++)); do
        script=${argv[i]}; [[ ${script##*/} == uno_udp.py ]] || continue
        [[ $script == /* ]] || script=$proc/cwd/$script
        cmp -s -- "$script" uno_udp.py || continue
        for ((j=i+1; j<${#argv[@]}; j++)); do
            case ${argv[j]} in
                --uno-port) device=${argv[j+1]:-};;
                --uno-port=*) device=${argv[j]#*=};;
                *) continue;;
            esac
            [[ $(realpath -m -- "$device") == "$(realpath -m -- "$uno")" ]] || continue
            kill -TERM "$pid" || continue
            for ((k=0; k<40; k++)); do kill -0 "$pid" 2>/dev/null || break; sleep .05; done
            if kill -0 "$pid" 2>/dev/null; then echo 'Previous Uno reader did not exit.' >&2; exit 1; fi
            break 2
        done
    done
done

reader= gui=
cleanup() {
    trap - EXIT HUP INT TERM
    for child in "$gui" "$reader"; do
        if [[ -n $child ]]; then kill -TERM "$child" 2>/dev/null || :; fi
    done
    wait || :
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' HUP TERM
cli=${ARDUINO_CLI:-arduino-cli}
if ! command -v "$cli" >/dev/null && [[ -z ${ARDUINO_CLI:-} ]]; then
    for bundled in "$HOME"/tools/arduino-ide_*/resources/app/lib/backend/resources/arduino-cli; do
        [[ ! -x $bundled ]] || cli=$bundled
    done
fi
command -v "$cli" >/dev/null || { echo 'Arduino CLI not found; set ARDUINO_CLI to its executable.' >&2; exit 1; }
[[ -c $uno ]] || { echo "Uno serial device not found: $uno" >&2; exit 1; }
if fuser "$uno"; then echo "Uno port busy: $uno" >&2; exit 1; fi
echo "Flashing and verifying local Uno pot firmware on $uno before starting telemetry…"
"$cli" compile --fqbn arduino:avr:uno --upload --verify --port "$uno" ../master-slave/uno-master
python3 -u uno_udp.py --uno-port "$uno" --host "$host" --udp-port 45715 9>&- & reader=$!
mkdir -p logs
trace=$(mktemp "logs/gui-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX.log")
echo "GUI motor and fault trace: $PWD/$trace"
echo 'Keep the arm and both grippers clear: once ready, the live GUI automatically applies every saved PWM and RS00 absolute target once and holds position.'
ssh -n -X "${opts[@]}" -o ServerAliveInterval=5 -o ServerAliveCountMax=2 "$target" \
    "cd ~/dev/design-engine/projects/robotics/machi-1/servo-pot-gui && exec $limits python3 -u servo-pot-gui.py --wifi --restore-rs00" 9>&- > >(tee "$trace") 2>&1 & gui=$!
# Either a closed GUI (including startup failure) or a failed sender ends the session.
wait -n