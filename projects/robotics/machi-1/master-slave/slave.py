"""Robot PC: flash the configured Mega, then listen for the remote Uno master."""
import argparse
import os
from pathlib import Path
import sys



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bind', default='0.0.0.0')
    parser.add_argument('--udp-port', type=int, default=45715)
    parser.add_argument('--mega-port', required=True, help='Verified local Mega USB device')
    parser.add_argument('--motor-port', default='/dev/ttyUSB0')
    parser.add_argument('--smooth-pitch', action='store_true')
    parser.add_argument('--confirm-secured-load-rs00', action='store_true', help='Use a 5 A RS00 ceiling')
    args = parser.parse_args()
    if not 1 <= args.udp_port <= 65535: parser.error('Invalid UDP port')
    bridge = Path(__file__).with_name('master.py')
    cmd = [sys.executable, '-u', str(bridge), '--limited', '--udp-bind', args.bind,
           '--udp-port', str(args.udp_port), '--discover-master', '--mega-port', args.mega_port,
           '--motor-port', args.motor_port]
    if args.smooth_pitch: cmd.append('--smooth-pitch')
    if args.confirm_secured_load_rs00:
        cmd.extend(['--confirm-secured-load-rs00', '--current', '5'])
    print(f'RS00 current ceiling: {5 if args.confirm_secured_load_rs00 else 1} A', flush=True)
    os.execv(sys.executable, cmd)


if __name__ == '__main__':
    try: main()
    except (KeyboardInterrupt, EOFError): pass
    except OSError as exc: sys.exit(str(exc))