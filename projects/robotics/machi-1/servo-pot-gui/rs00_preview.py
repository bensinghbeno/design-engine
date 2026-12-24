"""Absolute RS00 preview. No Tk or serial I/O at construction."""
import math
import os
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'actuators/robstride00/mega_pot_angle'))
import bridge
from pot_centers import _ranges


ACK = 2.0
LEASE = .5


def read_idle_encoder():
    with bridge.serial.Serial(os.getenv('RS00_PORT', '/dev/ttyUSB0'), 921600,
                              timeout=.02, write_timeout=.1, exclusive=True) as port:
        return math.degrees(bridge.position(bridge.Link(port, 127, 253, timeout=.15)))


class Preview:
    def __init__(self):
        try:
            self._lo, self._hi = -math.inf, math.inf
            if 'RS00_MIN_DEG' in os.environ or 'RS00_MAX_DEG' in os.environ:
                self._lo, self._hi = (float(os.environ[k]) for k in ('RS00_MIN_DEG', 'RS00_MAX_DEG'))
                if not (math.isfinite(self._lo) and math.isfinite(self._hi) and self._lo < self._hi):
                    raise ValueError
        except (KeyError, ValueError) as exc:
            raise ValueError('Set verified finite absolute RS00_MIN_DEG < RS00_MAX_DEG') from exc
        self._cv = threading.Condition()
        self._thread = self._fault = None
        self._seq = self._ack = 0
        self._stop = False
        self._closed = False
        self._setter = threading.Lock()
        self._sample = None

    def check(self):
        with self._cv:
            if self._fault:
                raise RuntimeError(self._fault)

    def heartbeat(self):
        with self._cv:
            self.check()
            if self._thread and not self._stop and self._ack:
                if time.monotonic() >= self._deadline:
                    self._abort('GUI heartbeat expired')
                    self.check()
                self._deadline = time.monotonic() + LEASE
                return self._sample

    def _abort(self, message):
        self._fault = message
        self._stop = True
        self._cv.notify_all()

    def set_target(self, degrees, band_text=None):
        if not self._setter.acquire(False):
            raise RuntimeError('Another target is pending')
        try:
            with self._cv:
                self.check()
                if self._closed:
                    raise RuntimeError('Preview closed')
                if not math.isfinite(degrees) or not self._lo <= degrees <= self._hi:
                    if self._thread:
                        self._abort('Target outside verified travel')
                    raise ValueError('Target outside verified travel')
                end = time.monotonic() + ACK
                if self._thread and self._stop:
                    raise RuntimeError('Release in progress')
                self._bands = _ranges('RS00', bridge.load_bands()['RS00'] if band_text is None else band_text)
                self._target = degrees
                self._seq += 1
                if not self._thread:
                    self._stop = False
                    self._deadline = end
                    self._thread = threading.Thread(target=self._run, daemon=True)
                    self._thread.start()
                self._cv.notify_all()
                if not self._cv.wait_for(lambda: self._ack == self._seq or self._stop, max(0, end-time.monotonic())):
                    self._abort('Target confirmation timed out; stop pending')
                self.check()
                if self._stop:
                    raise RuntimeError('Target cancelled')
        finally:
            self._setter.release()

    def release(self, *, close=False):
        with self._cv:
            self._closed |= close
            self._stop = True
            self._cv.notify_all()
            if not self._cv.wait_for(lambda: self._thread is None, ACK):
                self._abort('STOP NOT CONFIRMED: disconnect motor power')
            self.check()

    def _active(self):
        with self._cv:
            if self._stop:
                return False
            if time.monotonic() >= self._deadline:
                raise RuntimeError('GUI heartbeat or startup deadline expired')
            return True

    def _run(self):
        try:
            with bridge.serial.Serial(os.getenv('RS00_PORT', '/dev/ttyUSB0'), 921600,
                                      timeout=.02, write_timeout=.1, exclusive=True) as port:
                link = bridge.Link(port, 127, 253, timeout=.15)
                try:
                    self._track(link)
                finally:
                    try:
                        link.stop()
                    except Exception as exc:
                        raise RuntimeError(f'STOP NOT CONFIRMED: disconnect motor power: {exc}') from exc
        except Exception as exc:
            with self._cv:
                self._abort(str(exc) or type(exc).__name__)
        finally:
            with self._cv:
                self._thread = None
                self._ack = 0
                self._cv.notify_all()

    def _path(self, here, target, bands):
        if not math.isfinite(here) or not self._lo <= here <= self._hi:
            raise RuntimeError('Encoder outside verified travel')
        if any(low <= target <= high for low, high in bands):
            raise RuntimeError('Target in blocked band')

    def _track(self, link):
        link.stop()
        if not 24 <= link.read(0x701C) <= 60:
            raise RuntimeError('Unsafe bus voltage')
        secured = os.getenv('RS00_SECURED_4A') == '1'
        current = 4.0 if secured else 1.0
        bridge.check_current(current, secured)
        for reg, value, fmt in ((0x7005, 2, 'B'), (0x700A, 0., 'f'), (0x7018, current, 'f'),
                                (0x7022, .5, 'f'), (0x7028, 10000, 'I')):
            if not self._active():
                return
            link.checked_write(reg, value, fmt)
        self._path(math.degrees(bridge.position(link)), self._target, self._bands)
        _, speed, temp = link.last_feedback
        if not (abs(speed) < .08 and temp < 60):
            raise RuntimeError(f'Unsafe startup speed or temperature: speed={speed:+.5f} rad/s '
                               f'({"OK" if abs(speed) < .08 else "FAIL"}, require |speed| < 0.08 rad/s); '
                               f'temperature={temp:.2f} °C ({"OK" if temp < 60 else "FAIL"}, require < 60 °C)')
        if not self._active():
            return
        link.send(3)
        if link.feedback() != 2:
            raise RuntimeError('Running state not confirmed')
        direction = None
        previous_cmd, previous_time = 0., time.monotonic()
        last_report_seq = None
        last_report_time = 0.
        while self._active():
            _, speed, temp = link.last_feedback
            if not (abs(speed) < .6 and temp < 60):
                raise RuntimeError('Unsafe running speed or temperature')
            here = bridge.position(link)
            with self._cv:
                self._sample = math.degrees(here)
                seq, target, bands = self._seq, self._target, self._bands
            self._path(math.degrees(here), target, bands)
            error = math.radians(target) - here
            desired = max(-.3, min(.3, bridge.tracking_velocity(error, .5)))
            tick = time.monotonic()
            step = .5 * min(.05, max(0., tick - previous_time))
            if previous_cmd * desired <= 0: previous_cmd = 0.
            cmd = math.copysign(min(abs(desired), abs(previous_cmd) + step), desired)
            previous_cmd, previous_time = cmd, tick
            sign = (cmd > 0) - (cmd < 0)
            now = time.monotonic()
            if seq != last_report_seq or direction != sign or now - last_report_time >= 1.:
                print(f'RS00 target={target:g}° encoder={math.degrees(here):.2f}° '
                      f'velocity request={math.degrees(cmd):+.2f}°/s measured={math.degrees(speed):+.2f}°/s', flush=True)
                last_report_seq, last_report_time = seq, now
            if direction != sign or not sign or sign*(here-anchor) >= math.radians(.25):
                anchor, progress, direction = here, now, sign
            elif now-progress >= bridge.PROGRESS_TIMEOUT_S:
                raise RuntimeError('No encoder progress')
            if not self._active():
                return
            link.write(0x700A, cmd)
            if link.feedback() != 2 or not math.isclose(link.read(0x700A), cmd, abs_tol=1e-6):
                raise RuntimeError('Velocity command not confirmed')
            with self._cv:
                if not self._active():
                    return
                if self._ack != seq:
                    self._deadline = time.monotonic() + LEASE
                    self._ack = seq
                    self._cv.notify_all()
                self._cv.wait_for(lambda: self._stop or self._seq != seq, bridge.TRACK_PERIOD_S)