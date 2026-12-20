"""Capture a settled neutral pose, save all six centers, then flash the arm controller."""
import argparse
from collections import deque
from pathlib import Path
import subprocess
import time

import serial
from pot_centers import CONFIG, save, stationary_centers

PINS = ('A0', 'A4', 'A8', 'A12', 'A1', 'A5')
SKETCH = Path(__file__).resolve().parents[1] / 'pot-test'


def settled(lines, reports=9, tolerance=12):
    """Require consecutive complete frames, quiet within frames and across them."""
    history = deque(maxlen=reports)
    stamp, frame = None, {}
    for line in lines:
        fields = line.strip().split(',')
        if len(fields) != 9 or fields[1] not in PINS:
            continue
        try:
            ms = int(fields[0])
            raw, pp, step = map(int, (fields[2], fields[6], fields[7]))
        except ValueError:
            history.clear()
            frame.clear()
            continue
        if ms != stamp:
            if stamp is None or not 250 <= ms-stamp <= 400 or len(frame) != len(PINS):
                history.clear()
            stamp, frame = ms, {}
        pin = fields[1]
        if pin in frame or not (0 <= raw <= 1023 and 0 <= pp <= tolerance and 0 <= step <= tolerance):
            frame[pin] = None
            history.clear()
            continue
        frame[pin] = raw
        if len(frame) != len(PINS) or None in frame.values():
            continue
        history.append(frame.copy())
        if len(history) == reports:
            samples = {p: [f[p] for f in history] for p in PINS}
            if all(max(v)-min(v) <= tolerance for v in samples.values()):
                return stationary_centers(samples)
    raise TimeoutError('No simultaneous settled pose detected; calibration not saved.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', default='/dev/ttyACM0')
    parser.add_argument('--already-flashed', action='store_true', help='skip upload if pot-test is already running')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--save', dest='preview', action='store_false', help='save centers and flash controller (default)')
    mode.add_argument('--preview', action='store_true', help='print centers only and leave pot-test running')
    parser.set_defaults(preview=False)
    args = parser.parse_args()
    if not args.already_flashed:
        # Refuse to reset a board currently owned by the controller or monitor.
        with serial.Serial(args.port, exclusive=True):
            pass
        subprocess.run(['arduino-cli', 'compile', '--fqbn', 'arduino:avr:mega', '--upload',
                        '--port', args.port, str(SKETCH)], check=True)
    print('Hold all six pots at their intended neutral positions. Waiting up to 60 seconds.', flush=True)
    with serial.Serial(args.port, 115200, timeout=.5, exclusive=True) as port:
        deadline = time.monotonic() + 60
        def lines():
            while time.monotonic() < deadline:
                yield port.readline().decode('ascii', errors='replace')
        centers = settled(lines())
    print('  '.join(f'{pin}={value}' for pin, value in centers.items()))
    if args.preview:
        print('Preview only: centers unchanged; pot-test remains on the Mega.')
        return
    save(centers)
    print(f'Saved {CONFIG}. Flashing master-slave on {args.port}...', flush=True)
    subprocess.run(['arduino-cli', 'compile', '--fqbn', 'arduino:avr:mega', '--upload',
                    '--verify', '--port', args.port, str(CONFIG.parent)], check=True)
    print('Controller firmware flashed and verified. Motor control has not been started.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc))