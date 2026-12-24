import subprocess
import runpy
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import control_session as c


class SessionTests(unittest.TestCase):
    def test_keyring_needs_no_identity_lookup_or_readable_fds(self):
        proc = Path('/proc/1271')
        with patch.object(Path, 'iterdir', side_effect=[[proc], PermissionError()]), \
             patch.object(Path, 'read_bytes', return_value=b'/usr/bin/gnome-keyring-daemon\0--daemonize\0'), \
             patch.object(Path, 'resolve', side_effect=AssertionError), patch.object(c, 'pidfd_call') as signal:
            c.preflight(False)
            signal.assert_not_called()

    def test_hidden_fd_does_not_mask_visible_holder(self):
        with patch.object(Path, 'iterdir', return_value=[1, 2]), \
             patch.object(c.os, 'readlink', side_effect=[PermissionError(), c.ACM]), \
             self.assertRaisesRegex(RuntimeError, 'held by PID 1271'):
            c.check_visible_holders(Path('/proc/1271'), {c.ACM})

    def test_unreadable_sender_exe_rejected_without_signal(self):
        cmd = f'python3\0{c.UNO}\0--host\0{c.HOST}\0--uno-port\0{c.ACM}\0'
        with tempfile.TemporaryDirectory() as d:
            proc = Path(d) / '1271'
            proc.mkdir()
            (proc / 'cmdline').write_bytes(cmd.encode())
            with patch.object(Path, 'iterdir', return_value=[proc]), \
                 patch.object(Path, 'resolve', side_effect=[c.UNO, PermissionError()]), \
                 patch.object(c, 'pidfd_call') as signal, self.assertRaisesRegex(RuntimeError, 'identity'):
                c.preflight(False)
            signal.assert_not_called()

    def test_sender_requests_exclusive_without_fallback(self):
        serial = Mock()
        serial.Serial.side_effect = OSError('busy')
        with patch.dict(c.sys.modules, serial=serial), patch.object(c.sys, 'argv', [str(c.UNO), '--uno-port', c.ACM]), \
             patch.object(c.socket, 'socket', side_effect=AssertionError), self.assertRaises(SystemExit) as exit:
            runpy.run_path(str(c.UNO), run_name='__main__')
        self.assertEqual(exit.exception.code, 1)
        serial.Serial.assert_called_once_with(c.ACM, 115200, timeout=.4, exclusive=True)

    def drive(self, chunks):
        ssh = Mock()
        ssh.poll.return_value = None
        sender = Mock()
        sender.poll.return_value = None
        with patch.object(c.select, 'select', return_value=([ssh.stdout], [], [])), patch.object(c.os, 'write'), \
             patch.object(c.os, 'read', side_effect=chunks), patch.object(c.sp, 'Popen', return_value=sender) as launch, \
             patch.object(c, 'stop') as stop:
            with self.assertRaises(RuntimeError):
                c.supervise(ssh, 42)
            ssh.stdin.close.assert_called_once()
            ssh.wait.assert_called_once()
            return launch.call_count, stop.call_count

    def test_fragmented_ready_then_disconnect(self):
        self.assertEqual(self.drive([c.PULSE + c.READY[:4], c.READY[4:], b'']), (1, 1))

    def test_startup_text_is_not_readiness(self):
        self.assertEqual(self.drive([b'Flashing READY\n']), (0, 0))

    def test_loss_before_ready(self):
        self.assertEqual(self.drive([c.PULSE, b'']), (0, 0))

    def test_recovery_frames_gate_sender(self):
        with patch.object(c, 'confirm') as confirm:
            self.assertEqual(self.drive([b'MACHI/1 ISOLATE\n', c.READY]), (0, 0))
            confirm.assert_not_called()
            self.assertEqual(self.drive([c.RESTORE[:5], c.RESTORE[5:], c.READY, b'']), (1, 1))
            confirm.assert_called_once_with(c.RESTORE)

    def test_no_escalation_for_frozen_motor(self):
        child = Mock(pid=123)
        child.poll.return_value = None
        child.wait.side_effect = subprocess.TimeoutExpired('controller', 6)
        with patch.object(c.os, 'killpg') as sig, self.assertRaises(RuntimeError):
            c.stop(child, motor=True)
        sig.assert_called_once_with(123, c.signal.SIGINT)
        child.kill.assert_not_called()

    def test_role_lock_cannot_be_taken_twice(self):
        with tempfile.TemporaryDirectory() as d, patch.object(c, 'STATE', Path(d)), c.lock('robot'):
            with self.assertRaises(RuntimeError), c.lock('robot'):
                self.fail('second launch acquired the role lock')

    def test_execed_slave_identity_and_device_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            proc = Path(d)
            (proc / 'exe').symlink_to(c.sys.executable)
            (proc / 'cwd').symlink_to(c.HERE)
            cmd = b'python3\0-u\0master.py\0--limited\0--udp-bind\x000.0.0.0\0--discover-master\0--mega-port\0/dev/ttyACM0\0'
            (proc / 'cmdline').write_bytes(cmd)
            self.assertTrue(c.matching(proc, True))
            (proc / 'cmdline').write_bytes(cmd.replace(b'ttyACM0', b'ttyACM1'))
            with self.assertRaises(RuntimeError):
                c.matching(proc, True)
            (proc / 'cwd').unlink()
            (proc / 'cwd').symlink_to(proc)
            (proc / 'master.py').touch()
            self.assertFalse(c.matching(proc, True))

    def test_interrupt_before_ready_closes_lease(self):
        ssh = Mock()
        ssh.poll.return_value = None
        with patch.object(c.os, 'write'), patch.object(c.select, 'select', side_effect=KeyboardInterrupt), \
             patch.object(c.sp, 'Popen') as launch, self.assertRaises(KeyboardInterrupt):
            c.supervise(ssh, 42)
        launch.assert_not_called()
        ssh.stdin.close.assert_called_once()
        ssh.wait.assert_called_once()

    def test_sender_failure_closes_lease(self):
        ssh = Mock()
        ssh.poll.return_value = None
        sender = Mock(returncode=1)
        sender.poll.return_value = 1
        with patch.object(c.os, 'write'), patch.object(c.select, 'select', return_value=([ssh.stdout], [], [])), \
             patch.object(c.os, 'read', return_value=c.READY), patch.object(c.sp, 'Popen', return_value=sender), \
             self.assertRaisesRegex(RuntimeError, 'Uno sender exited'):
            c.supervise(ssh, 42)
        ssh.stdin.close.assert_called_once()
        ssh.wait.assert_called_once()

    def test_remote_failure_keeps_restart_interlock(self):
        child = Mock(returncode=1)
        child.poll.return_value = 1
        with tempfile.TemporaryDirectory() as d, patch.object(c, 'STATE', Path(d)), \
             patch.object(c, 'LATCH', Path(d) / 'latch'), patch.object(c, 'preflight'), \
             patch.object(c.sp, 'Popen', return_value=child) as launch:
            self.assertEqual(c.remote(), 1)
            self.assertIn('/snap/bin', launch.call_args.kwargs['env']['PATH'].split(':'))
            with patch.object(c, 'recovery_check'), patch.object(c.os, 'write'), patch.object(c.os, 'read', return_value=b''), self.assertRaisesRegex(RuntimeError, 'not acknowledged'):
                c.remote()
            launch.assert_called_once()

    def test_locked_recovery_order_and_rollover(self):
        with tempfile.TemporaryDirectory() as d, patch.object(c, 'LATCH', Path(d) / 'marker'):
            c.LATCH.touch()
            old = c.LATCH.stat()
            events = []
            with patch.object(c, 'request', side_effect=lambda frame, _: events.append(frame)), \
                 patch.object(c, 'recovery_check', side_effect=lambda: events.append('check')):
                c.recover()
            self.assertEqual(events, ['check', c.RESTORE, 'check'])
            self.assertFalse(c.os.path.samestat(old, c.LATCH.stat()))

    def test_changed_marker_and_failed_probe_do_not_launch(self):
        for replace in (False, True):
            with tempfile.TemporaryDirectory() as d, patch.object(c, 'STATE', Path(d)), \
                 patch.object(c, 'LATCH', Path(d) / 'marker'), patch.object(c, 'request') as prompt, \
                 patch.object(c.sp, 'Popen') as launch, patch.object(c, 'preflight') as legacy:
                c.LATCH.write_text('old')
                def check():
                    if not replace:
                        raise RuntimeError('busy')
                    c.LATCH.unlink()
                    c.LATCH.write_text('new')
                with patch.object(c, 'recovery_check', side_effect=check), self.assertRaises(RuntimeError):
                    c.remote()
                self.assertEqual(c.LATCH.read_text(), 'new' if replace else 'old')
                self.assertEqual(prompt.call_count, 1 if replace else 0)
                launch.assert_not_called()
                legacy.assert_not_called()

    def test_noninteractive_or_eof_cannot_authorize(self):
        for tty in (False, True):
            with patch.object(c.os, 'isatty', return_value=tty), patch.object(c.termios, 'tcflush'), \
                 patch.object(c.os, 'read', return_value=b''), self.assertRaises(RuntimeError):
                c.confirm(c.RESTORE)

    def test_pid_reuse_does_not_signal(self):
        with patch.object(Path, 'iterdir', return_value=[Path('/proc/123')]), \
             patch.object(c, 'matching', side_effect=[True, False]), patch.object(c.os, 'close'), \
             patch.object(c, 'pidfd_call', return_value=99) as pidfd, self.assertRaisesRegex(RuntimeError, 'identity changed'):
            c.preflight(False)
        pidfd.assert_called_once_with('open', 123)