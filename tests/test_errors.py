# -*- coding: utf-8 -*-
""" Error handling tests. No serial port is required.

"""
import unittest

from phox_modbus import modbus

class FakeSerial:
    """Serial link that returns a given frame."""
    in_waiting = 0
    timeout = 0.1

    def __init__(self, frame):
        self.frame = bytes(frame)

    def read(self, size):
        data, self.frame = self.frame[:size], self.frame[size:]
        return data

    def reset_input_buffer(self):
        pass

    def write(self, data):
        pass

def link_with(frame):
    link = modbus.Modbus(port = None)
    link.serial_link = FakeSerial(frame)
    return link

def with_crc(frame):
    crc = modbus._crc16(frame)
    return frame + [crc & 0xFF, crc >> 8]

class TestErrors(unittest.TestCase):
    OBJECTS = [0, 3, *b"ABC", 1, 2, *b"DE"]
    FRAME = [1, 43, 14, 1, 1, 0, 0, 2, *OBJECTS]

    def test_device_id(self):
        found = link_with(with_crc(self.FRAME)).read_device_id(device_addr = 1)
        self.assertEqual(list(found.values()), ["ABC", "DE"])

    def test_truncated_device_id(self):
        frame = with_crc(self.FRAME)
        for size in range(1, len(frame)):
            with self.subTest(size = size), self.assertRaises(modbus.InvalidResponseError):
                link_with(frame[:size]).read_device_id(device_addr = 1)

    def test_inconsistent_device_id(self):
        """Correct CRC, but fewer objects than announced."""
        for size in (5, 6, 7, 8, 13):
            with self.subTest(size = size), self.assertRaises(modbus.InvalidResponseError):
                link_with(with_crc(self.FRAME[:size])).read_device_id(device_addr = 1)

    def test_write_value_out_of_range(self):
        for value in (-1, 0x10000):
            with self.assertRaises(ValueError) as caught:
                link_with([]).write_registers(device_addr = 1, reg_addr = 0, values = [0, value])
            self.assertIn("data[1]", str(caught.exception))

if __name__ == "__main__":
    unittest.main()
