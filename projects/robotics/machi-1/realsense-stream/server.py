"""Serve D435i RGB as browser-compatible MJPEG on the private LAN."""
import glob
import os
import shutil
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock


capture = Lock()


def rgb_device():
    for node in sorted(glob.glob('/sys/class/video4linux/video*')):
        path = Path(node)
        if 'RealSense' not in (path / 'name').read_text():
            continue
        device = '/dev/' + path.name
        formats = subprocess.check_output(['v4l2-ctl', '-d', device, '--list-formats'], text=True)
        if "'YUYV'" in formats:  # D435i color; do not substitute the stereo IR nodes
            return device


class Stream(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.client_address[0] not in ('192.168.0.102', self.server.server_address[0]):
            return self.send_error(403)
        if self.path not in ('/', '/rgb.mjpg'):
            return self.send_error(404)
        device = rgb_device()
        if not device:
            return self.send_error(503, 'RealSense RGB unavailable; check USB 3 connection')
        if not capture.acquire(False):
            return self.send_error(503, 'Camera already streaming')
        try:
            with subprocess.Popen(['ffmpeg', '-nostdin', '-loglevel', 'error', '-f', 'v4l2',
                    '-input_format', 'yuyv422', '-video_size', '640x480', '-framerate', '15',
                    '-i', device, '-c:v', 'mjpeg', '-q:v', '6', '-f', 'mpjpeg', 'pipe:1'],
                    stdout=subprocess.PIPE) as proc:
                try:
                    first = proc.stdout.read(1024)
                    if not first:
                        return self.send_error(503, 'Cannot capture RGB; close RealSense Viewer')
                    self.send_response(200)
                    self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=ffmpeg')
                    self.end_headers()
                    self.wfile.write(first)
                    shutil.copyfileobj(proc.stdout, self.wfile, 8192)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    proc.kill()
        finally:
            capture.release()


if __name__ == '__main__':
    ThreadingHTTPServer((os.getenv('RGB_BIND', '192.168.0.113'), 8765), Stream).serve_forever()