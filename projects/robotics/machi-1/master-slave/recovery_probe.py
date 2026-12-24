"""Read-only Linux recovery check. No arguments, device opens, or signals."""
import os
from pathlib import Path
import stat


def verify():
    mounts = [line.split() for line in Path('/proc/self/mountinfo').read_text().splitlines()]
    proc_mounts = [row for row in mounts if row[4] == '/proc' and row[row.index('-') + 1] == 'proc']
    if len(proc_mounts) != 1 or proc_mounts[0][3] != '/':
        raise RuntimeError('Cannot verify procfs mount')
    if os.geteuid() and any(opt.startswith('hidepid=') and opt != 'hidepid=0'
                            for opt in proc_mounts[0][-1].split(',')):
        raise PermissionError('Process visibility is restricted')
    devices = set()
    for path in ('/dev/ttyACM0', '/dev/ttyUSB0'):
        info = os.stat(path)
        if not stat.S_ISCHR(info.st_mode):
            raise RuntimeError(f'Not a serial device: {path}')
        devices.add(info.st_rdev)
    for proc in Path('/proc').iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            argv = (proc / 'cmdline').read_bytes().split(b'\0')
            names = {os.path.basename(arg) for arg in argv}
            if names & {b'arduino-cli', b'avrdude', b'master.py', b'slave.py',
                        b'flash_monitor.py', b'uno_udp.py', b'servo-pot-gui.py'}:
                raise RuntimeError(f'Controller or uploader PID {proc.name} still present')
            for entry in (proc / 'fd').iterdir():
                try:
                    info = entry.stat()
                except FileNotFoundError:
                    continue  # fd closed since enumeration
                if stat.S_ISCHR(info.st_mode) and info.st_rdev in devices:
                    raise RuntimeError(f'Serial port held by PID {proc.name}')
        except (FileNotFoundError, ProcessLookupError):
            if proc.exists():
                raise


if __name__ == '__main__':
    verify()