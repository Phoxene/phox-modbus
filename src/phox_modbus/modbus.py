# -*- coding: utf-8 -*-
""" Python driver for Modbus RTU on serial port.

Usage:
    This driver has been developed as the Modbus layer for
    PHOXENE devices that implement a serial Modbus communication.
    
    It is mainly used by PHOXENE applications and device drivers.

Modbus protocol violations:
    - By default, the driver uses frame length prediction instead of the T1.5 timeout.
        -> can be skipped by adding kwarg mode = "legacy" to the modbus requests.
    - If some extra data is received during the T3.5 timeout:
        - the timeout is restarted
        - a feedback event is generated
        - the frame is processed while the Modbus protocol says it shall not be.


Exceptions handling:
    Functions involving serial communication can raise the following exceptions:
        serial.SerialException(IOError): 
                Base class for serial port related exceptions
        serial.SerialTimeoutException(SerialException):
                Write timeout
        serial.PortNotOpenError(SerialException): 
                Port is not open

    ModbusError(IOError) is the base exception for:
        SlaveExceptionError(ModbusError):
                Exceptions that the Modbus device reports.
        IllegalRequestError(SlaveExceptionError):
                The slave has received an illegal request.
        
        MasterReportedError(ModbusError):
                Exceptions that are detected by the master.
        NoResponseError(MasterReportedError):
                No response from the slave.
        InvalidResponseError(MasterReportedError):
                The response does not fulfill the Modbus standard.
"""

import functools
import logging
import threading
import time
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from typing import Any, Callable, Iterable, List, Optional, Sequence, Union

import serial

try:
    __version__ = version("phox-modbus")
except PackageNotFoundError:        # Sources used without installation, or frozen application
    __version__ = "unknown"

# Silent unless the application configures the logging of "phox_modbus" (or of all the modules)
logger = logging.getLogger("phox_modbus")
logger.addHandler(logging.NullHandler())

exceptions_dict = {
    1 : "Illegal function",
    2 : "Illegal address",
    3 : "Illegal data value",
    4 : "Device failure",
    5 : "Acknowledge",
    6 : "Busy",
    7 : "Negative ack",
    8 : "Memory parity error",
    9 : "Gateway path unavailable",
    10: "Gateway target device failed to respond"
 }

parity_dict = {'odd' : serial.PARITY_ODD, 'even' : serial.PARITY_EVEN, 'none' : serial.PARITY_NONE}

objects_id_dict = {
    0 : "VendorName",
    1 : "ProductCode",
    2 : "MajorMinorRevision",
    3 : "VendorUrl",
    4 : "ProductName",
    5 : "ModelName",
    6 : "UserApplicationName"
}

def _word2bytes(value: int) -> list:
    """Split a word into a list of bytes, big endian.
    
    Args:
        value: 16bits word.

    Returns:
        list (int): list of two bytes, msb first.
    """
    return([value >> 8, value & 0xFF])

def crc16(frame: Iterable[int]) -> int:
    """Compute the Modbus CRC16 of a frame.

    The low byte is sent first: ``[*frame, crc & 0xFF, crc >> 8]``.
    The CRC16 of a frame that includes its right CRC is 0.

    :param frame: Bytes of the frame.

    :returns: CRC16 value.
    :rtype: int
    """
    POLYNOME = 0xA001
    crc = 0xFFFF
    for word in frame:
        crc ^= word
        for j in range(0, 8):
            parity = crc
            crc >>= 1
            if parity % 2:crc ^= POLYNOME
    return(crc)

def _is_key_request(frame: list) -> bool:
    """Function 05 with a value that is neither ON nor OFF: the value is a key."""
    return len(frame) >= 2 and frame[1] == 5 and list(frame[4:6]) not in ([0xFF, 0x00], [0x00, 0x00])

def _hex(frame: list) -> str:
    return " ".join(f"{byte:02X}" for byte in frame)

class ModbusError(IOError):
    """Exception raised in case of Modbus communication error.

    :ivar device_addr: Modbus address given in the request, or None if unknown (int or None).
    :ivar function: Modbus function of the request, or None if unknown (int or None).
    :ivar exception_code: Exception code sent by the device, or None if the error
                          is not an exception sent by the device (int or None).

    .. versionadded:: 1.3
        device_addr, function and exception_code.
    """
    device_addr: Optional[int] = None
    function: Optional[int] = None
    exception_code: Optional[int] = None

class SlaveExceptionError(ModbusError):
    """Exceptions that the Modbus device reports."""

class IllegalRequestError(SlaveExceptionError):
    """The slave has received an illegal request.
    
    Can be "Illegal function", "Illegal address" or "Illegal data value"
    """

class MasterReportedError(ModbusError):
    """Exceptions that are detected by the master."""

class NoResponseError(MasterReportedError):
    """No response from the slave."""

class InvalidResponseError(MasterReportedError):
    """The response does not fulfill the Modbus standard."""

@dataclass(frozen = True)
class CommEventCounter:
    """Response of :meth:`Modbus.get_comm_event_counter`.

    :ivar status: Status word. 0xFFFF if the device is still processing a command, 0 otherwise.
    :ivar event_count: Number of requests completed successfully.
    """
    status: int
    event_count: int

@dataclass(frozen = True)
class CommEventLog:
    """Response of :meth:`Modbus.get_comm_event_log`.

    :ivar status: Status word. 0xFFFF if the device is still processing a command, 0 otherwise.
    :ivar event_count: Number of requests completed successfully.
    :ivar message_count: Number of messages processed.
    :ivar events: Event bytes (64 at most), the most recent one first.
    """
    status: int
    event_count: int
    message_count: int
    events: List[int]

@dataclass(frozen = True)
class ServerId:
    """Response of :meth:`Modbus.report_server_id`.

    :ivar server_id: Identifier of the device. Its content depends on the device:
                     a text (``server_id.decode("ascii")``) or a number (``server_id[0]``) for example.
    :ivar running: True if the run indicator status is ON.
    """
    server_id: bytes
    running: bool

BROADCAST_ADDR = 0
MODBUS_ADDR_RANGE = range(0, 247 + 1)
REG_ADDR_RANGE = range(0, 0xFFFF + 1)
DATA_RANGE = range(0, 0xFFFF + 1)
# Maximum number of registers that can be written in a single operation
MAX_WRITE_LENGTH = 123
# Number of registers that can be read in a single operation
NB_REG_READ_RANGE = range(1, 125 + 1)
# Modbus functions that can be sent to all the devices
BROADCAST_FUNCTIONS = [5, 6, 16, 22]
HACKS = ['bad_parity', 'bad_baudrate', 'serial_overflow', 'corrupt_crc', 'add_one_byte',
         'add_two_bytes', 'miss_one_byte']

def _check_mode(mode: str) -> None:
    if mode not in ['legacy', 'fast']:
        raise ValueError(f"Unsupported value {mode} for mode parameter")

def _check_request(device_addr: int, instr: int, mode: str, hack: Optional[str], args: dict) -> None:
    """Raise a ValueError if an argument of the request is out of range."""
    if device_addr not in MODBUS_ADDR_RANGE:
        raise ValueError("Modbus address shall be in [0..247]")
    if device_addr == BROADCAST_ADDR and instr not in BROADCAST_FUNCTIONS:
        raise ValueError(f"Unsupported Modbus instruction {instr} in broadcast")
    _check_mode(mode)
    if hack is not None and hack not in HACKS:
        raise ValueError(f"Unsupported value {hack} for hack parameter")
    if 'reg_addr' in args and args['reg_addr'] not in REG_ADDR_RANGE:
        raise ValueError(f"reg_addr {args['reg_addr']} is not in {REG_ADDR_RANGE}")
    if 'nb_reg' in args and args['nb_reg'] not in NB_REG_READ_RANGE:
        raise ValueError(f"quantity of registers {args['nb_reg']} is not in  {NB_REG_READ_RANGE}")
    for name in ('value', 'and_mask', 'or_mask'):
        if name in args and args[name] not in DATA_RANGE:
            raise ValueError(f"Value {args[name]} is not in {DATA_RANGE}")
    if 'data' in args:
        _check_data(args['data'])

def _check_data(data) -> None:
    """Raise a ValueError if the value, or one of the values, can not be written."""
    if data is None:
        raise ValueError("data = None")
    if isinstance(data, int):
        if data not in DATA_RANGE:
            raise ValueError(f"data = {data} is not in {DATA_RANGE}")
        return
    if len(data) == 0:
        raise ValueError("No value to write")
    if len(data) > MAX_WRITE_LENGTH:
        raise ValueError(f"Data length > {MAX_WRITE_LENGTH}")
    for i, word in enumerate(data):
        if word not in DATA_RANGE:
            raise ValueError(f"data[{i}] = {word} that is not in {DATA_RANGE}")

def _request_data(instr: int, args: dict) -> List[int]:
    """Return the bytes of the request that are between the function code and the CRC."""
    # 3: Read holding registers / 4: Read input registers
    if instr in [3, 4]:
        return [*_word2bytes(args['reg_addr']), *_word2bytes(args['nb_reg'])]
    # 5: Force single coil / 6: Preset single register
    if instr in [5, 6]:
        return [*_word2bytes(args['reg_addr']), *_word2bytes(args['data'])]
    # 8: Diagnostics
    if instr == 8:
        subfunction = args['subfunction']
        # Subfunction 0: Query data
        if subfunction == 0:
            value = args['value']
        # Subfunction 1: Restart communication option
        # Subfunction 2: Return diagnostic register
        # Subfunction 4: Force listen only mode
        # Subfunction 10: Clear counters and Diagnostic registers
        # Subfunctions 11 to 18: Return a message counter
        # Subfunction 20: Clear overrun counter and flag
        elif subfunction in [1, 2, 4, 10, 20, *range(11, 19)]:
            value = 0
        else:
            raise ValueError(f"Unsupported subfunction {subfunction}")
        return [*_word2bytes(subfunction), *_word2bytes(value)]
    # 11: Get comm event count / 12: Get comm event log / 17: Report slave ID
    if instr in [11, 12, 17]:
        return []
    # 16: Write registers
    if instr == 16:
        data = args['data']
        # Address, quantity of registers, byte count, values
        content = [*_word2bytes(args['reg_addr']), *_word2bytes(len(data)), 2 * len(data)]
        for value in data:
            content.extend(_word2bytes(value))
        return content
    # 22: Mask write register
    if instr == 22:
        return [*_word2bytes(args['reg_addr']), *_word2bytes(args['and_mask']), *_word2bytes(args['or_mask'])]
    # 43: Read device identification
    if instr == 43:
        return [args['mei_type'], args['idcode'], args['object_id']]
    raise ValueError(f"Unsupported instruction: {instr}")

def _add_crc(frame: List[int], hack: Optional[str] = None) -> List[int]:
    """Return the frame with its CRC. A hack makes it wrong on purpose, to test a device."""
    if hack == 'add_one_byte':
        frame = [*frame, 0x55]
    elif hack == 'add_two_bytes':
        frame = [*frame, 0x55, 0x56]
    elif hack == 'miss_one_byte':
        frame = frame[:-1]
    crc = crc16(frame)
    if hack == 'corrupt_crc':
        crc = (crc + 1) & 0xFFFF
    frame = [*frame, crc & 0x00FF, crc >> 8]
    if hack == 'serial_overflow':
        frame.extend([0xFF] * 260)
    return frame


class Modbus:
    """Modbus class:
    Open a serial based Modbus link.
    Give standard methods for Modbus functions.

    The link can be used in a ``with`` statement, that closes it at the end.

    The same link can be used by several threads: one request is processed at a time, the other ones
    wait for their turn. A sequence of requests (read then write for example) is not protected:
    another thread can send a request in between.

    .. versionadded:: 1.3
        ``with`` statement, use by several threads, 'none' parity.

    .. versionchanged:: 1.3
        An unknown argument raises a TypeError. It was ignored.
    
    .. note::
        A feedback (sent and received frames...) is provided by registering
        a function using the register_feedback_handler method

    All the methods that send a request also accept the following arguments, that shall be named:

    * timeout (float): read timeout in seconds, for this request only.
    * mode (str): 'fast' (default) or 'legacy'. The fast mode computes the length of the
      response, the legacy mode waits for the T1.5 timeout.
    
    :param port: Serial port name or None (default). If a name is given, the port is opened immediately.
    :param baudrate: Serial link baudrate. Default is 19200.
    :param timeout: Read timeout in seconds. Default is 0.1s.
    :param parity: Serial link parity. Possible values are 'even' (default), 'odd' or 'none'.
                   Without parity, two stop bits are sent, as the Modbus standard requires.
    :param max_serial_latency: Maximum expected serial latency of the system, in seconds.
                               Default is 0.001s.
                               Increase it if pieces of frames are lost in legacy mode.
    """
    def __init__(self, 
                 port: Optional[str] = None, 
                 baudrate: int = 19200, 
                 timeout: float = 0.1, 
                 parity: str = 'even',
                 max_serial_latency: float = 0.001
                 ):   
        # Held during a request. Reentrant: a feedback handler can use the link
        self._lock = threading.RLock()
        self.serial_link = serial.Serial(port = port,
                                         stopbits = serial.STOPBITS_ONE,
                                         bytesize = serial.EIGHTBITS,
                                         timeout = timeout,
                                         write_timeout = 0)
        self._stopbits = serial.STOPBITS_ONE
        self.max_serial_latency = max_serial_latency
        self.default_timeout = timeout
        self.parity = parity
        self.init_baudrate = baudrate   # Used to restore default baudrate
        self.baudrate = baudrate

        # Assign to the feedback handler an empty function that accept kwargs
        self.feedback = lambda **kwargs: None 
        self._key_sent = False          # True if the last request contains a key

    @property
    def parity(self) -> str:
        """Get or set the Modbus link parity. 
        Setting to a new value will reconfigure the serial port automatically.
        """
        return(self._parity)
    
    @parity.setter
    def parity(self, parity: str):
        if parity not in parity_dict:
            raise ValueError ('parity parameter shall be "odd", "even" or "none"')
        # A character always has 11 bits: the parity bit is replaced by a second stop bit.
        # A device that expects a single stop bit receives it correctly.
        stopbits = serial.STOPBITS_TWO if parity == 'none' else serial.STOPBITS_ONE
        with self._lock:
            self._parity = parity
            self.serial_link.parity = parity_dict[parity]
            if stopbits != self._stopbits:
                self.serial_link.stopbits = self._stopbits = stopbits

    @property
    def baudrate(self) -> int:
        """Get or set the Modbus link baudrate. 
        Setting to a new value will reconfigure the serial port automatically.
        """
        return(self.serial_link.baudrate)
    
    @baudrate.setter
    def baudrate(self, baudrate: int):
        with self._lock:
            self.serial_link.baudrate = baudrate
            self._char_time = 11 / baudrate
            self.t15 = max(1.5 * (11 / baudrate), self.max_serial_latency)
            self.t35 = max(3.5 * (11 / baudrate), 2 * self.max_serial_latency)

    @property
    def timeout(self) -> float:
        """Get or set the Modbus link receive timeout, in seconds.
        It applies to all the next requests, except those that have their own timeout argument.
        Setting to a new value will reconfigure the serial port automatically.
        """
        return(self.default_timeout)

    @timeout.setter
    def timeout(self, timeout: float):
        with self._lock:
            self._set_serial_timeout(timeout)
            self.default_timeout = timeout

    def _set_serial_timeout(self, timeout):
        if not isinstance (timeout, (int, float)):
            raise ValueError ("timeout parameter must be a number")
        self.serial_link.timeout = timeout

    @property
    def is_open(self) -> bool:
        """True if the serial port is open."""
        return(self.serial_link.is_open)

    def register_feedback_handler(self, handler: Callable[..., Any]) -> None:
        """Register a feedback output handler.

        The handler is called with keyword arguments that depend on the feedback,
        so it shall accept any of them (``def handler(**kwargs)``):

        * Sent (list of int): frame sent to the device.
        * Event (str): what happened, see the table.
        * Received (list of int or None): received bytes, if the event is about them.

        ====================  ==========================================================
        Event                 Meaning
        ====================  ==========================================================
        frame_ok              The response is right
        modbus_exception      The device answers with an exception
        no_response           The device does not answer
        crc_error             The CRC of the response is wrong
        frame_length_error    The length of the response is wrong
        unexpected_content    The response does not correspond to the request
        t15_timeout           The reception stopped before the end of the response
        extra_data            Bytes were received after the end of the response
        extra_ff_byte         A 0xFF byte was removed at the end of the response
        legacy_mode_used      The length of the response can not be computed
        raw_response          Response to exchange_frame: it is not checked
        ====================  ==========================================================

        The first six ones and raw_response end the request. The other ones come before one of them.

        .. versionchanged:: 2.0
            Names of the events.

        .. warning::
            Frames are transmitted as they are. If a key is sent to the device, it
            is included in the sent frame and in its echo: do not log them.
            The ``phox_modbus`` logger hides it.

        :param handler: Function called each time there is
                        a feedback from the Modbus class.
                        It replaces the previous one.
        """
        self.feedback = handler

    def open(self, port: Optional[str] = None) -> None:
        """Open the Modbus link.

        :param port: Serial port name. If None (default), the last port used is opened again.

        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """
        if port is not None:
            self.serial_link.port = port
        self.serial_link.open()
 
    def close(self) -> None:
        """Close the Modbus link."""
        self.serial_link.close()

    def __enter__(self) -> 'Modbus':
        """Open the Modbus link, if it is not already open and if its port is known."""
        if self.serial_link.port is not None and not self.is_open:
            self.open()
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def read_registers(self, 
                       device_addr: int, 
                       reg_addr: int, 
                       nb_reg: int = 1,
                       *,
                       timeout: Optional[float] = None, mode: str = 'fast'
                       ) -> List[int]:
        """Implements Modbus function 03: Read holding registers.

        :param device_addr: Modbus slave address of the device (1 to 247).
        :param reg_addr: Starting address (0x0000 to 0xFFFF).
        :param nb_reg: Quantity of registers to read (1 to 125).

        :returns: Registers' content.
        :rtype: list[int]

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                             or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """       
        return(self._request(device_addr = device_addr, instr = 3,
                             reg_addr = reg_addr, nb_reg = nb_reg, timeout = timeout, mode = mode))

    def read_register(self, 
                       device_addr: int, 
                       reg_addr: int,
                       *,
                       timeout: Optional[float] = None, mode: str = 'fast'
                       ) -> int:
        """Implements Modbus function 03: Read holding registers, for a single register.

        :param device_addr: Modbus slave address of the device (1 to 247).
        :param reg_addr: Register address (0x0000 to 0xFFFF).

        :returns: Register's value.
        :rtype: int

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """            
        return(self._request(device_addr = device_addr, instr = 3,
                             reg_addr = reg_addr, nb_reg = 1, timeout = timeout, mode = mode)[0])

    def write_single_coil(self,
                          device_addr: int,
                          coil_addr: int,
                          state: Union[bool, str],
                          *,
                          timeout: Optional[float] = None, mode: str = 'fast'
                          ) -> None:
        """Implements Modbus function 05: Force single coil.

        :param device_addr: Modbus slave address of the device (1 to 247), or 0 to address
                            all the devices (broadcast: no answer is expected).
        :param coil_addr: Coil's address (0x0000 to 0xFFFF).
        :param state: True or False. 'ON' and 'OFF' are accepted too.

        .. versionchanged:: 2.0
            True and False are accepted. 'KEY' is removed.

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """        
        state_dict = {True: 0xFF00, False: 0x0000, 'ON': 0xFF00, 'OFF': 0x0000}
        if state not in state_dict:
            raise ValueError("state parameter shall be True, False, 'ON' or 'OFF'")
        self._request(device_addr = device_addr, instr = 5, 
                      reg_addr = coil_addr, data =  state_dict[state], timeout = timeout, mode = mode)

    def send_key(self, device_addr: int, coil_addr: int, key: int, *,
                 timeout: Optional[float] = None, mode: str = 'fast') -> None:
        """PHOXENE devices only: sends a key with the Modbus function 05.

        This is not a standard Modbus request. The key is hidden in the log of the driver.

        :param device_addr: Modbus slave address of the device (1 to 247), or 0 to address
                            all the devices (broadcast: no answer is expected).
        :param coil_addr: Coil's address (0x0000 to 0xFFFF).
        :param key: Key (0x0000 to 0xFFFF).

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """
        # The message does not contain the value
        if not isinstance(key, int) or key not in DATA_RANGE:
            raise ValueError("The key shall be an integer from 0x0000 to 0xFFFF")
        self._request(device_addr = device_addr, instr = 5,
                      reg_addr = coil_addr, data = key, timeout = timeout, mode = mode)

    def write_register(self,
                       device_addr: int,
                       reg_addr: int,
                       value: int,
                       *,
                       timeout: Optional[float] = None, mode: str = 'fast'
                       ) -> None:       
        """Implements Modbus function 06: Preset single register.

        :param device_addr: Modbus slave address of the device (1 to 247), or 0 to address
                            all the devices (broadcast: no answer is expected).
        :param reg_addr: Register address (0x0000 to 0xFFFF).
        :param value: Value to write (0x0000 to 0xFFFF).
        
        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                             or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """          
        self._request(device_addr = device_addr, instr = 6, 
                      reg_addr = reg_addr, data = value, timeout = timeout, mode = mode)

    def mask_write_register(self,
                       device_addr: int,
                       reg_addr: int,
                       and_mask: int,
                       or_mask: int,
                       *,
                       timeout: Optional[float] = None, mode: str = 'fast'
                       ) -> None:       
        """Implements Modbus function 22: Mask write register.

        Modifies some bits of a register without changing the other ones. The device computes:

        ``new value = (current value AND and_mask) OR (or_mask AND (NOT and_mask))``

        In and_mask, set to 1 the bits to keep and to 0 the bits to modify.
        In or_mask, give the new value of the bits to modify.

        :param device_addr: Modbus slave address of the device (1 to 247), or 0 to address
                            all the devices (broadcast: no answer is expected).
        :param reg_addr: Register address (0x0000 to 0xFFFF).
        :param and_mask: Bits to keep (0x0000 to 0xFFFF).
        :param or_mask: New value of the other bits (0x0000 to 0xFFFF).

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                             or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """          
        self._request(device_addr = device_addr, instr = 22, 
                      reg_addr = reg_addr, and_mask = and_mask, or_mask = or_mask, timeout = timeout, mode = mode)

    def query_data(self, device_addr: int, value: int, *,
                   timeout: Optional[float] = None, mode: str = 'fast') -> int:
        """Implements Modbus function 08 > Sub-function 00: Query data.

        :param device_addr: Modbus slave address of the device (1 to 247).
        :param value: Value to send (0x0000 to 0xFFFF).

        :returns: The value returned by the device, that shall be the same as the one sent.
        :rtype: int

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """                     
        return(self._request(device_addr = device_addr, instr = 8,
                              subfunction = 0, value = value, timeout = timeout, mode = mode))

    def send_bad_request(self, device_addr: int, error: str, value: int = 0x5354, *,
                         timeout: Optional[float] = None, mode: str = 'fast') -> bool:
        """Sends a wrong request on purpose, to check that a device detects the communication errors.

        The request is always a query data (function 08 > Sub-function 00), that does not modify the device.
        The device shall ignore it, and count the error if it has such counters (see diag_read).

        :param device_addr: Modbus slave address of the device (1 to 247).
        :param error: Error to generate:

            * 'corrupt_crc': wrong CRC.
            * 'add_one_byte', 'add_two_bytes': frame too long, with a right CRC.
            * 'miss_one_byte': frame too short, with a right CRC.
            * 'bad_parity': right frame, sent with another parity.
            * 'bad_baudrate': right frame, sent twice too fast.
            * 'serial_overflow': right frame, followed by 260 bytes.

        :param value: Value to send (0x0000 to 0xFFFF).

        :returns: False if the device does not answer (expected behaviour),
                  True if it answers as if the request were right.
        :rtype: bool

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: The device answers with an exception or with an invalid response.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.

        .. versionadded:: 2.0
            Replaces the ``hack`` argument of the other methods.
        """
        if error not in HACKS:
            raise ValueError(f"Unsupported value {error} for error parameter")
        try:
            self._request(device_addr = device_addr, instr = 8,
                          subfunction = 0, value = value, timeout = timeout, mode = mode, hack = error)
        except NoResponseError:
            return False
        return True

    def exchange_frame(self, frame: Iterable[int], *,
                       timeout: Optional[float] = None, mode: str = 'fast') -> Optional[List[int]]:
        """Sends any frame, and returns the response of the device.

        Nothing is checked, neither in the frame nor in the response: it is up to the application.
        It allows to use a function that the driver does not know, or to study the behaviour of a device.

        :param frame: Bytes to send, including the CRC (see :func:`crc16`).

        :returns: Bytes received, including the CRC.
                  None if the frame is sent to all the devices (broadcast: no answer is expected).
        :rtype: list[int] or None

        :raises ValueError: Arguments are out of range.
        :raises NoResponseError: The device does not answer.
        :raises InvalidResponseError: Less than 5 bytes are received.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.

        .. versionadded:: 2.0
        """
        frame = list(frame)
        if len(frame) == 0 or any(byte not in range(0, 0xFF + 1) for byte in frame):
            raise ValueError("The frame shall contain values from 0x00 to 0xFF")
        _check_mode(mode)
        with self._lock:
            self._set_serial_timeout(self.default_timeout if timeout is None else timeout)
            self._send_frame(frame)
            if frame[0] == BROADCAST_ADDR:
                self._wait_end_of_frame(frame)
                return None
            rx_data = self._receive_frame(mode)
            self._report(Event = "raw_response", Received = rx_data)
            return rx_data

    def restart_communication(self, device_addr: int, *,
                              timeout: Optional[float] = None, mode: str = 'fast') -> None:
        """Implements Modbus function 08 > Sub-function 01: Restart communication.

        This is the only request that ends the listen only mode (see force_listen_only).

        .. note::
            According to the Modbus standard, a device in listen only mode restarts
            but does not answer: NoResponseError is raised in this case.

        :param device_addr: Modbus slave address of the device (1 to 247).

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """   
        self._request(device_addr = device_addr,
                             instr = 8, subfunction = 1, timeout = timeout, mode = mode)

    def return_diag_register(self, device_addr: int, *,
                             timeout: Optional[float] = None, mode: str = 'fast') -> int:
        """Implements Modbus function 08 > Sub-function 02: Return diagnostic register.

        :param device_addr: Modbus slave address of the device (1 to 247).

        :returns: Content of the diagnostic register. Its meaning depends on the device.
        :rtype: int
        
        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """   
        return self._request(device_addr = device_addr,
                             instr = 8, subfunction = 2, timeout = timeout, mode = mode)

    def force_listen_only(self, device_addr: int, *,
                          timeout: Optional[float] = None, mode: str = 'fast') -> None:
        """Implements Modbus function 08 > Sub-function 04: Force listen only.

        The device stops answering until its communication is restarted (see restart_communication).

        .. note::
            According to the Modbus standard, the device does not answer this request:
            the absence of response is not an error and NoResponseError is not raised.
            As a consequence, a device that is missing or disconnected is not detected.

        :param device_addr: Modbus slave address of the device (1 to 247).

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: The device answers with an exception (sub-function not supported
                             for example) or with an invalid response.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """   
        try:
            self._request(device_addr = device_addr,
                                 instr = 8, subfunction = 4, timeout = timeout, mode = mode)
        except NoResponseError:
            pass        # Normal case: the device does not answer

    def diag_read(self, device_addr: int, subfunction: int, *,
                  timeout: Optional[float] = None, mode: str = 'fast') -> int:
        """Implements Modbus function 08 > Sub-functions 11 to 18: Return counters.
        
        :param device_addr: Modbus slave address of the device (1 to 247).
        :param subfunction: Sub-function (11 to 18). The other diagnostic sub-functions are
                            accepted too, including 1 (restart communication)
                            and 10 (clear counters and diagnostic register),
                            that modify the state of the device.

        :returns: The requested counter value. For sub-function 10, the value sent back by the device.
        :rtype: int

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """        
        return self._request(device_addr = device_addr,
                             instr = 8, subfunction = subfunction, timeout = timeout, mode = mode)

    def clear_overrun(self, device_addr: int, *,
                      timeout: Optional[float] = None, mode: str = 'fast') -> None:
        """Implements Modbus function 08 > Sub-function 20: Clear overrun counter and flag.

        :param device_addr: Modbus slave address of the device (1 to 247).

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """   
        self._request(device_addr = device_addr,
                             instr = 8, subfunction = 20, timeout = timeout, mode = mode)

    def write_registers(self,
                        device_addr: int, 
                        reg_addr: int, 
                        values: Sequence[int], 
                        *,
                        timeout: Optional[float] = None, mode: str = 'fast'
                        ) -> None:          
        """Implements Modbus function 16: Write multiple registers.
        
        :param device_addr: Modbus slave address of the device (1 to 247), or 0 to address
                            all the devices (broadcast: no answer is expected).
        :param reg_addr: First register's address (0x0000 to 0xFFFF).
        :param values: List of values to write (0x0000 to 0xFFFF, 1 to 123 values).

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                             or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """         
        self._request(device_addr = device_addr, instr = 16,
                      reg_addr = reg_addr, data = values, timeout = timeout, mode = mode)
    
    def read_device_id(self, device_addr: int, idcode: int = 1, object_id: int = 0, *,
                       timeout: Optional[float] = None, mode: str = 'fast') -> dict:
        """Implements Modbus function 43 > MEI 14: Read device identification.

        If the device splits its response into several frames, the next ones are requested automatically.

        .. versionchanged:: 2.0
            A response in several frames is accepted.

        :param device_addr: Modbus slave address of the device (1 to 247).
        :param idcode: Read device ID code 
                       (1: basic, 2: regular, 3: extended, 4: specific).
        :param object_id: Id of the first requested object.

        :returns: Objects of the device, as text for the standard ones ('VendorName', 'ProductCode'...).
            The other objects are lists of bytes, and their key is the object id (int).
        :rtype: dict
        
        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """        
        objects: dict = {}
        previous_id = -1
        with self._lock:                # No other request between the parts of the response
            while True:
                found, next_id = self._request(device_addr = device_addr, instr = 43,
                                               mei_type = 14, idcode = idcode, object_id = object_id,
                                               timeout = timeout, mode = mode)
                objects.update(found)
                if next_id is None or idcode == 4:      # 4: only one object is requested
                    return objects
                if next_id <= previous_id:              # The device always sends the same part
                    error = InvalidResponseError("Next object id error")
                    error.device_addr, error.function = device_addr, 43
                    raise error
                object_id = previous_id = next_id

    def get_comm_event_log(self, device_addr: int, *,
                           timeout: Optional[float] = None, mode: str = 'fast') -> CommEventLog:
        """Implements Modbus function 12: Get comm event log.

        :param device_addr: Modbus slave address of the device (1 to 247).

        :returns: Status, number of events and messages, last events.
        :rtype: CommEventLog

        .. versionchanged:: 2.0
            Returns an object instead of a dict.
        
        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """        
        return(self._request(device_addr = device_addr, instr = 12, timeout = timeout, mode = mode))

    def get_comm_event_counter(self, device_addr: int, *,
                               timeout: Optional[float] = None, mode: str = 'fast') -> CommEventCounter:
        """Implements Modbus function 11: Get comm event counter.

        :param device_addr: Modbus slave address of the device (1 to 247).

        :returns: Status and number of events.
        :rtype: CommEventCounter

        .. versionchanged:: 2.0
            Returns an object instead of a dict.
        
        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """        
        return(self._request(device_addr = device_addr, instr = 11, timeout = timeout, mode = mode))


    def report_server_id(self, device_addr: int, *,
                         timeout: Optional[float] = None, mode: str = 'fast') -> ServerId:
        """Implements Modbus function 17: Report server ID.

        :param device_addr: Modbus slave address of the device (1 to 247).

        :returns: Identifier and run indicator of the device.
        :rtype: ServerId

        .. versionchanged:: 2.0
            Returns an object instead of a dict.
        
        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """        
        return(self._request(device_addr = device_addr, instr = 17, timeout = timeout, mode = mode))

    def _request(self, device_addr: int, instr: int, **kwargs):
        """Process a request and complete the Modbus errors with its address and its function."""
        try:
            with self._lock:
                return self._process_request(device_addr, instr, **kwargs)
        except ModbusError as exc:
            exc.device_addr = device_addr
            exc.function = instr
            raise

    def _process_request(self, device_addr: int, instr: int,
                 mode: str = 'fast', hack: Optional[str] = None,
                 timeout: Optional[float] = None, **kwargs):
        """Modbus general request function
        Supported Modbus functions:
            * Function 03 (read holding registers)
            * Function 04 (read input registers)
            * Function 05 (force single coil)
            * Function 06 (preset single register)
            * Function 08 (diagnostic)
            * Function 11 (get comm event counter)
            * Function 12 (get comm event log)
            * Function 16 (write_registers)
            * Function 17 (Report server ID)
            * Function 22 (Mask write register)
            * Function 43 (Read Device Identification)

        :param timeout: timeout to be used instead of the default timeout
        :param kwargs:
                reg_addr (int): first register address or coil address
                nb_reg (int): nb of registers to read / write
                data (list[int]): values to write
                subfunction (int):Sub-function required for function 8
                mei_type (int): Mei type required for function 43
                id_code (int): id_code required for function 43
                object_id (int): object id required for function 43
                and_mask (int): and mask required for function 22
                or_mask (int): or mask required for function 22

        :returns: Value(s) returned by the modbus device (int, list[int] or dict)

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """       
        _check_request(device_addr, instr, mode, hack, kwargs)
        # Not fine but does not increase significantly the execution time
        self._set_serial_timeout(self.default_timeout if timeout is None else timeout)
        tx_data = _add_crc([device_addr, instr, *_request_data(instr, kwargs)], hack)

        if hack in ['bad_parity', 'bad_baudrate']:
            self._send_with_bad_setting(tx_data, hack)
        else:
            self._send_frame(tx_data)

        if device_addr == BROADCAST_ADDR:       # No response expected
            self._wait_end_of_frame(tx_data)
            return None

        rx_data = self._receive_frame(mode)
        self._frame_check(device_addr, instr, rx_data)
        return self._decode_response(instr, rx_data, tx_data, kwargs)

    def _decode_response(self, instr: int, rx_data: list, tx_data: list, args: dict):
        """Return the content of a response that has been checked by _frame_check."""
        if instr in [3, 4]:
            return self._decode_instr_3_4(rx_data, args['nb_reg'])
        if instr in [5, 6, 16]:
            return self._decode_instr_5_6_16(rx_data, tx_data)
        if instr == 8:
            return self._decode_instr_8(rx_data, args['subfunction'])
        if instr == 11:
            return self._decode_instr_11(rx_data)
        if instr == 12:
            return self._decode_instr_12(rx_data)
        if instr == 17:
            return self._decode_instr_17(rx_data)
        if instr == 22:
            return self._decode_instr_22(rx_data, tx_data)
        return self._decode_instr_43(rx_data, args['idcode'])

    def _report(self, **items):
        """Give a feedback to the handler, and log it without the keys."""
        if "Sent" in items:
            self._key_sent = _is_key_request(items["Sent"])
        self.feedback(**items)
        if not logger.isEnabledFor(logging.DEBUG):
            return
        port = getattr(self.serial_link, "port", None)
        if "Sent" in items:
            text = "key request (hidden)" if self._key_sent else _hex(items["Sent"])
            logger.debug("%s Sent: %s", port, text)
            return
        received = items.get("Received")
        if received is None:
            logger.debug("%s %s", port, items["Event"])
            return
        text = _hex(received)
        # The response to a key request is an echo: everything is hidden, including the CRC that would allow
        # to find the key. Only a valid Modbus exception, that can not contain the key, is shown.
        if self._key_sent and not (len(received) == 5 and received[1] == 0x85 and crc16(received) == 0):
            text = f"{len(received)} bytes (hidden)"
        logger.debug("%s %s: %s", port, items["Event"], text)

    def _send_frame(self, data):
        self.serial_link.reset_input_buffer()
        self.serial_link.write(data)
        self._report(Sent = data)

    def _wait_end_of_frame(self, data):
        """Without this delay, the request that follows a broadcast would be sent without any silence."""
        time.sleep(len(data) * self._char_time + self.t35)

    def _send_with_bad_setting(self, data, hack):
        # The initial setting is always restored, even if the frame can not be sent
        parity, baudrate = self.parity, self.baudrate
        try:
            if hack == 'bad_parity':
                self.parity = 'odd' if parity == 'even' else 'even'
            else:
                self.baudrate = 2 * baudrate
            self._send_frame(data)
            time.sleep(0.1)     # Without this delay, the setting is sometimes restored before the frame is sent
        finally:
            if hack == 'bad_parity':
                self.parity = parity
            else:
                self.baudrate = baudrate

    def _frame_check(self, device_addr, instr, rx_data):
        # CRC check
        # crc computation on the entire frame shall give 0
        if crc16(rx_data) != 0:
            self._report(Event = "crc_error", Received = rx_data)
            raise InvalidResponseError("CRC error")
        # Check that the received frame is from the requested device
        if rx_data[0] != device_addr:   # Not the expected device
            self._report(Event = "unexpected_content", Received = rx_data)
            raise InvalidResponseError("Modbus device address does not match. "
                            f"Expected: {device_addr}, Received: {rx_data[0]}")

        # Check that the returned instruction is consistent with the request
        if rx_data[1] & 0b1111111!= instr:
            self._report(Event = "unexpected_content", Received = rx_data)
            raise InvalidResponseError("Returned instruction does not match. "
                            f"Expected: {instr}, Received: {rx_data[1]}")

        # Check if the returned frame is an exception
        if (rx_data[1] & 0b10000000) != 0:
            self._report(Event = "modbus_exception", Received = rx_data)
            # Illegal request Modbus exceptions (legal exception's codes)
            if rx_data[2] in [1, 2, 3]:     
                error = IllegalRequestError(f"{exceptions_dict[rx_data[2]]}")
            # Other legal exception's codes, or illegal one
            else:
                exception_str = exceptions_dict.get(rx_data[2], "Illegal exception code")
                error = SlaveExceptionError(f"Receive Modbus Exception code "
                                            f"{rx_data[2]}: {exception_str}")
            error.exception_code = rx_data[2]
            raise error

    def _decode_instr_3_4(self, rx_data : list, nb_reg: int) -> list:
        # Check the frame length conformity
        if len(rx_data)!= rx_data[2] + 5:     
            self._report(Event = 'frame_length_error', Received = rx_data)
            raise InvalidResponseError("Frame length error")
        # Check the frame content conformity 
        if rx_data[2] != 2 * nb_reg:  # 3rd byte == nb bytes ?
            self._report(Event = 'unexpected_content', Received = rx_data)
            raise InvalidResponseError("Returned data length error")
        # Returned frame is conform
        self._report(Event = "frame_ok", Received = rx_data)
        data = []
        for i in range (nb_reg):
            data.append((rx_data[3 + 2 * i] << 8) + rx_data[4 + 2 * i])
        return(data)
    
    def _decode_instr_5_6_16(self, rx_data : list, tx_data: list) -> None:
        if len(rx_data)!= 8:
            self._report(Event = "frame_length_error", Received = rx_data)
            raise InvalidResponseError(f"Frame length error: {len(rx_data)} bytes received")
        # Check the frame content conformity (shall be an echo)
        if rx_data[2:6] != tx_data[2:6]:
            self._report(Event = "unexpected_content", Received = rx_data)
            raise InvalidResponseError("Returned content does not match")
        self._report(Event = "frame_ok", Received = rx_data)
        return

    def _decode_instr_8(self, rx_data : list, subfunction: int) -> int:
        # Check the frame length conformity
        if len(rx_data)!= 8:
            self._report(Event = "frame_length_error", Received = rx_data)
            raise InvalidResponseError("Frame length error")
        # Check the diagnostic subfunction conformity
        if (rx_data[2] << 8 ) + rx_data[3] != subfunction:
            self._report(Event = "unexpected_content", Received = rx_data)
            raise InvalidResponseError("Returned sub-function error")
        # Returned frame is conform
        self._report(Event = "frame_ok", Received = rx_data)
        return((rx_data[4] << 8) + rx_data[5])
    
    def _decode_instr_11(self, rx_data : list) -> CommEventCounter:
        if len(rx_data) != 8:
            self._report(Event = "frame_length_error", Received = rx_data)
            raise InvalidResponseError("Frame length error")
        self._report(Event = "frame_ok", Received = rx_data)
        return CommEventCounter(status = (rx_data[2] << 8) + rx_data[3],
                                event_count = (rx_data[4] << 8) + rx_data[5])

    def _decode_instr_12(self, rx_data : list) -> CommEventLog:
        # According to the Modbus specification, Event count is not the number
        # of recorded event but the number of successful message completion
        byte_count = rx_data[2]
        # Status, event count and message count are always present (6 bytes)
        if byte_count < 6 or len(rx_data) != byte_count + 5:
            self._report(Event = "frame_length_error", Received = rx_data)
            raise InvalidResponseError("Frame length error")
        self._report(Event = "frame_ok", Received = rx_data)
        nb_events = byte_count - 6
        return CommEventLog(status = (rx_data[3] << 8) + rx_data[4],
                            event_count = (rx_data[5] << 8) + rx_data[6],
                            message_count = (rx_data[7] << 8) + rx_data[8],
                            events = rx_data[9 : 9 + nb_events])
    
    def _decode_instr_17(self, rx_data : list) -> ServerId:
        byte_count = rx_data[2]
        # The run indicator status is always present (1 byte)
        if byte_count < 1 or len(rx_data) != byte_count + 5:
            self._report(Event = "frame_length_error", Received = rx_data)
            raise InvalidResponseError("Frame length error")
        id_length = byte_count - 1
        if rx_data[byte_count + 2] not in [0x00, 0xFF]:
            self._report(Event = "unexpected_content", Received = rx_data)
            raise InvalidResponseError("Unexpected value for run indicator status field")
        self._report(Event = "frame_ok", Received = rx_data)
        return ServerId(server_id = bytes(rx_data[3 : 3 + id_length]), running = rx_data[byte_count + 2] == 0xFF)

    def _decode_instr_22(self, rx_data : list, tx_data: list) -> None:
        if len(rx_data)!= 10:
            self._report(Event = "frame_length_error", Received = rx_data)
            raise InvalidResponseError(f"Frame length error: {len(rx_data)} bytes received")
        # Check the frame content conformity (shall be an echo)
        if rx_data[2:8] != tx_data[2:8]:
            self._report(Event = "unexpected_content", Received = rx_data)
            raise InvalidResponseError("Returned content does not match")
        self._report(Event = "frame_ok", Received = rx_data)
        return  

    def _decode_instr_43(self, rx_data : list, idcode : int) -> tuple:
        """Return the objects, and the id of the next one to request (None if nothing follows)."""
        # MEI type = 14: Read device identification                     
        if rx_data[2] == 14:
            if len(rx_data) < 10:
                self._report(Event = "frame_length_error", Received = rx_data)
                raise InvalidResponseError("Frame length error")
            if rx_data[3] != idcode:
                self._report(Event = "unexpected_content", Received = rx_data)
                raise InvalidResponseError("Returned idcode error")
            # rx_data[4] = conformity level
            if rx_data[4] not in [0x01, 0x02, 0x03, 0x81, 0x82, 0x83]:
                self._report(Event = "unexpected_content", Received = rx_data)
                raise InvalidResponseError("Conformity level byte value is invalid")
            # rx_data[5] = more follows. 0x00 = nothing follows, 0xFF = more follows
            if rx_data[5] not in [0x00, 0xFF]:
                self._report(Event = "unexpected_content", Received = rx_data)
                raise InvalidResponseError("More follow byte value is invalid")
            more_follows = rx_data[5] == 0xFF
            if not more_follows and rx_data[6] != 0:
                self._report(Event = "unexpected_content", Received = rx_data)
                raise InvalidResponseError("Next object id error")
            number_of_objects = rx_data[7]
            object_position = 8                     # First object ID position in rx_data is on byte 8
            object_dict: dict = {}
            object_id = 0xFF
            for i in range(0, number_of_objects):
                if len(rx_data) < object_position + 4:      # Object id, object length and CRC
                    self._report(Event = "frame_length_error", Received = rx_data)
                    raise InvalidResponseError("Frame length error")
                object_id = rx_data[object_position]
                object_length = rx_data[object_position + 1]
                object_value = rx_data[(object_position + 2):(object_position + 2 + object_length)]
                object_str = ''.join(chr(c) for c in object_value)
                object_position += (object_length + 2)
                if object_id in objects_id_dict:
                    key = objects_id_dict[object_id]
                    object_dict[key] = object_str
                else: 
                    key = object_id
                    object_dict[key] = object_value
            # The next object shall be after the last one received
            if more_follows and rx_data[6] <= object_id:
                self._report(Event = "unexpected_content", Received = rx_data)
                raise InvalidResponseError("Next object id error")
            self._report(Event = "frame_ok", Received = rx_data)
            return object_dict, rx_data[6] if more_follows else None
        self._report(Event = "unexpected_content", Received = rx_data)
        raise InvalidResponseError(f"Returned MEI type error. Expected: 14, Received: {rx_data[2]}")
    
    def _receive_frame(self, mode):
     # Receive the first bytes within timeout
        rx_data = list(self.serial_link.read(5))
        if len(rx_data) == 0:          # Received list is empty (timeout)
            self._report(Event = 'no_response', Received = None)
            raise NoResponseError("Empty frame")
        if len(rx_data) < 5:           # Received list length is < 5 bytes
            self._report(Event = 'frame_length_error', Received = rx_data)
            raise InvalidResponseError("Frame length error")
        if mode == 'fast': 
            return self._fast_reception(rx_data)
        else: 
            return self._legacy_reception(rx_data)

    def _fast_reception(self, rx_data: list) -> list:
        # --- Modbus reception in fast mode
        # (computation of the expected received frame length instead of timeout)
        # Exceptions and functions for which 5 bytes are expected:
        
        expected_length = len(rx_data)

        if rx_data[1] == 7 or rx_data[1] > 127:           
            pass
        # Functions for which rx_data[2] is a byte_count
        elif rx_data[1] in [3, 4, 12, 17, 23]:
            expected_length += rx_data[2]
            rx_data.extend(list(self.serial_link.read(rx_data[2])))
        # Functions for which 8 bytes (3 more bytes) are expected
        elif rx_data[1] in [5, 6, 8, 11, 15, 16]:
            expected_length += 3
            rx_data.extend(list(self.serial_link.read(3)))
        # Functions for which 10 bytes (5 more bytes) are expected
        elif rx_data[1] == 22:
            expected_length += 5
            rx_data.extend(list(self.serial_link.read(5)))
        # Function 43: Encapsulated Interface Transport
        elif rx_data[1] == 43:
            # MEI type = 14: Read device identification                     
            if rx_data[2] == 14:
                # A minimum of 13 bytes (8 more bytes) are expected
                # 5 more byte are read
                rx_data.extend(list(self.serial_link.read(5)))
                expected_length += 5
                index = 8                     # First object ID position in rx_data is on byte 8
                # rx_data[7] is the number of objects in the frame
                for i in range(0, rx_data[7] if len(rx_data) > 7 else 0):
                    if len(rx_data) < index + 2:    # Truncated frame: rejected later by the CRC check
                        break
                    object_length = rx_data[index + 1]
                    # Expected frame size is increased from object length + 2 bytes
                    rx_data.extend(list(self.serial_link.read(object_length + 2)))
                    expected_length += 2
                    index += object_length + 2
         # If the function is not supported in fast mode, turn to legacy mode
        else:
            self._report(Event = "legacy_mode_used")
            return self._legacy_reception(rx_data)
        
        # If the expected frame length is not received, wait for T1.5 timeout and read the remaining bytes 
        if len(rx_data) < expected_length:
            time.sleep(self.t15)
            if self.serial_link.in_waiting == 0:
                self._report(Event = "t15_timeout")
            bytes_to_read = expected_length - len(rx_data)
            rx_data.extend(list(self.serial_link.read(bytes_to_read)))
        
        time.sleep(self.t35)
        
        # If some unexpected data comes in the receive buffer after reading the expected frame length.
        while self.serial_link.in_waiting != 0:
            extra_data = list(self.serial_link.read(self.serial_link.in_waiting))
            self._report(Event = "extra_data", Received = extra_data)
            time.sleep(self.t35)
        return rx_data
    
    def _legacy_reception(self, rx_data: list) -> list:
        # --- Modbus reception in legacy mode (wait for a timeout)
        # According to the client system (computer, OS, RS485 transceiver...)
        # Legacy mode can catch additionnal bytes or lose pieces of frame
        # This is due to serial link latency that can be > T1.5 timeout 
        # Legacy mode is not recommanded
        # Legacy mode can be used in debug to catch a modbus string while ignoring the expected length
        time.sleep(self.t15)
        while self.serial_link.in_waiting != 0:
            rx_data.extend(list(self.serial_link.read(
                                        self.serial_link.in_waiting)))
            time.sleep(self.t15)
        # Sometimes, an extra 0xFF byte is received
        # The issue is not identified but patched by removing the last byte
        if rx_data[-1] == 0xFF and crc16(rx_data) != 0:
            self._report(Event = "extra_ff_byte", Received = rx_data)
            rx_data.pop()
        # T3.5 timeout
        time.sleep(self.t35 - self.t15)
        while self.serial_link.in_waiting != 0:
            # Extra data is reveived before the T3.5 timeout
            extra_data = list(self.serial_link.read(self.serial_link.in_waiting))
            self._report(Event = "extra_data", Received = extra_data)
            time.sleep(self.t35)
        return rx_data

def _with_former_arguments(method):
    """Tells what to use instead of the arguments that were removed in the version 2.0."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        if 'f_key' in kwargs or any(isinstance(value, str) and value == 'KEY' for value in (*args, kwargs.get('state'))):
            raise TypeError("'KEY' and f_key are not accepted since phox_modbus 2.0: use the send_key method")
        if 'hack' in kwargs:
            raise TypeError("hack is not accepted since phox_modbus 2.0: use the send_bad_request method")
        return method(self, *args, **kwargs)
    return wrapper

# Done here so that the declarations of the methods, read by the editors, stay simple
for _name in ('read_registers', 'read_register', 'write_single_coil', 'write_register', 'write_registers',
              'mask_write_register', 'query_data', 'restart_communication', 'return_diag_register',
              'force_listen_only', 'diag_read', 'clear_overrun', 'read_device_id', 'get_comm_event_log',
              'get_comm_event_counter', 'report_server_id'):
    setattr(Modbus, _name, _with_former_arguments(getattr(Modbus, _name)))
