# PHOXENE Modbus driver

![PyPI version](https://img.shields.io/pypi/v/phox_modbus.svg)
![python](https://img.shields.io/pypi/pyversions/phox_modbus.svg)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Documentation Status](https://readthedocs.org/projects/phox-modbus/badge/?version=main)](https://phox-modbus.readthedocs.io/)

![Phoxene Logo](https://www.phoxene.com/wp-content/uploads/2024/06/logo_phoxene_160x89.png)

This module is a Python driver for Modbus RTU on a serial port.

It has been developed as the Modbus layer for PHOXENE devices that
implement a serial Modbus communication.

It is mainly used by PHOXENE applications and device drivers.

# Installation
```shell
pip install phox-modbus
```

# Quick start
```python
from phox_modbus import modbus

DEVICE = 1                                  # Modbus address of the device

with modbus.Modbus(port="COM3") as link:    # On Linux: "/dev/ttyUSB0" for example
    try:
        values = link.read_registers(DEVICE, reg_addr=0, nb_reg=4)
        print(values)                       # List of 4 integers (0 to 65535)
    except modbus.ModbusError as exc:
        print(f"Modbus error: {exc}")
```

# Documentation
https://phox-modbus.readthedocs.io/en/main/

# Requirements
* Python 3.9 or newer
* pySerial 3.5 or newer (installed with phox-modbus)
* Windows 10 or newer, Debian 11 or newer

Tested with devices on Windows 10, Windows 11 and Debian 12.2

![Windows Logo](https://img.shields.io/badge/Windows-0078D6?style=for-the-badge&logo=windows&logoColor=white)
![Debian Logo](https://img.shields.io/badge/Debian-A81D33?style=for-the-badge&logo=debian&logoColor=white)

# Change log
https://github.com/Phoxene/phox-modbus/blob/main/CHANGELOG.md

# Licence
MIT License Copyright (c) 2023-2027 PHOXENE

See the [LICENSE](https://github.com/Phoxene/phox-modbus/blob/main/LICENSE) file

# Authors
Written by Aurélien PLANTIN <a.plantin@phoxene.com>