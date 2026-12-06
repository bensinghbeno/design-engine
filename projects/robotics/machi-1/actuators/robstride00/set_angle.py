"""Move an unloaded RS00 to an encoder angle, then disable (no position hold)."""

import argparse
import math
import time

from control import LOGGER, Link, configure_logging, identifier


def position(link):
    value = link.read(0x7019)
    if not math.isfinite(value):
        raise RuntimeError('Invalid encoder position')
    return value


def move(link, degrees, relative=False):
    if not math.isfinite(degrees):
        raise ValueError('Angle must be finite')
    try:
        link.stop()
        start = position(link)
        target = math.radians(degrees) + (start if relative else 0)
        travel = abs(target - start)
        if travel > math.pi + 1e-8:
            raise ValueError('Requested travel exceeds 180 degrees; check encoder zero and target')
        tolerance = math.radians(1)
        LOGGER.info('Encoder %.2f deg -> target %.2f deg', math.degrees(start), math.degrees(target))
        if travel <= tolerance:
            return start
        if not 24 <= link.read(0x701C) <= 60:
            raise RuntimeError('Bus voltage outside RS00 range')
        for reg, value, fmt in [(0x7005, 2, 'B'), (0x700A, 0., 'f'), (0x7018, .5, 'f'),
                                (0x7022, .5, 'f'), (0x7028, 10000, 'I')]:
            link.checked_write(reg, value, fmt)
        link.send(3)
        deadline = time.monotonic() + travel / .2 + 8
        best, last_progress = travel, time.monotonic()
        settled = 0
        while time.monotonic() < deadline:
            if link.feedback() != 2:
                raise RuntimeError('Motor did not confirm running state')
            _, speed, temperature = link.last_feedback
            here = position(link)
            error = target - here
            if (not math.isfinite(speed) or not math.isfinite(temperature) or temperature >= 60
                    or abs(speed) > .6 or not min(start, target)-.05 <= here <= max(start, target)+.05):
                raise RuntimeError('Temperature, speed or encoder travel outside test limits')
            now = time.monotonic()
            if abs(error) < best - math.radians(.25):
                best, last_progress = abs(error), now
            if now - last_progress > 3:
                raise RuntimeError('No encoder progress toward requested angle')
            inside = abs(error) <= tolerance
            settled = settled + 1 if inside and abs(speed) < .08 else 0
            if settled >= 3:
                return here
            # Slow down near the endpoint; issue zero while verifying settling.
            link.write(0x700A, 0. if inside else max(-.2, min(.2, error)))
            time.sleep(.05)
        raise TimeoutError('Angle target not reached before deadline')
    finally:
        try:
            link.stop()
        except Exception:
            LOGGER.error('STOP NOT CONFIRMED. Use the hardware power disconnect.')
            raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', default='/dev/ttyUSB0')
    parser.add_argument('--motor-id', type=identifier, default=127)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--read', action='store_true', help='Read encoder degrees without changing motor state')
    group.add_argument('--angle-deg', type=float, help='Absolute angle from existing encoder zero (no wrap)')
    group.add_argument('--relative-deg', type=float, help='Signed change from current encoder angle')
    parser.add_argument('--confirm-unloaded-rs00', action='store_true')
    args = parser.parse_args(argv)
    degrees = args.relative_deg if args.relative_deg is not None else args.angle_deg
    if args.motor_id == 253:
        parser.error('Motor and host IDs must differ')
    if not args.read and (not args.confirm_unloaded_rs00 or not math.isfinite(degrees)):
        parser.error('Motion requires a finite angle and --confirm-unloaded-rs00')
    args.command = 'set-angle'
    configure_logging(args)
    try:
        import serial
        with serial.Serial(args.port, 921600, timeout=.02, write_timeout=.2, exclusive=True) as port:
            link = Link(port, args.motor_id, 253)
            if args.read:
                LOGGER.info('Encoder: %.2f deg', math.degrees(position(link)))
            else:
                reached = move(link, degrees, args.relative_deg is not None)
                LOGGER.info('Reached %.2f deg before disable; no holding torque.', math.degrees(reached))
    except (ImportError, OSError, RuntimeError, ValueError, KeyboardInterrupt) as error:
        parser.exit(1, f'Angle command failed: {error}\n')


if __name__ == '__main__':
    main()