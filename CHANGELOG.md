
## [2.0.0] - 2027-01-01
See the "From 1.3 to 2.0" page of the documentation. Reading and writing registers is not changed.
- **get_comm_event_counter, get_comm_event_log and report_server_id return an object instead of a dict:
  response.event_count instead of response["Event count"]**
- **report_server_id: server_id is always of type bytes, running is a bool**
- write_single_coil: the state is True or False. 'ON' and 'OFF' are still accepted
- **write_single_coil: 'KEY' and f_key are replaced by the send_key method (PHOXENE devices only)**
- **The hack argument is removed. The wrong requests are sent by the send_bad_request method, with query data only**
- **register_feedback_handler: regular names for the events (frame_ok, no_response, frame_length_error...)**
- exchange_frame: send any frame and return the response. crc16 is public
- read_device_id: accept a response split into several frames
- Fix the spelling of some error messages

## [1.3.0] - 2027-01-01
- ModbusError: add the device_addr, function and exception_code attributes
- Log the frames and the events with the standard logging module ("phox_modbus" logger, DEBUG level). The keys are hidden
- Modbus: can be used in a with statement, and by several threads
- Modbus: 'none' parity (with two stop bits)
- write_registers: accept the broadcast address (0)
- Broadcast: wait for the end of the frame, so that the next request is not mixed with it
- The class and the exceptions can be imported from the package: from phox_modbus import Modbus, ModbusError
- Type annotations are available for the applications (py.typed)
- **An unknown argument (a misspelled one for example) raises a TypeError. It was ignored**
- write_registers: an empty list raises a ValueError. The invalid request was sent to the device
- 'corrupt_crc' hack: fix an error when the CRC of the frame is 0xFFFF
- The internal function that handles the requests is split into smaller ones

## [1.2.3] - 2027-01-01
- Minor corrections
- Requires Python >= 3.9. Tested with Python 3.9 to 3.15
- Remove outdated logs and information from the modbus.py file
- Add the CONTRIBUTING.md file
- Add support for Modbus function 22 (Mask write register)
- Fix an incomplete frame issue that occurs with long frames in fast mode
- Fix the fallback to legacy mode for functions not supported in fast mode
- Fix the run indicator status decoding in report_server_id ("OFF" was not recognized)
- report_server_id: "Server ID" is an int when the device returns an 8-bit ID (still a str for historical firmwares)
- read_device_id: a truncated response raises InvalidResponseError instead of IndexError
- write_registers: a value out of range raises ValueError instead of UnboundLocalError
- timeout: a value set with the timeout property is now kept. It was replaced by the initial value at the next request
- open: when no port is given, the last port used (or the one given to the constructor) is opened again
- get_comm_event_counter, get_comm_event_log, report_server_id: a response with a wrong length raises InvalidResponseError
- read_device_id: a response with an unexpected MEI type raises InvalidResponseError instead of returning None
- force_listen_only: NoResponseError is no longer raised when the device does not answer, as the Modbus standard requires
- query_data: a missing value raises TypeError instead of a misleading ValueError
- bad_parity and bad_baudrate hacks: the initial setting is always restored, even if the request can not be sent
- Correct the text of some error messages
- modbus.__version__ is read from the installed package
- Documentation: add a quick start, correct the supported systems (Windows 10 and Debian 11 or newer) and the broadcast address
- Documentation: describe the timeout, mode and hack arguments, the feedback and the returned values
- Tests that need a device are skipped unless the PHOX_MODBUS_TEST_PORT environment variable is defined
- GitHub workflows: run the tests before each build, publish to TestPyPI only on request

## [1.2.2] - 2025-09-16
- Correct an issue with GitHub sigstore

## [1.2.1] - 2025-09-15
- Correct an issue with pypi publishing

## [1.2.0] - 2025-09-11
- Add a max_serial_latency parameter to the Modbus class. This parameter is intented to increase Modbus T1.5 and T3.5 parameters
-  when the client Modbus client serial latency can not comply with Modbus standard
- Add restart communication support (Modbus function 08 sub-function 01)
- Add return diag register support (Modbus function 08 sub-function 02)
- Add force listen only support (Modbus function 08 sub-function 04)
- Add clear overrun support (Modbus function 08 sub-function 20)

## [1.1.0]
- Fix a bug affecting query data diagnostic command
- Add "bad_parity" and "serial_overflow" hacks

## [1.0.1]
- Fix a bug where two consecutive request lead to reception error on a non-addressed device because the T3.5 modbus timing was not respected.
- Add T1.5 and T3.5 modbus timeouts updated accordingly to baudrate (1.5 x 11 x bit duration; 3.5 x 11 x bit duration). For baudrate > 19200bps, minimum T1.5 = 750µs and T3.5 = 1750µs are not respected in order not to slow down the communication at high baudrates


