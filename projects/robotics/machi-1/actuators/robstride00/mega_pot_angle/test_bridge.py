import unittest
from unittest.mock import Mock, patch

import bridge


class BridgeTests(unittest.TestCase):
    def test_smooth_trial_reduces_initial_step_and_reaches_endpoint(self):
        normal, gentle = bridge.PotFilter(500), bridge.PotFilter(500, True)
        for _ in range(2):
            a, b = normal.update(1023), gentle.update(1023)
        self.assertTrue(500 < b < a)
        for _ in range(40):
            b = gentle.update(1023)
        self.assertEqual(b, 1023)

    def test_pot_filter_rejects_spikes_and_tracks_sustained_motion(self):
        knob = bridge.PotFilter(500)
        for raw in [499, 501, 910, 500, 498, 502]:
            self.assertEqual(knob.update(raw), 500)
        ramp = [knob.update(1023) for _ in range(30)]
        self.assertEqual(ramp, sorted(ramp))
        self.assertLess(ramp[1], 1023)
        self.assertEqual(ramp[-1], 1023)
        for _ in range(30):
            value = knob.update(0)
        self.assertEqual(value, 0)

    def test_current_bounds(self):
        bridge.check_current(8, True)
        bridge.check_current(1, False)
        for amps, secured in [(1.01, False), (8.01, True), (0, True), (-1, True), (float('nan'), True), (float('inf'), True)]:
            with self.assertRaises(ValueError):
                bridge.check_current(amps, secured)

    def test_moving_knob_and_endpoint_braking(self):
        for direction in (-1, 1):
            error = direction * .1
            base = bridge.tracking_velocity(error)
            command = bridge.moving_command(error, 0., 2., direction, 1.)
            self.assertGreater(direction * command, abs(base))
            self.assertEqual(bridge.moving_command(error, 0., 2., 0., 1.), base)
            self.assertEqual(bridge.moving_command(error, direction * 2., 2., direction, 1.), 0.)

    def test_acceleration_units_and_bounds(self):
        self.assertEqual(bridge.acceleration_limit(), 1)
        self.assertEqual(bridge.acceleration_limit(angular=20), 20)
        self.assertEqual(bridge.acceleration_limit(angular=140), 140)
        self.assertEqual(bridge.acceleration_limit(linear=1, radius=.25), 4)
        self.assertEqual(bridge.acceleration_limit(linear=20, radius=.25), 20)
        for kwargs in [dict(angular=140.01), dict(angular=float('nan')), dict(linear=20),
                       dict(linear=21, radius=1), dict(linear=1, radius=0), dict(radius=1)]:
            with self.assertRaises(ValueError):
                bridge.acceleration_limit(**kwargs)

    def test_immediate_cap_braking_and_deadband(self):
        for direction in (-1, 1):
            self.assertAlmostEqual(bridge.tracking_velocity(direction * 500) * 60 / bridge.math.tau, direction * 150)
            far = direction * bridge.tracking_velocity(direction * .3)
            near = direction * bridge.tracking_velocity(direction * .05)
            self.assertTrue(0 < near < far)
            self.assertEqual(bridge.tracking_velocity(direction * bridge.ANGLE_TOL), 0)

    def test_wait_for_five_consecutive_center_samples(self):
        readings = [200, 484, 484, 505, 479, 484, 487, 484, 489]
        with patch('bridge.sample', side_effect=readings) as sample, patch('bridge.time.sleep'), patch('builtins.print') as output:
            bridge.wait_for_center(Mock())
        self.assertEqual(sample.call_count, len(readings))
        self.assertIn('stable 0/5', output.call_args_list[3].args[0])
        self.assertIn('stable 5/5', output.call_args_list[-2].args[0])

    def test_mapping(self):
        self.assertEqual([135 + bridge.offset(x, 135) for x in (0, 479, 484, 489, 1023)],
                 [0, 135, 135, 135, 270])
        self.assertEqual([bridge.offset(x, 15) for x in (0, 479, 484, 489, 1023)],
                         [-15, 0, 0, 0, 15])
        self.assertLess(bridge.offset(463, 15), 0)
        self.assertGreater(bridge.offset(505, 15), 0)

    @patch('bridge.secrets.token_hex', return_value='abcd1234')
    def test_samples(self, _):
        port = Mock()
        port.read_until.return_value = b'POT abcd1234 1023\r\n'
        self.assertEqual(bridge.sample(port), 1023)
        port.write.assert_called_once_with(b'?abcd1234\n')
        for reply in (b'', b'POT 00000000 512\n', b'POT abcd1234 1024\n', b'POT abcd1234 1'):
            port.read_until.return_value = reply
            with self.assertRaises(RuntimeError):
                bridge.sample(port)

    def test_arming_and_lost_pot(self):
        for samples, armed in [([0], False), ([479, 481, 484, 487, 489, 1023, TimeoutError()], True)]:
            link = Mock(last_feedback=(0., 0., 25.))
            link.read.side_effect = lambda reg: 48 if reg == 0x701C else 0
            link.feedback.return_value = 2
            with patch('bridge.sample', side_effect=samples), patch('bridge.time.sleep'), self.assertRaises((RuntimeError, TimeoutError)):
                trace = Mock()
                bridge.follow(Mock(), link, 15, trace=trace, current=2, secured=True)
            link.checked_write.assert_any_call(0x7018, 2, 'f')
            self.assertEqual(link.send.called, armed)
            self.assertEqual(link.stop.call_count, 2)
            if armed:
                expected = 0.0  # Isolated 1023 immediately after neutral is rejected.
                link.write.assert_called_once_with(0x700A, expected)
                trace.writerow.assert_called_once()
                row = trace.writerow.call_args.args[0]
                self.assertEqual(len(row), len(bridge.TRACE_FIELDS))
                self.assertEqual(list(row[:7]), sorted(row[:7]))
                self.assertEqual(row[7:], (1023, 0, 0, 0, expected, 1))