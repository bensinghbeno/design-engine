"""Foreground supervision for the documented two-PC configuration (Linux)."""
import argparse
import contextlib
import ctypes
import fcntl
import os
from pathlib import Path
import re
import select
import signal
import socket
import subprocess as sp
import sys
import stat
import tempfile
import termios
import time

HERE = Path(__file__).resolve().parent
HOST = '192.168.0.113'
SSH = 'anafi@' + HOST
REMOTE = '/home/anafi/dev/design-engine/projects/robotics/machi-1/master-slave/control_session.py'
UNO = HERE.parent / 'servo-pot-gui/uno_udp.py'
ACM, CAN = '/dev/ttyACM0', '/dev/ttyUSB0'
READY = b'MACHI/1 READY\n'
PULSE = b'MACHI/1 ALIVE\n'
STATE = Path.home() / '.local/state/machi-1'
LATCH = STATE / 'verify-power-isolated'
RESTORE = b'MACHI/1 RESTORE\n'


def recovery_check():
    from recovery_probe import verify
    try:
        verify()
    except PermissionError:
        # Never elevate the controller or execute privileged checkout code.
        if sp.run(['/usr/bin/sudo', '-n', '--', '/usr/bin/python3', '-I',
                   '/usr/local/libexec/machi-recovery-probe.py'], stdin=sp.DEVNULL,
                  stdout=sys.stderr).returncode:
            raise RuntimeError('Cannot verify all robot processes and port holders')
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(('0.0.0.0', 45715))


def request(frame, expected):
    os.write(1, frame)
    while True:
        answer = os.read(0, 1)
        if answer != b'.':  # heartbeat bytes queued before the prompt
            break
    if answer != expected:
        raise RuntimeError('Recovery not acknowledged; refusing startup')


def recover():
    # Called only under robot flock. Pin the original inode throughout recovery.
    with os.fdopen(os.open(LATCH, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as old:
        original = os.fstat(old.fileno())
        if not stat.S_ISREG(original.st_mode):
            raise RuntimeError('Unexpected recovery marker type')
        recovery_check()
        request(RESTORE, b'A')
        recovery_check()
        with tempfile.NamedTemporaryFile(dir=LATCH.parent, delete=False) as fresh:
            pass
        try:
            current = LATCH.lstat()
            if not os.path.samestat(original, current) or current.st_ctime_ns != original.st_ctime_ns:
                raise RuntimeError('Recovery marker changed; refusing startup')
            os.replace(fresh.name, LATCH)  # no unlatched window, even on crash
        finally:
            Path(fresh.name).unlink(missing_ok=True)


def confirm(frame):
    if not os.isatty(0):
        raise RuntimeError('Restart recovery requires an interactive master terminal')
    termios.tcflush(0, termios.TCIFLUSH)
    print('When power is restored and the area is clear, press Enter to arm (Ctrl+C to cancel).', file=sys.stderr, flush=True)
    if os.read(0, 256) != b'\n':
        raise RuntimeError('Acknowledgement not received; refusing startup')


@contextlib.contextmanager
def lock(role):
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / (role + '.lock')).open('a') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if role != 'robot' or not LATCH.is_file() or not interrupt_orphan(os.fstat(f.fileno())):
                raise RuntimeError(f'{role} session still owns lock; no verified orphan to stop.')
            # Never unlink or replace the lock, even after confirmed process exit.
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield f.fileno()


def orphan_holder(proc, locked):
    status = (proc / 'status').read_text()
    if not re.search(r'^PPid:\s+1$', status, re.M) or not matching(proc, True):
        return False
    # A direct launch can also be reparented to init. Require evidence of the
    # inherited exclusive flock, not just a matching script or open file.
    for entry in (proc / 'fd').iterdir():
        if os.path.samestat(entry.stat(), locked):
            info = (proc / 'fdinfo' / entry.name).read_text()
            if re.search(r'^lock:\s+\d+: FLOCK\s+ADVISORY\s+WRITE\s', info, re.M):
                return True
    return False


def interrupt_orphan(locked):
    candidates = []
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            if proc.stat().st_uid == os.getuid() and orphan_holder(proc, locked):
                candidates.append(proc)
        except (FileNotFoundError, ProcessLookupError):
            continue
    if len(candidates) != 1:
        return False
    proc, = candidates
    fd = pidfd_call('open', int(proc.name))
    try:
        if not orphan_holder(proc, locked):
            return False
        print(f'Requesting graceful shutdown of orphan controller PID {proc.name}', file=sys.stderr, flush=True)
        pidfd_call('interrupt', fd)
        if not select.select([fd], [], [], 6)[0]:
            raise RuntimeError('Orphan did not exit; isolate actuator power. Lock retained; no forced kill.')
        return True
    finally:
        os.close(fd)


def matching(proc, robot):
    """Only interrupt recognized, unambiguous Python script invocations."""
    scripts = (HERE / 'slave.py', HERE / 'master.py') if robot else (UNO,)
    gui = UNO.with_name('servo-pot-gui.py')
    names = {p.name for p in (*scripts, gui)}
    python = r'python3?(?:\.\d+)?'
    try:
        argv = os.fsdecode((proc / 'cmdline').read_bytes()).rstrip('\0').split('\0')
    except PermissionError:
        try:
            comm = (proc / 'comm').read_text().strip()
        except PermissionError:
            return False
        if comm in names or re.fullmatch(python, comm):
            raise RuntimeError(f'Cannot verify controller command line for PID {proc.name}.')
        return False
    args = argv[1:]
    if args[:1] == ['-u']:
        args.pop(0)
    if not args or Path(args[0]).name not in names:
        return False
    try:
        script = Path(args.pop(0))
        if not script.is_absolute():
            script = (proc / 'cwd').resolve(strict=True) / script
        script = script.resolve(strict=True)
        if script not in (*scripts, gui):
            return False
        if (proc.stat().st_uid != os.getuid() or not re.fullmatch(python, Path(argv[0]).name)
                or not re.fullmatch(python, (proc / 'exe').resolve(strict=True).name)):
            raise RuntimeError(f'Ambiguous controller PID {proc.name}; inspect manually.')
    except OSError as exc:
        if not proc.exists():
            return False
        raise RuntimeError(f'Cannot verify controller identity for PID {proc.name}.') from exc
    if script == gui:
        raise RuntimeError(f'GUI PID {proc.name} is active; close it manually before motion control.')
    if script not in ((HERE / 'slave.py', HERE / 'master.py') if robot else (UNO,)):
        return False
    if args[:1] == ['--control']:
        return False
    # Refuse unknown modes rather than treating a coincidental path as ownership.
    opts = {}
    if robot and script.name == 'master.py' and args[-3:] == ['--confirm-secured-load-rs00', '--current', '5']:
        del args[-3:]
    elif robot and script.name == 'slave.py' and args[-1:] == ['--confirm-secured-load-rs00']:
        args.pop()
    while args:
        key = args.pop(0)
        if key in opts:
            raise RuntimeError(f'Ambiguous controller PID {proc.name}; inspect manually.')
        if key in ('--limited', '--discover-master', '--smooth-pitch', '--local-gui'):
            opts[key] = True
        elif key in ('--uno-port', '--host', '--udp-port', '--mega-port', '--pot-port', '--bind', '--udp-bind', '--motor-port') and args:
            opts[key] = args.pop(0)
        else:
            raise RuntimeError(f'Unrecognized controller mode PID {proc.name}; inspect manually.')
    if not robot:
        eligible = (set(opts) <= {'--host', '--uno-port', '--udp-port', '--local-gui'} and opts.get('--host') == HOST
                    and os.path.realpath(opts.get('--uno-port', '')) == os.path.realpath(ACM))
    else:
        common = {'--motor-port', '--mega-port', '--udp-port', '--smooth-pitch'}
        role = ((set(opts) <= common | {'--bind'} and opts.get('--bind', '0.0.0.0') == '0.0.0.0') if script.name == 'slave.py' else
                (set(opts) <= common | {'--pot-port', '--limited', '--discover-master', '--udp-bind'} and
                 opts.get('--limited') and opts.get('--discover-master') and opts.get('--udp-bind') == '0.0.0.0'))
        eligible = (role and not {'--pot-port', '--mega-port'} <= set(opts)
                    and os.path.realpath(opts.get('--mega-port', opts.get('--pot-port', ''))) == os.path.realpath(ACM)
                    and os.path.realpath(opts.get('--motor-port', CAN)) == os.path.realpath(CAN))
    if not eligible or opts.get('--udp-port', '45715') != '45715':
        raise RuntimeError(f'Controller PID {proc.name} has different role/devices; inspect manually.')
    return True


def pidfd_call(name, *args):
    # Python 3.8 on the robot can lack bindings even on a pidfd-capable kernel.
    if name == 'open' and hasattr(os, 'pidfd_open'):
        return os.pidfd_open(*args)
    if name == 'interrupt' and hasattr(signal, 'pidfd_send_signal'):
        return signal.pidfd_send_signal(args[0], signal.SIGINT)
    if os.uname().machine not in ('x86_64', 'aarch64', 'armv7l'):
        raise RuntimeError('No supported pidfd binding; stop the legacy controller manually.')
    libc = ctypes.CDLL(None, use_errno=True)
    result = (libc.syscall(434, args[0], 0) if name == 'open' else
              libc.syscall(424, args[0], int(signal.SIGINT), None, 0))
    if result < 0:
        err = ctypes.get_errno()
        raise OSError(err, 'pidfd operation failed: ' + os.strerror(err))
    return result


def check_visible_holders(proc, devs):
    """A visible holder vetoes startup; hidden fds are not evidence either way.

    The Uno sender also requests pyserial's advisory exclusive lock. Neither
    check rules out a hidden or later non-cooperating opener.
    """
    try:
        for item in (proc / 'fd').iterdir():
            try:
                target = os.readlink(item)
            except (PermissionError, FileNotFoundError, ProcessLookupError):
                continue
            if target in devs:
                raise RuntimeError(f'{target} held by PID {proc.name}; close its controller/GUI manually.')
    except (PermissionError, FileNotFoundError, ProcessLookupError):
        pass


def preflight(robot):
    devs = {os.path.realpath(p) for p in ((ACM, CAN) if robot else (ACM,))}
    for proc in Path('/proc').iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            if matching(proc, robot):
                if robot:
                    LATCH.touch()
                fd = pidfd_call('open', int(proc.name))
                try:
                    if not matching(proc, robot):
                        raise RuntimeError('Controller identity changed; refusing launch.')
                    pidfd_call('interrupt', fd)
                    if not select.select([fd], [], [], 6)[0]:
                        raise RuntimeError(f'PID {proc.name} did not stop; isolate power. No forced kill.')
                finally:
                    os.close(fd)
                continue
            check_visible_holders(proc, devs)
        except (FileNotFoundError, ProcessLookupError):
            continue
    if robot:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(('0.0.0.0', 45715))


def stop(child, motor=False):
    if child.poll() is not None:
        return
    os.killpg(child.pid, signal.SIGINT)
    try:
        child.wait(timeout=6)
    except sp.TimeoutExpired:
        if motor:
            raise RuntimeError('Robot did not exit; isolate power. Controller left locked, not killed.')
        child.kill()
        child.wait()


def parent_watch():
    # Supervisors are single-threaded. Install before exec and close the fork race.
    parent = os.getpid()
    libc = ctypes.CDLL(None)
    def install():
        if libc.prctl(1, signal.SIGINT, 0, 0, 0) or os.getppid() != parent:
            os._exit(1)
    return install


def remote(secured=False):
    with lock('robot') as fd:
        if os.path.lexists(LATCH):
            recover()
        else:
            preflight(True)
            if LATCH.exists():  # legacy controller interrupted during preflight
                recover()
            else:
                LATCH.touch(exist_ok=False)
        protocol = os.dup(1)
        try:
            env = dict(os.environ, MACHI_READY_FD=str(protocol), PATH=os.environ.get('PATH', '') + ':/snap/bin')
            profile = ['--confirm-secured-load-rs00'] if secured else []
            child = sp.Popen([sys.executable, '-u', str(HERE / 'slave.py'), '--mega-port', ACM, '--smooth-pitch'] + profile,
                             stdin=sp.DEVNULL, stdout=sys.stderr, pass_fds=(protocol, fd), env=env,
                             preexec_fn=parent_watch(), start_new_session=True)
        finally:
            os.close(protocol)
        try:
            last = time.monotonic()
            while child.poll() is None:
                if select.select([0], [], [], .25)[0]:
                    data = os.read(0, 4096)
                    if not data or data.strip(b'.'):
                        break
                    last = time.monotonic()
                    os.write(1, PULSE)
                    status = Path(f'/proc/{child.pid}/status').read_text()
                    if any(line.startswith(('State:\tT', 'State:\tt')) for line in status.splitlines()):
                        raise RuntimeError('Robot controller suspended; isolate actuator power')
                if time.monotonic() - last > 8:
                    raise RuntimeError('Master heartbeat lost')
            return child.returncode or 0
        finally:
            stop(child, motor=True)


def supervise(ssh, lockfd, area_clear=False):
    sender = None
    data = b''
    started = time.monotonic()
    last_reply = started
    pulse = 0
    phase = 'initial'
    try:
        while ssh.poll() is None:
            now = time.monotonic()
            if now - pulse >= 1:
                os.write(ssh.stdin.fileno(), b'.')
                pulse = now
            if sender is None and now - started > 240:
                raise RuntimeError('Timed out waiting for configured Mega')
            if now - last_reply > (12 if sender else 30):
                raise RuntimeError('Robot supervisor heartbeat lost; verify safe stop')
            if sender is not None and sender.poll() is not None:
                raise RuntimeError(f'Uno sender exited ({sender.returncode})')
            readable = select.select([0, ssh.stdout], [], [], .2)[0]
            if 0 in readable and not os.read(0, 4096):
                return 0
            if ssh.stdout in readable:
                chunk = os.read(ssh.stdout.fileno(), 256)
                if not chunk:
                    break
                data += chunk
                while b'\n' in data:
                    line, data = data.split(b'\n', 1)
                    if line + b'\n' == PULSE:
                        last_reply = now
                    elif line + b'\n' == RESTORE and phase == 'initial' and sender is None:
                        if data:
                            raise RuntimeError('Premature recovery frame')
                        if not area_clear:
                            confirm(line + b'\n')
                        os.write(ssh.stdin.fileno(), b'A')
                        phase = 'armed'
                        started = last_reply = time.monotonic()
                    elif line + b'\n' == READY and sender is None:
                        sender = sp.Popen([sys.executable, '-u', str(UNO), '--uno-port', ACM, '--host', HOST],
                                          stdin=sp.DEVNULL, start_new_session=True, pass_fds=(lockfd,), preexec_fn=parent_watch())
                    else:
                        raise RuntimeError('Unexpected SSH control output; refusing startup')
                if not any(frame.startswith(data) for frame in (READY, PULSE, RESTORE)):
                    raise RuntimeError('Unexpected SSH control output; refusing startup')
        raise RuntimeError('Remote session ended')
    finally:
        ssh.stdin.close()
        try:
            if sender is not None:
                stop(sender)
        finally:
            try:
                ssh.wait(timeout=10)
            except sp.TimeoutExpired:
                stop(ssh)
            ssh.stdout.close()


def signals():
    def interrupt(*_):
        raise KeyboardInterrupt
    for sig in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, interrupt)


def local_main(args):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--confirm-area-clear', action='store_true', help='Authorize arming for this launch without a second Enter prompt')
    parser.add_argument('--confirm-secured-load-rs00', action='store_true', help='Select the 5 A RS00 ceiling for a secured load')
    options = parser.parse_args(args)
    if options.confirm_area_clear and not os.isatty(0):
        parser.error('--confirm-area-clear requires an interactive operator terminal')
    signals()
    try:
        runtime = Path(os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}'))
        with lock('master') as fd, (runtime / 'machi-live-gui.lock').open('a') as gui:
            try:
                fcntl.flock(gui, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError('Live GUI launcher active; close it before starting control.')
            preflight(False)
            if sp.run(['bash', str(HERE / 'flash-uno.sh'), ACM]).returncode:
                raise RuntimeError('Local Uno flash failed; robot controller not started.')
            ssh = sp.Popen(['ssh', '-T', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes', '-oConnectTimeout=10',
                            '-oServerAliveInterval=3', '-oServerAliveCountMax=2', SSH, 'exec python3 -u ' + REMOTE + (' --confirm-secured-load-rs00' if options.confirm_secured_load_rs00 else '')],
                           stdin=sp.PIPE, stdout=sp.PIPE, start_new_session=True)
            os.set_blocking(ssh.stdin.fileno(), False)
            return supervise(ssh, fd, options.confirm_area_clear)
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == '__main__':
    signals()
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--confirm-secured-load-rs00', action='store_true')
    sys.exit(remote(parser.parse_args().confirm_secured_load_rs00))