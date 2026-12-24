#!/bin/bash
set -eu
fps=${1-30}
if (( $# > 1 )) || [[ ! $fps =~ ^(6|15|30)$ ]]; then
	echo "Usage: $0 [6|15|30] (1920x1080 RGB fps; default 30)" >&2
	exit 2
fi
cd "$(dirname "$0")"
dev=$(python3 -c 'from server import rgb_device; print(rgb_device() or "")')
[[ -n "$dev" ]] || { echo 'No D435i RGB input' >&2; exit 1; }
# Serialize simultaneous launches; close fd 9 on exec so the next launch can take over.
exec 9>"${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/machi-realsense-sender.lock"
flock -x 9
is_sender() {
	local -a argv=()
	[[ -r /proc/$1/cmdline ]] || return 1
	mapfile -d '' -t argv < "/proc/$1/cmdline" || return 1
	[[ ${argv[0]##*/} == gst-launch-1.0 && ${argv[1]:-} == -q && ${argv[2]:-} == v4l2src && ${argv[3]:-} == "device=$dev" && " ${argv[*]} " == *' ! rtph264pay pt=96 config-interval=-1 mtu=1200 ! udpsink '* && " ${argv[*]} " == *' port=5000 sync=false async=false '* ]]
}
for pid in $(pgrep -u "$UID" -x gst-launch-1.0 || true); do
	is_sender "$pid" || continue
	echo "Stopping existing RealSense sender (PID $pid)" >&2
	kill -INT "$pid" 2>/dev/null || true
	for ((i=0; i<40; i++)); do is_sender "$pid" || break; sleep 0.05; done
	if is_sender "$pid"; then kill -KILL "$pid"; fi
done
# Keep automatic exposure, but don't let it slow capture in dim light.
v4l2-ctl -d "$dev" -c exposure_dynamic_framerate=0
exec gst-launch-1.0 -q v4l2src device="$dev" ! "video/x-raw,format=YUY2,width=1920,height=1080,framerate=$fps/1" \
	! queue max-size-buffers=1 leaky=downstream ! videoconvert ! video/x-raw,format=I420 \
	! x264enc tune=zerolatency speed-preset=ultrafast bitrate=8000 key-int-max=15 bframes=0 \
	! rtph264pay pt=96 config-interval=-1 mtu=1200 ! udpsink host="${VIEWER_IP:-192.168.0.102}" port=5000 sync=false async=false 9>&-