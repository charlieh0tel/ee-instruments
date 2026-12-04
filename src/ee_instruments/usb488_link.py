"""What pyvisa-py's USB instrument leaves out: go to local and the status
byte, by USB488 class requests.  NO DEVICE CLEAR: see the end.

pyvisa-py's USB instrument (`USB0::<vendor>::<product>::<serial>::0::INSTR`;
pyvisa-py 0.8.1, pyvisa_py/usb.py `USBInstrSession`, protocols/usbtmc.py
`USBTMC`) has no device clear, no read_stb and no go to local: `clear()`
and `read_stb()` answer that the operation is not supported
(sessions.py).  Of the USB488 requests it sends one, REN_CONTROL with
wValue 1, on open, to an interface whose capabilities have it.

The session is reached through `resource.visalib.sessions[resource.session]`.
Its `interface` is the USBTMC object: `usb_dev` (the pyusb device),
`usb_intf.bInterfaceNumber`, `usb_send_ep`, `usb_recv_ep`, `timeout` (ms)
and `usb_intr_in`, the interface's interrupt-IN endpoint, None for an
interface that has none (protocols/usbutil.py `find_endpoint`).  A session
without those is logged and taken for a resource this module cannot serve.

A class request is a control transfer with bmRequestType 0xA1 (class,
interface, IN) and wIndex the interface number.  The first byte of every
answer is USBTMC_status, 0x01 for success.  Seen on a Rohde & Schwarz
SMB100A (USB ID 0aad:0054; interface class 0xFE, subclass 3, protocol 1,
which is USB488):

- GET_CAPABILITIES, bRequest 7, wValue 0, 0x18 bytes: answered
  `01 00 00 01 00 01 00 00 00 00 00 00 00 01 07 0f` and zeros.  Byte 14 is
  the USB488 interface capabilities: bit 2 a 488.2 USB488 interface, bit 1
  REN_CONTROL, GO_TO_LOCAL and LOCAL_LOCKOUT accepted, bit 0 TRIGGER
  accepted.  Byte 15 is the device capabilities.
- GO_TO_LOCAL, bRequest 161, wValue 0, 1 byte: answered 0x01, and the
  generator went to its front panel.  Sent last in a session it leaves the
  generator in local; a query after it puts the generator in remote again.
- REN_CONTROL, bRequest 160, wValue 1 or 0, 1 byte: answered 0x01 for both.
  Not sent here.
- READ_STATUS_BYTE, bRequest 128, wValue a tag from 2 to 127, 3 bytes:
  answered `01 <tag> 00`, and the status byte then came as a packet of two
  bytes on the interrupt-IN endpoint, `0x80 | tag` and the status byte
  (`85 00` for tag 5).  With earlier interrupt packets left unread, the
  request answered status 0x20 (STATUS_INTERRUPT_IN_BUSY) instead.

So status_byte() reads and drops what the interrupt endpoint holds, with a
short timeout, before each request, takes 0x20 to mean that again and a new
request, and always reads the packet it asked for.  Service request
packets (`81 <status byte>`) are dropped with the rest: nothing here reads
them.  For an interface with no interrupt-IN endpoint, USB488 (rev. 1.0)
puts the status byte in the third byte of the answer.

local() asks the capabilities for bit 1 before GO_TO_LOCAL, and
status_byte() for bit 2 before READ_STATUS_BYTE; they are read once for a
resource.

Tried on the SMB100A through scpi.Connection: status_byte() read 0x04 with
an error queued and 0 once it was read, about 90 times a second, and
local() was answered success (sent by hand it put the generator back to
its front panel).  Not tried, and written from the standard: the status
byte of an interface with no interrupt-IN endpoint.

pyproject.toml holds pyvisa-py to the versions this is read against, and
scpi imports this module only when it uses it.

NO DEVICE CLEAR, and none is to be added from the standard alone.
USBTMC's (rev. 1.0) was tried on the SMB100A as the
standard has it: INITIATE_CLEAR (bRequest 5), CHECK_CLEAR_STATUS (6) until
it is no longer pending, then the bulk-OUT halt cleared.  Every step
answered success, and the generator then refused every bulk-OUT write
until its USB cable was unplugged and plugged in.  Reading the bulk-IN
endpoint empty, clearing the halt of both endpoints,
INITIATE_ABORT_BULK_OUT and a port reset did not recover it.  So this
module can send three requests (Request) and no other, and
scpi.Connection.clear() logs that a USB resource has no device clear.
"""

import itertools
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from enum import IntEnum
from typing import Any
from weakref import WeakKeyDictionary

import usb.core
from pyvisa_py.usb import USBInstrSession

logger = logging.getLogger(__name__)

# bmRequestType of a class request: device to host, class, interface.
_REQUEST_TYPE = 0xA1


class Request(IntEnum):
    """The bRequest of each class request this module sends.  INITIATE_CLEAR
    (5) is not to be one of them: see the module's docstring."""

    GET_CAPABILITIES = 7
    READ_STATUS_BYTE = 128
    GO_TO_LOCAL = 161


# USBTMC_status values, the first byte of an answer.
STATUS_SUCCESS = 0x01
STATUS_INTERRUPT_IN_BUSY = 0x20

# GET_CAPABILITIES: the answer's length, and the offset in it of the USB488
# interface capabilities.
_CAPABILITIES_LENGTH = 0x18
_INTERFACE_CAPABILITIES = 14
# Bits of the USB488 interface capabilities: a 488.2 USB488 interface, and
# one that accepts REN_CONTROL, GO_TO_LOCAL and LOCAL_LOCKOUT.
CAPABILITY_USB488 = 1 << 2
CAPABILITY_REN_CONTROL = 1 << 1

# The tags of READ_STATUS_BYTE: 0 and 1 are not allowed (1 marks a service
# request's packet).
_FIRST_TAG = 2
_LAST_TAG = 127
# Set in the first byte of an interrupt packet, with the tag.
_NOTIFY = 0x80
# Lengths of the answers to READ_STATUS_BYTE and GO_TO_LOCAL.
_STATUS_BYTE_LENGTH = 3
_GO_TO_LOCAL_LENGTH = 1

# How long a read of the interrupt endpoint waits for a stale packet, ms.
DRAIN_TIMEOUT_MS = 10
# How long the packet with the status byte is waited for, ms.
NOTIFY_TIMEOUT_MS = 1000
# The most interrupt packets dropped before a request, and the most that
# are not the one asked for dropped after it.
MAX_STALE = 16
# How often READ_STATUS_BYTE is asked while the answer is
# STATUS_INTERRUPT_IN_BUSY.
STATUS_TRIES = 3


@dataclass
class _Link:
    """What is kept for one USBTMC interface."""

    # The USB488 interface capabilities, as GET_CAPABILITIES answered them.
    capabilities: int
    # The tags of its READ_STATUS_BYTE requests, without end.
    tags: Iterator[int]


# By pyvisa-py's USBTMC object, for as long as its session has it.
_links: WeakKeyDictionary[Any, _Link] = WeakKeyDictionary()


def _session(resource: object) -> Any:
    """The pyvisa-py USB instrument session behind a pyvisa resource, or
    None."""
    sessions = getattr(getattr(resource, "visalib", None), "sessions", None)
    if sessions is None:
        return None
    session = sessions.get(getattr(resource, "session", None))
    return session if isinstance(session, USBInstrSession) else None


def _request(
    interface: Any,
    request: Request,
    value: int,
    length: int,
    accepted: tuple[int, ...] = (STATUS_SUCCESS,),
) -> bytes:
    """The answer to a class request, of `length` bytes and with a status
    among `accepted`; OSError for any other."""
    answer = bytes(
        interface.usb_dev.ctrl_transfer(
            _REQUEST_TYPE,
            request,
            value,
            interface.usb_intf.bInterfaceNumber,
            length,
            timeout=interface.timeout,
        )
    )
    if len(answer) != length or answer[0] not in accepted:
        raise OSError(f"USB488 {request.name} answered {answer.hex(' ')!r}")
    return answer


def _link(interface: Any) -> _Link:
    """What is kept for the interface; its capabilities are asked for the
    first time only."""
    if (link := _links.get(interface)) is None:
        answer = _request(interface, Request.GET_CAPABILITIES, 0, _CAPABILITIES_LENGTH)
        link = _links[interface] = _Link(
            answer[_INTERFACE_CAPABILITIES],
            itertools.cycle(range(_FIRST_TAG, _LAST_TAG + 1)),
        )
    return link


def _capable(interface: Any, capability: int, request: Request) -> bool:
    """Whether the interface's capabilities have the bit; logged if not."""
    capabilities = _link(interface).capabilities
    if capabilities & capability:
        return True
    logger.warning(
        "USB488 interface capabilities 0x%02x: no %s", capabilities, request.name
    )
    return False


def _unexpected(error: AttributeError) -> None:
    logger.warning("pyvisa-py's USB session is not as expected (%r)", error)


def local(resource: object) -> bool:
    """The instrument of a pyvisa-py USB resource back to its front panel,
    by GO_TO_LOCAL: True if it was sent.  False, with nothing sent, for any
    other resource and, logged, for an interface whose capabilities do not
    have it or a session that is not as pyvisa-py 0.8 has it.  Raises
    OSError (usb.core.USBError for a transfer that failed) if the
    instrument does not answer success."""
    if (session := _session(resource)) is None:
        return False
    try:
        interface = session.interface
        if not _capable(interface, CAPABILITY_REN_CONTROL, Request.GO_TO_LOCAL):
            return False
        _request(interface, Request.GO_TO_LOCAL, 0, _GO_TO_LOCAL_LENGTH)
    except AttributeError as error:
        _unexpected(error)
        return False
    return True


def _packet(endpoint: Any, timeout_ms: int | None) -> bytes:
    packet: bytes = bytes(endpoint.read(endpoint.wMaxPacketSize, timeout_ms))
    return packet


def _drain(endpoint: Any) -> None:
    """Read and drop what the interrupt endpoint holds, MAX_STALE packets
    at most."""
    for _ in range(MAX_STALE):
        try:
            stale = _packet(endpoint, DRAIN_TIMEOUT_MS)
        except usb.core.USBTimeoutError:
            return
        logger.info("dropped a stale USB488 interrupt packet %r", stale.hex(" "))


def _notified(endpoint: Any, tag: int, timeout_ms: int | None) -> int:
    """The status byte of the interrupt packet with the tag; other packets
    before it are dropped."""
    for _ in range(MAX_STALE):
        packet = _packet(endpoint, timeout_ms)
        if len(packet) >= 2 and packet[0] == _NOTIFY | tag:
            return packet[1]
        logger.info(
            "dropped USB488 interrupt packet %r, not tag %d's", packet.hex(" "), tag
        )
    raise OSError(f"no USB488 interrupt packet for tag {tag}")


def _read_status_byte(interface: Any) -> int:
    endpoint = interface.usb_intr_in
    tags = _link(interface).tags
    for _ in range(STATUS_TRIES):
        if endpoint is not None:
            _drain(endpoint)
        tag = next(tags)
        status, answered_tag, in_answer = _request(
            interface,
            Request.READ_STATUS_BYTE,
            tag,
            _STATUS_BYTE_LENGTH,
            accepted=(STATUS_SUCCESS, STATUS_INTERRUPT_IN_BUSY),
        )
        if status == STATUS_INTERRUPT_IN_BUSY:
            continue
        if answered_tag != tag:
            raise OSError(
                f"USB488 READ_STATUS_BYTE answered tag {answered_tag} to {tag}"
            )
        if endpoint is None:
            return in_answer
        return _notified(endpoint, tag, NOTIFY_TIMEOUT_MS)
    raise OSError(
        f"USB488 READ_STATUS_BYTE: interrupt endpoint busy, {STATUS_TRIES} times"
    )


def status_byte(resource: object) -> int | None:
    """The status byte of the instrument of a pyvisa-py USB resource, by
    READ_STATUS_BYTE; nothing goes to its parser.  None, with nothing
    asked, for any other resource and, logged, for an interface that is
    not a 488.2 USB488 one or a session that is not as pyvisa-py 0.8 has
    it.  Raises OSError (usb.core.USBError for a transfer that failed or
    timed out) if the instrument does not answer it."""
    if (session := _session(resource)) is None:
        return None
    try:
        interface = session.interface
        if not _capable(interface, CAPABILITY_USB488, Request.READ_STATUS_BYTE):
            return None
        return _read_status_byte(interface)
    except AttributeError as error:
        _unexpected(error)
        return None
