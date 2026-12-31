"""A SCPI instrument over pyvisa, with its settings as typed parameters.

`Connection` is the resource and its timeouts, for an instrument with no
error report to read.  `MessageInstrument` adds what is not SCPI: settings
sent, waited for and checked through `errors()` and `wait()`, which a command
language supplies.  `ScpiInstrument` supplies SCPI's.

Resources: a raw socket is `TCPIP::<host>::5025::SOCKET`; a GPIB instrument
behind a LAN gateway is `TCPIP::<gateway>::gpib0,<address>::INSTR`; one on
an Agilent 82357 adapter is `GPIB0::<address>::INSTR`, of
`pyvisa.ResourceManager("@agilent82357")` (the agilent-82357 package).
`resource_manager()` gives the manager for a name: that one for a name
starting `GPIB<board>::`, pyvisa-py's for any other.  `Connection.at()`
is a driver at a name, with that manager.

Terminations are pyvisa's unless a driver sets its own: `write()` ends a
message with CR LF, on GPIB with EOI on the line feed, and `read()` reads to
the end of the message (EOI) and strips blanks; a raw socket and a serial
port (`ASRL...`) get a line feed for both.  `write_bytes()` adds nothing.

A serial port is taken alone: one another program has open raises
`serial_port.PortInUse`, with nothing read or sent.

`connect()` opens the resource and sends the instrument nothing; `open()`
is that and what the driver sends to start.

On open: a device clear, then any stale output read and dropped, then the
error queue drained and cleared.  The read of stale output (`flush()`) is for
an instrument that speaks only when asked: it gives up, raising
`EndlessOutput`, on one that answers every read, which a driver must not
flush.  A 53132A behind an E5810A has handed an old
reading to the first query, and later queries then failed with I/O errors.
Behind a gateway flush() reads only what a serial poll says is there, by the
status byte's MAV, asked for FLUSH_TIMEOUT_S: a read with nothing to say
costs 10 s there (below), and queues -420 on some instruments.  On other
transports it reads until a read times out.

A write the instrument does not take, or a query it does not answer, in
time raises `TimeoutError`, whatever the transport: through a GPIB gateway
a timeout comes back as an I/O error, and pyvisa-py's USB backend raises a
ValueError raised while handling the transfer's ETIMEDOUT (pyvisa_py/
protocols/usbtmc.py, `USBRaw.write`), for a read too, which writes its
request first.  So every I/O error is taken for a timeout.  pyvisa-py's VXI-11
read answers an I/O error for any error of the server's but its timeout
(pyvisa_py/tcpip.py, `TCPIPInstrVxi11.read`): a device locked by another
link, a link the gateway no longer has after it restarted, an aborted
read.  Those raise `TimeoutError` too, and a driver that then settles
sends its device clear.

Through an E5810A gateway (VXI-11), a timed-out read leaves the gateway busy
until about 10 s after the read began; until then the next operation fails,
even a write it delivers (GATEWAY_BUSY_S; `gateway_host()` is the gateway of
a resource name).  So after a timed-out read (`settle()`) the pending
operation is aborted, where the resource can, and the next operation is a
device clear, tried a second time if it fails.

A resource can abort if it has an `abort()` (`Abortable`), or, for a driver
whose `ABORT_CHANNEL` is true, is pyvisa-py's for a gateway's device, by
VXI-11's abort channel (vxi11_link).  An E5810A does not answer the VXI-11
abort (docs/testing/vxi11_link.md), so `ABORT_CHANNEL` is false until a
driver is tried with a gateway that does.  A raw socket, a USB resource,
an instrument's own LAN port and the 82357 adapter, which aborts a
timed-out read itself, have none, and get the device clears alone.

pyvisa-py's VXI-11 raises EBADF for a host whose name does not resolve;
opening raises `HostNotFound` in its place.  It raises a bare Exception for
a VXI-11 link that is refused, as an E5810A refuses one (error 3) while a
read that was interrupted still waits; opening raises `ConnectionError`.

pyvisa-py's USB instrument has no device clear, no serial poll and no go
to local.  The last two are USB488 class requests (usb488_link).  There
is no device clear over USB, and usb488_link's docstring says why none is
to be added: `clear()` logs that and sends nothing.

vxi11_link and usb488_link are written against pyvisa-py's internals, so
each is imported only when it is used; if one cannot be imported, that is
logged and the resource gets nothing of it: no abort channel and no go to
local for a VXI-11 resource, no go to local and no serial poll for a USB
one.
"""

import errno
import importlib
import logging
import math
import re
import socket
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from types import ModuleType
from typing import Any, ClassVar, Generic, Protocol, Self, TypeVar, runtime_checkable

import pyvisa
from pyvisa.constants import RENLineOperation, StatusCode
from pyvisa.resources import GPIBInstrument

from ee_instruments import serial_port
from ee_instruments.units import MS_PER_S

logger = logging.getLogger(__name__)

# pyvisa's name for the agilent-82357 package's backend, a literal so that
# importing this module imports neither it nor pyusb; a test holds it to
# the package's.
AGILENT_82357_BACKEND = "@agilent82357"

# The modules written against pyvisa-py's internals: its VXI-11 session's
# and its USB instrument's.
VXI11_LINK = "ee_instruments.vxi11_link"
USB488_LINK = "ee_instruments.usb488_link"

# SCPI's INFinity; its not-a-number is 9.91e37.  A query answers one of
# them, or more, for a value there is not: no measurement, an open load.
INFINITY = 9.9e37
# VISA errors meaning the instrument gave no answer; the I/O error is also
# what pyvisa-py makes of every other error of a VXI-11 read.
NO_ANSWER = (StatusCode.error_timeout, StatusCode.error_io)
# How long flush() waits for stale output, by a read or, behind a gateway, by
# serial polls, and the time between those.
FLUSH_TIMEOUT_S = 0.5
FLUSH_POLL_S = 0.05
# The status byte's MAV, IEEE 488.2's bit for output waiting to be read.
MESSAGE_AVAILABLE = 1 << 4
# Bounds flush(), against an instrument that answers every read: the most
# messages it drops, and how long it reads for.
MAX_STALE = 100
FLUSH_LIMIT_S = 10.0
# Bounds the error-queue drain, against an instrument that never says no error.
MAX_ERRORS = 100
# SCPI's query for the oldest error, and its code for an empty error queue,
# the number before the comma.
ERROR_QUERY = "SYST:ERR?"
NO_ERROR = 0

# pyvisa's names for the backends, as a ResourceManager takes them:
# pyvisa-py, and the Agilent 82357 adapters' (the agilent-82357 package).
PYVISA_PY_BACKEND = "@py"
# A serial port's resource names start with this: `ASRL/dev/ttyACM0::INSTR`.
SERIAL_PREFIX = "ASRL"
# A gateway's GPIB device, in a resource name, starts with this: `gpib0,18`.
GATEWAY_DEVICE = "gpib"
# How long an E5810A gateway stays busy after a read through it timed out:
# until about 10 s after the read began (the note above).
GATEWAY_BUSY_S = 10.0
# pyvisa makes a backend's one manager without a lock: two threads at its
# first use would have two, and the first's end would close the other's
# resources.
_manager_lock = threading.Lock()
# A resource name on a GPIB board: `GPIB0::22::INSTR`, `GPIB::22`.
_GPIB_RESOURCE = re.compile(r"GPIB(\d*)::", re.IGNORECASE)

# A parameter's value.
T = TypeVar("T")
# An enumeration of SCPI mnemonics.
E = TypeVar("E", bound=StrEnum)


@runtime_checkable
class Resource(Protocol):
    """What this module uses of a pyvisa message-based resource."""

    timeout: float
    read_termination: str
    write_termination: str

    def write(self, message: str) -> int: ...

    def write_raw(self, message: bytes) -> int: ...

    def read(self) -> str: ...

    def read_bytes(self, count: int) -> bytes: ...

    def clear(self) -> None: ...

    def close(self) -> None: ...


@runtime_checkable
class PolledResource(Protocol):
    """A resource that answers a serial poll, as a GPIB instrument's does."""

    def read_stb(self) -> int: ...


@runtime_checkable
class Abortable(Protocol):
    """What ends the operation pending on a resource.  abort() raises
    OSError or pyvisa.errors.VisaIOError when it cannot."""

    def abort(self) -> None: ...


@runtime_checkable
class Localizable(Protocol):
    """A resource that returns its instrument to its front panel."""

    def local(self) -> None: ...


class ResourceOpener(Protocol):
    """A pyvisa resource manager."""

    def open_resource(self, resource_name: str, **kwargs: Any) -> object: ...


def resource_manager(resource_name: str) -> pyvisa.ResourceManager:
    """The resource manager that opens a resource name: the Agilent 82357
    adapters' backend for a GPIB board's (`GPIB0::22::INSTR`), whose boards
    AGILENT_82357_BOARDS assigns, and pyvisa-py for any other.  pyvisa
    keeps one manager a backend until it is closed, so resources of one
    backend share theirs.  Raises ValueError for what is no VISA resource
    name, which pyvisa would open with warnings, then refuse without naming
    it.  Threads may call it at once."""
    try:
        pyvisa.rname.ResourceName.from_string(resource_name)
    except pyvisa.rname.InvalidResourceName:
        raise ValueError(
            f"{resource_name!r}: not a VISA resource name, an interface and an"
            " address as in instruments.example.toml"
        ) from None
    with _manager_lock:
        if _GPIB_RESOURCE.match(resource_name):
            return pyvisa.ResourceManager(AGILENT_82357_BACKEND)
        return pyvisa.ResourceManager(PYVISA_PY_BACKEND)


def lan_instrument(resource_name: str) -> pyvisa.rname.TCPIPInstr | None:
    """A resource name `TCPIP::<host>::<device>::INSTR`, parsed; None for
    any other, and for what is not one."""
    try:
        parsed = pyvisa.rname.ResourceName.from_string(resource_name)
    except pyvisa.rname.InvalidResourceName:
        return None
    return parsed if isinstance(parsed, pyvisa.rname.TCPIPInstr) else None


def _serial_path(resource_name: str) -> str | None:
    """The path of a serial port's resource, `ASRL/dev/ttyACM0::INSTR`; None
    for any other resource name, a numbered port's among them."""
    try:
        parsed = pyvisa.rname.ResourceName.from_string(resource_name)
    except pyvisa.rname.InvalidResourceName:
        return None
    if not isinstance(parsed, pyvisa.rname.ASRLInstr):
        return None
    path = str(parsed.board)
    return path if path.startswith("/") else None


def gateway_host(resource_name: str) -> str | None:
    """The host of a LAN gateway's GPIB device
    (`TCPIP::<gateway>::gpib0,<address>::INSTR`); None for any other
    resource name, and for what is not one."""
    parsed = lan_instrument(resource_name)
    if parsed is None:
        return None
    if not parsed.lan_device_name.lower().startswith(GATEWAY_DEVICE):
        return None
    return str(parsed.host_address)


def lan_host(resource_name: str) -> str | None:
    """The host of a resource on the LAN, a gateway's among them, without
    pyvisa-py's `,port`; None for any other resource name, and for what is
    not one."""
    try:
        parsed = pyvisa.rname.ResourceName.from_string(resource_name)
    except pyvisa.rname.InvalidResourceName:
        return None
    if not isinstance(parsed, pyvisa.rname.TCPIPInstr | pyvisa.rname.TCPIPSocket):
        return None
    host, _, _ = str(parsed.host_address).partition(",")
    return host


def gpib_board(resource_name: str) -> int | None:
    """The board of a GPIB board's resource, `GPIB0::22::INSTR`; None for any
    other resource name."""
    found = _GPIB_RESOURCE.match(resource_name)
    return None if found is None else int(found[1] or 0)


def on_gpib(resource_name: str) -> bool:
    """Whether a resource name is of a GPIB instrument, on a board
    (`GPIB0::22::INSTR`) or behind a LAN gateway."""
    return (
        gpib_board(resource_name) is not None or gateway_host(resource_name) is not None
    )


class HostNotFound(ConnectionError):
    """An instrument's host name does not resolve."""


@contextmanager
def host_resolved(address: str) -> Iterator[None]:
    """A VXI-11 connection made within to `address`, a host or pyvisa-py's
    `host,port`, raises HostNotFound if the name does not resolve.
    pyvisa-py loses that error: it closes the socket on it, then sets the
    closed socket's mode, which raises EBADF (pyvisa_py/protocols/rpc.py,
    `_connect`).  So on an EBADF the name is looked up."""
    try:
        yield
    except OSError as error:
        if error.errno != errno.EBADF:
            raise
        host, _, _ = address.partition(",")
        try:
            socket.getaddrinfo(host, None, socket.AF_INET)
        except socket.gaierror as unresolved:
            raise HostNotFound(f"{host}: host not found") from unresolved
        raise


def _internals(module: str) -> ModuleType | None:
    """A module written against pyvisa-py's internals, or None, logged, if
    this pyvisa-py is not one it can be imported with."""
    try:
        return importlib.import_module(module)
    except ImportError as error:
        logger.warning("%s cannot be imported (%r)", module, error)
        return None


# The quotes an instrument may put around a string.
_QUOTES = "'\""


def _text(value: str) -> str:
    return value.strip().strip(_QUOTES).strip().upper()


def same_text(expected: str, actual: str) -> bool:
    """Case-insensitive, quotes and surrounding blanks ignored."""
    return _text(expected) == _text(actual)


def short_form(mnemonic: str) -> str:
    """A SCPI mnemonic's short form: its leading capitals ("VOLTage" is
    "VOLT"), or all of it when it is in one case ("SINAD")."""
    short = "".join(c for c in mnemonic if not c.islower())
    return mnemonic if short == mnemonic or not short else short


def same_keyword(expected: str, actual: str) -> bool:
    """`expected` in SCPI's mixed case ("VOLTage:DC"); the answer may give each
    colon-separated mnemonic in its long or short form, in any case."""
    mnemonics = expected.strip().strip(_QUOTES).split(":")
    answered = _text(actual).split(":")
    return len(answered) == len(mnemonics) and all(
        a in (m.upper(), short_form(m).upper())
        for m, a in zip(mnemonics, answered, strict=True)
    )


# SCPI boolean spellings, in a command or an answer.
_BOOLEANS = {"0": False, "OFF": False, "1": True, "ON": True}


def on_off(on: bool) -> str:
    """A boolean as a SCPI command spells it."""
    return "ON" if on else "OFF"


def same_boolean(expected: str, actual: str) -> bool:
    """OFF matches 0 and ON matches 1."""
    want, got = _BOOLEANS.get(_text(expected)), _BOOLEANS.get(_text(actual))
    return want is not None and want == got


@dataclass(frozen=True)
class Codec(Generic[T]):
    """How a value is written in a command and read from an answer.  Each
    raises ValueError for what it does not take."""

    format: Callable[[T], str]
    parse: Callable[[str], T]


def _format_float(value: float) -> str:
    """Finite numbers only, and no bool, though bool is an int."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"not a finite number: {value!r}")
    try:
        number = float(value)
    except OverflowError as error:
        raise ValueError(f"not a finite number: {value!r}") from error
    if not math.isfinite(number):
        raise ValueError(f"not a finite number: {value!r}")
    return repr(number)


def _format_int(value: int) -> str:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"not an integer: {value!r}")
    return str(value)


# A number as SCPI writes one (NR1, NR2, NR3): digits only, no underscores,
# no words.
_NUMBER = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")


def _parse_float(answer: str) -> float:
    """Finite numbers only, as SCPI writes one."""
    if not _NUMBER.fullmatch(answer.strip()):
        raise ValueError(f"not a number: {answer!r}")
    number = float(answer)
    if not math.isfinite(number):
        raise ValueError(f"not a finite number: {answer!r}")
    return number


def _parse_int(answer: str) -> int:
    """A counter answers a count as +1.00000000000E+000.  Exact, however
    many digits."""
    if not _NUMBER.fullmatch(answer.strip()):
        raise ValueError(f"not a number: {answer!r}")
    value = Decimal(answer.strip())
    if value != value.to_integral_value():
        raise ValueError(f"not an integer: {answer!r}")
    return int(value)


def _format_bool(value: bool) -> str:
    if not isinstance(value, bool):
        raise ValueError(f"not a boolean: {value!r}")
    return on_off(value)


def _parse_bool(answer: str) -> bool:
    if (value := _BOOLEANS.get(_text(answer))) is None:
        raise ValueError(f"not a boolean: {answer!r}")
    return value


FLOAT = Codec(_format_float, _parse_float)
INT = Codec(_format_int, _parse_int)
BOOL = Codec(_format_bool, _parse_bool)


def keyword(enum: type[E]) -> Codec[E]:
    """An enumeration whose values are SCPI mnemonics in mixed case
    ("VOLTage:DC"), sent as they are; an answer may give each mnemonic in
    its long or short form, in any case."""

    def format(value: E) -> str:
        if not isinstance(value, enum):
            raise ValueError(f"not a {enum.__name__}: {value!r}")
        return value.value

    def parse(answer: str) -> E:
        for member in enum:
            if same_keyword(member.value, answer):
                return member
        raise ValueError(f"not a {enum.__name__}: {answer!r}")

    return Codec(format, parse)


def in_unit(unit: str, format: Callable[[float], str] = FLOAT.format) -> Codec[float]:
    """A number sent with its unit after it, a blank between if `unit`
    starts with one, and answered without."""
    return Codec(lambda value: f"{format(value)}{unit}", FLOAT.parse)


def readings(answer: str) -> list[float]:
    """A measurement query's comma-separated numbers (READ?, FETCh?),
    each as FLOAT reads one."""
    return [FLOAT.parse(number) for number in answer.split(",")]


def _format_floats(values: tuple[float, ...]) -> str:
    return ",".join(FLOAT.format(value) for value in values)


def _parse_floats(answer: str) -> tuple[float, ...]:
    return tuple(readings(answer))


# Comma-separated numbers, each written as FLOAT writes one.
FLOATS = Codec(_format_floats, _parse_floats)


def reading(value: float) -> float | None:
    """A reading, or None for INFINITY or more, of either sign: no reading."""
    return None if abs(value) >= INFINITY else value


def definite_block(data: bytes) -> bytes:
    """`data` as an IEEE 488.2 definite-length arbitrary block: `#`, the
    count of the length's digits, the length, then the bytes."""
    length = str(len(data))
    return f"#{len(length)}{length}".encode("ascii") + data


@dataclass(frozen=True, kw_only=True)
class Parameter(Generic[T]):
    """A setting of one type: `HEADER VALUE` sets it, `HEADER?` reads it."""

    header: str
    codec: Codec[T]

    def command(self, value: T) -> str:
        return f"{self.header} {self.codec.format(value)}"

    def query(self) -> str:
        return f"{self.header}?"


@dataclass(frozen=True)
class Mismatch:
    """A setting that reads back otherwise than expected."""

    name: str
    expected: str
    actual: str

    def __str__(self) -> str:
        return f"{self.name}: expected {self.expected}, read {self.actual}"


class InstrumentError(RuntimeError):
    """The instrument reported errors, in whatever its language."""

    def __init__(self, context: str, errors: list[str]) -> None:
        super().__init__(f"{context}: {'; '.join(errors)}")
        self.errors = errors


class ScpiError(InstrumentError):
    """A SCPI instrument queued errors."""


class SettingsMismatch(InstrumentError):
    """Settings read back differently from how they were set."""


# What a refused VXI-11 link may mean.
LINK_REFUSED = "; a gateway refuses links while a read, even one given up, still waits"


class EndlessOutput(RuntimeError):
    """The instrument answered every read of a flush()."""


class Connection:
    """An instrument's resource, open: messages written and read, a read
    that gets no answer raised as TimeoutError, device clear.  Use as a
    context manager, or open() and close()."""

    TIMEOUT_S: ClassVar[float] = 10.0
    # Look for a gateway's abort channel on open, for settle(): a second
    # VXI-11 link, made and destroyed.  An E5810A does not answer it: true
    # only for a driver that has been tried with a gateway that does.
    ABORT_CHANNEL: ClassVar[bool] = False

    def __init__(self, resource_manager: ResourceOpener, resource_name: str) -> None:
        self.resource_manager = resource_manager
        self.resource_name = resource_name
        self.inst: Resource | None = None
        # What aborts the resource's pending operation; None if nothing can.
        self._aborter: Abortable | None = None

    @classmethod
    def at(cls, resource_name: str) -> Self:
        """The instrument at a resource name, with the manager
        `resource_manager()` gives for it; not opened."""
        return cls(resource_manager(resource_name), resource_name)

    def __enter__(self) -> Self:
        # For what a subclass's open() does after this class's.
        with self._closed_on_failure():
            return self.open()

    def __exit__(self, *args: object) -> None:
        self.close()

    @contextmanager
    def _closed_on_failure(self) -> Iterator[None]:
        """Whatever is raised within closes the resource on its way out."""
        with ExitStack() as stack:
            stack.callback(self.close)
            yield
            stack.pop_all()

    def open(self) -> Self:
        """connect(), then what the driver sends to start, here nothing."""
        return self.connect()

    def connect(self) -> Self:
        """Open the resource and set it up, with nothing sent to the
        instrument; if that fails, it is closed again and the error raised."""
        assert self.inst is None
        self.inst = self._open_resource()
        with self._closed_on_failure():
            if isinstance(self.inst, Abortable):
                self._aborter = self.inst
            elif self.ABORT_CHANNEL and (link := _internals(VXI11_LINK)) is not None:
                aborter: Abortable | None = link.gateway_link(self.inst)
                self._aborter = aborter
            self.inst.timeout = self.TIMEOUT_S * MS_PER_S
        return self

    def _open_resource(self) -> Resource:
        kwargs = {}
        # Raw SCPI, on a socket or a serial port, needs explicit termination.
        name = self.resource_name.upper()
        path = _serial_path(self.resource_name)
        if path is not None:
            serial_port.check_free(path)
        if name.endswith("::SOCKET") or name.startswith(SERIAL_PREFIX):
            kwargs = {"read_termination": "\n", "write_termination": "\n"}
        lan = lan_instrument(self.resource_name)
        with nullcontext() if lan is None else host_resolved(lan.host_address):
            try:
                opened = self.resource_manager.open_resource(
                    self.resource_name, **kwargs
                )
            except Exception as error:
                # pyvisa-py raises a bare Exception for a link refused.
                if lan is None or type(error) is not Exception:
                    raise
                raise ConnectionError(
                    f"{self.resource_name}: {error}{LINK_REFUSED}"
                ) from error
        if not isinstance(opened, Resource):
            raise TypeError(f"{self.resource_name}: not a message-based instrument")
        if path is not None:
            with ExitStack() as stack:
                stack.callback(opened.close)
                serial_port.take(opened, path)
                stack.pop_all()
        return opened

    def close(self) -> None:
        if self.inst:
            self.inst.close()
        self.inst = None
        self._aborter = None

    def _resource(self) -> Resource:
        if self.inst is None:
            raise RuntimeError(f"{self.resource_name}: not open")
        return self.inst

    @contextmanager
    def _timeout(
        self, timeout_s: float | None, *, settle: bool = False
    ) -> Iterator[None]:
        """The resource's timeout `timeout_s` (None: as it is) for what is
        done within, then as it was.  With `settle`, a TimeoutError raised
        within is followed by settle() before the timeout is put back."""
        resource = self._resource()
        saved = resource.timeout
        if timeout_s is not None:
            resource.timeout = timeout_s * MS_PER_S
        try:
            yield
        except TimeoutError:
            if settle:
                self.settle()
            raise
        finally:
            resource.timeout = saved

    def write(self, command: str) -> None:
        with self._answered():
            self._resource().write(command)

    def write_bytes(self, message: bytes) -> None:
        """A message of exactly these bytes: nothing is encoded and no
        termination is added."""
        with self._answered():
            self._resource().write_raw(message)

    @contextmanager
    def _answered(self) -> Iterator[None]:
        """I/O within that the instrument does not take or answer in time
        raises TimeoutError: a VISA error in NO_ANSWER, or pyvisa-py's USB
        timeout, a ValueError raised while handling the USB transfer's
        ETIMEDOUT."""
        try:
            yield
        except pyvisa.errors.VisaIOError as error:
            if error.error_code in NO_ANSWER:
                raise TimeoutError(self.resource_name) from error
            raise
        except ValueError as error:
            context = error.__context__
            if isinstance(context, OSError) and context.errno == errno.ETIMEDOUT:
                raise TimeoutError(self.resource_name) from error
            raise

    def read(self) -> str:
        with self._answered():
            return self._resource().read().strip()

    def read_bytes(self, count: int) -> bytes:
        """Exactly `count` bytes as they come, across the ends of messages;
        the rest stays unread."""
        with self._answered():
            return self._resource().read_bytes(count)

    def serial_poll(self) -> int:
        """The status byte, by a serial poll: nothing is sent to the
        instrument's parser and no output of its is read.  For a pyvisa-py
        USB instrument, whose resource does not support it, by USB488's
        READ_STATUS_BYTE (usb488_link), which raises OSError if the
        instrument does not answer.  Raises TypeError for a resource that
        has no serial poll."""
        resource = self._resource()
        if not isinstance(resource, PolledResource):
            raise TypeError(f"{self.resource_name}: no serial poll")
        try:
            return resource.read_stb()
        except pyvisa.errors.VisaIOError as error:
            if error.error_code != StatusCode.error_nonsupported_operation:
                raise
            if (link := _internals(USB488_LINK)) is None:
                raise
            status: int | None = link.status_byte(resource)
            if status is None:
                raise
            return status

    def query(self, command: str) -> str:
        self.write(command)
        try:
            return self.read()
        except TimeoutError as error:
            raise TimeoutError(f"{self.resource_name}: {command}") from error

    def check_identity(self, identity: str) -> None:
        """Raises ValueError if `identity`, what the instrument answers its
        identity query, is of one the driver is not for.  Here none is."""

    def clear(self) -> None:
        """Device clear: ends a pending measurement, empties the output
        queue.  A resource that has none (pyvisa-py's USB instrument) is
        logged and left: what is cleared there is only what a read drops."""
        try:
            self._resource().clear()
        except pyvisa.errors.VisaIOError as error:
            if error.error_code != StatusCode.error_nonsupported_operation:
                raise
            logger.info("%s: the resource has no device clear", self.resource_name)

    def local(self) -> None:
        """The instrument back to its front panel (GPIB's go to local),
        by the resource's local() if it has one, by pyvisa's control_ren()
        for a GPIB instrument (the instrument addressed, then GTL; REN
        stays), VXI-11's device_local for a pyvisa-py VXI-11 resource, or
        USB488's GO_TO_LOCAL for a pyvisa-py USB instrument that accepts
        it.  Any other resource cannot: that is logged and nothing is
        sent."""
        resource = self._resource()
        if isinstance(resource, Localizable):
            resource.local()
        elif isinstance(resource, GPIBInstrument):
            resource.control_ren(RENLineOperation.address_gtl)
        elif not any(
            (link := _internals(module)) is not None and link.local(resource)
            for module in (VXI11_LINK, USB488_LINK)
        ):
            logger.warning(
                "%s: the resource cannot go to local; left as it is",
                self.resource_name,
            )

    def _abort(self) -> None:
        """End the pending operation, if the resource can; a failure is
        logged and left to the device clears."""
        if self._aborter is None:
            return
        try:
            self._aborter.abort()
        except (pyvisa.errors.VisaIOError, OSError) as error:
            logger.warning(
                "%s: abort after a timeout failed (%r)", self.resource_name, error
            )

    def settle(self) -> None:
        """After a read timed out: the pending operation aborted, if the
        resource can, then a device clear, a second if the first fails."""
        self._abort()
        try:
            self.clear()
        except (pyvisa.errors.VisaIOError, TimeoutError) as error:
            logger.info(
                "%s: device clear after a timeout failed (%s); clearing again",
                self.resource_name,
                error,
            )
            self.clear()

    def _output_waits(self) -> bool:
        """Whether a serial poll shows MAV within FLUSH_TIMEOUT_S."""
        deadline = time.monotonic() + FLUSH_TIMEOUT_S
        while True:
            with self._answered():
                status = self.serial_poll()
            if status & MESSAGE_AVAILABLE:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(FLUSH_POLL_S)

    def flush(self) -> list[str]:
        """Read, log and return output nobody asked for, until none comes:
        until a read times out, and then settle(), or, behind a gateway,
        until a serial poll shows none.  Raises EndlessOutput, with no
        settle(), after MAX_STALE messages or FLUSH_LIMIT_S: not for an
        instrument that answers every read."""
        polled = gateway_host(self.resource_name) is not None
        stale: list[str] = []
        deadline = time.monotonic() + FLUSH_LIMIT_S
        with self._timeout(FLUSH_TIMEOUT_S):
            while True:
                if len(stale) >= MAX_STALE or time.monotonic() >= deadline:
                    raise EndlessOutput(
                        f"{self.resource_name}: still output after"
                        f" {len(stale)} messages dropped; the last {stale[-1:]}"
                    )
                if polled and not self._output_waits():
                    return stale
                try:
                    stale.append(self.read())
                except TimeoutError:
                    break
                logger.warning(
                    "%s: dropped stale output %r", self.resource_name, stale[-1]
                )
        self.settle()
        return stale


class MessageInstrument(Connection, ABC):
    """An instrument spoken to in messages, whatever its command language,
    which says how its errors are read and how it is waited for."""

    # Clear the device on open, and read the errors left from before.
    CLEAR_ON_OPEN: ClassVar[bool] = True
    # Drop stale output then: not for one a read with nothing to say upsets.
    FLUSH_ON_OPEN: ClassVar[bool] = True
    # What a reported error is raised as.
    ERROR: ClassVar[type[InstrumentError]] = InstrumentError

    def open(self) -> Self:
        super().open()
        # The errors read, and so cleared, when the connection opened,
        # which a setter would otherwise take for its own.
        self.errors_at_open: list[str] = []
        if self.CLEAR_ON_OPEN:
            with self._closed_on_failure():
                self.clear()
                if self.FLUSH_ON_OPEN:
                    self.flush()
                # Info, not warning: on an 82357 adapter's GPIB the flush's own
                # read queues a query error (-420) when there was nothing to
                # read.
                self.errors_at_open = self.clear_errors()
                self._cleared()
        return self

    @abstractmethod
    def _cleared(self) -> None:
        """What the language does once the errors found on open are read."""

    @abstractmethod
    def errors(self) -> list[str]:
        """Read every error the instrument holds, leaving none."""

    @abstractmethod
    def wait(self) -> None:
        """Until the commands sent so far have finished."""

    def clear_errors(self) -> list[str]:
        """Drain the error queue, logging and returning what it held."""
        found = self.errors()
        for error in found:
            logger.info("%s: cleared queued error %s", self.resource_name, error)
        return found

    def check_errors(
        self, context: str, *, raises: type[InstrumentError] | None = None
    ) -> None:
        """Read the errors; raises `raises`, or the language's ERROR, with
        context, if there were any."""
        if errors := self.errors():
            raise (raises or self.ERROR)(f"{self.resource_name}: {context}", errors)

    def set(self, *commands: str) -> None:
        """Send each command and wait; raises ERROR if any was refused.
        For settings: a command that starts a measurement or an acquisition
        may never finish, and the wait would not return."""
        for command in commands:
            self.write(command)
        self.wait()
        self.check_errors("settings refused")

    def get(self, parameter: Parameter[T]) -> T:
        """What the instrument has; raises ValueError for an answer that is
        not of the parameter's type."""
        query = parameter.query()
        answer = self.query(query)
        try:
            return parameter.codec.parse(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error

    def expect(self, parameter: Parameter[T], value: T) -> None:
        """Read a parameter; raises SettingsMismatch unless it is `value`.
        For a setting made once that everything after depends on."""
        if (actual := self.get(parameter)) != value:
            mismatch = Mismatch(parameter.header, str(value), str(actual))
            raise SettingsMismatch(self.resource_name, [str(mismatch)])


# The preset settings; how they differ from *RST's is the model's.
SYSTEM_PRESET = "SYST:PRES"


class ScpiInstrument(MessageInstrument):
    """A SCPI instrument."""

    ERROR = ScpiError

    def _cleared(self) -> None:
        self.clear_status()

    def clear_status(self) -> None:
        """*CLS: empty the status registers and the error queue."""
        self.write("*CLS")

    def errors(self) -> list[str]:
        """Drain the error queue; returns the entries other than no error.
        Raises ValueError for an answer that does not begin with a code."""
        found: list[str] = []
        for _ in range(MAX_ERRORS):
            error = self.query(ERROR_QUERY)
            try:
                code = int(error.split(",", 1)[0])
            except ValueError as not_a_code:
                raise ValueError(
                    f"{self.resource_name}: {ERROR_QUERY} answered {error!r}"
                ) from not_a_code
            if code == NO_ERROR:
                return found
            found.append(error)
        raise ScpiError("error queue never emptied", found)

    def identity(self) -> str:
        return self.query("*IDN?")

    def wait(self) -> None:
        """Until the commands sent so far have finished."""
        self.query("*OPC?")

    def reset(self) -> None:
        """*RST, the instrument's default settings, and wait for it."""
        self.write("*RST")
        self.wait()


class PresetInstrument(ScpiInstrument):
    """A SCPI instrument that has SYSTem:PRESet."""

    def preset(self) -> None:
        """SYST:PRES, the instrument's preset settings; raises ScpiError if
        it was refused.  Not waited for by *OPC?: a preset can leave the
        instrument measuring continuously, where that may never answer (a
        2015's locks it up: 2015-900-01, *OPC?)."""
        self.write(SYSTEM_PRESET)
        self.check_errors("preset refused")
