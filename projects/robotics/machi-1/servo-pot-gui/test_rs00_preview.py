import math
import os
import unittest
from threading import Event
from unittest.mock import patch

import rs00_preview as p


class WorkerTests(unittest.TestCase):
    def replace(self, *args, **kwargs):
        patcher = patch(*args, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def setUp(self):
        env = patch.dict(os.environ, RS00_MIN_DEG='-20', RS00_MAX_DEG='20')
        env.start()
        self.addCleanup(env.stop)
        self.port = self.replace('bridge.serial.Serial')
        self.link = self.replace('bridge.Link').return_value
        self.link.last_feedback = (0, 0, 25)
        self.link.feedback.return_value = 2
        self.reg = {0x701C: 36, 0x7019: 0}
        self.link.read.side_effect = self.reg.__getitem__
        self.link.write.side_effect = self.reg.__setitem__
        self.bands = self.replace('bridge.load_bands', return_value={'RS00': ''})
        self.worker = p.Preview()
        self.port.assert_not_called()

    def test_no_limits_needed(self):
        del os.environ['RS00_MIN_DEG'], os.environ['RS00_MAX_DEG']
        worker = p.Preview()
        try:
            worker.set_target(25, '0-20')
            self.assertGreater(self.reg[0x700A], 0)
        finally:
            worker.release()

    def test_partial_limits(self):
        del os.environ['RS00_MIN_DEG']
        with self.assertRaisesRegex(ValueError, 'verified'):
            p.Preview()

    def test_motion_and_release(self):
        self.addCleanup(self.worker.release)
        os.environ.pop('RS00_SECURED_4A', None)
        self.reg[0x7019] = math.radians(1.25)
        self.worker.set_target(10)
        self.link.checked_write.assert_any_call(0x7018, 1.0, 'f')
        self.assertTrue(self.port.call_args.kwargs['exclusive'])
        self.assertTrue(0 < self.reg[0x700A] <= .3)
        self.assertAlmostEqual(self.worker.heartbeat(), 1.25)
        self.worker.set_target(-5)
        self.assertLess(self.reg[0x700A], 0)
        self.worker.release()
        self.assertEqual(self.link.stop.call_count, 2)

    def test_idle_encoder_only_reads_position(self):
        from unittest.mock import call
        self.reg[0x7019] = math.radians(-18.4)
        self.assertAlmostEqual(p.read_idle_encoder(), -18.4)
        self.assertTrue(self.port.call_args.kwargs['exclusive'])
        self.assertEqual(self.link.method_calls, [call.read(0x7019)])

    def test_confirmed_four_amp_profile(self):
        with patch.dict(os.environ, RS00_SECURED_4A='1'):
            try:
                self.worker.set_target(10)
                self.link.checked_write.assert_any_call(0x7018, 4.0, 'f')
            finally:
                self.worker.release()

    def test_bad_readback(self):
        self.link.write.side_effect = lambda reg, value: self.reg.update({reg: 0})
        with self.assertRaisesRegex(RuntimeError, 'not confirmed'):
            self.worker.set_target(10)

    def test_outside_start(self):
        self.reg[0x7019] = math.radians(30)
        with self.assertRaisesRegex(RuntimeError, 'outside'):
            self.worker.set_target(0)
        self.link.send.assert_not_called()

    def test_crossing_band_allowed(self):
        self.bands.return_value = {'RS00': '3-4'}
        self.worker.set_target(10)
        self.worker.release()

    def test_blocked_target(self):
        self.bands.return_value = {'RS00': '3-4'}
        with self.assertRaisesRegex(RuntimeError, 'blocked'):
            self.worker.set_target(4)
        self.link.send.assert_not_called()

    def test_stale(self):
        self.replace('rs00_preview.LEASE', .06)
        self.worker.set_target(10)
        self.worker._thread.join(1)
        with self.assertRaisesRegex(RuntimeError, 'heartbeat'):
            self.worker.check()
        self.assertEqual(self.link.stop.call_count, 2)

    def test_unconfirmed_stop(self):
        self.link.stop.side_effect = [None, TimeoutError()]
        self.worker.set_target(5)
        with self.assertRaisesRegex(RuntimeError, 'STOP NOT CONFIRMED'):
            self.worker.release()

    def test_stalled_encoder(self):
        self.replace('bridge.PROGRESS_TIMEOUT_S', .01)
        self.worker.set_target(10)
        self.worker._thread.join(1)
        with self.assertRaisesRegex(RuntimeError, 'No encoder progress'):
            self.worker.check()
        self.assertEqual(self.link.stop.call_count, 2)

    def test_bounded_setup(self):
        gate = Event()
        self.replace('rs00_preview.ACK', .05)
        self.link.checked_write.side_effect = lambda *args: gate.wait(1)
        with self.assertRaisesRegex(RuntimeError, 'timed out'):
            self.worker.set_target(10)
        thread = self.worker._thread
        gate.set()
        thread.join(1)
        self.link.send.assert_not_called()