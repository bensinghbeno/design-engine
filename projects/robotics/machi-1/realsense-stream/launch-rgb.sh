#!/usr/bin/env bash
set -eu
cd -- "$(dirname -- "$0")"
fps=${1-30}
if (( $# > 1 )) || [[ ! $fps =~ ^(6|15|30)$ ]]; then
    echo "Usage: $0 [6|15|30]" >&2
    exit 2
fi

# Match the standalone client too, without disturbing unrelated UDP viewers.
is_viewer() {
    local -a args=()
    mapfile -d '' -t args < "/proc/$1/cmdline" || return 1
    [[ ${args[0]##*/} == gst-launch-1.0 && "${args[*]:1}" == '-q udpsrc port=5000 caps=application/x-rtp,media=video,encoding-name=H264,clock-rate=90000,payload=96 ! rtph264depay ! avdec_h264 max-threads=1 ! queue max-size-buffers=1 leaky=downstream ! videoconvert ! autovideosink sync=false' ]]
}
viewer='' sender=''
cleanup() {
    [[ -z $viewer ]] || kill -TERM "$viewer" 2>/dev/null || :
    # Disconnecting SSH closes the remote watchdog's stdin.
    [[ -z $sender ]] || kill -TERM "$sender" 2>/dev/null || :
    wait || :
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP
for pid in $(pgrep -u "$UID" -x gst-launch-1.0 || :); do
    is_viewer "$pid" || continue
    kill -TERM "$pid" 2>/dev/null || :
    for ((i=0; i<40; i++)); do is_viewer "$pid" 2>/dev/null || break; sleep .05; done
    if is_viewer "$pid" 2>/dev/null; then kill -KILL "$pid" 2>/dev/null || :; fi
done
bash client.sh & viewer=$!
ssh -T -o BatchMode=yes anafi@192.168.0.113 "bash -c '
    export VIEWER_IP=\${SSH_CONNECTION%% *}
    bash ~/dev/design-engine/projects/robotics/machi-1/realsense-stream/live-send-1080p.sh $fps </dev/null & camera=\$!
    cat <&0 >/dev/null & watchdog=\$!
    wait -n; status=\$?
    kill \"\$camera\" \"\$watchdog\" 2>/dev/null || :
    wait; exit \"\$status\"
'" < <(tail --pid="$$" -f /dev/null) & sender=$!
wait -n "$viewer" "$sender"