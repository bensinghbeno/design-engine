"""MACHI1 receiver for one bridge run; errors end the session, never re-arm it."""
import re
from collections import Counter
import socket
import struct
import time

INPUT_TIMEOUT = 3.0
# Linux SO_TIMESTAMPNS (legacy native longs on Ubuntu with Python 3.8).
TIMESTAMPNS = getattr(socket, 'SO_TIMESTAMPNS', 35)
TIMESPEC = struct.Struct('@ll' if TIMESTAMPNS == 35 else '=qq')

FRAME = re.compile(rb'MACHI1 ([0-9]{1,20}) ' + b' '.join(
    b'A%d=([0-9]{1,4})' % i for i in range(6)) + rb' D2=([01])')


class UdpInputs:
    def __init__(self, sock, peer, mega):
        self.sock, self.peer, self.mega = sock, peer, mega
        self.source = self.frame = None
        self.stamp = -1
        self.received = 0.
        self.since_valid = Counter()
        self.last_poll = time.monotonic()
        self.started = self.last_poll
        self.report_at = self.started + 2
        self.counts = Counter()
        self.max_gap = self.max_poll = self.max_ack = 0.
        sock.setsockopt(socket.SOL_SOCKET, TIMESTAMPNS, 1)

    def report(self, now, reason):
        age = f'{now-self.received:.3f}s' if self.stamp >= 0 else 'never'
        print(f'UDP {reason} +{now-self.started:.2f}s peer={self.source} '
              f'rx={self.counts["rx"]} valid={self.counts["valid"]} sent_to_mega={self.counts["sent"]} '
              f'last_valid_age={age} max_packet_gap={self.max_gap:.3f}s '
              f'max_poll_gap={self.max_poll:.3f}s max_mega_ack={self.max_ack:.3f}s '
              f'rejected_since_valid={dict(self.since_valid)}', flush=True)

    def refresh(self):
        now = time.monotonic()
        wall = time.time()
        poll_gap = now-self.last_poll
        self.max_poll = max(self.max_poll, poll_gap)
        self.last_poll = now
        def expired():
            self.report(now, 'TIMEOUT')
            return RuntimeError(f'No fresh Uno input for {INPUT_TIMEOUT:g} seconds; peer={self.source}, '
                                f'last valid {now-self.received:.3f}s ago, poll gap {poll_gap:.3f}s, '
                                f'packets since last valid: {dict(self.since_valid) or "none"}; restart bridge to re-arm')
        newest = None
        for _ in range(64):
            try: packet, ancillary, _, addr = self.sock.recvmsg(257, socket.CMSG_SPACE(TIMESPEC.size))
            except BlockingIOError: break
            self.counts['rx'] += 1
            if addr[0] != self.peer or (self.source and addr != self.source):
                self.since_valid['other endpoint'] += 1; continue
            match = FRAME.fullmatch(packet)
            if not match:
                self.since_valid['malformed'] += 1; continue
            stamp, *adc, switch = map(int, match.groups())
            if stamp <= self.stamp or max(adc)>1023:
                self.since_valid['old sequence or invalid ADC'] += 1; continue
            arrival = None
            for level, kind, value in ancillary:
                if level == socket.SOL_SOCKET and kind == TIMESTAMPNS:
                    sec, ns = TIMESPEC.unpack_from(value)
                    arrival = now - max(0., wall - (sec + ns/1e9))
                    break
            if arrival is None or now-arrival >= INPUT_TIMEOUT:
                self.since_valid['missing or stale arrival timestamp'] += 1; continue
            if self.stamp >= 0: self.max_gap = max(self.max_gap, arrival-self.received)
            if self.source and self.frame and arrival-self.received >= INPUT_TIMEOUT:
                raise expired()
            self.since_valid.clear()
            self.counts['valid'] += 1
            self.received = arrival
            self.stamp, self.source = stamp, addr
            newest = ('U'+''.join(f'{v:04d}' for v in adc)+str(switch)+'\n').encode()
        if self.frame and now-self.received >= INPUT_TIMEOUT: raise expired()
        if newest:
            self.frame = newest
            before_ack = time.monotonic()
            self.mega.write(newest)
            reply = self.mega.read_until(b'\n', 8).strip()
            self.max_ack = max(self.max_ack, time.monotonic()-before_ack)
            if reply != b'U':
                self.report(time.monotonic(), 'ACK FAILURE')
                raise RuntimeError(f'Mega did not acknowledge UDP inputs: reply={reply!r}')
            self.counts['sent'] += 1
        if (newest and self.counts['sent']==1) or now >= self.report_at:
            self.report(now, 'health')
            self.report_at = now + 2
        return self.frame

    def write(self, data):
        if not self.refresh(): raise RuntimeError('No valid Uno frame')
        return self.mega.write(data)

    def read_until(self, *args):
        return self.mega.read_until(*args)