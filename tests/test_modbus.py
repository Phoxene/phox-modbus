# -*- coding: utf-8 -*-
""" Tests of the phox_modbus module that do not require any serial port.

"""
import unittest
from serial import PortNotOpenError

import phox_modbus.modbus as modbus                     # The module to be tested

class TestInternalFunctions(unittest.TestCase):
    def test_crc(self) -> None:
        # Simple crc computation result test
        self.assertEqual(modbus._crc16([1, 6, 0, 49, 0, 2]), 50265)
  
    def test_word2bytes(self) -> None:
        # Simple word2bytes result test
        self.assertEqual(modbus._word2bytes(0x4899), [0x48,0x99])

class TestWithNoCom(unittest.TestCase):
    def setUp(self):
        self.link = modbus.Modbus()

    def test_portnotopenerror(self) -> None:
        # Check that a read instruction without opening the port raises PortNotOpenError
        with self.assertRaises(PortNotOpenError):
            self.link.read_registers(device_addr = 1, reg_addr = 0, nb_reg = 1)

if __name__ == '__main__':
    unittest.main()
