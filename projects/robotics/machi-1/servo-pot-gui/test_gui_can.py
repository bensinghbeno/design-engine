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
    def set(self, value): self.value = value
    def trace_add(self, *_): pass


class GuiTests(unittest.TestCase):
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

    def exercise(self, remote=False, batch=False, error=False, jog=None):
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
        replace('load_gui_config', return_value=(pots, angles)); replace('load_bands', return_value=bands)
        slave = replace('slave_config', return_value=(pots, angles, bands)); save = replace('save_gui')
        future = pool.submit.return_value = Future()
        def button(text):
            return next(c.kwargs['command'] for c in ttk.Button.call_args_list if c.kwargs['text']==text)
        def interact():
            preview.assert_not_called()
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
        gui.run_gui(SimpleNamespace(slave='mock' if remote else None, udp_port=None if remote else 1, wifi=False), None, Mock())
        if not remote and jog not in ('release', 'range'): preview.return_value.release.assert_called_once_with(close=True)

    def test_measured_then_acknowledged_jog(self): self.exercise(jog='accepted')
    def test_release_discards_pending_read(self): self.exercise(jog='release')
    def test_jog_rejects_outside_encoder(self): self.exercise(jog='range')

    def test_row(self): self.exercise()
    def test_batch(self): self.exercise(batch=True)
    def test_failed_batch(self): self.exercise(batch=True,error=True)
    def test_remote(self): self.exercise(remote=True)