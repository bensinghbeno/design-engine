#!/bin/sh
# Run from a terminal in the viewer PC's graphical session.
exec gst-launch-1.0 -q udpsrc port=5000 caps='application/x-rtp,media=video,encoding-name=H264,clock-rate=90000,payload=96' ! rtph264depay ! avdec_h264 max-threads=1 ! queue max-size-buffers=1 leaky=downstream ! videoconvert ! autovideosink sync=false