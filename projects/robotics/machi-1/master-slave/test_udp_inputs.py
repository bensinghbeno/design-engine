import socket
import unittest
from unittest.mock import Mock, patch
from udp_inputs import UdpInputs


class UdpTest(unittest.TestCase):
    def test_order_mapping_and_stale_stop(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as rx, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
            rx.bind(('127.0.0.1', 0)); rx.setblocking(False)
            mega = Mock(); mega.read_until.return_value = b'U\r\n'
            bridge = UdpInputs(rx, '127.0.0.1', mega)
            line = b'MACHI1 42 A0=1 A1=2 A2=3 A3=4 A4=5 A5=6 D2=1'
            for packet in (line, line.replace(b'42', b'41'), line.replace(b'A0=1', b'A0=1024')):
                tx.sendto(packet, rx.getsockname())
                bridge.refresh()
            mega.write.assert_called_once_with(b'U0001000200030004000500061\n')
            with patch('udp_inputs.time.monotonic', return_value=bridge.received+2.99):
                self.assertTrue(bridge.refresh())
            with patch('udp_inputs.time.monotonic', return_value=bridge.received+3.0):
                with self.assertRaises(RuntimeError): bridge.write(b'R')
            self.assertEqual(mega.write.call_count, 1)