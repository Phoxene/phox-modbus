=========
modbus.py
=========

Modbus class
============
.. autoclass:: phox_modbus.modbus.Modbus
    :members:
    :exclude-members: send_key
    :undoc-members:
    :show-inheritance:
    :member-order: bysource

CRC
===
.. autofunction:: phox_modbus.modbus.crc16

Responses
=========
.. autoclass:: phox_modbus.modbus.CommEventCounter
.. autoclass:: phox_modbus.modbus.CommEventLog
.. autoclass:: phox_modbus.modbus.ServerId

.. _exceptions:

Exceptions
==========

All the Modbus exceptions inherit from ``ModbusError``::

    OSError (also named IOError)
    |-- ModbusError
    |   |-- SlaveExceptionError             The device answers with an exception
    |   |   `-- IllegalRequestError         ... illegal function, address or value
    |   `-- MasterReportedError             The driver detects an error
    |       |-- NoResponseError
    |       `-- InvalidResponseError
    `-- serial.SerialException              Serial port errors, from pySerial
        |-- serial.PortNotOpenError
        `-- serial.SerialTimeoutException

.. autoclass:: phox_modbus.modbus.ModbusError
    :show-inheritance:
.. autoclass:: phox_modbus.modbus.SlaveExceptionError
    :show-inheritance:
.. autoclass:: phox_modbus.modbus.IllegalRequestError
    :show-inheritance:
.. autoclass:: phox_modbus.modbus.MasterReportedError
    :show-inheritance:
.. autoclass:: phox_modbus.modbus.NoResponseError
    :show-inheritance:
.. autoclass:: phox_modbus.modbus.InvalidResponseError
    :show-inheritance:

Exceptions raised by pySerial
-----------------------------
.. autoclass:: serial.SerialException
    :show-inheritance:
.. autoclass:: serial.PortNotOpenError
    :show-inheritance:
.. autoclass:: serial.SerialTimeoutException
    :show-inheritance:
