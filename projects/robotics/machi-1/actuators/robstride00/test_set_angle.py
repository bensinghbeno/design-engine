import math
import unittest
from unittest.mock import Mock, call, patch

from set_angle import move


class AngleTests(unittest.TestCase):
    def test_absolute_and_relative_signed_motion(self):
        for requested, relative, target in [(95, False, 95), (-5, True, 85)]:
            link = Mock(last_feedback=(0., 0., 30.))
            positions = iter(map(math.radians, [90, 90, target, target, target]))
            link.read.side_effect = lambda reg: 48 if reg == 0x701C else next(positions)
            link.feedback.return_value = 2
            with patch('set_angle.time.sleep'):
                self.assertAlmostEqual(math.degrees(move(link, requested, relative)), target)
            first_speed = link.write.call_args_list[0].args[1]
            self.assertGreater(first_speed * (target - 90), 0)
            self.assertEqual(link.write.call_args_list[-1], call(0x700A, 0.))
            self.assertEqual(link.mock_calls[-1], call.stop())

    def test_excessive_move_never_enables(self):
        link = Mock()
        link.read.return_value = 0.
        with self.assertRaises(ValueError):
            move(link, 181)
        link.send.assert_not_called()

    def test_lost_feedback_attempts_stop(self):
        link = Mock()
        link.read.side_effect = [0., 48.]
        link.feedback.side_effect = TimeoutError('lost')
        with self.assertRaises(TimeoutError):
            move(link, 5)
        self.assertEqual(link.mock_calls[-1], call.stop())