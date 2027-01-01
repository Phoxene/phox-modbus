===========
phox-modbus
===========

Overview
========

This module is a Python driver for Modbus RTU on a serial port.

It has been developed as the Modbus layer for PHOXENE devices that
implement a serial Modbus communication.

It is released under the MIT License, see the LICENSE file for more details.

Copyright (c) 2023-2027 PHOXENE


Features
========
* Implemented Modbus functions:
    * Function 03 - Read holding registers
    * Function 05 - Force single coil
    * Function 06 - Preset single register
    * Function 08 - Subfunctions 0, 1, 2, 4, 10 to 18 and 20 - Diagnostics
    * Function 11 - Get comm event counter
    * Function 12 - Get comm event log
    * Function 16 - Write multiple registers
    * Function 17 - Report server ID
    * Function 22 - Mask write register
    * Function 43 - MEI 14 - Read device identification
* Fast reception mode: the length of the response is computed, instead of waiting for
  the Modbus receive timeout. A legacy mode, that waits for this timeout, is available.
* Hack tools, to test the response of a Modbus device to corrupted frames.
* Optional feedback of sent and received frames as well as Modbus events,
  mainly for debugging.
* The files in this package are 100% pure Python.

Requirements
============
* Python 3.9 or newer
* pySerial 3.5 or newer (installed with phox-modbus)
* Windows 10 or newer
* Debian 11 or newer

Installation
============
phox-modbus can be installed from PyPI:

.. code-block:: console

    pip install phox-modbus

On Debian 12 and newer, pip requires a virtual environment:

.. code-block:: console

    sudo apt install python3-venv
    python3 -m venv venv
    venv/bin/pip install phox-modbus

On Linux, the user shall be allowed to use the serial ports. On Debian, add them to the
``dialout`` group, then log in again:

.. code-block:: console

    sudo usermod -a -G dialout $USER

Developers may also be interested in the source archive, because it contains examples, tests and this documentation.
