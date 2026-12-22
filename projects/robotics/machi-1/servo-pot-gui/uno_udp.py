"""Relay fresh Uno serial lines to a GUI on this PC. Never opens actuator ports."""
import argparse
import socket
import time

HOST = '127.0.0.1'
DEFAULT_PORT = 45715


class LocalReceiver:
    """Nonblocking serial-like input. Sender timestamps share this PC's clock."""
    def __init__(self, port):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.sock.bind((HOST, port))
            self.sock.setblocking(False)
        except Exception:
            self.sock.close()
            raise
        self.latest = -1

    @property
    def is_open(self):
        return self.sock.fileno() >= 0

    def close(self):
        self.sock.close()

    def read(self, size):
        newest = b''
        for _ in range(64):
            try: packet = self.sock.recv(257)
            except BlockingIOError: break
            parts = packet.split(b' ', 2)
            if len(packet)>256 or len(parts)!=3 or parts[0]!=b'MACHI1' or not parts[1].isdigit():
                continue
            stamp = int(parts[1]); line = parts[2]
            if stamp <= self.latest or not 0 <= time.monotonic_ns()-stamp < 500_000_000:
                continue
            if not line.startswith(b'A0=') or b'\n' in line or b'\r' in line: continue
            self.latest, newest = stamp, line + b'\n'
        return newest


def main():
    import serial
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--uno-port', required=True)
    parser.add_argument('--udp-port', type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    if not 1 <= args.udp_port <= 65535: parser.error('Invalid UDP port')
    try:
        with serial.Serial(args.uno_port, 115200, timeout=.4, exclusive=True) as uno, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            print(f'{args.uno_port} → {HOST}:{args.udp_port}', flush=True)
            while True:
                line = uno.read_until(b'\n', 128)
                if line.startswith(b'A0=') and line.endswith(b'\n'):
                    packet = f'MACHI1 {time.monotonic_ns()} '.encode() + line.rstrip(b'\r\n')
                    sock.sendto(packet, (HOST, args.udp_port))
    except KeyboardInterrupt: pass
    except OSError as exc: parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()