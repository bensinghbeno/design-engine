"""Exercise the GUI callbacks without a display, serial device or SSH."""
import importlib.util
from concurrent.futures import Future
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location('gui', Path(__file__).with_name('servo-pot-gui.py'))
gui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gui)


class Var:
    def __init__(self, value=None): self.value = value
    def get(self): return self.value
    def set(self, value):
        self.value = value
        if hasattr(self, 'callback'): self.callback()
    def trace_add(self, _, callback): self.callback = callback


class GuiTests(unittest.TestCase):
    def test_udp_queue_delay_is_not_erased_by_read(self):
        import uno_udp as udp
        with patch.object(udp.socket, 'socket') as sock, patch.object(udp.time, 'time_ns', return_value=2_000_000_000), patch.object(udp.time, 'monotonic', return_value=100):
            receiver = udp.LocalReceiver(1, 'mock-wifi')
            def packet(seq, sec, ns):
                stamp = (udp.socket.SOL_SOCKET, receiver.timestamp_opt, udp.struct.pack('@ll', sec, ns))
                return f'MACHI1 {seq} A0=500'.encode(), [stamp], 0, None
            sock.return_value.recvmsg.side_effect = [packet(1, 1, 500_000_000), BlockingIOError(),
                                                      packet(2, 1, 990_000_000), BlockingIOError()]
            self.assertTrue(receiver.read(4096)); self.assertAlmostEqual(receiver.received_at, 99.5)
            self.assertTrue(receiver.read(4096)); self.assertAlmostEqual(receiver.received_at, 99.99)

    def test_absolute_preset_preserves_standalone_trim(self):
        import pot_centers as cal
        pots = {k:(lo+hi)//2 for k,(lo,hi) in cal.LIMITS.items()}
        angles = {k:v[1] for k,v in cal.AXES.items()}
        with TemporaryDirectory() as tmp, patch.object(cal, 'CONFIG', Path(tmp)/'test.json'):
            cal.save(pots, servos={**angles, 'RS00': -8})
            self.assertEqual(cal.load_gui_config()[1]['RS00'], 0)
            cal.save_gui(pots, servos={**angles, 'RS00': 9}, bands=cal.load_bands())
            cal.save(pots)
            self.assertEqual(cal.load_config()[1]['RS00'], -8)
            self.assertEqual(cal.load_gui_config()[1]['RS00'], 9)

    def exercise(self, remote=False, batch=False, error=False, jog=None, startup=None):
        def replace(name, **kwargs):
            p = patch.object(gui, name, **kwargs); self.addCleanup(p.stop); return p.start()
        tk, ttk = replace('tk'), replace('ttk')
        tk.StringVar = tk.IntVar = Var
        root = tk.Tk.return_value
        replace('Gauge'); replace('mega_candidates', return_value=['mock'])
        replace('serial'); preview = replace('Preview'); pool = replace('ThreadPoolExecutor').return_value
        pots = dict.fromkeys(gui.PINS, 512)
        angles = {k:a[1] for k,a in gui.AXES.items()}
        bands = dict.fromkeys(angles, '')
        if startup: angles['RS00'] = 7
        if startup == 'blocked': bands['RS00'] = '5-10'
        if startup == 'blocked_pwm': bands['D40'] = f"{angles['D40']}-{angles['D40']}"
        replace('load_gui_config', return_value=(pots, angles)); replace('load_bands', return_value=bands)
        slave = replace('slave_config', return_value=(pots, angles, bands)); save = replace('save_gui')
        future = pool.submit.return_value = Future()
        def button(text):
            return next(c.kwargs['command'] for c in ttk.Button.call_args_list if c.kwargs['text']==text)
        def interact():
            preview.assert_not_called()
            if startup:
                receiver = replace('LocalReceiver').return_value
                receiver.read.return_value = b'A0=500 A1=500 A2=500 A3=500 A4=500 A5=500 D2=1\n'
                clock = replace('monotonic', return_value=100)
                port = gui.serial.Serial.return_value
                def reply():
                    cmd = port.write.call_args.args[0].strip()
                    if cmd == b'V' and not any(c.args[0].startswith(b'U') for c in port.write.call_args_list):
                        clock.return_value += .25
                        return b''
                    if cmd.startswith(b'U'): return b'U'
                    if startup == 'legacy' and cmd == b'Q': return b''
                    if startup == 'bad_ack' and cmd.startswith(b'J'): return b'?'
                    return {b'V': b'PREVIEW1', b'Q': b'EXACTJ1'}.get(cmd, cmd)
                port.readline.side_effect = reply
                root.after_idle.call_args.args[0]()  # connect to mocks
                probe = root.after.call_args.args[1]
                # The first probe waits for a complete Uno frame.
                if startup == 'mode': button('Switch to manual mode')()
                probe(); pool.submit.assert_not_called()
                heartbeat = next(c.args[1] for c in root.after.call_args_list if c.args[1].__name__ == 'heartbeat')
                receiver.received_at = clock.return_value
                heartbeat(); probe()
                clock.return_value += .175
                heartbeat()  # Drain a delayed packet; the first V timed out.
                probe(); pool.submit.assert_not_called()
                receiver.received_at = clock.return_value
                heartbeat(); probe()  # UDP U/V handshake now succeeds.
                pool.submit.assert_not_called()
                if startup == 'release': button('Release servos')()
                if startup == 'edit': ttk.Entry.call_args_list[1].kwargs['textvariable'].set('12')
                if startup == 'mode': button('Switch to manual mode')()
                if startup == 'fault': receiver.read.side_effect = OSError('input fault')
                clock.return_value += .01
                heartbeat(); pool.submit.assert_not_called()  # queued pre-probe sample
                if startup == 'stale': clock.return_value += 6
                receiver.received_at = clock.return_value
                heartbeat()
                writes = lambda: [c.args[0].strip() for c in port.write.call_args_list]
                if startup in ('live', 'mode', 'bad_ack', 'mid_release'):
                    pool.submit.assert_called_once_with(preview.return_value.set_target, 7, '')
                    future.set_result(None)
                    next(c.args[1] for c in reversed(root.after.call_args_list) if c.args[1].__name__ == 'poll')()
                    expected = [f'J{k[1:]}{angles[k]:03d}'.encode() for k in gui.AXES if k != 'RS00']
                    for i in range(len(expected)+2):
                        if i == 1 and startup == 'mid_release': button('Release servos')()
                        heartbeat()
                    self.assertEqual([x for x in writes() if x.startswith(b'J')], expected if startup in ('live','mode') else expected[:1])
                    self.assertIn(b'H' if startup in ('live','mode') else b'X', writes())
                    button('Release servos')(); probe(); self.assertEqual(pool.submit.call_count, 1)
                else:
                    pool.submit.assert_not_called()
                    self.assertFalse(any(x.startswith(b'J') for x in writes()))
                return
            if not remote: button('Switch to manual mode')()
            entry = ttk.Entry.call_args_list[1].kwargs['textvariable']; entry.set('7')
            if jog:
                current = next(c.kwargs['textvariable'] for c in ttk.Entry.call_args_list if c.kwargs.get('state') == 'readonly')
                def poll(name):
                    next(c.args[1] for c in reversed(root.after.call_args_list) if c.args[1].__name__ == name)()
                button('+')()
                pool.submit.assert_called_once_with(gui.read_idle_encoder)
                future.set_running_or_notify_cancel()
                if jog == 'release': button('Release servos')()
                future.set_result(138 if jog == 'range' else 12.6)
                command = pool.submit.return_value = Future()
                poll('poll_read')
                if jog != 'accepted':
                    preview.assert_not_called(); self.assertEqual(pool.submit.call_count, 1)
                    if jog == 'release': self.assertEqual(current.get(), '—')
                    return
                pool.submit.assert_called_with(preview.return_value.set_target, 14, '')
                preview.return_value.heartbeat.return_value = 10.1
                command.set_result(None); poll('poll'); poll('heartbeat')
                self.assertEqual(current.get(), '10'); self.assertEqual(entry.get(), '14')
                entry.set('33'); button('−')()
                pool.submit.assert_called_with(preview.return_value.set_target, 13, '')
                button('Release servos')(); self.assertEqual(current.get(), '—')
                return
            button('Apply edits, capture pot neutrals and save' if batch else 'Apply')()
            if remote:
                preview.assert_not_called(); pool.submit.assert_not_called(); return
            pool.submit.assert_called_once_with(preview.return_value.set_target, 7, '')
            save.assert_not_called()
            callbacks = {c.args[1].__name__:c.args[1] for c in root.after.call_args_list}
            callbacks['heartbeat'](); preview.return_value.heartbeat.assert_called_once()
            if error: future.set_exception(RuntimeError('no ACK'))
            else: future.set_result(None)
            if batch: angles['RS00'] = 7  # mocked storage readback
            callbacks['poll']()
            if batch and not error: save.assert_called_once()
            else: save.assert_not_called()
        root.mainloop.side_effect = interact
        gui.run_gui(SimpleNamespace(slave='mock' if remote else None, udp_port=None if remote else 1, wifi=bool(startup), restore_rs00=startup != 'disabled', mega_port=None), None, Mock())
        if startup: return
        if not remote and jog not in ('release', 'range'): preview.return_value.release.assert_called_once_with(close=True)

    def test_measured_then_acknowledged_jog(self): self.exercise(jog='accepted')
    def test_release_discards_pending_read(self): self.exercise(jog='release')
    def test_jog_rejects_outside_encoder(self): self.exercise(jog='range')

    def test_row(self): self.exercise()
    def test_batch(self): self.exercise(batch=True)
    def test_failed_batch(self): self.exercise(batch=True,error=True)
    def test_remote(self): self.exercise(remote=True)

    def test_startup_ready_once(self): self.exercise(startup='live')
    def test_startup_legacy_firmware_never_moves(self): self.exercise(startup='legacy')
    def test_startup_pwm_blocked_before_can(self): self.exercise(startup='blocked_pwm')
    def test_startup_pwm_ack_failure(self): self.exercise(startup='bad_ack')
    def test_startup_release_during_pwm(self): self.exercise(startup='mid_release')
    def test_startup_release(self): self.exercise(startup='release')
    def test_startup_edit(self): self.exercise(startup='edit')
    def test_startup_mode(self): self.exercise(startup='mode')
    def test_startup_fault(self): self.exercise(startup='fault')
    def test_startup_blocked(self): self.exercise(startup='blocked')
    def test_startup_stale(self): self.exercise(startup='stale')
    def test_startup_opt_out(self): self.exercise(startup='disabled')