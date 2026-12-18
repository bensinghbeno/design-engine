"""Mega / RS00 master: A0 shoulder pitch, A4 shoulder roll, A8 elbow pitch, A12 elbow yaw."""
import argparse
import json
import csv
from contextlib import ExitStack
from datetime import datetime, timezone
from pot_centers import CONFIG, validate, stationary_centers, save
import math
from pathlib import Path
import secrets
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'actuators/robstride00/mega_pot_angle'))
import bridge
import serial


ROLL_BUFFER = 5
PICKUP_BUFFER = 10  # ADC counts; match pickupBuffer in the Mega sketch.
ROLL_MIN_DEG, ROLL_NEUTRAL_DEG, ROLL_MAX_DEG = 50, 80, 100
ROLL_LOW_ADC, ROLL_HIGH_ADC = 454, 680


def roll_angle(adc, center):
    adc = max(ROLL_LOW_ADC, min(ROLL_HIGH_ADC, adc))
    if adc <= center:
        return round(ROLL_NEUTRAL_DEG + (center-adc)*(ROLL_MAX_DEG-ROLL_NEUTRAL_DEG)/(center-ROLL_LOW_ADC))
    return round(ROLL_NEUTRAL_DEG - (adc-center)*(ROLL_NEUTRAL_DEG-ROLL_MIN_DEG)/(ROLL_HIGH_ADC-center))


def servo_loop(port, stop, errors, centers):
    def waiting(pin):
        return f'waiting (hold {centers[pin]-PICKUP_BUFFER}..{centers[pin]+PICKUP_BUFFER} for 500 ms)'
    ready = False
    accepted = centers['A4']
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
            elbow_state = 'tracking' if elbow_ready else waiting('A8')
            center = centers['A4']
            was_ready = ready
            sent_target = target
            ready |= abs(adc - center) <= PICKUP_BUFFER
            sample = center if abs(adc - center) <= ROLL_BUFFER else max(ROLL_LOW_ADC, min(ROLL_HIGH_ADC, adc))
            if ready and (abs(sample - accepted) >= 4 or sample in (ROLL_LOW_ADC, center, ROLL_HIGH_ADC)):
                accepted = sample
                target = roll_angle(sample, center)
            if start >= next_report or ready != was_ready or elbow_state != last_elbow_state:
                state = ('tracking' if ready else
                         f"waiting (move A4 to {centers['A4']-PICKUP_BUFFER}..{centers['A4']+PICKUP_BUFFER})")
                print(f'\nROLL A4={adc} pickup={state} sent_deg={sent_target} next_deg={target}', flush=True)
                print(f'ELBOW PITCH D39 A8={elbow_adc if elbow_adc != -1 else "pending"} pickup={elbow_state} '
                      f'target_deg={elbow_deg} commanded_us={elbow_us}', flush=True)
                last_elbow_state = elbow_state
                yaw_state = 'tracking' if yaw_ready else waiting('A12')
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


def snapshot(mega):
    tag = b'S' + secrets.token_hex(4).encode()
    mega.write(tag + b'\n')
    reply = mega.read_until(b'\n', 80)
    fields = reply.split()
    if (not reply.endswith(b'\n') or len(fields) != 8 or fields[0] != tag
            or not all(v.isdigit() for v in fields[1:])):
        raise RuntimeError('Invalid snapshot; check port and flash updated master-slave firmware')
    values = list(map(int, fields[1:]))
    if any(v > limit for v, limit in zip(values, [1023]*4 + [180, 260, 180])):
        raise RuntimeError('Out-of-range Mega snapshot')
    return values


def calibrate(a):
    pots = a.calibrate == 'pots'
    pins = ['A0', 'A4', 'A8', 'A12']
    columns = pins if pots else ['D35_cmd_deg','D39_cmd_deg','D41_cmd_deg','RS00_encoder_deg']
    samples = {pin: [] for pin in pins}
    folder = CONFIG.parent / 'logs'
    folder.mkdir(exist_ok=True)
    path = folder / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S.%fZ}-{a.calibrate}.csv"
    with ExitStack() as stack:
        log = stack.enter_context(path.open('x', newline='', buffering=1))
        writer = csv.writer(log)
        writer.writerow(['utc'] + columns)
        print(f'Logging to {path}', flush=True)
        mega = stack.enter_context(serial.Serial(a.pot_port, 115200, timeout=.3, exclusive=True, write_timeout=.2))
        time.sleep(2)
        mega.reset_input_buffer()
        if not pots:
            can = stack.enter_context(serial.Serial(a.motor_port, 921600, timeout=.02, exclusive=True, write_timeout=.2))
            link = bridge.Link(can, a.motor_id, 253)
        while True:
            values = snapshot(mega)
            if pots:
                row = values[:4]
                for pin, value in zip(pins, row):
                    samples[pin].append(value)
            else:
                row = values[4:] + [round(math.degrees(bridge.position(link)), 3)]
            writer.writerow([datetime.now(timezone.utc).isoformat()] + row)
            print(' '.join(f'{k}={v}' for k,v in zip(columns,row)), flush=True)
            if pots and len(samples['A0']) == 25:
                centers = stationary_centers(samples)
                save(centers)
                print(f'Saved {centers} to {CONFIG}')
                return
            time.sleep(.2)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pot-port', default='/dev/ttyACM0')
    p.add_argument('--motor-port', default='/dev/ttyUSB0')
    p.add_argument('--motor-id', type=bridge.identifier, default=127)
    p.add_argument('--current', type=float, default=3.)
    p.add_argument('--accel-rad-s2', type=float, default=100.)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--confirm-secured-load-rs00', action='store_true')
    mode.add_argument('--calibrate', choices=('pots', 'positions'), help='capture neutral pots or monitor actuator positions')
    a = p.parse_args()
    if a.calibrate:
        if a.calibrate == 'positions' and (a.motor_id == 253 or Path(a.pot_port).resolve() == Path(a.motor_port).resolve()):
            p.error('Use separate ports and a motor ID different from host 253')
        try:
            calibrate(a)
        except (ValueError, OSError, RuntimeError) as exc:
            p.exit(1, f'Calibration stopped: {exc}\n')
        return
    try:
        centers = validate(json.loads(CONFIG.read_text()))
    except (ValueError, OSError) as exc:
        p.error(f'{CONFIG}: {exc}')
    bridge.check_current(a.current, True)
    bridge.acceleration_limit(angular=a.accel_rad_s2)
    if a.motor_id == 253 or Path(a.pot_port).resolve() == Path(a.motor_port).resolve():
        p.error('Use separate ports and a motor ID different from host 253')
    stop, errors = threading.Event(), []
    with serial.Serial(a.pot_port, 115200, timeout=.15, write_timeout=.1, exclusive=True) as mega:
        time.sleep(2)
        mega.reset_input_buffer()
        command = f"C{centers['A8']:04d}{centers['A12']:04d}".encode()
        mega.write(command + b'\n')
        if mega.read_until(b'\n', 32).rstrip(b'\r\n') != command:
            raise RuntimeError('Calibration not acknowledged; flash the updated master-slave sketch')
        view = PortView(mega, threading.Lock(), stop)
        worker = threading.Thread(target=servo_loop, args=(view, stop, errors, centers))
        worker.start()
        try:
            bridge.wait_for_center(view, pin='A0', center=centers['A0'], buffer=PICKUP_BUFFER)
            with serial.Serial(a.motor_port, 921600, timeout=.02, write_timeout=.2, exclusive=True) as can:
                bridge.follow(view, bridge.Link(can, a.motor_id, 253), 135, current=a.current,
                              accel=a.accel_rad_s2, secured=True, reverse=True, center=centers['A0'])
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