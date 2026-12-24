"""Serve Machi over ADB and play the greeting on the host PC."""
import audioop
import json
from http.server import HTTPServer, SimpleHTTPRequestHandler
import subprocess
import sys
import wave

from pathlib import Path

clip = Path(__file__).with_name('game-invitation.wav')
ready = clip.is_file()
if not ready:
    print('Game invitation recording missing.', flush=True)
if ready:
    with wave.open(str(clip)) as wav:
        rate = wav.getframerate()
        step = max(1, rate // 50)
        levels = []
        while True:
            samples = wav.readframes(step)
            if not samples:
                break
            levels.append(min(1, 6 * audioop.rms(samples, 2) / 32768))

class Handler(SimpleHTTPRequestHandler):
    player = None

    def do_POST(self):
        origin = 'http://127.0.0.1:%d' % self.server.server_port
        if self.path != '/play' or self.headers.get('Origin') != origin:
            self.send_error(403)
            return
        if Handler.player and Handler.player.poll() is None:
            self.send_error(409)
            return
        if not ready:
            self.send_error(503, 'Game invitation recording missing')
            return
        try:
            Handler.player = subprocess.Popen(['paplay', str(clip)])
        except OSError:
            self.send_error(503)
            return
        body = json.dumps(dict(levels=levels, step_ms=1000 * step / rate)).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

HTTPServer(('127.0.0.1', int(sys.argv[1])), Handler).serve_forever()