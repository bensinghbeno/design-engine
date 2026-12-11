"""Mega / RS00 master: A0 shoulder pitch, A4 shoulder roll, A8 elbow pitch, A12 elbow yaw."""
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


PITCH_CENTER = 539  # Rounded mean of the stationary A0 pot-test readings.
ROLL_CENTER = 549
ROLL_BUFFER = 5
ROLL_MIN_DEG, ROLL_NEUTRAL_DEG, ROLL_MAX_DEG = 71, 82, 139


def roll_offset(adc):
    # Keep the existing 240/150-count travel on either side of neutral.
    delta = adc - ROLL_CENTER
    if abs(delta) <= ROLL_BUFFER:
        return 0
    return max(-240, min(150, delta))


def servo_loop(port, stop, errors):
    ready = False
    accepted = 0
    target = ROLL_NEUTRAL_DEG
    next_report = 0.0
    last_elbow_state = None
    try:
        while not stop.is_set():
            start = time.monotonic()
            tag = secrets.token_hex(4).encode()
            port.write(b'R' + tag + b' ' + str(target).encode() + b'\n')
            line = port.read_until(b'\n', 64)
            fields = line.split()
            if (not line.endswith(b'\n') or len(fields) != 12 or fields[:2] != [b'A4', tag]
                    or fields[8] != b'A12' or fields[10] not in (b'0', b'1')
                    or fields[3] != b'A8' or fields[5] not in (b'0', b'1')
                    or not fields[2].isdigit() or int(fields[2]) > 1023):
                raise RuntimeError(f'Invalid or missing A4 roll reply: {line!r}')
            adc = int(fields[2])
            elbow_adc, elbow_ready, elbow_deg, elbow_us = map(int, fields[4:8])
            yaw_adc, yaw_ready, yaw_deg = map(int, fields[9:])
            elbow_state = ('tracking' if elbow_ready else 'waiting (hold 661..671 for 500 ms)')
            offset = roll_offset(adc)
            was_ready = ready
            sent_target = target
            ready |= offset == 0
            if ready and (abs(offset - accepted) >= 4 or offset in (-240, 0, 150)):
                accepted = offset
                target = ROLL_NEUTRAL_DEG + ((offset * (ROLL_NEUTRAL_DEG - ROLL_MIN_DEG) + 120) // 240 if offset <= 0
                                             else (offset * (ROLL_MAX_DEG - ROLL_NEUTRAL_DEG) + 75) // 150)
            if start >= next_report or ready != was_ready or elbow_state != last_elbow_state:
                state = ('tracking' if ready else
                         f'waiting (move A4 to {ROLL_CENTER-ROLL_BUFFER}..{ROLL_CENTER+ROLL_BUFFER})')
                print(f'\nROLL A4={adc} pickup={state} sent_deg={sent_target} next_deg={target}', flush=True)
                print(f'ELBOW PITCH D39 A8={elbow_adc if elbow_adc != -1 else "pending"} pickup={elbow_state} '
                      f'target_deg={elbow_deg} commanded_us={elbow_us}', flush=True)
                last_elbow_state = elbow_state
                yaw_state = 'tracking' if yaw_ready else 'waiting (hold 681..691 for 500 ms)'
                print(f'ELBOW YAW D41 A12={yaw_adc} pickup={yaw_state} target_deg={yaw_deg}', flush=True)
                next_report = start + .5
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
            bridge.wait_for_center(view, pin='A0', center=PITCH_CENTER)
            with serial.Serial(a.motor_port, 921600, timeout=.02, write_timeout=.2, exclusive=True) as can:
                bridge.follow(view, bridge.Link(can, a.motor_id, 253), 135, current=a.current,
                              accel=a.accel_rad_s2, secured=True, reverse=True, center=PITCH_CENTER)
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