#!/usr/bin/env bash
# Loop a local video into a v4l2loopback device at playback speed.
set -euo pipefail
if (( $# < 1 || $# > 2 )); then
    echo "Usage: bash $0 BOTTOM.mp4 [DEVICE] (top: live HP IR camera)" >&2; exit 2
fi
video=$1
device=${2:-/dev/video10}
[[ -f $video && -r $video ]] || { echo "Cannot read video: $video" >&2; exit 1; }
[[ -c $device && -w $device ]] && v4l2-ctl -d "$device" --get-fmt-video-out >/dev/null || {
    echo "No writable video output at $device. For /dev/video10, run: bash ir_virtual_cam.sh setup" >&2; exit 1;
}
echo "Top: live IR. Bottom: $video. Output: $device. Press Ctrl+C to stop."
panel='fps=30,scale=720:640:flags=bicubic:force_original_aspect_ratio=decrease:out_color_matrix=bt709:out_range=tv,setsar=1,format=yuv420p,pad=720:640:(ow-iw)/2:(oh-ih)/2:black'
exec ffmpeg -hide_banner -loglevel warning -thread_queue_size 32 -f v4l2 -input_format gray \
    -video_size 640x360 -framerate 30 -i /dev/video2 -re -stream_loop -1 -i "$video" \
    -filter_complex_threads 1 -filter_complex "[0:v:0]setpts=PTS-STARTPTS,tblend=all_mode=lighten,${panel}[top];[1:v:0]setpts=PTS-STARTPTS,${panel}[bottom];[top][bottom]vstack=inputs=2[out]" \
    -map '[out]' -an -c:v rawvideo -pix_fmt nv12 -colorspace bt709 -color_range tv -threads:v 1 -f v4l2 "$device"