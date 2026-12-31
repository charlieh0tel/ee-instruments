"""What pyvisa-py's VXI-11 session leaves out: the abort channel for a
resource behind a LAN/GPIB gateway, device_local, and whether anything
listens at a gateway's GPIB address.

The session is reached through `resource.visalib.sessions[resource.session]`
(pyvisa-py 0.8.1, pyvisa_py/tcpip.py `TCPIPInstrVxi11`), for its host, core
port, link, device name and timeouts.

Go to local.  `local()` calls `device_local` on the session's own core
client, which has it (protocols/vxi11.py `CoreClient.device_local`), with
the session's lock and I/O timeouts.  Nothing in pyvisa-py calls it:
`control_ren()` on a TCPIP resource answers that the operation is not
supported (sessions.py `gpib_control_ren`).  python-vxi11's
`Instrument.local()` is the same RPC.

Abort.  VXI-11 (rev. 1.0, `device_abort`) ends the operation in
progress on a link through a second RPC program, the async channel
(0x0607B0 version 1, procedure 1), on the TCP port `create_link` answers.
A gateway that still waits on the bus for a read its client gave up on is
what it is for.

pyvisa-py does not use it: `TCPIPInstrVxi11.after_parsing()` drops the
abort port `create_link` answers, and nothing calls `DEVICE_ABORT`, though
protocols/vxi11.py has its constants.

`gateway_link()` makes a second core connection, creates and destroys a link
of its own to the same device to learn the abort port, and returns a
`GatewayLink`.  Its `abort()` connects to that port, calls
`device_abort(link)` for the resource's link and disconnects.  The RPC
client, packer and unpacker are pyvisa-py's (protocols/rpc.py, vxi11.py).

Listener.  `has_listener()` says whether a device on a gateway's GPIB
listens at an address, with no data sent it.  On a connection of its own it
links to the gateway's interface (`gpib0`, no address) and drives the bus
by VXI-11.2's `device_docmd`: with ATN, the command bytes unlisten, the
gateway's own talk address and the listen address; ATN off; then NDAC,
which a listener holds true and which is false with none (IEEE 488.1).
After it ATN is on again and unlisten sent.  Without the talk address an
E5810A reads NDAC 0 whatever is there.  REN is on, so what listened is left
in remote.  It is None, logged, where the gateway answers one of these with
an error.

The abort is only for a device that is not the host itself (`gpib0,11`, not
`inst0`): an instrument with its own LAN port gets no second link and no abort.

AN E5810A DOES NOT ANSWER THE ABORT, and closes the abort port with the core
connection that was given it, here a second one, closed at once.  Written from
the VXI-11 specification and pyvisa-py's source, the abort has worked only
against a fake server (tests/fake_vxi11.py).  So no driver asks for it:
scpi.Connection's `ABORT_CHANNEL` is false.

pyproject.toml holds pyvisa-py to the versions this is read against, and
scpi imports this module only when it uses it.

# Testing

.. include:: ../../docs/testing/vxi11_link.md
   :start-line: 2
"""

import logging
import random
import re
import struct
import time
from typing import Any

import pyvisa
from pyvisa_py.protocols import rpc, vxi11, xdrlib
from pyvisa_py.tcpip import VXI11_ERRORS_TO_VISA, TCPIPInstrVxi11, Vxi11CoreClient

from ee_instruments.scpi import host_resolved, lan_instrument

logger = logging.getLogger(__name__)

# How long a connection to the gateway may take, ms.
OPEN_TIMEOUT_MS = 2000
# The name of a host's own device starts with this (VXI-11.3: inst0).
_OWN_DEVICE = "inst"
# Bits of a client ID, as pyvisa-py draws its own.
_CLIENT_ID_BITS = 31
# What a failed RPC raises, besides OSError: no connection or a refused or
# malformed reply.
_RPC_ERRORS = (rpc.RPCError, xdrlib.Error, EOFError)

# device_docmd's commands on a gateway's interface (VXI-11.2).
SEND_COMMAND = 0x020000
BUS_STATUS = 0x020001
ATN_CONTROL = 0x020002
# What BUS_STATUS is asked for: the NDAC line, and the gateway's own GPIB
# address.
NDAC = 3
BUS_ADDRESS = 8
# The command bytes of IEEE 488.1: unlisten, and what a talk and a listen
# address is added to.
UNLISTEN = 0x3F
TALK = 0x40
LISTEN = 0x20
# The highest primary address: the next one's listen byte is UNLISTEN.
MAX_GPIB_ADDRESS = 30
# From ATN off to the reading of NDAC, s: as tried.
LISTENER_SETTLE_S = 0.01
# A bus command's I/O timeout and lock timeout, ms: as tried.
DOCMD_TIMEOUT_MS = 5000
# A device with a primary address alone, `gpib0,18`: its interface, its
# address.
_GPIB_DEVICE = re.compile(r"(gpib\d*),(\d+)", re.IGNORECASE)
# device_docmd's 16-bit integers, in network order.
_SHORT = struct.Struct(">H")


class _AbortClient(rpc.RawTCPClient):  # type: ignore[misc]
    """The async channel: device_abort, its one procedure."""

    def __init__(self, host: str, port: int) -> None:
        self.packer = vxi11.Vxi11Packer()
        self.unpacker = vxi11.Vxi11Unpacker(b"")
        super().__init__(
            host,
            vxi11.DEVICE_ASYNC_PROG,
            vxi11.DEVICE_ASYNC_VERS,
            port,
            OPEN_TIMEOUT_MS,
        )

    def device_abort(self, link: int) -> int:
        """The Device_Error the server answers, 0 for none."""
        error: int = self.make_call(
            vxi11.DEVICE_ABORT,
            link,
            self.packer.pack_device_link,
            self.unpacker.unpack_device_error,
        )
        return error


def _raise_for(error: int) -> None:
    """A VXI-11 Device_Error as pyvisa's, for 0 nothing."""
    if error:
        raise pyvisa.errors.VisaIOError(
            VXI11_ERRORS_TO_VISA.get(error, pyvisa.constants.StatusCode.error_io)
        )


class GatewayLink:
    """A resource's VXI-11 link, and the port its abort channel is on."""

    def __init__(self, host: str, abort_port: int, link: int) -> None:
        self.host = host
        self.abort_port = abort_port
        self.link = link

    def abort(self) -> None:
        """End the operation in progress on the link.  Raises OSError if the
        gateway cannot be reached or does not answer within pyvisa-py's RPC
        timeout, and pyvisa.errors.VisaIOError for an error it answers."""
        try:
            client = _AbortClient(self.host, self.abort_port)
            try:
                answered = client.device_abort(self.link)
            finally:
                client.close()
        except _RPC_ERRORS as error:
            raise ConnectionError(
                f"{self.host}: VXI-11 abort on port {self.abort_port}: {error!r}"
            ) from error
        _raise_for(answered)


def _session(resource: object) -> Any:
    """The pyvisa-py VXI-11 session behind a pyvisa resource, or None."""
    sessions = getattr(getattr(resource, "visalib", None), "sessions", None)
    if sessions is None:
        return None
    session = sessions.get(getattr(resource, "session", None))
    return session if isinstance(session, TCPIPInstrVxi11) else None


def local(resource: object) -> bool:
    """The instrument of a pyvisa-py VXI-11 resource back to its front
    panel, by `device_local`; False, with nothing sent, for any other
    resource.  Raises pyvisa.errors.VisaIOError for an error the server
    answers and OSError if it does not answer."""
    if (session := _session(resource)) is None:
        return False
    _raise_for(
        session.interface.device_local(
            session.link, 0, session.lock_timeout, session._io_timeout
        )
    )
    return True


def _abort_port(session: Any, device: str) -> int:
    """The abort port `create_link` answers for a link of our own, which
    is destroyed at once."""
    core = Vxi11CoreClient(
        session.interface.host, session.interface.port, OPEN_TIMEOUT_MS
    )
    try:
        error, link, abort_port, _ = core.create_link(
            random.getrandbits(_CLIENT_ID_BITS), False, session.lock_timeout, device
        )
        _raise_for(error)
        _raise_for(core.destroy_link(link))
    finally:
        core.close()
    port: int = abort_port
    return port


def gateway_link(resource: object) -> GatewayLink | None:
    """The link of a pyvisa-py VXI-11 resource for a gateway's device, with
    its abort port; None for any other resource, and, logged, when the
    gateway does not give the port."""
    if (session := _session(resource)) is None:
        return None
    device: str = session.parsed.lan_device_name
    if device.lower().startswith(_OWN_DEVICE):
        return None
    host: str = session.interface.host
    try:
        port = _abort_port(session, device)
    except (*_RPC_ERRORS, OSError, pyvisa.errors.VisaIOError) as error:
        logger.warning("%s: no VXI-11 abort channel for %s: %r", host, device, error)
        return None
    if not port:
        logger.warning("%s: no VXI-11 abort port for %s", host, device)
        return None
    return GatewayLink(host, port, session.link)


class _Bus:
    """A gateway's GPIB, by device_docmd on a link to its interface.  Each
    method raises pyvisa.errors.VisaIOError for an error it answers."""

    def __init__(self, core: Any, link: int) -> None:
        self._core = core
        self._link = link

    def _command(self, command: int, data: bytes, *, item_size: int) -> bytes:
        error, answered = self._core.device_docmd(
            self._link,
            0,
            DOCMD_TIMEOUT_MS,
            DOCMD_TIMEOUT_MS,
            command,
            True,
            item_size,
            data,
        )
        _raise_for(error)
        return bytes(answered)

    def send(self, *commands: int) -> None:
        """Command bytes, sent with ATN."""
        self._command(SEND_COMMAND, bytes(commands), item_size=1)

    def set_attention(self, *, on: bool) -> None:
        self._command(ATN_CONTROL, _SHORT.pack(on), item_size=_SHORT.size)

    def status(self, item: int) -> int:
        """NDAC or BUS_ADDRESS."""
        answered = self._command(BUS_STATUS, _SHORT.pack(item), item_size=_SHORT.size)
        value: int
        (value,) = _SHORT.unpack(answered)
        return value

    def has_listener(self, address: int) -> bool:
        own_address = self.status(BUS_ADDRESS)
        try:
            self.send(UNLISTEN, TALK + own_address, LISTEN + address)
            self.set_attention(on=False)
            time.sleep(LISTENER_SETTLE_S)
            return bool(self.status(NDAC))
        finally:
            self.set_attention(on=True)
            self.send(UNLISTEN)


def has_listener(resource_name: str) -> bool | None:
    """Whether anything listens at the address of a gateway's GPIB device,
    `TCPIP::<gateway>::gpib0,<address>::INSTR`, which is sent no data and
    is left in remote.  None, with nothing sent, for any other resource
    name, one with a secondary address among them; None, logged, when the
    gateway does not say.  Raises OSError if the gateway cannot be reached
    or does not answer in time."""
    if (parsed := lan_instrument(resource_name)) is None:
        return None
    if (device := _GPIB_DEVICE.fullmatch(parsed.lan_device_name)) is None:
        return None
    interface, address = device[1], int(device[2])
    if address > MAX_GPIB_ADDRESS:
        return None
    host, _, port = parsed.host_address.partition(",")
    try:
        with host_resolved(host):
            core = Vxi11CoreClient(host, int(port) if port else None, OPEN_TIMEOUT_MS)
    except _RPC_ERRORS as unreachable:
        raise ConnectionError(f"{host}: VXI-11: {unreachable}") from unreachable
    try:
        error, link, _, _ = core.create_link(
            random.getrandbits(_CLIENT_ID_BITS), False, DOCMD_TIMEOUT_MS, interface
        )
        _raise_for(error)
        try:
            return _Bus(core, link).has_listener(address)
        finally:
            core.destroy_link(link)
    except (*_RPC_ERRORS, struct.error, pyvisa.errors.VisaIOError) as refused:
        logger.warning(
            "%s: does not say what listens on %s: %r", host, interface, refused
        )
        return None
    finally:
        core.close()
