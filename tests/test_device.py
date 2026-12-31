# -*- coding: utf-8 -*-
""" Tests with a real PHOXENE device (address 1). They write in its registers.

They are skipped unless the serial port is given by an environment variable:
    PHOX_MODBUS_TEST_PORT = COM8
"""
import os
import unittest

import phox_modbus.modbus as modbus                     # The module to be tested
from phox_modbus.modbus import IllegalRequestError

COM_PORT = os.environ.get("PHOX_MODBUS_TEST_PORT")

@unittest.skipUnless(COM_PORT, "PHOX_MODBUS_TEST_PORT is not defined")
class TestWithCom(unittest.TestCase):
    def setUp(self):
        self.link = modbus.Modbus()
        self.link.open(port = COM_PORT)

    def tearDown(self):
        self.link.close()

    def test_single_write(self) -> None:
        # Read and write test reset_on_failure register
        self.link.write_register(device_addr = 1, reg_addr = 39, value = 879)
        self.assertEqual(self.link.read_register(device_addr = 1, reg_addr = 39), 879)

    def test_legacy_mode(self) -> None:
        # Query data in legacy mode
        self.assertEqual(self.link.query_data(device_addr = 1, value = 25639, mode = "legacy"), 25639)

    def test_not_allowed_broadcast(self) -> None:
        with self.assertRaises(ValueError): #Ajouter la vérification du text
            self.link.read_register(device_addr = 0, reg_addr = 0)

@unittest.skipUnless(COM_PORT, "PHOX_MODBUS_TEST_PORT is not defined")
class TestIllegalRequests(unittest.TestCase):
    def setUp(self):
        self.link = modbus.Modbus()
        self.link.open(port = COM_PORT)
    
    def tearDown(self):
        self.link.close()
    
    def test_illegal_address(self) -> None:
        # Try to read a register at an non-afffected Modbus register's address
        with self.assertRaises(IllegalRequestError):
            self.link.read_register(device_addr = 1, reg_addr = 0xF100) 
        # Try to read out of read only register's range
        # Read only registers are 72 registers from 256
        with self.assertRaises(IllegalRequestError):
            self.link.read_registers(device_addr = 1, reg_addr = 256, nb_reg = 73)
        # Try to write a read only register's address (status)
        with self.assertRaises(IllegalRequestError):
            self.link.write_register(device_addr = 1, reg_addr = 256, value = 0)
    
    def test_illegal_value(self) -> None:
        # Try to write modbus_addr_preset with value > 247
        with self.assertRaises(IllegalRequestError):
            self.link.write_register(device_addr = 1, reg_addr = 48, value = 248)

if __name__ == '__main__':
    unittest.main()
