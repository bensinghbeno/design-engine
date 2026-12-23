"""Relay fresh Uno serial lines to a GUI on this PC. Never opens actuator ports."""
import argparse
import csv
import re
from datetime import datetime, timezone
import socket
import struct
import time
import json
import subprocess
from pathlib import Path

HOST = '127.0.0.1'
DEFAULT_PORT = 45715
UNO_LINE = re.compile(b' '.join(b'A%d=([0-9]{1,4})' % i for i in range(6)) + rb' D2=[01]')


def relay(uno, sock, dest, log, mirror=None):
    writer = csv.writer(log)
    writer.writerow(('utc','event','frame','wire_stamp_ns','read_ms','send_ms','bytes','detail'))
    sent = empty = invalid = 0
    last_valid = last_sent = report = time.monotonic()
    def row(event, stamp='', read_ms='', send_ms='', size=0, detail=''):
        writer.writerow((datetime.now(timezone.utc).isoformat(),event,sent,stamp,read_ms,send_ms,size,detail))
    try:
        while True:
            start = time.monotonic()
            line = uno.read_until(b'\n', 128)
            now = time.monotonic(); read_ms = round(1000*(now-start), 2)
            body = line.rstrip(b'\r\n'); match = UNO_LINE.fullmatch(body)
            if not line:
                empty += 1; row('serial_timeout', read_ms=read_ms)
            elif not line.endswith(b'\n') or not match or any(int(v)>1023 for v in match.groups()):
                invalid += 1; row('invalid_serial', read_ms=read_ms, size=len(line), detail=repr(line))
            else:
                last_valid = now; stamp = time.monotonic_ns()
                packet = f'MACHI1 {stamp} '.encode() + body
                try: sock.sendto(packet, dest)
                except OSError as exc:
                    row('send_error', stamp, read_ms, detail=str(exc)); raise
                last_sent = time.monotonic(); sent += 1
                row('sent', stamp, read_ms, round(1000*(last_sent-now),2), len(packet))
                if mirror is not None:
                    try: mirror.sendto(packet, (HOST, dest[1]))
                    except OSError as exc: row('local_gui_error', stamp, detail=str(exc))
            end = time.monotonic()
            if end-report >= 2:
                print(f'Uno TX: sent={sent} serial_timeouts={empty} invalid={invalid} last_valid_age={end-last_valid:.2f}s last_send_age={end-last_sent:.2f}s', flush=True)
                report=end
    except OSError as exc:
        row('io_error', detail=str(exc)); raise
    finally: row('stopped')

def wifi_ipv4():
    try:
        links = json.loads(subprocess.check_output(['ip','-j','-4','addr','show','up'], text=True))
        for link in links:
            if (Path('/sys/class/net') / link['ifname'] / 'wireless').is_dir():
                for addr in link['addr_info']:
                    if addr['scope'] == 'global': return addr['local']
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    return None


class LocalReceiver:
    """Nonblocking serial-like input. Sender timestamps share this PC's clock."""
    def __init__(self, port, host=HOST):
        self.local = host == HOST
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.sock.bind((host, port))
            self.sock.setblocking(False)
        except Exception:
            self.sock.close()
            raise
        self.latest = -1
        self.received_at = None
        # Linux SO_TIMESTAMPNS (native long timespec). Never date a queued
        # datagram by the time the Tk event loop finally dequeues it.
        self.timestamp_opt = getattr(socket, 'SO_TIMESTAMPNS', 35)
        self.sock.setsockopt(socket.SOL_SOCKET, self.timestamp_opt, 1)

    @property
    def is_open(self):
        return self.sock.fileno() >= 0

    def close(self):
        self.sock.close()

    def read(self, size):
        newest = b''
        for _ in range(64):
            try: packet, ancillary, _, _ = self.sock.recvmsg(257, socket.CMSG_SPACE(struct.calcsize('@ll')))
            except BlockingIOError: break
            parts = packet.split(b' ', 2)
            if len(packet)>256 or len(parts)!=3 or parts[0]!=b'MACHI1' or not parts[1].isdigit():
                continue
            stamp = int(parts[1]); line = parts[2]
            if stamp <= self.latest or (self.local and not 0 <= time.monotonic_ns()-stamp < 500_000_000):
                continue
            if not line.startswith(b'A0=') or b'\n' in line or b'\r' in line: continue
            arrival = next((struct.unpack('@ll', data) for level, opt, data in ancillary
                            if level == socket.SOL_SOCKET and opt == self.timestamp_opt), None)
            if arrival is None: continue
            sec, ns = arrival
            age = (time.time_ns() - (sec * 10**9 + ns)) / 1e9
            if age < 0: continue
            self.received_at = time.monotonic() - age
            if self.local: self.received_at = min(self.received_at, stamp / 1e9)
            self.latest, newest = stamp, line + b'\n'
        return newest


def main():
    import serial
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--uno-port', required=True)
    parser.add_argument('--host', default=HOST, help='GUI destination IPv4 address (default: localhost)')
    parser.add_argument('--udp-port', type=int, default=DEFAULT_PORT)
    parser.add_argument('--local-gui', action='store_true', help='Also mirror frames to localhost on the same UDP port for the master PC GUI')
    args = parser.parse_args()
    if not 1 <= args.udp_port <= 65535: parser.error('Invalid UDP port')
    try:
        with serial.Serial(args.uno_port, 115200, timeout=.4, exclusive=True) as uno, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            print(f'{args.uno_port} → {args.host}:{args.udp_port}', flush=True)
            path = Path('logs') / f'uno-tx-{datetime.now(timezone.utc):%Y%m%dT%H%M%S.%fZ}.csv'
            path.parent.mkdir(exist_ok=True)
            with path.open('x', buffering=1, newline='') as log:
                print(f'Sender diagnostics: {path.resolve()}', flush=True)
                if args.local_gui and socket.gethostbyname(args.host) != HOST:
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as mirror:
                        mirror.setblocking(False)
                        relay(uno, sock, (args.host,args.udp_port), log, mirror)
                else:
                    relay(uno, sock, (args.host,args.udp_port), log)
    except KeyboardInterrupt: pass
    except OSError as exc: parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()