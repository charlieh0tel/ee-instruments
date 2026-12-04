"""A fake of pyvisa-py's USB instrument session, for tests: the objects
usb488_link reaches, and a device that answers USB488 class requests as a
Rohde & Schwarz SMB100A did.

No USB: FakeSession is a pyvisa-py USBInstrSession made without opening
anything.
"""

from array import array
from collections import deque
from dataclasses import dataclass

import pyvisa
import usb.core
from fake_scpi import FakeResource
from pyvisa.constants import StatusCode
from pyvisa_py.usb import USBInstrSession

# bRequest values.
GET_CAPABILITIES = 7
READ_STATUS_BYTE = 128
REN_CONTROL = 160
GO_TO_LOCAL = 161
# USBTMC_status values.
SUCCESS = 0x01
INTERRUPT_IN_BUSY = 0x20
FAILED = 0x80
# What the generator answered GET_CAPABILITIES, but for byte 14, the USB488
# interface capabilities, which was SMB100A_CAPABILITIES.
CAPABILITIES = bytes.fromhex("01 00 00 01 00 01 00 00 00 00 00 00 00 01 00 0f") + bytes(
    8
)
INTERFACE_CAPABILITIES = 14
SMB100A_CAPABILITIES = 0x07
# The handle the fake library has the session under.
SESSION = 1


@dataclass(frozen=True)
class Transfer:
    """One control transfer received."""

    request_type: int
    request: int
    value: int
    index: int
    length: int
    timeout: int | None


class FakeInterruptEndpoint:
    """The interrupt-IN endpoint: packets wait in `packets` to be read."""

    wMaxPacketSize = 2

    def __init__(self) -> None:
        self.packets: deque[bytes] = deque()
        # The timeout of every read, in order.
        self.timeouts: list[int | None] = []

    def read(self, size: int, timeout: int | None = None) -> "array[int]":
        assert size == self.wMaxPacketSize
        self.timeouts.append(timeout)
        if not self.packets:
            raise usb.core.USBTimeoutError("Operation timed out")
        return array("B", self.packets.popleft())


class FakeDevice:
    """The pyusb device: answers the class requests of one interface.

    READ_STATUS_BYTE answers INTERRUPT_IN_BUSY while interrupt packets
    wait unread, as the generator did, and for the next `busy` requests
    whatever waits.  With `fails`, every transfer raises usb.core.USBError.
    `status` is the USBTMC_status of an answer that would be success.
    `wrong_tag` is added to the tag READ_STATUS_BYTE answers, `silent`
    leaves out its interrupt packet, and the packets in `ahead` come
    before it.
    """

    def __init__(
        self,
        endpoint: FakeInterruptEndpoint | None,
        *,
        interface_number: int,
        capabilities: int,
    ) -> None:
        self.endpoint = endpoint
        self.interface_number = interface_number
        self.capabilities = capabilities
        self.status_byte = 0
        self.busy = 0
        self.fails = False
        self.status = SUCCESS
        self.wrong_tag = 0
        self.silent = False
        self.ahead: list[bytes] = []
        # Whether the instrument is in remote.
        self.remote = True
        # Every control transfer received, in order.
        self.transfers: list[Transfer] = []

    def ctrl_transfer(
        self,
        bmRequestType: int,
        bRequest: int,
        wValue: int = 0,
        wIndex: int = 0,
        data_or_wLength: int | None = None,
        timeout: int | None = None,
    ) -> "array[int]":
        assert data_or_wLength is not None
        self.transfers.append(
            Transfer(bmRequestType, bRequest, wValue, wIndex, data_or_wLength, timeout)
        )
        if self.fails:
            raise usb.core.USBError("Pipe error")
        assert (bmRequestType, wIndex) == (0xA1, self.interface_number)
        return array("B", self._answer(bRequest, wValue)[:data_or_wLength])

    def _answer(self, request: int, value: int) -> bytes:
        if request == GET_CAPABILITIES:
            answer = bytearray(CAPABILITIES)
            answer[0] = self.status
            answer[INTERFACE_CAPABILITIES] = self.capabilities
            return bytes(answer)
        if request in (REN_CONTROL, GO_TO_LOCAL):
            if self.status == SUCCESS:
                self.remote = request == REN_CONTROL and bool(value)
            return bytes([self.status])
        # Anything else, INITIATE_CLEAR above all, fails the test.
        assert request == READ_STATUS_BYTE, request
        assert 2 <= value <= 127
        if self.status != SUCCESS:
            return bytes([self.status, value, 0])
        if self.busy or (self.endpoint is not None and self.endpoint.packets):
            self.busy = max(self.busy - 1, 0)
            return bytes([INTERRUPT_IN_BUSY, value, 0])
        tag = value + self.wrong_tag
        if self.endpoint is None:
            return bytes([SUCCESS, tag, self.status_byte])
        self.endpoint.packets.extend(self.ahead)
        self.ahead.clear()
        if not self.silent:
            self.endpoint.packets.append(bytes([0x80 | value, self.status_byte]))
        return bytes([SUCCESS, tag, 0])

    def requests(self) -> list[int]:
        """The bRequest of every transfer, in order."""
        return [transfer.request for transfer in self.transfers]


@dataclass
class FakeInterfaceDescriptor:
    """What usb488_link uses of pyusb's interface."""

    bInterfaceNumber: int


class FakeUsbtmc:
    """pyvisa-py's USBTMC object, as far as usb488_link reaches into it."""

    def __init__(
        self,
        *,
        interrupt: bool = True,
        interface_number: int = 0,
        capabilities: int = SMB100A_CAPABILITIES,
        timeout: int | None = 2000,
    ) -> None:
        self.usb_intr_in = FakeInterruptEndpoint() if interrupt else None
        self.usb_dev = FakeDevice(
            self.usb_intr_in,
            interface_number=interface_number,
            capabilities=capabilities,
        )
        self.usb_intf = FakeInterfaceDescriptor(interface_number)
        self.timeout = timeout


class FakeSession(USBInstrSession):  # type: ignore[misc]
    """A pyvisa-py USB instrument session that opened nothing."""

    def __init__(self, interface: object) -> None:
        self.interface = interface


class FakeLibrary:
    """pyvisa-py's library, as far as its sessions."""

    def __init__(self, session: object) -> None:
        self.sessions = {SESSION: session}


class FakeUsbResource(FakeResource):
    """A pyvisa resource of pyvisa-py's USB instrument: no device clear and
    no read_stb, and its session in its library."""

    def __init__(self, interface: object) -> None:
        super().__init__()
        self.visalib = FakeLibrary(FakeSession(interface))
        self.session = SESSION

    def read_stb(self) -> int:
        raise pyvisa.errors.VisaIOError(StatusCode.error_nonsupported_operation)

    def clear(self) -> None:
        raise pyvisa.errors.VisaIOError(StatusCode.error_nonsupported_operation)
