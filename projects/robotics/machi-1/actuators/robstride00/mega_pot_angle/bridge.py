"""Local Mega A1 -> RobStride angle bridge. Preview unless explicitly armed."""
import argparse
import csv
from datetime import datetime, timezone
import math
from pathlib import Path
import secrets
import sys
import time

import serial

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from control import Link, identifier
from set_angle import position
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'master-slave'))
from pot_centers import blocked, load_bands


def sample(port):
    tag = secrets.token_hex(4).encode('ascii')
    port.write(b'?' + tag + b'\n')
    line = port.read_until(b'\n', 32)
    fields = line.split()
    if (not line.endswith(b'\n') or len(fields) != 3 or fields[:2] != [b'POT', tag]
            or not fields[2].isdigit() or int(fields[2]) > 1023):
        raise RuntimeError('Missing, stale or invalid Mega A1 reply')
    return int(fields[2])


POT_CENTER = 484
POT_DEADBAND = 20  # ADC counts on either side of the mechanical center


def offset(raw, span, center=POT_CENTER):
    # Small central deadband; endpoints remain exactly +/-span.
    low, high = center - POT_DEADBAND, center + POT_DEADBAND
    if raw < low:
        return span * (raw - low) / low
    if raw > high:
        return span * (raw - high) / (1023 - high)
    return 0.


ACCEL_RAD_S2 = 1.0  # Default unloaded bench setting.
ANGLE_TOL = math.radians(1)
PROGRESS_TIMEOUT_S = 5.0


MAX_SHAFT_ACCEL = 140
MAX_COMMAND_RAD_S = 150 * math.tau / 60  # 150 shaft RPM in either direction.
TRACK_PERIOD_S = .040  # Start-to-start target, including serial transactions.


class PotFilter:
    def __init__(self, center, extra_smooth=False, min_change=4):
        self.min_change = min_change
        self.alpha = .2 if extra_smooth else .4
        self.history = [center] * 3
        self.level = self.accepted = center

    def update(self, raw):
        self.history = self.history[1:] + [raw]
        median = sorted(self.history)[1]
        self.level += self.alpha * (median - self.level)
        value = round(self.level)
        if abs(median - self.level) < 1 and median in (0, 1023):
            self.accepted = median
        elif abs(value - self.accepted) >= self.min_change:
            self.accepted = value
        return self.accepted


def acceleration_limit(angular=None, linear=None, radius=None):
    if linear is not None:
        if angular is not None or not 0 < linear <= 20:
            raise ValueError('Specify one acceleration limit; linear limit must be >0 and <=20 m/s²')
        if radius is None or not math.isfinite(radius) or radius <= 0:
            raise ValueError('--accel-m-s2 needs a finite positive --radius-m (distance from shaft axis)')
        return min(20., linear / radius)
    if radius is not None:
        raise ValueError('--radius-m is only used with --accel-m-s2')
    angular = ACCEL_RAD_S2 if angular is None else angular
    if not 0 < angular <= MAX_SHAFT_ACCEL:
        raise ValueError(f'Angular acceleration must be >0 and <={MAX_SHAFT_ACCEL} rad/s²')
    return angular


def tracking_velocity(error, accel=ACCEL_RAD_S2):
    distance = max(0., abs(error) - ANGLE_TOL)
    # Reserve braking margin and one nominal control interval of travel.
    brake = .7 * min(accel, ACCEL_RAD_S2)  # Do not assume stronger braking without measurement.
    delay_term = brake * .05
    braking_cap = math.sqrt(delay_term**2 + 2 * brake * distance) - delay_term
    return math.copysign(min(braking_cap, MAX_COMMAND_RAD_S), error)


def moving_command(error, here_offset, span_rad, pot_velocity, accel):
    catch_up = tracking_velocity(error, accel)
    if not catch_up or catch_up * pot_velocity <= 0:
        return catch_up
    # Follow the knob while it is moving away. Reserve stopping distance at
    # the physical sweep boundary even if the operator keeps turning.
    room = max(0., span_rad - math.copysign(1., error) * here_offset)
    return math.copysign(min(abs(pot_velocity + catch_up), tracking_velocity(room, accel)), error)


def wait_for_center(pot, pin='A1', center=POT_CENTER, buffer=POT_DEADBAND):
    low, high = center - buffer, center + buffer
    count = 0
    while count < 5:
        raw = sample(pot)
        count = count + 1 if low <= raw <= high else 0
        print(f'\r{pin}={raw:4d} | Center knob at {low}–{high} | stable {count}/5', end='', flush=True)
        if count < 5:
            time.sleep(.1)
    print('\nCentered. Keep the knob still during motor setup.', flush=True)


TRACE_FIELDS = ('loop_start_ms', 'feedback_received_ms', 'encoder_received_ms', 'pot_request_ms',
                'pot_received_ms', 'write_start_ms', 'write_done_ms', 'a1', 'target_offset_deg',
                'encoder_offset_deg', 'measured_rad_s', 'command_rad_s', 'accel_rad_s2')


def check_current(current, secured):
    if not 0 < current <= 8:
        raise ValueError('Motor current limit must be >0 and <=8 A')
    if current > 1 and not secured:
        raise ValueError('Above 1 A requires --confirm-secured-load-rs00')


class PotNotNeutral(RuntimeError):
    """The final neutral check rejected the motor before enable."""


def follow(pot, link, span, *, trace=None, accel=ACCEL_RAD_S2, current=.5, secured=False, reverse=False, center=POT_CENTER, neutral_trim=0, extra_smooth=False, bands=None):
    check_current(current, secured)
    accel = acceleration_limit(angular=accel)
    # Fault threshold, not a command clamp: bound any plausible speed for
    # the full configured sweep including the existing 3-degree travel margin.
    speed_trip = max(.6, 1.2 * tracking_velocity(math.radians(2 * span + 3), accel))
    try:
        link.stop()
        if bands is None:
            bands = load_bands()
        origin = position(link)
        origin_deg = math.degrees(origin)
        accepted = neutral_trim
        if blocked('RS00', origin_deg + accepted, bands):
            raise RuntimeError('RS00 startup target is in a blocked band; motor not enabled')
        if not 24 <= link.read(0x701C) <= 60:
            raise RuntimeError('Bus voltage outside RS00 range')
        for reg, value, fmt in [(0x7005, 2, 'B'), (0x700A, 0., 'f'), (0x7018, current, 'f'),
                                (0x7022, accel, 'f'), (0x7028, 10000, 'I')]:
            link.checked_write(reg, value, fmt)
        if any(offset(sample(pot), span, center) != 0 for _ in range(5)):
            raise PotNotNeutral('Center the potentiometer before arming')
        _, speed, temp = link.last_feedback
        if not abs(speed) < .08 or not temp < 60:
            raise RuntimeError(f'RS00 not armed: speed={speed:.4f} rad/s (require |speed| < 0.08), '
                               f'temperature={temp:.1f} C (require < 60 C)')
        link.send(3)
        announce_ready = True
        anchor, last_progress, direction = origin, time.monotonic(), 0
        epoch = time.perf_counter()
        previous_target = previous_time = None
        knob = PotFilter(center, extra_smooth)
        def stamp():
            return round((time.perf_counter() - epoch) * 1000, 3)
        while True:
            loop_start = stamp()
            if link.feedback() != 2:
                raise RuntimeError('Running state not confirmed')
            feedback_time = stamp()
            if announce_ready:
                print('Ready to control. Ctrl+C to disable.', flush=True)
                announce_ready = False
            _, speed, temp = link.last_feedback
            here = position(link)
            encoder_time = stamp()
            if not (abs(speed) < speed_trip and temp < 60 and abs(here-origin) <= math.radians(span+3)):
                raise RuntimeError('Speed, temperature or travel limit exceeded')
            pot_request = stamp()
            raw = sample(pot)
            pot_received = stamp()
            target = offset(knob.update(raw), -span if reverse else span, center)
            if neutral_trim:
                target += neutral_trim * (1 - abs(target) / span)
            if not blocked('RS00', origin_deg + target, bands):
                accepted = target
            target = accepted
            error = origin + math.radians(target) - here
            sign = 0 if abs(error) <= ANGLE_TOL else (1 if error > 0 else -1)
            now = time.monotonic()
            if not sign or sign != direction or sign*(here-anchor) >= math.radians(.25):
                anchor, last_progress = here, now
            elif now-last_progress > PROGRESS_TIMEOUT_S:
                raise RuntimeError(f'No encoder progress toward target for {now-last_progress:.2f}s: '
                                   f'target={target:.2f}°, encoder={math.degrees(here-origin):.2f}° (relative to startup)')
            direction = sign
            target_rad = math.radians(target)
            dt = 0 if previous_time is None else (pot_received - previous_time) / 1000
            delta = 0 if previous_target is None else target_rad - previous_target
            # Ignore tiny ADC changes and stale intervals; don't extrapolate
            # after the knob stops or reverses.
            pot_velocity = delta / dt if not extra_smooth and .01 <= dt <= .1 and abs(delta) > ANGLE_TOL else 0.
            command = moving_command(error, here-origin, math.radians(span), pot_velocity, accel)
            previous_target, previous_time = target_rad, pot_received
            write_start = stamp()
            link.write(0x700A, command)
            if trace is not None:
                trace.writerow((loop_start, feedback_time, encoder_time, pot_request, pot_received,
                                write_start, stamp(), raw, target, math.degrees(here-origin),
                                speed, command, accel))
            elapsed_s = (stamp() - loop_start) / 1000
            time.sleep(max(0., TRACK_PERIOD_S - elapsed_s))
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
    group = p.add_mutually_exclusive_group()
    group.add_argument('--accel-rad-s2', type=float, help=f'Shaft angular acceleration limit (>0..{MAX_SHAFT_ACCEL} rad/s²; default 1)')
    group.add_argument('--accel-m-s2', type=float, help='Tangential acceleration limit (>0..20 m/s²); requires --radius-m')
    p.add_argument('--radius-m', type=float, help='Distance from output axis in meters for the tangential limit')
    p.add_argument('--span-deg', type=float, default=135, help='Travel either side of startup angle (1..135; default: 135 for 270 degrees total)')
    p.add_argument('--current', type=float, default=.5, metavar='AMPS', help='Motor current ceiling (>0..8 A; default 0.5 A; not a continuous rating)')
    arm = p.add_mutually_exclusive_group()
    arm.add_argument('--confirm-unloaded-rs00', action='store_true', help='Enable unloaded tracking (up to 1 A)')
    arm.add_argument('--confirm-secured-load-rs00', action='store_true', help='Enable tracking with a guarded, secured load; required above 1 A')
    args = p.parse_args()
    try:
        check_current(args.current, args.confirm_secured_load_rs00)
        accel = acceleration_limit(args.accel_rad_s2, args.accel_m_s2, args.radius_m)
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
            if not (args.confirm_unloaded_rs00 or args.confirm_secured_load_rs00):
                while True:
                    raw = sample(pot)
                    delta = offset(raw, args.span_deg)
                    print(f'A1={raw:4d}  knob target={args.span_deg + delta:.2f} deg  offset={delta:+.2f} deg', flush=True)
                    time.sleep(.1)
            wait_for_center(pot)
            with serial.Serial(args.motor_port, 921600, timeout=.02, write_timeout=.2, exclusive=True) as motor:
                directory = Path(__file__).resolve().parents[1] / 'logs'
                directory.mkdir(exist_ok=True)
                path = directory / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ-pot-latency.csv')
                with path.open('x', newline='', encoding='utf-8') as stream:
                    trace = csv.writer(stream)
                    trace.writerow(TRACE_FIELDS)
                    print(f'Pot latency log: {path}', flush=True)
                    print(f'Acceleration: {accel:g} rad/s²; current ceiling: {args.current:g} A', flush=True)
                    follow(
                        pot, Link(motor, args.motor_id, 253), args.span_deg,
                        trace=trace, accel=accel, current=args.current,
                        secured=args.confirm_secured_load_rs00,
                    )
    except KeyboardInterrupt:
        return
    except (OSError, RuntimeError, ValueError) as exc:
        p.exit(1, f'Bridge stopped: {exc}\n')


if __name__ == '__main__':
    main()