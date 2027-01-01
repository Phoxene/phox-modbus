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

import logging
import threading
import time
from importlib.metadata import PackageNotFoundError, version
from typing import Any, Callable, List, Optional, Sequence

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
    5 : "Acknoledge",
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

def _crc16(frame : list):
    """Compute the Modbus CRC16 of a frame (list of words)
    
    Args:
        frame: (list (int)): list of words

    Returns:
        int: crc16 value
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
    device_addr = None
    function = None
    exception_code = None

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
    * hack (str): sends a corrupted request, in order to test a device: 'bad_parity',
      'bad_baudrate', 'serial_overflow', 'corrupt_crc', 'add_one_byte', 'add_two_bytes'
      or 'miss_one_byte'.
    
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
        * Event (str): 'Frame_OK', 'No_response', 'CRC_error', 'Frame_lenght_error',
          'Unexpected_content', 'Modbus Exception' or a description of the event.
        * Received (list of int or None): received frame. Always comes with Event.

        .. warning::
            Frames are transmitted as they are. A key given to write_single_coil (f_key)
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
                       timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None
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
                             reg_addr = reg_addr, nb_reg = nb_reg, timeout = timeout, mode = mode, hack = hack))

    def read_register(self, 
                       device_addr: int, 
                       reg_addr: int,
                       *,
                       timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None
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
                             reg_addr = reg_addr, nb_reg = 1, timeout = timeout, mode = mode, hack = hack)[0])

    def write_single_coil(self,
                          device_addr: int,
                          coil_addr: int,
                          state: str,
                          f_key: Optional[int] = None,
                          *,
                          timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None
                          ) -> None:
        """Implements Modbus function 05: Force single coil.

        :param device_addr: Modbus slave address of the device (1 to 247), or 0 to address
                            all the devices (broadcast: no answer is expected).
        :param coil_addr: Coil's address (0x0000 to 0xFFFF).
        :param state: 'ON', 'OFF' or 'KEY' (PHOXENE devices only: sends the value of f_key).
        :param f_key: Value to send (0x0000 to 0xFFFF) when state is 'KEY'. Ignored otherwise.
        
        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """        
        state_dict = {'ON': 0xFF00, 'OFF': 0x0000, 'KEY': f_key}
        if state not in state_dict:
            raise ValueError("Unexpected value for state parameter")
        if state == 'KEY' and f_key is None:
            raise ValueError("f_key parameter is missing")
        self._request(device_addr = device_addr, instr = 5, 
                      reg_addr = coil_addr, data =  state_dict[state], timeout = timeout, mode = mode, hack = hack)

    def write_register(self,
                       device_addr: int,
                       reg_addr: int,
                       value: int,
                       *,
                       timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None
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
                      reg_addr = reg_addr, data = value, timeout = timeout, mode = mode, hack = hack)

    def mask_write_register(self,
                       device_addr: int,
                       reg_addr: int,
                       and_mask: int,
                       or_mask: int,
                       *,
                       timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None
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
                      reg_addr = reg_addr, and_mask = and_mask, or_mask = or_mask, timeout = timeout, mode = mode, hack = hack)

    def query_data(self, device_addr: int, value: int, *,
                   timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None) -> int:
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
                              subfunction = 0, value = value, timeout = timeout, mode = mode, hack = hack))

    def restart_communication(self, device_addr: int, *,
                              timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None) -> None:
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
                             instr = 8, subfunction = 1, timeout = timeout, mode = mode, hack = hack)

    def return_diag_register(self, device_addr: int, *,
                             timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None) -> int:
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
                             instr = 8, subfunction = 2, timeout = timeout, mode = mode, hack = hack)

    def force_listen_only(self, device_addr: int, *,
                          timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None) -> None:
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
                                 instr = 8, subfunction = 4, timeout = timeout, mode = mode, hack = hack)
        except NoResponseError:
            pass        # Normal case: the device does not answer

    def diag_read(self, device_addr: int, subfunction: int, *,
                  timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None) -> int:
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
                             instr = 8, subfunction = subfunction, timeout = timeout, mode = mode, hack = hack)

    def clear_overrun(self, device_addr: int, *,
                      timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None) -> None:
        """Implements Modbus function 08 > Sub-function 20: Clear overrun counter and flag.

        :param device_addr: Modbus slave address of the device (1 to 247).

        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """   
        self._request(device_addr = device_addr,
                             instr = 8, subfunction = 20, timeout = timeout, mode = mode, hack = hack)

    def write_registers(self,
                        device_addr: int, 
                        reg_addr: int, 
                        values: Sequence[int], 
                        *,
                        timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None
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
                      reg_addr = reg_addr, data = values, timeout = timeout, mode = mode, hack = hack)
    
    def read_device_id(self, device_addr: int, idcode: int = 1, object_id: int = 0, *,
                       timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None) -> dict:
        """Implements Modbus function 43 > MEI 14: Read device identification.

        A response split into several frames ('more follows') is not supported.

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
        return(self._request(device_addr = device_addr, instr = 43,
                             mei_type = 14, idcode = idcode, object_id = object_id,
                             timeout = timeout, mode = mode, hack = hack))

    def get_comm_event_log(self, device_addr: int, *,
                           timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None) -> dict:
        """Implements Modbus function 12: Get comm event log.

        :param device_addr: Modbus slave address of the device (1 to 247).

        :returns: 'Status' (int), 'Event count' (int), 'Message count' (int), 'Events' (list of int, max 64).
        :rtype: dict
        
        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """        
        return(self._request(device_addr = device_addr, instr = 12, timeout = timeout, mode = mode, hack = hack))

    def get_comm_event_counter(self, device_addr: int, *,
                               timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None) -> dict:
        """Implements Modbus function 11: Get comm event counter.

        :param device_addr: Modbus slave address of the device (1 to 247).

        :returns: 'Status' (int), 'Event count' (int).
        :rtype: dict
        
        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """        
        return(self._request(device_addr = device_addr, instr = 11, timeout = timeout, mode = mode, hack = hack))


    def report_server_id(self, device_addr: int, *,
                         timeout: Optional[float] = None, mode: str = 'fast', hack: Optional[str] = None) -> dict:
        """Implements Modbus function 17: Report server ID.

        :param device_addr: Modbus slave address of the device (1 to 247).

        :returns: 'Server ID', 'Run indicator status' ('ON' or 'OFF').
            Server ID is a str for historical firmwares (several bytes)
            and an int (0 to 255) for firmwares that return an 8-bit ID.
        :rtype: dict
        
        :raises ValueError: Arguments are out of range.
        :raises ModbusError: Modbus protocol error
                            or the device answers with an exception.
        :raises serial.SerialException: Serial port is missing, busy,
                                        or can not be configured.
        """        
        return(self._request(device_addr = device_addr, instr = 17, timeout = timeout, mode = mode, hack = hack))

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
        # Modbus broadcast address
        BROADCAST_ADDR = 0
        # Allowed modbus address range
        MODBUS_ADDR_RANGE = range(0, 247 + 1)
        # Allowed values' range
        DATA_RANGE = range(0, 0xFFFF + 1)
        # Registers' address range
        REG_ADDR_RANGE = range(0, 0xFFFF + 1)
        # Maximum number of registers that can be write in a single operation
        MAX_WRITE_LENGTH = 123   
        # Allowed nb of registers to be read (function 03, 04 and 23)
        NB_REG_READ_RANGE = range(1, 125 + 1)

        if device_addr not in MODBUS_ADDR_RANGE:
            raise ValueError(f"Modbus address shall be in [0..247]")
        if device_addr == BROADCAST_ADDR and instr not in [5, 6, 16, 22]:
            raise ValueError(f"Unsupported Modbus instruction {instr} "
                             "in broadcast")
        if mode not in ['legacy','fast']:
            raise ValueError(f"Unsupported value {mode} for mode parameter")
        if hack not in [None, 'bad_parity', 'bad_baudrate', 'serial_overflow', 'corrupt_crc', 'add_one_byte',
                        'add_two_bytes', 'miss_one_byte']:
            raise ValueError(f"Unsupported value {hack} for hack parameter")
        if 'reg_addr' in kwargs and kwargs['reg_addr'] not in REG_ADDR_RANGE:
            raise ValueError(f"reg_addr {kwargs['reg_addr']} "
                             f"is not in {REG_ADDR_RANGE}")
        if 'nb_reg' in kwargs and kwargs['nb_reg'] not in NB_REG_READ_RANGE:
            raise ValueError(f"quantity of registers {kwargs['nb_reg']} "
                             f"is not in  {NB_REG_READ_RANGE}")
        
        if 'value' in kwargs and kwargs['value'] not in DATA_RANGE:
            raise ValueError(f"Value {kwargs['value']} "
                             f"is not in {DATA_RANGE}")
        if 'and_mask' in kwargs and kwargs['and_mask'] not in DATA_RANGE:
            raise ValueError(f"Value {kwargs['and_mask']} "
                             f"is not in {DATA_RANGE}")
        if 'or_mask' in kwargs and kwargs['or_mask'] not in DATA_RANGE:
            raise ValueError(f"Value {kwargs['or_mask']} "
                             f"is not in {DATA_RANGE}")
        if 'data' in kwargs:
            if kwargs['data'] == None:
                raise ValueError("data = None")
            # If data is an int
            if isinstance (kwargs['data'], int):
                if kwargs['data'] not in DATA_RANGE:
                    raise ValueError(f"data = {kwargs['data']} "
                                f"is not in {DATA_RANGE}")
            # If data is a list of int
            else:
                if len(kwargs['data']) == 0:
                    raise ValueError("No value to write")
                if len(kwargs['data']) > MAX_WRITE_LENGTH:
                    raise ValueError(f"Data lenght > {MAX_WRITE_LENGTH}")
                for i, word in enumerate(kwargs['data']):
                    if word not in DATA_RANGE:
                        raise ValueError(f"data[{i}] = {word} that "
                                        f"is not in {DATA_RANGE}")

        # Serial timeout management
        # Not fine but does not increase significantly the execution time
        self._set_serial_timeout(self.default_timeout if timeout is None else timeout)
        
        # Modbus frame construction
        tx_data = [device_addr, instr]
        # 3: Read holding registers / 4: Read input registers
        if instr in [3,4]:
            tx_data.extend(_word2bytes(kwargs['reg_addr']))
            tx_data.extend(_word2bytes(kwargs['nb_reg']))
        # 5: Force single coil / 6: Preset single register
        elif instr in [5,6]:
            tx_data.extend(_word2bytes(kwargs['reg_addr']))
            tx_data.extend(_word2bytes(kwargs['data']))
        # 8: Diagnostics
        elif instr == 8:
            subfunction = kwargs['subfunction']
            # Subfunction 0: Query data
            if subfunction == 0:                  
                value = kwargs['value']
            # Subfunction 1: Restart communication option
            # Subfunction 2: Return diagnostic register
            # Subfunction 4: Force listen only mode
            # subfunction 10: Clear counters and Diagnostic registers
            # Subfonctions 11 to 18: Return a message counter     
            # Subfunction 20: Clear overrun counter and flag            
            elif subfunction in [1, 2, 4, 10, 20, *range (11,19)]:
                value = 0
            else:
                raise ValueError(f"Unsuported subfunction {subfunction}")
            
            tx_data.extend(_word2bytes(subfunction))
            tx_data.extend(_word2bytes(value))

        # 11: Get comm event count / 12: Get comm event log / 17: Report slave ID
        elif instr in [11, 12, 17]:  
            pass

        # 16: write registers
        elif instr == 16:       
            data = kwargs['data']   # Raise an exception if data key not in kwargs
            tx_data.extend(_word2bytes(kwargs['reg_addr']))
            nb_reg = len(data)
            if nb_reg > MAX_WRITE_LENGTH:
                raise ValueError(f"Data length is > {MAX_WRITE_LENGTH}")
            # Quantity of registers
            tx_data.append(0)                   # MSB is always 0
            tx_data.append(nb_reg)
            # Byte count
            tx_data.append(2 * nb_reg)
            for value in data:
                tx_data.extend(_word2bytes(value))
        
        # 22: Mask write register
        elif instr == 22:
            tx_data.extend(_word2bytes(kwargs['reg_addr']))
            tx_data.extend(_word2bytes(kwargs['and_mask']))
            tx_data.extend(_word2bytes(kwargs['or_mask']))

        # 43: Read device identification
        elif instr == 43:      
            tx_data.append(kwargs['mei_type'])
            tx_data.append(kwargs['idcode'])
            tx_data.append(kwargs['object_id'])

        else:
            raise ValueError(f"Unsuported instruction: {instr}")

        # Frame hacks:
        # Add one byte to the tx_data list
        if hack == 'add_one_byte':  tx_data.append(0x55)
        # Add two bytes to the tx_data list
        if hack == 'add_two_bytes': tx_data.extend([0x55, 0x56])
        # Remove the last byte of the tx_data list 
        if hack == 'miss_one_byte': del tx_data[-1]

        # Add CRC bytes to the Modbus frame to be send
        crc = _crc16(tx_data)  

        # CRC hack:
        if hack == 'corrupt_crc': crc += 1
        tx_data.extend((crc & 0x00FF,crc >> 8))

        # Serial overflow hack:
        if hack == 'serial_overflow': 
            for i in range(260):
                tx_data.append(0xFF)

        # Send the frame
        if hack in ['bad_parity', 'bad_baudrate']:
            self._send_with_bad_setting(tx_data, hack)
        else:
            self._send_frame(tx_data)

        if device_addr == BROADCAST_ADDR:       # No response expected
            # Without this delay, the next request would follow the frame without any silence
            time.sleep(len(tx_data) * self._char_time + self.t35)
            return None

        # Frame reception
        rx_data = self._receive_frame(mode)
        # frame integrity verification
        self._frame_check(device_addr, instr, rx_data)
        # Frame decoding according to instruction
        if rx_data[1] in [5, 6, 16]:
            return self._decode_instr_5_6_16(rx_data, tx_data)
        if rx_data[1] in [3,4]:
            return self._decode_instr_3_4(rx_data, kwargs['nb_reg'])
        if rx_data[1] == 8:
            return self._decode_instr_8(rx_data, kwargs['subfunction'])
        if rx_data[1] == 11:
            return self._decode_instr_11(rx_data)
        if rx_data[1] == 12:
           return self._decode_instr_12(rx_data)
        if rx_data[1] == 17:
            return self._decode_instr_17(rx_data)
        if rx_data[1] == 22:
            return self._decode_instr_22(rx_data, tx_data)
        if rx_data[1] == 43:
            return self._decode_instr_43(rx_data, kwargs['idcode'])
        # Received instruction is not implemented at reception side 
        raise ValueError("Instruction not allowed")
    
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
        if self._key_sent and not (len(received) == 5 and received[1] == 0x85 and _crc16(received) == 0):
            text = f"{len(received)} bytes (hidden)"
        logger.debug("%s %s: %s", port, items["Event"], text)

    def _send_frame(self, data):
        self.serial_link.reset_input_buffer()
        self.serial_link.write(data)
        self._report(Sent = data)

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
        if _crc16(rx_data) != 0:
            self._report(Event = "CRC_error", Received = rx_data)
            raise InvalidResponseError("CRC error")
        # Check that the received frame is from the requested device
        if rx_data[0] != device_addr:   # Not the expected device
            self._report(Event = "Unexpected_content", Received = rx_data)
            raise InvalidResponseError("Modbus device address does not match. "
                            f"Expected: {device_addr}, Received: {rx_data[0]}")

        # Check that the returned instruction is consistent with the request
        if rx_data[1] & 0b1111111!= instr:
            self._report(Event = "Unexpected_content", Received = rx_data)
            raise InvalidResponseError("Returned instruction does not match. "
                            f"Expected: {instr}, Received: {rx_data[1]}")

        # Check if the returned frame is an exception
        if (rx_data[1] & 0b10000000) != 0:
            self._report(Event = "Modbus Exception", Received = rx_data)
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
            self._report(Event = 'Frame_lenght_error', Received = rx_data)
            raise InvalidResponseError("Frame lenght error")
        # Check the frame content conformity 
        if rx_data[2] != 2 * nb_reg:  # 3rd byte == nb bytes ?
            self._report(Event = 'Unexpected_content', Received = rx_data)
            raise InvalidResponseError("Returned data lenght error")
        # Returned frame is conform
        self._report(Event = "Frame_OK", Received = rx_data)
        data = []
        for i in range (nb_reg):
            data.append((rx_data[3 + 2 * i] << 8) + rx_data[4 + 2 * i])
        return(data)
    
    def _decode_instr_5_6_16(self, rx_data : list, tx_data: list) -> None:
        if len(rx_data)!= 8:
            self._report(Event = "Frame_lenght_error", Received = rx_data)
            raise InvalidResponseError(f"Frame lenght error: {len(rx_data)} bytes received")
        # Check the frame content conformity (shall be an echo)
        if rx_data[2:6] != tx_data[2:6]:
            self._report(Event = "Unexpected_content", Received = rx_data)
            raise InvalidResponseError("Returned content does not match")
        ### J'ai un doute pour 'Frame_OK', on pourrait trouver mieux ?
        self._report(Event = "Frame_OK", Received = rx_data)
        return

    def _decode_instr_8(self, rx_data : list, subfunction: int) -> int:
        # Check the frame length conformity
        if len(rx_data)!= 8:
            self._report(Event = "Frame_lenght_error", Received = rx_data)
            raise InvalidResponseError("Frame lenght error")
        # Check the diagnostic subfunction conformity
        if (rx_data[2] << 8 ) + rx_data[3] != subfunction:
            self._report(Event = "Unexpected_content", Received = rx_data)
            raise InvalidResponseError("Returned sub-function error")
        # Returned frame is conform
        self._report(Event = "Frame_OK", Received = rx_data)
        return((rx_data[4] << 8) + rx_data[5])
    
    def _decode_instr_11(self, rx_data : list) -> dict:
        if len(rx_data) != 8:
            self._report(Event = "Frame_lenght_error", Received = rx_data)
            raise InvalidResponseError("Frame lenght error")
        self._report(Event = "Frame_OK", Received = rx_data)
        dict = {}
        dict["Status"] = (rx_data[2] << 8) + rx_data[3]
        dict["Event count"] = (rx_data[4] << 8) + rx_data[5]
        return(dict)

    def _decode_instr_12(self, rx_data : list) -> dict:
        # According to the Modbus specification, Event count is not the number
        # of recorded event but the number of successful message completion
        byte_count = rx_data[2]
        # Status, event count and message count are always present (6 bytes)
        if byte_count < 6 or len(rx_data) != byte_count + 5:
            self._report(Event = "Frame_lenght_error", Received = rx_data)
            raise InvalidResponseError("Frame lenght error")
        self._report(Event = "Frame_OK", Received = rx_data)
        nb_events = byte_count - 6
        dict = {}
        dict["Status"] = (rx_data[3] << 8) + rx_data[4]
        dict["Event count"] = (rx_data[5] << 8) + rx_data[6]
        dict["Message count"] = (rx_data[7] << 8) + rx_data[8]
        dict["Events"] = rx_data[9 : 9 + nb_events]
        return(dict)
    
    def _decode_instr_17(self, rx_data : list) -> dict:
        byte_count = rx_data[2]
        # The run indicator status is always present (1 byte)
        if byte_count < 1 or len(rx_data) != byte_count + 5:
            self._report(Event = "Frame_lenght_error", Received = rx_data)
            raise InvalidResponseError("Frame lenght error")
        id_length = byte_count - 1
        if rx_data[byte_count + 2] == 0:
            run_indicator_status = "OFF"
        elif rx_data[byte_count + 2] == 0xFF:
            run_indicator_status = "ON"
        else:
            self._report(Event = "Unexpected_content", Received = rx_data)
            raise InvalidResponseError("Unexpected value for run indicator status field")
        self._report(Event = "Frame_OK", Received = rx_data)
        dict = {}
        if id_length == 1:
            # New firmwares: 8-bit numeric ID
            dict["Server ID"] = rx_data[3]
        else:
            # Historical firmwares: ID is a string
            dict["Server ID"] = ''.join(chr(c) for c in rx_data[3 : 3 + id_length])
        dict["Run indicator status"] = run_indicator_status
        return(dict)

    def _decode_instr_22(self, rx_data : list, tx_data: list) -> None:
        if len(rx_data)!= 10:
            self._report(Event = "Frame_lenght_error", Received = rx_data)
            raise InvalidResponseError(f"Frame lenght error: {len(rx_data)} bytes received")
        # Check the frame content conformity (shall be an echo)
        if rx_data[2:8] != tx_data[2:8]:
            self._report(Event = "Unexpected_content", Received = rx_data)
            raise InvalidResponseError("Returned content does not match")
        self._report(Event = "Frame_OK", Received = rx_data)
        return  

    def _decode_instr_43(self, rx_data : list, idcode : int) -> dict:
        # MEI type = 14: Read device identification                     
        if rx_data[2] == 14:
            if len(rx_data) < 10:
                self._report(Event = "Frame_lenght_error", Received = rx_data)
                raise InvalidResponseError("Frame lenght error")
            if rx_data[3] != idcode:
                self._report(Event = "Unexpected_content", Received = rx_data)
                raise InvalidResponseError("Returned idcode error")
            # rx_data[4] = conformity level
            if rx_data[4] not in [0x01, 0x02, 0x03, 0x81, 0x82, 0x83]:
                self._report(Event = "Unexpected_content", Received = rx_data)
                raise InvalidResponseError("Conformity level byte value is invalid")
            # rx_data[5] = more follows. 0x00 = nothing follows, 0xFF = more follows
            if rx_data[5] not in [0x00, 0xFF]:
                self._report(Event = "Unexpected_content", Received = rx_data)
                raise InvalidResponseError("More follow byte value is invalid")
            if rx_data[5] == 0xFF:
                self._report(Event = "Unexpected_content", Received = rx_data)
                raise InvalidResponseError("More follow option is not supported")
            if rx_data[6] != 00:
                self._report(Event = "Unexpected_content", Received = rx_data)
                raise InvalidResponseError("Next object id error")
            number_of_objects = rx_data[7]
            object_position = 8                     # First object ID position in rx_data is on byte 8
            object_dict = {}
            for i in range(0, number_of_objects):
                if len(rx_data) < object_position + 4:      # Object id, object length and CRC
                    self._report(Event = "Frame_lenght_error", Received = rx_data)
                    raise InvalidResponseError("Frame lenght error")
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
            self._report(Event = "Frame_OK", Received = rx_data)
            return(object_dict)
        self._report(Event = "Unexpected_content", Received = rx_data)
        raise InvalidResponseError(f"Returned MEI type error. Expected: 14, Received: {rx_data[2]}")
    
    def _receive_frame(self, mode):
     # Receive the first bytes within timeout
        rx_data = list(self.serial_link.read(5))
        if len(rx_data) == 0:          # Received list is empty (timeout)
            self._report(Event = 'No_response', Received = None)
            raise NoResponseError("Empty frame")
        if len(rx_data) < 5:           # Received list length is < 5 bytes
            self._report(Event = 'Frame_lenght_error', Received = rx_data)
            raise InvalidResponseError("Frame lenght error")
        if mode == 'fast': 
            return self._fast_reception(rx_data)
        else: 
            return self._legacy_reception(rx_data)

    def _fast_reception(self, rx_data: list) -> list:
        # --- Modbus reception in fast mode
        # (computation of the expected receveid frame lenght instead of timeout)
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
                    # Expected frame size is increased from object lenght + 2 bytes
                    rx_data.extend(list(self.serial_link.read(object_length + 2)))
                    expected_length += 2
                    index += object_length + 2
         # If the function is not supported in fast mode, turn to legacy mode
        else:
            self._report(Event = "Received frame can't be decoded in fast mode, turn to legacy mode")
            return self._legacy_reception(rx_data)
        
        # If the expected frame length is not received, wait for T1.5 timeout and read the remaining bytes 
        if len(rx_data) < expected_length:
            time.sleep(self.t15)
            if self.serial_link.in_waiting == 0:
                self._report(Event = "A T1.5 timeout occured before receiving all expected data")
            bytes_to_read = expected_length - len(rx_data)
            rx_data.extend(list(self.serial_link.read(bytes_to_read)))
        
        time.sleep(self.t35)
        
        # If some unexpected data comes in the receive buffer after reading the expected frame length.
        while self.serial_link.in_waiting != 0:
            extra_data = list(self.serial_link.read(self.serial_link.in_waiting))
            self._report(Event = "Extra data received before T3.5 timeout", Received = extra_data)
            time.sleep(self.t35)
        return rx_data
    
    def _legacy_reception(self, rx_data: list) -> list:
        # --- Modbus reception in legacy mode (wait for a timeout)
        # According to the client system (computer, OS, RS485 transceiver...)
        # Legacy mode can catch additionnal bytes or lose pieces of frame
        # This is due to serial link latency that can be > T1.5 timeout 
        # Legacy mode is not recommanded
        # Legacy mode can be used in debug to catch a modbus string while ignoring the expected lenght
        time.sleep(self.t15)
        while self.serial_link.in_waiting != 0:
            rx_data.extend(list(self.serial_link.read(
                                        self.serial_link.in_waiting)))
            time.sleep(self.t15)
        # Sometimes, an extra 0xFF byte is received
        # The issue is not identified but patched by removing the last byte
        if rx_data[-1] == 0xFF and _crc16(rx_data) != 0:
            self._report(Event = "Extra 0xFF byte error", Received = rx_data)
            rx_data.pop()
        # T3.5 timeout
        time.sleep(self.t35 - self.t15)
        while self.serial_link.in_waiting != 0:
            # Extra data is reveived before the T3.5 timeout
            extra_data = list(self.serial_link.read(self.serial_link.in_waiting))
            self._report(Event = "Extra data received before T3.5 timeout", Received = extra_data)
            time.sleep(self.t35)
        return rx_data