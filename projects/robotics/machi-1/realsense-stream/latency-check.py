"""Local camera → RTP/UDP → decoder benchmark. Stop the sender before running."""
import argparse
import collections
import statistics
import time

import gi
gi.require_version('Gst', '1.0')
from gi.repository import Gst
from server import rgb_device

parser = argparse.ArgumentParser()
parser.add_argument('--fps', type=int, choices=[30, 60], default=30)
parser.add_argument('--bitrate', type=int, default=1500)
parser.add_argument('--send-30', action='store_true')
args = parser.parse_args()
Gst.init(None)
pending = collections.deque()
samples = []
pipe = Gst.parse_launch(
    f'v4l2src device={rgb_device()} ! video/x-raw,format=YUY2,width=640,height=480,framerate={args.fps}/1 '
    + ('! videorate drop-only=true ! video/x-raw,framerate=30/1 ' if args.send_30 else '') +
    '! queue max-size-buffers=1 leaky=downstream ! videoconvert ! video/x-raw,format=I420 '
    f'! x264enc name=enc tune=zerolatency speed-preset=ultrafast bitrate={args.bitrate} key-int-max=15 bframes=0 '
    '! rtph264pay pt=96 config-interval=-1 mtu=1200 ! udpsink host=127.0.0.1 port=15000 sync=false async=false '
    'udpsrc port=15000 caps="application/x-rtp,media=video,encoding-name=H264,clock-rate=90000,payload=96" '
    '! rtph264depay ! avdec_h264 max-threads=1 ! videoconvert ! ximagesink name=screen sync=false async=false')


def probe(pad, info, source):
    if source:
        pending.append(info.get_buffer().pts)
    elif pending:
        age = pipe.get_clock().get_time() - pipe.get_base_time() - pending.popleft()
        samples.append((time.monotonic(), age / Gst.MSECOND))
    return Gst.PadProbeReturn.OK


for name in ['enc', 'screen']:
    pipe.get_by_name(name).get_static_pad('sink').add_probe(Gst.PadProbeType.BUFFER, probe, name == 'enc')
pipe.set_state(Gst.State.PLAYING)
try:
    err = pipe.get_bus().timed_pop_filtered(12 * Gst.SECOND, Gst.MessageType.ERROR)
    if err:
        raise RuntimeError(err.parse_error())
finally:
    pipe.set_state(Gst.State.NULL)
samples = samples[30:]
if len(samples) < 10 or len(pending) > 2:
    raise RuntimeError('Insufficient or unmatched frames')
ages = sorted(age for _, age in samples)
fps = (len(samples) - 1) / (samples[-1][0] - samples[0][0])
print(f'{len(ages)} frames, {fps:.2f} fps, capture PTS to local display input: median {statistics.median(ages):.1f} ms, p95 {ages[int(.95*len(ages))]:.1f} ms')