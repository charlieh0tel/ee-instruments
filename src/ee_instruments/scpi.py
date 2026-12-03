"""A SCPI instrument over pyvisa, with its settings as data.

Resources: a raw socket is `TCPIP::<host>::5025::SOCKET`; a GPIB instrument
behind a LAN gateway is `TCPIP::<gateway>::gpib0,<address>::INSTR`.

On open: a device clear, then any stale output read and dropped, then the
error queue drained and cleared.  A 53132A behind an E5810A has handed an old
reading to the first query, and later queries then failed with I/O errors.

A query that gets no answer in time raises `TimeoutError`, whatever the
transport: through a GPIB gateway a timeout comes back as an I/O error.

Through an E5810A gateway (VXI-11), a timed-out read leaves the gateway busy
until about 10 s after the read began; until then the next operation fails,
even a write it delivers.  So after a timed-out read the next operation is a
device clear, tried a second time if it fails (settle()).
"""

import logging
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, ClassVar, Generic, Protocol, Self, TypeVar, runtime_checkable

import pyvisa
from pyvisa.constants import StatusCode

logger = logging.getLogger(__name__)

MS_PER_S = 1000
# VISA errors meaning the instrument gave no answer.
NO_ANSWER = (StatusCode.error_timeout, StatusCode.error_io)
# How long a read on open waits for stale output.
FLUSH_TIMEOUT_S = 0.5
# Bounds the error-queue drain, against an instrument that never says no error.
MAX_ERRORS = 100
# SCPI's code for an empty error queue, the number before the comma.
NO_ERROR = 0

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

    def read(self) -> str: ...

    def clear(self) -> None: ...

    def close(self) -> None: ...


class ResourceOpener(Protocol):
    """A pyvisa resource manager."""

    def open_resource(self, resource_name: str, **kwargs: Any) -> object: ...


class Comparison(Protocol):
    """Whether an instrument's answer matches the value expected."""

    def __call__(self, expected: str, actual: str) -> bool: ...


@dataclass(frozen=True)
class Numeric:
    """Numbers, in any SCPI format: +1.00000E+006 matches 1e6."""

    abs_tol: float = 0.0
    rel_tol: float = 1e-9

    def __call__(self, expected: str, actual: str) -> bool:
        try:
            return math.isclose(
                float(expected),
                float(actual),
                rel_tol=self.rel_tol,
                abs_tol=self.abs_tol,
            )
        except ValueError:
            return False


def _text(value: str) -> str:
    return value.strip().strip('"').strip().upper()


def same_text(expected: str, actual: str) -> bool:
    """Case-insensitive, quotes and surrounding blanks ignored."""
    return _text(expected) == _text(actual)


def starts_with(expected: str, actual: str) -> bool:
    """The answer begins with the expected text, as same_text compares."""
    return _text(actual).startswith(_text(expected))


def _short_form(mnemonic: str) -> str:
    """A SCPI mnemonic's short form: its leading capitals ("VOLTage" is
    "VOLT"), or all of it when it is in one case ("SINAD")."""
    short = "".join(c for c in mnemonic if not c.islower())
    return mnemonic if short == mnemonic or not short else short


def same_keyword(expected: str, actual: str) -> bool:
    """`expected` in SCPI's mixed case ("VOLTage:DC"); the answer may give each
    colon-separated mnemonic in its long or short form, in any case."""
    mnemonics = expected.strip().strip("'\"").split(":")
    answered = _text(actual).split(":")
    return len(answered) == len(mnemonics) and all(
        a in (m.upper(), _short_form(m).upper())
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


EXACT = Numeric()


def same_fields(expected: str, actual: str) -> bool:
    """Comma-separated fields, each the same number or, failing that, the
    same text: `PERC,90,50,10` matches `PERC,+90.0,+50.0,+10.0`."""
    want, got = expected.split(","), actual.split(",")
    return len(want) == len(got) and all(
        EXACT(w, g) or same_text(w, g) for w, g in zip(want, got, strict=True)
    )


@dataclass(frozen=True)
class Codec(Generic[T]):
    """How a value is written in a command and read from an answer.  Each
    raises ValueError for what it does not take."""

    format: Callable[[T], str]
    parse: Callable[[str], T]


def _format_float(value: float) -> str:
    """Finite numbers only, and no bool, though bool is an int."""
    if isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"not a finite number: {value!r}")
    return repr(float(value))


def _format_int(value: int) -> str:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"not an integer: {value!r}")
    return str(value)


def _parse_int(answer: str) -> int:
    """A counter answers a count as +1.00000000000E+000."""
    value = float(answer)
    if not value.is_integer():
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


FLOAT = Codec(_format_float, float)
INT = Codec(_format_int, _parse_int)
BOOL = Codec(_format_bool, _parse_bool)


def keyword(enum: type[E]) -> Codec[E]:
    """An enumeration whose values are SCPI mnemonics in mixed case
    ("VOLTage:DC"), sent as they are; an answer may give each mnemonic in
    its long or short form, in any case."""

    def parse(answer: str) -> E:
        for member in enum:
            if same_keyword(member.value, answer):
                return member
        raise ValueError(f"not a {enum.__name__}: {answer!r}")

    return Codec(str, parse)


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
class Setting:
    """One instrument setting: how to set it and how to check it."""

    name: str
    command: str
    query: str
    expected: str
    compare: Comparison

    @classmethod
    def scpi(cls, name: str, header: str, value: object, compare: Comparison) -> Self:
        """The usual form: `HEADER VALUE` sets it, `HEADER?` reads it back."""
        return cls(name, f"{header} {value}", f"{header}?", str(value), compare)


@dataclass(frozen=True)
class Mismatch:
    """A setting whose read-back differs from what was set."""

    name: str
    expected: str
    actual: str

    def __str__(self) -> str:
        return f"{self.name}: expected {self.expected}, read {self.actual}"


class ScpiError(RuntimeError):
    """The instrument queued errors."""

    def __init__(self, context: str, errors: list[str]) -> None:
        super().__init__(f"{context}: {'; '.join(errors)}")
        self.errors = errors


class SettingsMismatch(ScpiError):
    """Settings read back differently from how they were set."""


class ScpiInstrument:
    """A SCPI instrument.  Use as a context manager, or open() and close()."""

    TIMEOUT_S: ClassVar[float] = 10.0
    # Clear the device and drop stale output on open.
    CLEAR_ON_OPEN: ClassVar[bool] = True

    def __init__(self, resource_manager: ResourceOpener, resource_name: str) -> None:
        self.resource_manager = resource_manager
        self.resource_name = resource_name
        self.inst: Resource | None = None

    def __enter__(self) -> Self:
        return self.open()

    def __exit__(self, *args: object) -> None:
        self.close()

    def open(self) -> Self:
        assert self.inst is None
        self.inst = self._open_resource()
        self.inst.timeout = self.TIMEOUT_S * MS_PER_S
        if self.CLEAR_ON_OPEN:
            self.clear()
            for stale in self.flush():
                logger.warning("%s: dropped stale output %r", self.resource_name, stale)
            # Info, not warning: on GPIB the flush's own read queues a query
            # error (-420) when there was nothing to read.
            self.clear_errors()
            self.write("*CLS")
        return self

    def _open_resource(self) -> Resource:
        kwargs = {}
        # Raw SCPI needs explicit termination.
        if self.resource_name.upper().endswith("::SOCKET"):
            kwargs = {"read_termination": "\n", "write_termination": "\n"}
        opened = self.resource_manager.open_resource(self.resource_name, **kwargs)
        if not isinstance(opened, Resource):
            raise TypeError(f"{self.resource_name}: not a message-based instrument")
        return opened

    def close(self) -> None:
        if self.inst:
            self.inst.close()
        self.inst = None

    def _resource(self) -> Resource:
        if self.inst is None:
            raise RuntimeError(f"{self.resource_name}: not open")
        return self.inst

    def write(self, command: str) -> None:
        self._resource().write(command)

    def read(self) -> str:
        try:
            return self._resource().read().strip()
        except pyvisa.errors.VisaIOError as error:
            if error.error_code in NO_ANSWER:
                raise TimeoutError(self.resource_name) from error
            raise

    def query(self, command: str) -> str:
        self.write(command)
        try:
            return self.read()
        except TimeoutError as error:
            raise TimeoutError(f"{self.resource_name}: {command}") from error

    def clear(self) -> None:
        """Device clear: ends a pending measurement, empties the output queue."""
        self._resource().clear()

    def settle(self) -> None:
        """After a read timed out: a device clear, a second if the first fails."""
        try:
            self.clear()
        except (pyvisa.errors.VisaIOError, TimeoutError) as error:
            logger.info(
                "%s: device clear after a timeout failed (%s); clearing again",
                self.resource_name,
                error,
            )
            self.clear()

    def flush(self) -> list[str]:
        """Read and return output nobody asked for, until none comes; the
        last read times out, so then settle()."""
        resource = self._resource()
        saved, resource.timeout = resource.timeout, FLUSH_TIMEOUT_S * MS_PER_S
        stale = []
        try:
            while True:
                try:
                    stale.append(self.read())
                except TimeoutError:
                    break
        finally:
            resource.timeout = saved
        self.settle()
        return stale

    def errors(self) -> list[str]:
        """Drain the error queue; returns the entries other than no error."""
        found: list[str] = []
        for _ in range(MAX_ERRORS):
            error = self.query("SYST:ERR?")
            if int(error.split(",", 1)[0]) == NO_ERROR:
                return found
            found.append(error)
        raise ScpiError("error queue never emptied", found)

    def clear_errors(self) -> None:
        """Drain the error queue, logging what it held."""
        for error in self.errors():
            logger.info("%s: cleared queued error %s", self.resource_name, error)

    def check_errors(self, context: str, raises: type[ScpiError] = ScpiError) -> None:
        """Drain the error queue; raises `raises`, with context, if it held
        any."""
        if errors := self.errors():
            raise raises(f"{self.resource_name}: {context}", errors)

    def identity(self) -> str:
        return self.query("*IDN?")

    def wait(self) -> None:
        """Until the commands sent so far have finished."""
        self.query("*OPC?")

    def reset(self) -> None:
        """*RST, the instrument's default settings, and wait for it."""
        self.write("*RST")
        self.wait()

    def set(self, *commands: str) -> None:
        """Send each command and wait; raises ScpiError if any was refused.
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

    def apply(self, settings: Iterable[Setting]) -> None:
        """Send each setting; raises ScpiError if any was refused."""
        self.set(*(setting.command for setting in settings))

    def verify(self, settings: Iterable[Setting]) -> list[Mismatch]:
        """Read each setting back; returns those that differ."""
        mismatches = []
        for setting in settings:
            actual = self.query(setting.query)
            if not setting.compare(setting.expected, actual):
                mismatches.append(Mismatch(setting.name, setting.expected, actual))
        return mismatches

    def set_and_verify(self, settings: list[Setting]) -> None:
        """apply() then verify(); raises ScpiError if any setting is refused,
        SettingsMismatch if any reads back otherwise."""
        self.apply(settings)
        self._check_settings(settings)

    def set_changed_and_verify(self, settings: list[Setting]) -> None:
        """As set_and_verify(), but each setting is read first, in order, and
        sent only if it differs: for settings kept in non-volatile memory."""
        for setting in settings:
            if not setting.compare(setting.expected, self.query(setting.query)):
                self.apply([setting])
        self._check_settings(settings)

    def _check_settings(self, settings: list[Setting]) -> None:
        """Raises SettingsMismatch if any setting reads back otherwise."""
        if mismatches := self.verify(settings):
            raise SettingsMismatch(
                f"{self.resource_name}: settings differ", [str(m) for m in mismatches]
            )
