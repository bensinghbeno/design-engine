#!/usr/bin/env bash
# Local-only IR camera relay. Run setup once per boot, then start as your user.
set -euo pipefail

input=/dev/video2
output=/dev/video10
node=/sys/devices/virtual/video4linux/video10
label='HP IR Relay'

ready() {
    [[ -c $output && -r $node/name && $(<"$node/name") == "$label" ]]
}

writer_ok() {
    v4l2-ctl -d "$output" --get-fmt-video-out >/dev/null 2>&1
}

load_relay() {
    sudo modprobe v4l2loopback video_nr=10 card_label="$label" exclusive_caps=0
    udevadm settle
    ready && writer_ok || { echo "Loopback loaded, but $output does not provide a usable video output." >&2; exit 1; }
    echo "Writer ready: $output ($label)."
}

case "${1:-start}" in
    setup)
        if ready; then
            writer_ok || { echo 'Relay exists but output format query failed. Close relay clients and run ./ir_virtual_cam.sh repair.' >&2; exit 1; }
            echo "$output is ready."; exit 0
        fi
        if [[ -e $output ]]; then echo "$output belongs to another device; refusing to reuse it." >&2; exit 1; fi
        if [[ -d /sys/module/v4l2loopback ]]; then
            echo 'v4l2loopback is already loaded without the requested relay. No existing devices were removed. Configure video10 at module load or retry setup after reboot.' >&2
            exit 1
        fi
        load_relay
        ;;
    repair)
        ready || { echo 'Expected HP IR Relay not found; use setup instead.' >&2; exit 1; }
        if writer_ok; then echo 'Writer already ready; no reload needed.'; exit 0; fi
        for other in /sys/devices/virtual/video4linux/video*; do
            [[ $other == "$node" ]] || { echo 'Another virtual video device exists; refusing a global driver reload.' >&2; exit 1; }
        done
        if fuser "$output" >/dev/null 2>&1; then echo 'Close apps using the virtual camera first.' >&2; exit 1; fi
        # Never force an unload: the kernel refuses if another process uses it.
        sudo modprobe -r v4l2loopback
        load_relay
        ;;
    status)
        if [[ -c $input ]]; then echo "IR input: $input present"; else echo "IR input: $input missing"; fi
        if ready; then
            if writer_ok; then echo "Virtual device: $output writer ready"; else echo 'Relay exists, but writer is unavailable. Stop any running producer before using repair.'; fi
        else echo 'Virtual device not set up. Run: ./ir_virtual_cam.sh setup'; fi
        ;;
    start|preview)
        ready || { echo 'Run ./ir_virtual_cam.sh setup first.' >&2; exit 1; }
        if [[ ${1:-start} == preview ]]; then
            # Read the relay, not the physical camera. The producer must be running.
            exec ffplay -f v4l2 -video_size 640x360 -framerate 30 -i "$output"
        fi
        [[ -c $input && -r $input && -w $output ]] || { echo 'Check IR camera presence and device access permissions.' >&2; exit 1; }
        writer_ok || { echo 'Virtual camera rejected its output format query. Close any relay clients and run ./ir_virtual_cam.sh repair.' >&2; exit 1; }
        echo "Streaming $input -> $output. Press Ctrl+C to stop."
        # ffplay displays frames; ffmpeg can write the same capture into a V4L2 sink.
        # YUYV retains the grayscale image and is widely accepted by webcam readers.
        exec ffmpeg -hide_banner -loglevel warning -f v4l2 -input_format gray \
            -video_size 640x360 -framerate 30 -i "$input" -an \
            -c:v rawvideo -pix_fmt yuyv422 -threads:v 1 -f v4l2 "$output"
        ;;
    *) echo "Usage: $0 {setup|repair|start|status|preview}" >&2; exit 2 ;;
esac