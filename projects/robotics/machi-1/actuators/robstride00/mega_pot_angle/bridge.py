"""Local Mega A1 -> RobStride angle bridge. Preview unless explicitly armed."""
import argparse
import math
from pathlib import Path
import secrets
import sys
import time

import serial

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from control import Link, identifier
from set_angle import position


def sample(port):
    tag = secrets.token_hex(4).encode('ascii')
    port.write(b'?' + tag + b'\n')
    line = port.read_until(b'\n', 32)
    fields = line.split()
    if (not line.endswith(b'\n') or len(fields) != 3 or fields[:2] != [b'POT', tag]
            or not fields[2].isdigit() or int(fields[2]) > 1023):
        raise RuntimeError('Missing, stale or invalid Mega A1 reply')
    return int(fields[2])


POT_CENTER = 560
POT_DEADBAND = 15  # ADC counts on either side of the mechanical center


def offset(raw, span):
    # Small central deadband; endpoints remain exactly +/-span.
    low, high = POT_CENTER - POT_DEADBAND, POT_CENTER + POT_DEADBAND
    if raw < low:
        return span * (raw - low) / low
    if raw > high:
        return span * (raw - high) / (1023 - high)
    return 0.


DEFAULT_RPM = .2 * 60 / math.tau  # Preserve the existing bench default.


def speed_limit(rpm):
    if not 0 <= rpm <= 20:
        raise ValueError('Tracking speed must be between 0 and 20 RPM')
    return rpm * math.tau / 60


def wait_for_center(pot):
    low, high = POT_CENTER - POT_DEADBAND, POT_CENTER + POT_DEADBAND
    count = 0
    while count < 5:
        raw = sample(pot)
        count = count + 1 if low <= raw <= high else 0
        print(f'\rA1={raw:4d} | Center knob at {low}–{high} | stable {count}/5', end='', flush=True)
        if count < 5:
            time.sleep(.1)
    print('\nCentered. Keep the knob still during motor setup.', flush=True)


def follow(pot, link, span, speed_rpm=DEFAULT_RPM):
    limit = speed_limit(speed_rpm)
    if limit == 0:
        link.stop()
        print('0 RPM: motor confirmed disabled.')
        return
    try:
        link.stop()
        origin = position(link)
        if not 24 <= link.read(0x701C) <= 60:
            raise RuntimeError('Bus voltage outside RS00 range')
        for reg, value, fmt in [(0x7005, 2, 'B'), (0x700A, 0., 'f'), (0x7018, .5, 'f'),
                                (0x7022, .5, 'f'), (0x7028, 10000, 'I')]:
            link.checked_write(reg, value, fmt)
        if any(offset(sample(pot), span) != 0 for _ in range(5)):
            raise RuntimeError('Center the potentiometer before arming')
        _, speed, temp = link.last_feedback
        if not abs(speed) < .08 or not temp < 60:
            raise RuntimeError('Motor must be stationary and below 60 C')
        link.send(3)
        announce_ready = True
        anchor, last_progress, direction = origin, time.monotonic(), 0
        while True:
            if link.feedback() != 2:
                raise RuntimeError('Running state not confirmed')
            if announce_ready:
                print(f'Ready to control. Tracking at up to {speed_rpm:g} RPM. Ctrl+C to disable.', flush=True)
                announce_ready = False
            _, speed, temp = link.last_feedback
            here = position(link)
            if not (abs(speed) < max(.6, limit * 1.2) and temp < 60 and abs(here-origin) <= math.radians(span+3)):
                raise RuntimeError('Speed, temperature or travel limit exceeded')
            error = origin + math.radians(offset(sample(pot), span)) - here
            sign = 0 if abs(error) <= math.radians(1) else (1 if error > 0 else -1)
            now = time.monotonic()
            if not sign or sign != direction or sign*(here-anchor) >= math.radians(.25):
                anchor, last_progress = here, now
            elif now-last_progress > 3:
                raise RuntimeError('No encoder progress toward target')
            direction = sign
            # Allow braking distance at higher caps with the 0.5 rad/s² ramp.
            cap = min(limit, math.sqrt(.7 * abs(error)))
            link.write(0x700A, max(-cap, min(cap, error)) if sign else 0.)
            time.sleep(.04)
    finally:
        try:
            link.stop()
        except Exception:
            print('STOP NOT CONFIRMED: use hardware power disconnect.', file=sys.stderr)
            raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pot-port', required=True, help='Mega USB serial port')
    p.add_argument('--motor-port', default='/dev/ttyUSB0')
    p.add_argument('--motor-id', type=identifier, default=127)
    p.add_argument('--speed-rpm', type=float, default=DEFAULT_RPM, help='Maximum tracking speed in RPM (0..20; default: about 1.91; 0 disables live tracking)')
    p.add_argument('--span-deg', type=float, default=135, help='Travel either side of startup angle (1..135; default: 135 for 270 degrees total)')
    p.add_argument('--confirm-unloaded-rs00', action='store_true', help='Enable live tracking instead of preview')
    args = p.parse_args()
    try:
        speed_limit(args.speed_rpm)
    except ValueError as exc:
        p.error(str(exc))
    if not 1 <= args.span_deg <= 135 or args.motor_id == 253:
        p.error('Use a span of 1..135 degrees and a motor ID different from host ID 253')
    if Path(args.pot_port).resolve() == Path(args.motor_port).resolve():
        p.error('The Mega and CAN adapter require distinct serial ports')
    try:
        with serial.Serial(args.pot_port, 115200, timeout=.15, write_timeout=.1, exclusive=True) as pot:
            time.sleep(2)  # Opening the Mega USB serial port normally resets the board.
            pot.reset_input_buffer()
            if not args.confirm_unloaded_rs00:
                while True:
                    raw = sample(pot)
                    delta = offset(raw, args.span_deg)
                    print(f'A1={raw:4d}  knob target={args.span_deg + delta:.2f} deg  offset={delta:+.2f} deg', flush=True)
                    time.sleep(.1)
            if args.speed_rpm:
                wait_for_center(pot)
            with serial.Serial(args.motor_port, 921600, timeout=.02, write_timeout=.2, exclusive=True) as motor:
                follow(pot, Link(motor, args.motor_id, 253), args.span_deg, args.speed_rpm)
    except KeyboardInterrupt:
        return
    except (OSError, RuntimeError, ValueError) as exc:
        p.exit(1, f'Bridge stopped: {exc}\n')


if __name__ == '__main__':
    main()