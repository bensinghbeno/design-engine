"""Linux USB serial monitor for the Mega. No packages or sockets required."""

import errno
import fcntl
import os
import select
import struct
import sys
import termios
import time
import tty
from datetime import datetime


def log(direction, data):
    text = data.rstrip(b'\r\n').decode(errors='replace')
    print(f'{datetime.now().isoformat(timespec="milliseconds")} {direction} {text}')


def monitor(port):
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
    try:
        tty.setraw(fd)
        settings = termios.tcgetattr(fd)
        settings[4] = settings[5] = termios.B115200
        termios.tcsetattr(fd, termios.TCSANOW, settings)
        # Reset after configuring the port so the startup probe is captured.
        dtr = struct.pack('i', termios.TIOCM_DTR)
        try:
            fcntl.ioctl(fd, termios.TIOCMBIC, dtr)
            time.sleep(0.1)
            fcntl.ioctl(fd, termios.TIOCMBIS, dtr)
        except OSError as exc:
            if exc.errno != errno.ENOTTY:
                raise
            print('DTR unavailable; press RESET to repeat the startup check.')
        print(f'Monitoring {port} at 115200. Type a command and press Enter; Ctrl+C exits.')
        print('\n==================== ARDUINO SERIAL LOG START ====================')
        inputs = [fd, sys.stdin.fileno()]
        pending = b''
        while True:
            ready, _, _ = select.select(inputs, [], [])
            if fd in ready:
                chunk = os.read(fd, 4096)
                if not chunk:
                    raise OSError('Serial port disconnected')
                *lines, pending = (pending + chunk).split(b'\n')
                for line in lines:
                    log('RX', line)
            if sys.stdin.fileno() in ready:
                data = os.read(sys.stdin.fileno(), 4096)
                if not data:
                    inputs.remove(sys.stdin.fileno())
                    continue
                log('TX', data)
                while data:
                    data = data[os.write(fd, data):]
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        monitor(sys.argv[1])
    except KeyboardInterrupt:
        print('\nMonitor closed.')
    except OSError as error:
        sys.exit(f'Serial monitor error: {error}')