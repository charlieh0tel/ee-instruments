"""What pyvisa-py's VXI-11 session leaves out: the abort channel for a
resource behind a LAN/GPIB gateway, and device_local.

The session is reached through `resource.visalib.sessions[resource.session]`
(pyvisa-py 0.8.1, pyvisa_py/tcpip.py `TCPIPInstrVxi11`), for its host, core
port, link, device name and timeouts.

Go to local.  local() calls `device_local` on the session's own core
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

gateway_link() makes a second core connection, creates and destroys a link
of its own to the same device to learn the abort port, and returns a
GatewayLink.  Its abort() connects to that port, calls
`device_abort(link)` for the resource's link and disconnects.  The RPC
client, packer and unpacker are pyvisa-py's (protocols/rpc.py, vxi11.py).

Only for a device that is not the host itself (`gpib0,11`, not `inst0`):
an instrument with its own LAN port gets no second link and no abort.

THE ABORT IS NOT TRIED ON A GATEWAY.  Written from the VXI-11 specification and
pyvisa-py's source, and run only against a fake server
(tests/fake_vxi11.py).  So no driver asks for it: scpi.Connection's
ABORT_CHANNEL is false, and a driver sets it true once it is tried.

pyproject.toml holds pyvisa-py to the versions this is read against, and
scpi imports this module only when it uses it.

To check on an E5810A:

- that `create_link` on a second connection answers an abort port, and
  that the second link, created and destroyed, disturbs neither the bus
  nor the first;
- that the gateway takes `device_abort` on a new connection for a link
  made on another;
- after a read timed out: that the abort frees the gateway at once (the
  next operation works, with no wait for the rest of the read's timeout);
- that the aborted read's RPC then answers error 23 (abort), which
  pyvisa-py drops as a reply to an older call (rpc.py, `do_call`);
- whether a device clear is still needed after it (settle() sends one);
- that an abort with nothing pending does nothing.

Another thing to try for a gateway left busy: the "Clear ALL Pending
Operations" button of the E5810A's instruments page
(`/html/instrumentspage.html`, the form's `whichbutton` set to `toexpire`),
which the page says makes all timeouts expire at once, for every client.
Not tried, and nothing here uses it.
"""

import logging
import random
from typing import Any

import pyvisa
from pyvisa_py.protocols import rpc, vxi11, xdrlib
from pyvisa_py.tcpip import VXI11_ERRORS_TO_VISA, TCPIPInstrVxi11, Vxi11CoreClient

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
