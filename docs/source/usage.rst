===========
Quick start
===========

Read registers
==============

.. code-block:: python

    from phox_modbus import modbus

    DEVICE = 1                                  # Modbus address of the device

    with modbus.Modbus(port="COM3") as link:    # On Linux: "/dev/ttyUSB0" for example
        try:
            values = link.read_registers(DEVICE, reg_addr=0, nb_reg=4)
            print(values)                       # List of 4 integers (0 to 65535)
        except modbus.ModbusError as exc:
            print(f"Modbus error: {exc}")

The port is closed at the end of the ``with`` block, even if an error occurs.

The link is opened at 19200 bauds with an even parity by default. Other settings can be given.
Without ``with``, the link shall be closed with ``link.close()``:

.. code-block:: python

    link = modbus.Modbus(port="COM3", baudrate=9600, parity="odd", timeout=0.5)

The next examples use this link.

The class and the exceptions can also be imported directly:

.. code-block:: python

    from phox_modbus import Modbus, ModbusError

Write registers
===============

.. warning::
    These requests modify the device. Check the addresses and the values
    in the documentation of your device before using them.

.. code-block:: python

    # One register
    link.write_register(DEVICE, reg_addr=10, value=1500)

    # Several consecutive registers: 10, 11 and 12
    link.write_registers(DEVICE, reg_addr=10, values=[1500, 200, 0])

    # One coil
    link.write_single_coil(DEVICE, coil_addr=3, state=True)

    # Some bits of a register: bit 0 is set to 1, bit 1 to 0, the others are not modified
    link.mask_write_register(DEVICE, reg_addr=10, and_mask=0xFFFC, or_mask=0x0001)

These functions return nothing. An exception is raised if the device does not confirm the request.

Not all the devices support the function 22 (mask write register).
Those that do not support it answer with an IllegalRequestError.

A request can be sent to all the devices of the bus at once, with the address 0 (broadcast).
It is available for the functions that write. No device answers, so the errors are not detected:

.. code-block:: python

    link.write_register(0, reg_addr=10, value=1500)

Handle the errors
=================

Catching ``ModbusError`` is enough for all the Modbus errors.
More specific exceptions tell what happened:

.. code-block:: python

    import serial

    try:
        value = link.read_register(DEVICE, reg_addr=0)
    except modbus.NoResponseError:
        print("No answer: check the wiring, the address, the baudrate and the parity")
    except modbus.InvalidResponseError as exc:
        print(f"Corrupted or unexpected answer: {exc}")
    except modbus.SlaveExceptionError as exc:
        print(f"The device refuses the request: {exc}")
    except serial.SerialException as exc:
        print(f"Serial port error: {exc}")

The attributes of the exception give the address of the device, the Modbus function and the exception code
sent by the device:

.. code-block:: python

    try:
        link.write_register(DEVICE, reg_addr=10, value=1500)
    except modbus.SlaveExceptionError as exc:
        if exc.exception_code == 6:
            print(f"Device {exc.device_addr} is busy, try again later")
        else:
            raise

A ``ValueError`` is raised, and nothing is sent, if an argument is out of range.

All the exceptions are described in :ref:`exceptions`.

Identify a device
=================

.. code-block:: python

    response = link.report_server_id(DEVICE)
    print(response.server_id, response.running)
    # b'\x0c' True

    print(link.read_device_id(DEVICE))
    # {'VendorName': 'PHOXENE', 'ProductCode': '...', 'MajorMinorRevision': '...'}

Read and clear the communication counters
=========================================

.. code-block:: python

    messages = link.diag_read(DEVICE, subfunction=11)       # Messages seen on the bus
    crc_errors = link.diag_read(DEVICE, subfunction=12)     # CRC errors
    print(messages, crc_errors)

    link.diag_read(DEVICE, subfunction=10)                  # Clear all the counters

Display the frames
==================

A function can be registered to receive the sent and received frames, for debugging:

.. code-block:: python

    def show(**kwargs):
        for name, content in kwargs.items():
            print(f"{name}: {content}")

    link.register_feedback_handler(show)
    link.read_register(DEVICE, reg_addr=0)
    # Sent: [1, 3, 0, 0, 0, 1, 132, 10]
    # Event: frame_ok
    # Received: [1, 3, 2, 0, 100, 185, 175]

.. warning::
    These frames are complete. If a key is sent to the device, do not write them in a file.

Send any frame
==============

.. versionadded:: 2.0

``exchange_frame`` sends a frame as it is and returns the response, without any check.
It allows to use a function that the driver does not know:

.. code-block:: python

    from phox_modbus import crc16

    frame = [DEVICE, 4, 0, 0, 0, 2]             # Function 04: read 2 input registers
    crc = crc16(frame)
    response = link.exchange_frame([*frame, crc & 0xFF, crc >> 8])
    if crc16(response) == 0:
        print(response)

Log the frames
==============

.. versionadded:: 1.3

The frames and the events are also sent to the standard ``logging`` module of Python, by the ``phox_modbus`` logger
at the DEBUG level. The keys are hidden. Nothing is displayed unless the logging is configured:

.. code-block:: python

    import logging

    logging.basicConfig(filename="modbus.log", format="%(asctime)s %(message)s")
    logging.getLogger("phox_modbus").setLevel(logging.DEBUG)

    link.read_register(DEVICE, reg_addr=0)
    # 2027-01-01 12:00:00,000 COM3 Sent: 01 03 00 00 00 01 84 0A
    # 2027-01-01 12:00:00,012 COM3 frame_ok: 01 03 02 00 64 B9 AF

If your application already displays the DEBUG messages of all the modules, the messages of the driver are hidden with
``logging.getLogger("phox_modbus").setLevel(logging.INFO)``.
