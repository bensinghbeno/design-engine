import unittest
from unittest.mock import Mock, patch

import bridge


class BridgeTests(unittest.TestCase):
    def test_wait_for_five_consecutive_center_samples(self):
        readings = [200, 560, 560, 576, 545, 560, 570, 560, 575]
        with patch('bridge.sample', side_effect=readings) as sample, patch('bridge.time.sleep'), patch('builtins.print') as output:
            bridge.wait_for_center(Mock())
        self.assertEqual(sample.call_count, len(readings))
        self.assertIn('stable 0/5', output.call_args_list[3].args[0])
        self.assertIn('stable 5/5', output.call_args_list[-2].args[0])

    def test_tracking_speed_rpm(self):
        for rpm, expected in [(0, 0), (bridge.DEFAULT_RPM, .2), (10, 1.04719755), (20, 2.09439510)]:
            self.assertAlmostEqual(bridge.speed_limit(rpm), expected)
        for invalid in [-.01, 20.01, float('nan'), float('inf')]:
            with self.assertRaises(ValueError):
                bridge.speed_limit(invalid)

    def test_zero_rpm_never_enables(self):
        link = Mock()
        bridge.follow(Mock(), link, 135, 0)
        link.stop.assert_called_once_with()
        link.send.assert_not_called()

    def test_mapping(self):
        self.assertEqual([135 + bridge.offset(x, 135) for x in (0, 545, 560, 575, 1023)],
                 [0, 135, 135, 135, 270])
        self.assertEqual([bridge.offset(x, 15) for x in (0, 545, 560, 575, 1023)],
                         [-15, 0, 0, 0, 15])
        self.assertLess(bridge.offset(544, 15), 0)
        self.assertGreater(bridge.offset(576, 15), 0)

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
        for samples, armed in [([0], False), ([545, 552, 560, 569, 575, 1023, TimeoutError()], True)]:
            link = Mock(last_feedback=(0., 0., 25.))
            link.read.side_effect = lambda reg: 48 if reg == 0x701C else 0
            link.feedback.return_value = 2
            with patch('bridge.sample', side_effect=samples), patch('bridge.time.sleep'), self.assertRaises((RuntimeError, TimeoutError)):
                bridge.follow(Mock(), link, 15)
            self.assertEqual(link.send.called, armed)
            self.assertEqual(link.stop.call_count, 2)
            if armed:
                link.write.assert_called_once_with(0x700A, .2)