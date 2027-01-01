#!/usr/bin/env python3
"""
List the available serial ports and ask for a selection in the terminal.
Dependency: pyserial (`pip install pyserial`)
"""

from typing import Optional
import sys
from serial.tools import list_ports


def list_serial_ports():
    """Return a list of list_ports_common.ListPortInfo objects"""
    return list(list_ports.comports())


def pretty_print_ports(ports):
    if not ports:
        print("No serial port found.")
        return
    print("Available serial ports:")
    for i, p in enumerate(ports, start=1):
        # p.device: port name (COM3 or /dev/ttyUSB0 for example)
        # p.description, p.hwid: additional information
        print(f"  [{i}] {p.device}\t- {p.description}\t({p.hwid})")


def ask_user_choice(ports) -> Optional[str]:
    """
    Ask the user to choose a port. Return p.device (str),
    or None if nothing is chosen.
    """
    if not ports:
        return None

    if len(ports) == 1:
        # Only one port: offer to use it
        only = ports[0].device
        ans = input(f"Only one port found ({only}). Use it? [Y/n] ").strip().lower()
        if ans in ("", "y", "yes"):
            return only
        return None

    while True:
        s = input("Type the number of a port (or 'q' to quit): ").strip()
        if s.lower() in ("q", "quit", "exit"):
            return None
        if not s:
            print("Type a number or 'q'.")
            continue
        if not s.isdigit():
            print("Invalid input: type a number.")
            continue
        n = int(s)
        if 1 <= n <= len(ports):
            return ports[n - 1].device
        print(f"Number out of range (1..{len(ports)}).")


def select_com_port() -> Optional[str]:
    ports = list_serial_ports()
    pretty_print_ports(ports)
    chosen = ask_user_choice(ports)
    if chosen:
        print(f"Selected port: {chosen}")
    else:
        print("No port selected.")
    return chosen


if __name__ == "__main__":
    select_com_port()