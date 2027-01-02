"""Write firmware to a Peak Atlas DCA Pro (DCA75).

    peak_dca75_flash [--config FILE] [--serial SN] HEX

HEX is the file Peak's updater installs, `DCAPro0029.hex` for firmware 0029;
it is not in this repository.  It is encrypted, so that it is whole and fills
the DCA75's program memory is all that can be told of it.  It is checked
before anything is sent, and the bootloader's memory map before anything is
erased: one that is not MEMORY is refused, and the unit restarted as it was.

The unit's identity and calibration constants are printed before, and read
again after: a serial number or a constant that differs is an error.  It
takes about 30 s.

Stopped once the memory is erased, by Ctrl-C or anything else, the unit stays
in its bootloader with no firmware, and the same command begins again there.
The bootloader cannot give the calibration, so it is then printed after, and
compared with nothing.

The bootloader is another USB device, 04d8:003c, and needs its own udev rule
beside peak_dca75's:

    SUBSYSTEM=="usb", ATTR{idVendor}=="04d8", ATTR{idProduct}=="003c", \\
        MODE="0660", GROUP="plugdev", TAG+="uaccess"

It is a HID device of 64-byte packets, the first byte a command:

    51  query; answers 51, the bytes of data a packet holds, the bytes at an
        address, then of each region its type, address and length
    52  erase the program memory; a query after it is answered once it is
    53  program: address, count, the data at the end of the packet
    54  the last data is sent
    55  restart

The sequence is that of Peak's PC software V1.1.25.147.

# Testing

.. include:: ../../docs/testing/peak_dca75_flash.md
   :start-line: 2
"""

import argparse
import contextlib
import hashlib
import logging
import struct
import sys
import time
from collections.abc import Callable, Iterator
from enum import IntEnum
from pathlib import Path
from types import TracebackType
from typing import Any, NamedTuple, Protocol, Self, TypeVar

import usb.core
import usb.util

from ee_instruments import cli
from ee_instruments.config import SERIAL
from ee_instruments.config import Config as Settings
from ee_instruments.peak_dca75 import (
    CONFIG_SECTION,
    NAME,
    NotFound,
    PeakDca75,
    add_serial_argument,
    connect,
    denied,
    find_device,
    usb_serial,
)

logger = logging.getLogger(__name__)

BOOTLOADER_PRODUCT = 0x003C
INTERFACE = 0
PACKET_BYTES = 64
TIMEOUT_S = 5.0
ERASE_TIMEOUT_S = 30.0
# How long the unit may take to come back as its bootloader, or from it; how
# often it is looked for; and how long it is left alone once there.
RETURN_TIMEOUT_S = 30.0
RETURN_POLL_S = 0.2
RETURN_SETTLE_S = 1.0


class Command(IntEnum):
    """The first byte of a packet."""

    QUERY = 0x51
    ERASE = 0x52
    PROGRAM = 0x53
    COMPLETE = 0x54
    RESET = 0x55


class Memory(NamedTuple):
    """The program memory: how much data a packet holds, the bytes at an
    address, and where it is."""

    packet_data: int
    address_bytes: int
    start: int
    length: int


MEMORY = Memory(packet_data=58, address_bytes=1, start=0x1000, length=0x1EC00)

# A query's answer: the command, Memory's first two, the region's type, its
# address and its length.
_QUERIED = struct.Struct("<BBBBII")
# A program packet's head: the command, the address, the count of data.
_PROGRAM = struct.Struct("<BIB")

# An Intel HEX record: ":", then in hex a count, an address, a type, the
# data and a checksum.
_RECORD_START = ":"
_RECORD_HEAD = struct.Struct(">BHB")
_DATA, _END, _HIGH_ADDRESS = 0, 1, 4


class HexError(ValueError):
    """A file that is not the DCA75's firmware, whole."""


def read_image(path: Path) -> bytes:
    """The program memory in an Intel HEX file.  Raises HexError unless it
    has each byte of MEMORY once, and no other."""
    data = bytearray(MEMORY.length)
    seen = bytearray(MEMORY.length)
    high = 0
    ended = False
    try:
        lines = path.read_text("ascii").split()
    except UnicodeDecodeError as error:
        raise HexError(f"{path}: not an Intel HEX file") from error
    for number, line in enumerate(lines, 1):
        address, kind, content = _record(line, f"{path}: record {number}")
        if ended:
            raise HexError(f"{path}: record {number}: after the end")
        if kind == _END:
            ended = True
        elif kind == _HIGH_ADDRESS:
            high = int.from_bytes(content, "big") << 16
        else:
            at = high + address - MEMORY.start
            until = at + len(content)
            if at < 0 or until > MEMORY.length or any(seen[at:until]):
                raise HexError(
                    f"{path}: record {number}: address {high + address:#x} is"
                    " not in the DCA75's program memory, or is there twice"
                )
            data[at:until] = content
            seen[at:until] = b"\1" * len(content)
    if not ended:
        raise HexError(f"{path}: cut short: no end record")
    if not all(seen):
        missing = MEMORY.start + seen.index(0)
        raise HexError(f"{path}: not the DCA75's firmware: nothing at {missing:#x}")
    return bytes(data)


def _record(line: str, where: str) -> tuple[int, int, bytes]:
    """A record's address, type and data."""
    try:
        raw = bytes.fromhex(line.removeprefix(_RECORD_START))
    except ValueError as error:
        raise HexError(f"{where}: not Intel HEX") from error
    size = _RECORD_HEAD.size + 1
    if not line.startswith(_RECORD_START) or len(raw) < size:
        raise HexError(f"{where}: not Intel HEX")
    count, address, kind = _RECORD_HEAD.unpack_from(raw)
    if len(raw) != count + size or sum(raw) % 256:
        raise HexError(f"{where}: wrong length or checksum")
    if kind not in {_DATA, _END, _HIGH_ADDRESS}:
        raise HexError(f"{where}: type {kind} is not known")
    return address, kind, raw[_RECORD_HEAD.size : -1]


class Transport(Protocol):
    """Passes packets to and from a bootloader."""

    def send(self, packet: bytes, *, timeout_s: float) -> None: ...

    def receive(self, *, timeout_s: float) -> bytes: ...

    def close(self) -> None: ...


class HidTransport:
    """A bootloader's two interrupt endpoints, taken from the kernel's HID
    driver."""

    def __init__(self, device: Any) -> None:
        """Raises OSError if the device cannot be opened."""
        self._device = device
        try:
            if device.is_kernel_driver_active(INTERFACE):
                device.detach_kernel_driver(INTERFACE)
            usb.util.claim_interface(device, INTERFACE)
            ends = list(device.get_active_configuration()[(INTERFACE, 0)])
        except usb.core.USBError as error:
            usb.util.dispose_resources(device)
            raise denied(error) from error
        self._out, self._in = (
            next(
                end.bEndpointAddress
                for end in ends
                if usb.util.endpoint_direction(end.bEndpointAddress) == way
            )
            for way in (usb.util.ENDPOINT_OUT, usb.util.ENDPOINT_IN)
        )

    def send(self, packet: bytes, *, timeout_s: float) -> None:
        try:
            sent = self._device.write(self._out, packet, round(timeout_s * 1000))
        except usb.core.USBTimeoutError as error:
            raise TimeoutError(f"not sent in {timeout_s} s") from error
        if sent != len(packet):
            raise OSError(f"{sent} bytes sent of {len(packet)}")

    def receive(self, *, timeout_s: float) -> bytes:
        try:
            return bytes(
                self._device.read(self._in, PACKET_BYTES, round(timeout_s * 1000))
            )
        except usb.core.USBTimeoutError as error:
            raise TimeoutError(f"no answer in {timeout_s} s") from error

    def close(self) -> None:
        usb.util.dispose_resources(self._device)


class Bootloader:
    """A DCA75's bootloader through `transport`.  Use as a context manager,
    which closes it."""

    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._transport.close()

    def _send(self, packet: bytes, *, timeout_s: float = TIMEOUT_S) -> None:
        self._transport.send(packet.ljust(PACKET_BYTES, b"\0"), timeout_s=timeout_s)

    def memory(self, *, timeout_s: float = TIMEOUT_S) -> Memory:
        """The program memory, as the bootloader has it."""
        self._send(bytes([Command.QUERY]), timeout_s=timeout_s)
        reply = self._transport.receive(timeout_s=timeout_s)
        if len(reply) != PACKET_BYTES or reply[0] != Command.QUERY:
            raise OSError(f"{NAME}: bootloader: answered {reply[:12].hex(' ')!r}")
        _, packet_data, address_bytes, _, start, length = _QUERIED.unpack_from(reply)
        return Memory(packet_data, address_bytes, start, length)

    def erase(self) -> None:
        """Erase the program memory, and wait until it is."""
        self._send(bytes([Command.ERASE]))
        self.memory(timeout_s=ERASE_TIMEOUT_S)

    def program(self, image: bytes) -> None:
        """Write the whole program memory, erased before."""
        if len(image) != MEMORY.length:
            raise ValueError(f"an image of {len(image)} bytes, not {MEMORY.length}")
        for at in range(0, len(image), MEMORY.packet_data):
            data = image[at : at + MEMORY.packet_data]
            head = _PROGRAM.pack(Command.PROGRAM, MEMORY.start + at, len(data))
            self._send(head + data.rjust(MEMORY.packet_data, b"\0"))
        self._send(bytes([Command.COMPLETE]))

    def reset(self) -> None:
        """Restart the unit, on its firmware if it has one."""
        self._send(bytes([Command.RESET]))


_R = TypeVar("_R")


def _awaited(find: Callable[[], _R]) -> _R:
    """What `find` returns, once the unit is back on the bus.  Raises its
    error if that lasts RETURN_TIMEOUT_S."""
    deadline = time.monotonic() + RETURN_TIMEOUT_S
    while True:
        try:
            return find()
        # Not there yet, or not the user's yet, or gone as it was opened.
        except OSError:
            if time.monotonic() > deadline:
                raise
        time.sleep(RETURN_POLL_S)


def _bootloader(*, serial: str | None) -> Any:
    return find_device(serial=serial, product=BOOTLOADER_PRODUCT)


@contextlib.contextmanager
def _unfinished() -> Iterator[None]:
    """Says what to do about a unit left with no firmware."""
    try:
        yield
    except BaseException:
        logger.error(
            "%s: in its bootloader with no whole firmware: run the same command again",
            NAME,
        )
        raise


def _report(unit: PeakDca75, when: str) -> bytes:
    """Prints a unit's identity and calibration, which it returns."""
    calibration = unit.calibration_bytes()
    print(f"{when}: {unit.identity()}")
    print(f"{when}: calibration {calibration.hex()}", flush=True)
    return calibration


def flash(image: bytes, *, serial: str | None) -> None:
    """Write the program memory of the unit of `serial`, or of the only one,
    or of one in its bootloader already.  Raises RuntimeError for a
    bootloader of another memory map, with nothing erased, and for a
    calibration that is not as before."""
    before = None
    try:
        unit = connect(serial=serial, any_firmware=True)
    except NotFound as error:
        try:
            device = _bootloader(serial=serial)
        except NotFound:
            raise error from None
        serial = usb_serial(device)
        print(f"{serial} is in its bootloader already", flush=True)
    else:
        with unit:
            serial = unit.state().serial
            before = _report(unit, "before")
            unit.enter_bootloader()
        _awaited(lambda: _bootloader(serial=serial))
        time.sleep(RETURN_SETTLE_S)
        device = _bootloader(serial=serial)
    with Bootloader(HidTransport(device)) as bootloader:
        memory = bootloader.memory()
        if memory != MEMORY:
            bootloader.reset()
            raise RuntimeError(
                f"{NAME}: the bootloader has {memory}, not {MEMORY}: nothing erased"
            )
        with _unfinished():
            print("erasing", flush=True)
            bootloader.erase()
            print("programming", flush=True)
            bootloader.program(image)
        bootloader.reset()
    with _awaited(lambda: connect(serial=serial, any_firmware=True)) as unit:
        after = _report(unit, "after")
    if before is not None and after != before:
        raise RuntimeError(f"{NAME}: the calibration is not as before")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Write firmware to a Peak Atlas DCA Pro (DCA75)."
    )
    cli.add_config_argument(parser)
    add_serial_argument(parser)
    parser.add_argument("file", type=Path, metavar="HEX", help="Peak's firmware file")
    args = parser.parse_args(argv)
    image = read_image(args.file)
    serial = args.serial
    if serial is None:
        serial = Settings.load(args.config).optional_string(CONFIG_SECTION, SERIAL)
    print(f"{args.file}: SHA-256 {hashlib.sha256(args.file.read_bytes()).hexdigest()}")
    flash(image, serial=serial)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
