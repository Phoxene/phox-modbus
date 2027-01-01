========
Examples
========

Two example scripts are provided in the ``examples`` folder of the
`project <https://github.com/Phoxene/phox-modbus/tree/main/examples>`_.
They are not installed by pip. Both only read the device, at the Modbus address 1:

* ``simple_read.py`` reads the first four registers and displays the results.
* ``speed_test.py`` reads a register many times to evaluate the communication speed (serial link latency).
