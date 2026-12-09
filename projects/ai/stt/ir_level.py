#!/usr/bin/env python3
"""Set a standard V4L2 LED intensity control, if the camera exposes one.

Never changes exposure/gamma or probes undocumented vendor registers.
Percentages describe the exposed control range, not calibrated light output.
"""
import argparse
import re
import subprocess
import sys


def percent(value):
    number = int(value)
    if not 0 <= number <= 100:
        raise argparse.ArgumentTypeError('level must be from 0 to 100')
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', default='/dev/video2')
    parser.add_argument('--level', type=percent, help='0 = minimum exposed intensity; 100 = maximum')
    parser.add_argument('--list', action='store_true', help='show controls without changing anything')
    parser.add_argument('--dry-run', action='store_true', help='show the intended change without applying it')
    args = parser.parse_args()
    if args.level is None and not args.list:
        parser.error('provide --level 0..100 or --list')
    result = subprocess.run(['v4l2-ctl', '-d', args.device, '--list-ctrls-menus'],
                            capture_output=True, text=True, check=True)
    if args.list:
        print(result.stdout.strip() or 'No standard V4L2 controls exposed by this device.')
        return 0
    # Standard LED torch intensity only: ordinary image brightness and flash
    # intensity do not safely control continuous IR illumination.
    match = re.search(
        r'^\s*led_torch_intensity\s+0x[0-9a-fA-F]+\s+\(int\)\s*:\s*'
        r'min=(-?\d+)\s+max=(-?\d+)\s+step=(\d+)([^\n]*)', result.stdout, re.M)
    if not match:
        print('Unsupported: this device exposes no standard LED torch intensity control.\n'
              'No settings changed. A documented, camera-specific interface is required.\n'
              'Exposure or software brightness would not reduce IR emitter power.', file=sys.stderr)
        return 2
    minimum, maximum, step = map(int, match.group(1, 2, 3))
    if step <= 0 or maximum < minimum or any(
            flag in match.group(4) for flag in ('inactive', 'disabled', 'read-only')):
        print('LED intensity control is unavailable or has an invalid range. No changes made.', file=sys.stderr)
        return 2
    value = minimum + round(((maximum - minimum) // step) * args.level / 100) * step
    print('LED torch intensity: {} ({}% of exposed range).'.format(value, args.level))
    if args.level == 0:
        print('Minimum intensity does not necessarily mean the emitter is off.')
    if not args.dry_run:
        subprocess.run(['v4l2-ctl', '-d', args.device,
                        '--set-ctrl=led_torch_intensity={}'.format(value)], check=True)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, subprocess.CalledProcessError) as error:
        print('Unable to access camera controls: {}'.format(error), file=sys.stderr)
        sys.exit(1)