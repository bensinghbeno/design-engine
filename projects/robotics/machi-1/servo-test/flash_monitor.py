#!/usr/bin/env python3
"""Copy beside an Arduino sketch to compile, upload, then open a serial monitor."""

import argparse
from contextlib import contextmanager
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


@contextmanager
def sketch_folder(folder, main):
    files = sorted(folder.glob('*.ino'))
    primary = folder / (folder.name + '.ino')
    if main:
        primary = folder / main
        if primary not in files:
            raise ValueError('--main must name a .ino file beside this script')
    elif primary not in files:
        if len(files) != 1:
            raise ValueError('No unique main sketch. Place beside a .ino file or specify --main NAME.ino')
        primary = files[0]
    if folder.name == primary.stem:
        yield folder
    else:
        # Arduino requires a primary .ino matching the directory name. Retain
        # companion tabs, headers and src/ without renaming the user’s files.
        with tempfile.TemporaryDirectory(prefix='arduino-sketch-') as tmp:
            dest = Path(tmp) / primary.stem
            shutil.copytree(folder, dest, ignore=shutil.ignore_patterns('.git', '__pycache__', 'build', '.venv'))
            yield dest


def choose_board(cli, port, fqbn):
    if port and fqbn:
        return port, fqbn
    result = subprocess.check_output([cli, 'board', 'list', '--format', 'json'], text=True)
    matches = {(entry['port']['address'], board['fqbn'])
               for entry in json.loads(result)['detected_ports']
               if entry['port'].get('protocol') == 'serial'
               for board in entry.get('matching_boards', []) if board.get('fqbn')}
    choices = [(p, b) for p, b in matches if (not port or p == port) and (not fqbn or fqbn == b)]
    if len(choices) != 1:
        raise ValueError('Cannot uniquely identify the board. Run arduino-cli board list, '
                         'then specify --port and --fqbn. Unknown USB adapters are not auto-selected.')
    return choices[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', help='Board port, e.g. /dev/ttyACM0')
    parser.add_argument('--fqbn', help='Board identifier, e.g. arduino:avr:mega')
    parser.add_argument('--baud', type=int, default=115200, help='Match Serial.begin (default: 115200)')
    parser.add_argument('--main', help='Primary .ino filename if ambiguous')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--compile-only', action='store_true', help='Do not upload or open serial')
    mode.add_argument('--monitor-only', action='store_true', help='Open serial without compiling or flashing')
    args = parser.parse_args()
    if args.baud <= 0:
        parser.error('--baud must be positive')
    if not args.compile_only and importlib.util.find_spec('serial') is None:
        parser.exit(1, 'Install pyserial in this Python environment for the USB monitor.\n')
    def monitor(port):
        print(f'Opening {port} at {args.baud} baud. Ctrl+C to exit.', flush=True)
        subprocess.run([sys.executable, '-m', 'serial.tools.miniterm', '--eol', 'LF',
                        '--echo', '--exit-char', '3', port, str(args.baud)], check=True)

    cli = shutil.which('arduino-cli')
    if not cli and not (args.monitor_only and args.port):
        parser.exit(1, 'Install arduino-cli and the board core first.\n')
    try:
        if args.monitor_only:
            monitor(args.port or choose_board(cli, None, args.fqbn)[0])
            return 0
        with sketch_folder(Path(__file__).resolve().parent, args.main) as sketch:
            if args.compile_only and args.fqbn:
                port, board = None, args.fqbn
            else:
                port, board = choose_board(cli, args.port, args.fqbn)
            cmd = [cli, 'compile', '--fqbn', board]
            if not args.compile_only:
                cmd += ['--upload', '--port', port]
            print(f'{sketch.name}: {board}' + (f' on {port}' if port else ''), flush=True)
            subprocess.run(cmd + [str(sketch)], check=True)
        if not args.compile_only:
            monitor(port)
    except KeyboardInterrupt:
        return 130
    except subprocess.CalledProcessError as exc:
        return exc.returncode or 1
    except (OSError, ValueError, KeyError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())