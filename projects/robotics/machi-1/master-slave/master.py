"""Dual-pot Mega / RS00 master. Close Arduino Serial Monitor before use."""
import argparse
import math
from pathlib import Path
import secrets
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'actuators/robstride00/mega_pot_angle'))
import bridge
import serial


def servo_loop(port, stop, errors):
    ready = False
    accepted = -4
    target = 120
    try:
        while not stop.is_set():
            start = time.monotonic()
            tag = secrets.token_hex(4).encode()
            port.write(b'S' + tag + b' ' + str(target).encode() + b'\n')
            line = port.read_until(b'\n', 32)
            fields = line.split()
            if (not line.endswith(b'\n') or len(fields) != 3 or fields[:2] != [b'A0', tag]
                    or not fields[2].isdigit() or int(fields[2]) > 1023):
                raise RuntimeError('Invalid or missing servo response')
            raw = min(390, int(fields[2]))
            ready |= 232 <= raw <= 248
            if ready and (abs(raw - accepted) >= 4 or raw in (0, 240, 390)):
                accepted = raw
                target = (55 + (raw * 65 + 120) // 240 if raw <= 240
                          else 120 + ((raw - 240) * 47 + 75) // 150)
            stop.wait(max(0, .020 - (time.monotonic() - start)))
    except Exception as exc:
        errors.append(exc)
        stop.set()


class PortView:
    """Lock a whole tagged request/reply, not each individual serial call."""
    def __init__(self, port, lock, stop):
        self.port, self.lock, self.stop = port, lock, stop

    def write(self, data):
        if self.stop.is_set():
            raise RuntimeError('Controller stopped')
        self.lock.acquire()
        try:
            self.port.write(data)
        except BaseException:
            self.lock.release()
            raise

    def read_until(self, *args):
        try:
            return self.port.read_until(*args)
        finally:
            self.lock.release()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pot-port', default='/dev/ttyACM0')
    p.add_argument('--motor-port', default='/dev/ttyUSB0')
    p.add_argument('--motor-id', type=bridge.identifier, default=127)
    p.add_argument('--current', type=float, default=3.)
    p.add_argument('--accel-rad-s2', type=float, default=100.)
    p.add_argument('--confirm-secured-load-rs00', action='store_true', required=True)
    a = p.parse_args()
    bridge.check_current(a.current, True)
    bridge.acceleration_limit(angular=a.accel_rad_s2)
    if a.motor_id == 253 or Path(a.pot_port).resolve() == Path(a.motor_port).resolve():
        p.error('Use separate ports and a motor ID different from host 253')
    stop, errors = threading.Event(), []
    with serial.Serial(a.pot_port, 115200, timeout=.15, write_timeout=.1, exclusive=True) as mega:
        time.sleep(2)
        mega.reset_input_buffer()
        view = PortView(mega, threading.Lock(), stop)
        worker = threading.Thread(target=servo_loop, args=(view, stop, errors))
        worker.start()
        try:
            bridge.wait_for_center(view)
            with serial.Serial(a.motor_port, 921600, timeout=.02, write_timeout=.2, exclusive=True) as can:
                bridge.follow(view, bridge.Link(can, a.motor_id, 253), 135, current=a.current,
                              accel=a.accel_rad_s2, secured=True, reverse=True)
        finally:
            stop.set()
            worker.join()
            if errors:
                raise errors[0]


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass