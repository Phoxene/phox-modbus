# -*- coding: utf-8 -*-
""" Error handling tests. No serial port is required.

"""
import gc
import re
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import serial

from phox_modbus import modbus

class FakeSerial:
    """Serial link that returns a given frame."""
    port = "COM_TEST"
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
    crc = modbus.crc16(frame)
    return frame + [crc & 0xFF, crc >> 8]

class TestResponses(unittest.TestCase):
    """Correct CRC but inconsistent content: always an InvalidResponseError."""
    def test_refused(self):
        for name, frame in (("get_comm_event_counter", [1, 11, 0]), ("get_comm_event_counter", [1, 11, 0, 0, 0, 1, 0]),
                            ("get_comm_event_log", [1, 12, 0]), ("get_comm_event_log", [1, 12, 2, 0, 0]),
                            ("get_comm_event_log", [1, 12, 8, 0, 0, 0, 1, 0, 2]),
                            ("report_server_id", [1, 17, 0]), ("report_server_id", [1, 17, 4, 65, 0xFF]),
                            ("read_device_id", [1, 43, 13, 0, 0])):
            for mode in ("fast", "legacy"):
                with self.subTest(name = name, frame = frame, mode = mode):
                    with self.assertRaises(modbus.InvalidResponseError):
                        getattr(link_with(with_crc(frame)), name)(1, mode = mode)

    def test_accepted(self):
        for name, frame, expected in (
                ("get_comm_event_counter", [1, 11, 0, 0, 1, 2], modbus.CommEventCounter(0, 258)),
                ("get_comm_event_log", [1, 12, 8, 0, 0, 0, 1, 0, 2, 64, 4],
                 modbus.CommEventLog(0, 1, 2, [64, 4])),
                ("get_comm_event_log", [1, 12, 6, 0, 0, 0, 1, 0, 2],
                 modbus.CommEventLog(0, 1, 2, [])),
                ("report_server_id", [1, 17, 4, *b"Sx4", 0xFF], modbus.ServerId(b"Sx4", True)),
                ("report_server_id", [1, 17, 2, 7, 0], modbus.ServerId(b"\x07", False))):
            with self.subTest(name = name, frame = frame):
                self.assertEqual(getattr(link_with(with_crc(frame)), name)(1), expected)

    def test_messages(self):
        for frame, text in (([2, 6, 0, 0, 0, 1], "does not match. Expected: 1, Received: 2"),
                            ([1, 6, 0, 0, 0, 1, 9], "Frame length error: 9 bytes received")):
            with self.assertRaises(modbus.InvalidResponseError) as caught:
                link = link_with([])
                link.serial_link = BufferedSerial(with_crc(frame))
                link.write_register(1, 0, 1, mode = "legacy")
            self.assertIn(text, str(caught.exception))
            self.assertIsNone(caught.exception.errno)

    def test_error_attributes(self):
        """The errors give the address, the function and the exception code of the device."""
        for code in range(1, 13):
            kind = modbus.IllegalRequestError if code <= 3 else modbus.SlaveExceptionError
            with self.subTest(code = code), self.assertRaises(kind) as caught:
                link_with(with_crc([7, 0x83, code])).read_register(7, 0)
            self.assertEqual((caught.exception.device_addr, caught.exception.function, caught.exception.exception_code),
                             (7, 3, code))
        self.assertIn("12: Illegal exception code", str(caught.exception))
        for frame, kind in (([], modbus.NoResponseError), ([7, 3, 2, 0, 1, 0, 0], modbus.InvalidResponseError)):
            with self.assertRaises(kind) as caught:
                link_with(frame).read_register(7, 0)
            self.assertEqual((caught.exception.device_addr, caught.exception.function, caught.exception.exception_code),
                             (7, 3, None))
        self.assertIsNone(modbus.ModbusError("text").function)

    def test_force_listen_only(self):
        """No response is the normal case, the other errors are still reported."""
        for mode in ("fast", "legacy"):
            with self.subTest(mode = mode):
                self.assertIsNone(link_with([]).force_listen_only(1, mode = mode))
                # Device that answers anyway
                self.assertIsNone(link_with(with_crc([1, 8, 0, 4, 0, 0])).force_listen_only(1))
                with self.assertRaises(modbus.IllegalRequestError):
                    link_with(with_crc([1, 0x88, 1])).force_listen_only(1, mode = mode)
                with self.assertRaises(modbus.InvalidResponseError):
                    link_with([1, 0x88, 1, 0, 0]).force_listen_only(1, mode = mode)
        # The other diagnostic requests still report the absence of response
        with self.assertRaises(modbus.NoResponseError):
            link_with([]).restart_communication(1)

class TestLog(unittest.TestCase):
    KEY = 0x5AC3        # Not a real key

    def log_of(self, link, function, *args, **kwargs):
        with self.assertLogs("phox_modbus", "DEBUG") as logs:
            try:
                getattr(link, function)(*args, **kwargs)
            except modbus.ModbusError:
                pass
        return [record.getMessage() for record in logs.records]

    def test_frames(self):
        link = link_with([1, 3, 2, 0, 100, 185, 175])
        self.assertEqual(self.log_of(link, "read_register", 1, 0),
                         ["COM_TEST Sent: 01 03 00 00 00 01 84 0A", "COM_TEST frame_ok: 01 03 02 00 64 B9 AF"])
        self.assertEqual(self.log_of(link_with([]), "read_register", 1, 0)[1], "COM_TEST no_response")
        for state, value in ((True, "FF 00"), (False, "00 00"), ("ON", "FF 00"), ("OFF", "00 00")):
            self.assertIn(value, self.log_of(link_with([]), "write_single_coil", 1, 0, state)[0])

    def test_key_is_hidden(self):
        echo = with_crc([1, 5, 0, 0, self.KEY >> 8, self.KEY & 0xFF])
        secrets = [f"{byte:02X}" for byte in (self.KEY >> 8, self.KEY & 0xFF, echo[6], echo[7])]
        for answer in (echo, echo[:7], echo[1:], echo[3:], echo + [0xFF], [9] + echo):
            for mode in ("fast", "legacy"):
                link = link_with([])
                link.serial_link = BufferedSerial(answer)
                text = " ".join(self.log_of(link, "send_key", 1, 0, self.KEY, mode = mode))
                with self.subTest(answer = answer, mode = mode):
                    self.assertIn("hidden", text)
                    self.assertFalse(set(secrets) & set(text.replace(":", " ").split()), text)
        # The refusal of the device is visible, and so are the next frames
        link = link_with(with_crc([1, 0x85, 3]))
        self.assertIn("01 85 03", self.log_of(link, "send_key", 1, 0, self.KEY)[1])
        link.serial_link = FakeSerial([1, 3, 2, 0, 100, 185, 175])
        self.assertIn("01 03 02 00 64", self.log_of(link, "read_register", 1, 0)[1])

    def test_events_are_documented(self):
        source = Path(modbus.__file__).read_text(encoding = "utf8")
        used = set(re.findall(r"Event = [\"'](.*?)[\"']", source))
        table = modbus.Modbus.register_feedback_handler.__doc__.split("====\n")[2]
        self.assertEqual({line.split()[0] for line in table.splitlines() if line.strip(" =")}, used)

    def test_feedback(self):
        received = []
        link = link_with([1, 3, 2, 0, 100, 185, 175])
        link.register_feedback_handler(lambda **items: received.append(items))
        link.read_register(1, 0)
        self.assertEqual(received, [{"Sent": [1, 3, 0, 0, 0, 1, 132, 10]},
                                    {"Event": "frame_ok", "Received": [1, 3, 2, 0, 100, 185, 175]}])

class BufferedSerial(FakeSerial):
    """All the frame is already received."""
    in_waiting = property(lambda self: len(self.frame))

class TestSettings(unittest.TestCase):
    ANSWER = with_crc([1, 6, 0, 0, 0, 1])

    def test_timeout(self):
        link = link_with(3 * self.ANSWER)
        link.timeout = 0.5
        link.write_register(1, 0, 1)
        self.assertEqual((link.timeout, link.serial_link.timeout), (0.5, 0.5))
        link.write_register(1, 0, 1, timeout = 2)       # For this request only
        self.assertEqual((link.timeout, link.serial_link.timeout), (0.5, 2))
        link.write_register(1, 0, 1, timeout = None)
        self.assertEqual(link.serial_link.timeout, 0.5)
        with self.assertRaises(ValueError):
            link.timeout = "1"
        self.assertEqual(link.timeout, 0.5)

    def test_parity(self):
        for parity, expected in (("even", ("E", 1)), ("odd", ("O", 1)), ("none", ("N", 2))):
            link = modbus.Modbus(parity = parity)
            self.assertEqual((link.parity, link.serial_link.parity, link.serial_link.stopbits), (parity, *expected))
        for parity in ("none", "odd", "none", "even"):
            link.parity = parity
            self.assertEqual(link.serial_link.stopbits, 2 if parity == "none" else 1)
        with self.assertRaises(ValueError):
            link.parity = "N"
        self.assertEqual(link.parity, "even")

    def test_broadcast(self):
        """No response is read. The next request waits for the end of the frame."""
        for name, args in (("write_single_coil", (0, "ON")), ("write_register", (0, 1)),
                           ("write_registers", (0, [1, 2, 3])), ("mask_write_register", (0, 1, 1))):
            link, sent = link_with([]), []
            link.register_feedback_handler(lambda **items: sent.append(items))
            with self.subTest(name = name), mock.patch("time.sleep") as sleep:
                self.assertIsNone(getattr(link, name)(0, *args))
                self.assertEqual([list(items) for items in sent], [["Sent"]])
                self.assertEqual(sent[0]["Sent"][0], 0)
                self.assertAlmostEqual(sleep.call_args[0][0], (len(sent[0]["Sent"]) + 3.5) * 11 / 19200)
        for name, args in (("read_registers", (0, 1)), ("query_data", (1,)), ("report_server_id", ())):
            with self.subTest(name = name), self.assertRaises(ValueError):
                getattr(link_with([]), name)(0, *args)

    def test_corrupt_crc(self):
        """The wrong CRC is always sent, even if the right one is the highest."""
        for crc, expected in ((0x1234, [0x35, 0x12]), (0xFFFF, [0, 0])):
            with self.subTest(crc = crc), mock.patch.object(modbus, "crc16", return_value = crc):
                self.assertEqual(modbus._add_crc([1, 17], "corrupt_crc"), [1, 17, *expected])

    def test_import_from_package(self):
        import phox_modbus
        for name in phox_modbus.__all__:
            self.assertIs(getattr(phox_modbus, name), getattr(modbus, name))

    def test_open_again(self):
        link = modbus.Modbus()
        with mock.patch.object(serial.Serial, "open", autospec = True) as opened:
            link.open("COM_A")
            link.close()
            link.open()
            self.assertEqual((opened.call_count, link.serial_link.port), (2, "COM_A"))
            link.open("COM_B")
            self.assertEqual(link.serial_link.port, "COM_B")
        with self.assertRaises(serial.SerialException):
            modbus.Modbus().open()

    def test_bad_requests_restore_settings(self):
        for parity in ("even", "odd", "none"):
            for hack in ("bad_parity", "bad_baudrate"):
                for failure in (None, serial.SerialException("port lost")):
                    with self.subTest(parity = parity, hack = hack, failure = failure):
                        link = modbus.Modbus(parity = parity, baudrate = 19200)
                        used = []
                        def send(data):
                            used.append((link.parity, link.baudrate))
                            raise failure or modbus.InvalidResponseError()
                        with mock.patch.object(link, "_send_frame", send), self.assertRaises(IOError):
                            link.send_bad_request(1, hack)
                        self.assertNotEqual(used, [(parity, 19200)])
                        self.assertEqual((link.parity, link.baudrate), (parity, 19200))
                        self.assertIsInstance(link.baudrate, int)

    def test_query_data_without_value(self):
        with self.assertRaises(TypeError):
            link_with([]).query_data(1)

    def test_version(self):
        self.assertIsInstance(modbus.__version__, str)

class TestSharing(unittest.TestCase):
    def test_with(self):
        gc.collect()        # The links of the other tests shall not be closed during this one
        with mock.patch.object(serial.Serial, "open", autospec = True) as opened, \
             mock.patch.object(serial.Serial, "close", autospec = True) as closed:
            with modbus.Modbus() as link:               # No port: nothing to open
                self.assertEqual(opened.call_count, 0)
                link.open("COM_A")
            self.assertEqual((opened.call_count, closed.call_count), (1, 1))
            with link as same:                          # Opened again on the same port
                self.assertIs(same, link)
            self.assertEqual((opened.call_count, closed.call_count), (2, 2))
            with self.assertRaises(ZeroDivisionError):
                with link:
                    1 / 0
            self.assertEqual(closed.call_count, 3)

    def test_threads(self):
        """Each thread receives the response to its own request."""
        class Device(FakeSerial):
            def write(self, data):
                self.frame = bytes(with_crc([data[0], 3, 2, data[2], data[3]]))
                time.sleep(0.0005)                      # Gives the other threads a chance to interfere

        link = link_with([])
        link.serial_link = Device([])
        errors = []
        def work(device_addr):
            try:
                for reg_addr in range(device_addr * 256, device_addr * 256 + 10):
                    value = link.read_register(device_addr, reg_addr)
                    if value != reg_addr:
                        errors.append((reg_addr, value))
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target = work, args = (addr,)) for addr in range(1, 9)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(errors, [])

    def test_request_in_feedback(self):
        """A feedback handler can use the link, and the link is released after an error."""
        link = link_with(2 * [1, 3, 2, 0, 100, 185, 175])
        values = []
        def handler(**items):
            if "Received" in items and not values:
                values.append(None)
                values.append(link.read_register(1, 0))
        link.register_feedback_handler(handler)
        self.assertEqual(link.read_register(1, 0), 100)
        self.assertEqual(values, [None, 100])
        with self.assertRaises(modbus.NoResponseError):
            link.read_register(1, 0)
        free = []
        thread = threading.Thread(target = lambda: free.append(link._lock.acquire(timeout = 1)))
        thread.start()
        thread.join()
        self.assertEqual(free, [True])

class TestArguments(unittest.TestCase):
    """Nothing is sent if an argument is wrong."""
    METHODS = {"read_registers": (1, 0, 1), "read_register": (1, 0), "write_single_coil": (1, 0, True), "send_key": (1, 0, 0x1234),
               "write_register": (1, 0, 1), "mask_write_register": (1, 0, 1, 1), "query_data": (1, 1), "send_bad_request": (1, "corrupt_crc"),
               "restart_communication": (1,), "return_diag_register": (1,), "force_listen_only": (1,),
               "diag_read": (1, 11), "clear_overrun": (1,), "write_registers": (1, 0, [1]), "read_device_id": (1,),
               "get_comm_event_log": (1,), "get_comm_event_counter": (1,), "report_server_id": (1,)}

    def setUp(self):
        self.link = link_with([])
        self.sent = []
        self.link.register_feedback_handler(lambda **items: self.sent.append(items["Sent"]) if "Sent" in items else None)

    def test_all_the_methods_are_tested(self):
        others = {"open", "close", "register_feedback_handler", "exchange_frame"}
        public = {name for name, item in vars(modbus.Modbus).items() if callable(item) and not name.startswith("_")}
        self.assertEqual(public - others, set(self.METHODS))

    def test_unknown_argument(self):
        for name, args in self.METHODS.items():
            with self.subTest(name = name), self.assertRaises(TypeError) as caught:
                getattr(self.link, name)(*args, timeuot = 1)
            self.assertIn("timeuot", str(caught.exception))
        self.assertEqual(self.sent, [])

    def test_wrong_option(self):
        for name, args in self.METHODS.items():
            for option in ({"mode": "slow"}, {"timeout": "1"}):
                with self.subTest(name = name, option = option), self.assertRaises(ValueError):
                    getattr(self.link, name)(*args, **option)
        self.assertEqual(self.sent, [])

    def test_options_are_used(self):
        """The timeout and the mode reach the request."""
        for name, args in self.METHODS.items():
            with self.subTest(name = name), mock.patch.object(self.link, "_receive_frame", side_effect = modbus.InvalidResponseError) as received:
                with self.assertRaises(modbus.InvalidResponseError):
                    getattr(self.link, name)(*args, timeout = 3, mode = "legacy")
                received.assert_called_once_with("legacy")
                self.assertEqual(self.link.serial_link.timeout, 3)

    def test_former_hack(self):
        for name in self.METHODS.keys() - {"send_key", "send_bad_request"}:
            with self.subTest(name = name), self.assertRaises(TypeError) as caught:
                getattr(self.link, name)(*self.METHODS[name], hack = "corrupt_crc")
            self.assertIn("send_bad_request", str(caught.exception))
        self.assertEqual(self.sent, [])

    def test_bad_request(self):
        """The request is always a query data, that is wrong as requested."""
        right = with_crc([1, 8, 0, 0, 0x53, 0x54])
        expected = {"corrupt_crc": right[:6] + [right[6] + 1, right[7]], "add_one_byte": with_crc(right[:6] + [0x55]),
                    "add_two_bytes": with_crc(right[:6] + [0x55, 0x56]), "miss_one_byte": with_crc(right[:5]),
                    "bad_parity": right, "bad_baudrate": right, "serial_overflow": right + 260 * [0xFF]}
        self.assertEqual(set(expected), set(modbus.HACKS))
        for error, frame in expected.items():
            with self.subTest(error = error), mock.patch.object(self.link, "serial_link", FakeSerial([])) as port:
                port.baudrate = 19200
                self.assertIs(self.link.send_bad_request(1, error), False)
                self.assertEqual(self.sent.pop(), frame)
                port.frame = bytes(right)
                self.assertIs(self.link.send_bad_request(1, error), True)
                port.frame = bytes(with_crc([1, 0x88, 3]))
                with self.assertRaises(modbus.IllegalRequestError):
                    self.link.send_bad_request(1, error)
                self.sent.clear()
        for error in (None, "", "other"):
            with self.subTest(error = error), self.assertRaises(ValueError):
                self.link.send_bad_request(1, error)
        self.assertEqual(self.sent, [])

    def test_coil_state(self):
        for state in (2, None, "on", "True", ""):
            with self.subTest(state = state), self.assertRaises(ValueError):
                self.link.write_single_coil(1, 0, state)
        self.assertEqual(self.sent, [])

    def test_key(self):
        """A wrong key is refused, and never displayed."""
        for key in (None, "23235", 70123, -23235, 1.5):
            with self.subTest(key = key), self.assertRaises(ValueError) as caught:
                self.link.send_key(1, 0, key)
            self.assertNotIn(str(key).strip("-"), str(caught.exception))
        for args, kwargs in (((1, 0, "KEY", 23235), {}), ((1, 0, "KEY"), {"f_key": 23235}), ((1, 0), {"state": "KEY"}),
                             ((1, 0, "ON"), {"f_key": 23235})):
            with self.subTest(args = args, kwargs = kwargs), self.assertRaises(TypeError) as caught:
                self.link.write_single_coil(*args, **kwargs)
            self.assertIn("send_key", str(caught.exception))
            self.assertNotIn("23235", str(caught.exception))
        self.assertEqual(self.sent, [])
        with self.assertRaises(modbus.NoResponseError):
            self.link.send_key(1, 2, 0x1234)
        self.assertEqual(self.sent[0][:6], [1, 5, 0, 2, 0x12, 0x34])

    def test_empty_list(self):
        with self.assertRaises(ValueError):
            self.link.write_registers(1, 0, [])
        self.assertEqual(self.sent, [])

class TestRawFrames(unittest.TestCase):
    def setUp(self):
        self.link, self.items = link_with([]), []
        self.link.register_feedback_handler(lambda **items: self.items.append(items))

    def test_exchange(self):
        """The frames are not checked, even if they are wrong."""
        for mode in ("fast", "legacy"):
            for answer in ([1, 3, 2, 0, 100, 185, 175], [1, 3, 2, 0, 100, 0, 0], with_crc([1, 0xC1, 1]), with_crc([9, 65, 1, 2, 3])):
                self.link.serial_link = BufferedSerial(answer)
                self.items.clear()
                with self.subTest(mode = mode, answer = answer):
                    self.assertEqual(self.link.exchange_frame(bytes([1, 65, 7]), mode = mode, timeout = 2), answer)
                    self.assertEqual(self.link.serial_link.timeout, 2)
                    self.assertEqual(self.items[0], {"Sent": [1, 65, 7]})
                    self.assertEqual(self.items[-1], {"Event": "raw_response", "Received": answer})

    def test_no_response(self):
        with self.assertRaises(modbus.NoResponseError):
            self.link.exchange_frame([1, 65, 7])
        self.assertEqual(self.link.serial_link.timeout, 0.1)
        self.link.serial_link = FakeSerial([1, 2])
        with self.assertRaises(modbus.InvalidResponseError):
            self.link.exchange_frame([1, 65, 7])
        with mock.patch("time.sleep") as sleep:
            self.assertIsNone(self.link.exchange_frame([0, 65, 7]))
        self.assertEqual(sleep.call_count, 1)

    def test_arguments(self):
        for frame, options in (([], {}), ([1, 256], {}), ([-1], {}), ([1, 2], {"mode": "slow"}), ([1, 2], {"timeout": "1"})):
            with self.subTest(frame = frame, options = options), self.assertRaises(ValueError):
                self.link.exchange_frame(frame, **options)
        self.assertEqual(self.items, [])

    def test_key_is_hidden(self):
        frame = with_crc([1, 5, 0, 0, 0x5A, 0xC3])
        self.link.serial_link = BufferedSerial(frame)
        with self.assertLogs("phox_modbus", "DEBUG") as logs:
            self.link.exchange_frame(frame)
        self.assertNotIn("5A", "".join(logs.output))

class TestErrors(unittest.TestCase):
    OBJECTS = [0, 3, *b"ABC", 1, 2, *b"DE"]
    FRAME = [1, 43, 14, 1, 1, 0, 0, 2, *OBJECTS]

    def test_device_id(self):
        found = link_with(with_crc(self.FRAME)).read_device_id(device_addr = 1)
        self.assertEqual(list(found.values()), ["ABC", "DE"])

    def test_device_id_in_several_frames(self):
        def part(more, next_id, *objects, idcode = 2):
            data = [byte for number, text in objects for byte in (number, len(text), *text)]
            return with_crc([1, 43, 14, idcode, 2, more, next_id, len(objects), *data])
        first, second = part(0xFF, 2, (0, b"ABC"), (1, b"DE")), part(0xFF, 0x80, (2, b"1.0"))
        last = part(0, 0, (0x80, b"xy"))
        link, sent = link_with(first + second + last), []
        link.register_feedback_handler(lambda **items: sent.append(items["Sent"]) if "Sent" in items else None)
        self.assertEqual(link.read_device_id(1, idcode = 2),
                         {"VendorName": "ABC", "ProductCode": "DE", "MajorMinorRevision": "1.0", 0x80: [*b"xy"]})
        self.assertEqual([frame[:5] for frame in sent], [[1, 43, 14, 2, 0], [1, 43, 14, 2, 2], [1, 43, 14, 2, 0x80]])
        # A specific object is requested alone
        self.assertEqual(link_with(part(0xFF, 2, (1, b"DE"), idcode = 4)).read_device_id(1, 4, 1), {"ProductCode": "DE"})
        for name, frames in (("same part again", first + first), ("next before the last", part(0xFF, 1, (0, b"A"), (1, b"B"))),
                             ("no object", part(0xFF, 2)), ("next without more", part(0, 2, (0, b"A")))):
            with self.subTest(name = name), self.assertRaises(modbus.InvalidResponseError) as caught:
                link_with(frames).read_device_id(1, idcode = 2)
            self.assertEqual((caught.exception.device_addr, caught.exception.function), (1, 43))
        with self.assertRaises(modbus.NoResponseError):
            link_with(first).read_device_id(1, idcode = 2)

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
