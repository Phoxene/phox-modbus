===============
From 1.3 to 2.0
===============

Programs that only read and write registers do not need any change: ``read_register``, ``read_registers``,
``write_register``, ``write_registers`` and ``mask_write_register`` work as before, and so do the exceptions.

To stay with the version 1.3, install the driver with ``pip install "phox-modbus<2"``,
or write ``phox-modbus<2`` in your requirements.

Responses
=========

Three functions return an object instead of a dictionary:

.. list-table::
    :header-rows: 1

    * - 1.3
      - 2.0
    * - ``link.get_comm_event_counter(1)["Status"]``
      - ``link.get_comm_event_counter(1).status``
    * - ``link.get_comm_event_counter(1)["Event count"]``
      - ``link.get_comm_event_counter(1).event_count``
    * - ``link.get_comm_event_log(1)["Status"]``
      - ``link.get_comm_event_log(1).status``
    * - ``link.get_comm_event_log(1)["Event count"]``
      - ``link.get_comm_event_log(1).event_count``
    * - ``link.get_comm_event_log(1)["Message count"]``
      - ``link.get_comm_event_log(1).message_count``
    * - ``link.get_comm_event_log(1)["Events"]``
      - ``link.get_comm_event_log(1).events``
    * - ``link.report_server_id(1)["Server ID"]``
      - ``link.report_server_id(1).server_id``
    * - ``link.report_server_id(1)["Run indicator status"] == "ON"``
      - ``link.report_server_id(1).running``

``server_id`` is always of type ``bytes``. It was a text or a number, depending on the device:

.. code-block:: python

    server_id = link.report_server_id(1).server_id
    number = server_id[0]                   # Device that returns a number
    text = server_id.decode("latin-1")      # Device that returns a text

Coils
=====

The state is ``True`` or ``False``. ``"ON"`` and ``"OFF"`` are still accepted:

.. code-block:: python

    link.write_single_coil(1, coil_addr=3, state=True)

The state ``"KEY"`` and the ``f_key`` argument are removed. The error message tells what to use instead.

Wrong requests
==============

The ``hack`` argument, that sends a wrong request in order to test a device, is replaced by a method.
It always sends a query data, so it can not modify the device:

.. code-block:: python

    # 1.3
    try:
        link.query_data(1, value=0x5354, hack="corrupt_crc")
    except modbus.NoResponseError:
        print("The device ignores the wrong request")

    # 2.0
    if not link.send_bad_request(1, "corrupt_crc"):
        print("The device ignores the wrong request")

Feedback events
===============

The events given to the function registered with ``register_feedback_handler`` have new names:

.. list-table::
    :header-rows: 1

    * - 1.3
      - 2.0
    * - ``Frame_OK``
      - ``frame_ok``
    * - ``Modbus Exception``
      - ``modbus_exception``
    * - ``No_response``
      - ``no_response``
    * - ``CRC_error``
      - ``crc_error``
    * - ``Frame_lenght_error``
      - ``frame_length_error``
    * - ``Unexpected_content``
      - ``unexpected_content``
    * - ``A T1.5 timeout occured before receiving all expected data``
      - ``t15_timeout``
    * - ``Extra data received before T3.5 timeout``
      - ``extra_data``
    * - ``Extra 0xFF byte error``
      - ``extra_ff_byte``
    * - ``Received frame can't be decoded in fast mode, turn to legacy mode``
      - ``legacy_mode_used``

The names of the arguments (``Sent``, ``Event`` and ``Received``) are not changed.

The spelling of some error messages is fixed ("length" instead of "lenght"). Use the type of the exception
and its ``exception_code`` attribute rather than its text.

Internal functions
==================

The functions whose name starts with an underscore can change at any time. Two of them have a public replacement:

* ``modbus._crc16`` is now ``modbus.crc16``.
* ``link._send_frame`` and ``link._receive_frame`` are replaced by ``link.exchange_frame``.
