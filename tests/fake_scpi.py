"""A fake SCPI instrument behind a fake pyvisa resource manager, for tests."""

from collections import deque
from collections.abc import Callable
from typing import Any

import numpy as np
import numpy.typing as npt
import pyvisa
from pyvisa.constants import StatusCode

from ee_instruments.scpi import MESSAGE_AVAILABLE

NO_ERROR = '+0,"No error"'
UNDEFINED_HEADER = '-113,"Undefined header"'
# A counter's timebase as it leaves the factory: automatic selection on, the
# internal oscillator, a 10 MHz external reference.
FACTORY_TIMEBASE = {
    "ROSC:SOUR:AUTO?": "1",
    "ROSC:SOUR?": "INT",
    "ROSC:EXT:FREQ?": "+1.00000000E+007",
}


def echo_value(header: str, value: str) -> str:
    """The instrument answers a setting's query with the value as sent."""
    return value


def like_a_counter(header: str, value: str) -> str:
    """How a counter answers: numbers in scientific form, OFF as 0."""
    if value == "OFF":
        return "0"
    try:
        return f"{float(value):+.11E}"
    except ValueError:
        return value


# Highest offset, V, like_a_scope() accepts; it clamps any higher.
MAX_OFFSET_V = 2.0
# How like_a_scope() answers a boolean sent as a keyword.
SCOPE_BOOLEANS = {"ON": "1", "OFF": "0"}


# What a function generator's load query answers for high impedance.
HIGH_IMPEDANCE_ANSWER = "+9.90000000000000E+37"


def short_form(mnemonic: str) -> str:
    """A keyword as a query answers it: its capitals and digits."""
    short = "".join(c for c in mnemonic if not c.islower())
    return short or mnemonic


def like_a_function_generator(header: str, value: str) -> str:
    """How a 33120A or 33500B answers: a number in scientific form, high
    impedance as 9.9E+37, ON and OFF as 1 and 0, a keyword in its short
    form."""
    if header.endswith(":LOAD") and value.upper().startswith("INF"):
        return HIGH_IMPEDANCE_ANSWER
    if value in ("ON", "OFF"):
        return str(int(value == "ON"))
    try:
        return f"{float(value):+.12E}"
    except ValueError:
        return short_form(value)


def like_a_scope(header: str, value: str) -> str:
    """How a Keysight scope answers: short keywords, booleans as 0 or 1 (but
    the lister's OFF as OFF), numbers to three significant digits, an offset
    clamped to its range, a glitch trigger's level without the source sent
    with it."""
    if header == ":TRIGger:GLITch:LEVel":
        value = value.split(",", maxsplit=1)[0]
    if value in SCOPE_BOOLEANS and header != ":LISTer:DISPlay":
        return SCOPE_BOOLEANS[value]
    if "," in value:
        return ",".join(like_a_scope(header, field) for field in value.split(","))
    if value[:1].isalpha() and value != value.upper():
        # A keyword's short form: its capitals and digits.
        return "".join(c for c in value if not c.islower())
    if value in ("0", "1"):
        return value
    try:
        number = float(value)
    except ValueError:
        return value
    if header.endswith(":OFFSet"):
        number = min(number, MAX_OFFSET_V)
    return f"{number:+.2E}"


class FakeResource:
    """Answers queries from `answers`, which `HEADER VALUE` commands update.

    `late` is output that arrives after a device clear, as a reply to a query
    that timed out can.  A query in `sequences` takes its answers in turn,
    the last one repeated.  Headers in `refused`, a command without a
    value its own header, queue an error instead.  Queries
    in `silent` get no answer.  With `stalls`, the operation after a read that
    timed out fails, as through an E5810A gateway: a write is delivered all
    the same, a device clear is not.  read_bytes() takes its bytes from `raw`;
    write_raw() keeps its message in `written_raw`.  read_stb() answers
    `status_byte`, with MAV while there is output.  A command without `?`
    that has an entry in `answers` or `sequences` answers too, as `*TRG`
    does.  A query in `depends` answers by another query's present answer,
    as a 4263B's correction data does by the frequency set.
    """

    def __init__(
        self,
        idn: str = "FAKE,MODEL,0,1.0",
        echo: Callable[[str, str], str] = echo_value,
        timeout_status: StatusCode = StatusCode.error_timeout,
    ) -> None:
        self.timeout = 2000.0
        self.read_termination = ""
        self.write_termination = ""
        self.idn = idn
        self.echo = echo
        self.timeout_status = timeout_status
        # Every command and query written, in order.
        self.written: list[str] = []
        # Every message written as bytes, in order.
        self.written_raw: list[bytes] = []
        # Replies waiting to be read.
        self.output: deque[str] = deque()
        # Bytes waiting to be read by count.
        self.raw = bytearray()
        # Query -> its answer.
        self.answers: dict[str, str] = {}
        # Query -> its answers, in turn; the last one repeats.
        self.sequences: dict[str, deque[str]] = {}
        # Query -> (another query, that one's answer -> this one's answer).
        self.depends: dict[str, tuple[str, dict[str, str]]] = {}
        self.errors: deque[str] = deque()
        self.late: list[str] = []
        self.refused: set[str] = set()
        self.silent: set[str] = set()
        self.stalls = False
        # A read timed out and the next operation will fail.
        self.stalled = False
        self.clears = 0
        self.closed = False
        # What a serial poll answers.
        self.status_byte = 0

    def _unstall(self, error: Exception) -> None:
        """Raise `error` if a read timed out just before."""
        if self.stalled:
            self.stalled = False
            raise error

    def write(self, message: str) -> int:
        self._write(message)
        self._unstall(pyvisa.errors.VisaIOError(StatusCode.error_io))
        return len(message)

    def write_raw(self, message: bytes) -> int:
        self.written_raw.append(message)
        self._unstall(pyvisa.errors.VisaIOError(StatusCode.error_io))
        return len(message)

    def _write(self, message: str) -> None:
        self.written.append(message)
        if message in self.silent:
            pass
        elif (
            message.split(" ", 1)[0].endswith("?")
            or message in self.answers
            or message in self.sequences
        ):
            self.output.append(self._answer(message))
        elif message == "*CLS":
            self.errors.clear()
        elif message in self.refused:
            self.errors.append(UNDEFINED_HEADER)
        elif " " in message:
            header, value = message.split(" ", 1)
            if header in self.refused:
                self.errors.append(UNDEFINED_HEADER)
            else:
                self.answers[f"{header}?"] = self.echo(header, value)

    def _answer(self, query: str) -> str:
        if query == "SYST:ERR?":
            return self.errors.popleft() if self.errors else NO_ERROR
        if query == "*OPC?":
            return "1"
        if query == "*IDN?":
            return self.idn
        if (depend := self.depends.get(query)) is not None:
            other, answers = depend
            return answers[self._answer(other)]
        if sequence := self.sequences.get(query):
            return sequence.popleft() if len(sequence) > 1 else sequence[0]
        return self.answers[query]

    def read(self) -> str:
        self._unstall(pyvisa.errors.VisaIOError(StatusCode.error_io))
        if not self.output:
            self.stalled = self.stalls
            raise pyvisa.errors.VisaIOError(self.timeout_status)
        return self.output.popleft() + "\n"

    def read_bytes(self, count: int) -> bytes:
        self._unstall(pyvisa.errors.VisaIOError(StatusCode.error_io))
        if len(self.raw) < count:
            self.stalled = self.stalls
            raise pyvisa.errors.VisaIOError(self.timeout_status)
        taken, self.raw = bytes(self.raw[:count]), self.raw[count:]
        return taken

    def read_stb(self) -> int:
        return self.status_byte | (MESSAGE_AVAILABLE if self.output else 0)

    def clear(self) -> None:
        self._unstall(TimeoutError("socket.timeout"))
        self.clears += 1
        self.output.clear()
        self.raw.clear()
        self.output.extend(self.late)
        self.late.clear()

    def close(self) -> None:
        self.closed = True


class FakeManager:
    """Opens the one resource it was given."""

    def __init__(self, resource: object) -> None:
        self.resource = resource
        # (resource name, keyword arguments) for each open_resource call.
        self.opened: list[tuple[str, dict[str, Any]]] = []

    def open_resource(self, resource_name: str, **kwargs: Any) -> object:
        self.opened.append((resource_name, kwargs))
        return self.resource


class FakeBlocks:
    """pyvisa's binary-block query, answering each query with the next of
    `blocks`, uint16 samples."""

    def __init__(self, *blocks: list[int]) -> None:
        self.blocks = deque(np.array(b, dtype=np.uint16) for b in blocks)
        # Every query sent, in order.
        self.queries: list[str] = []

    def query_binary_values(
        self, message: str, datatype: str, container: object
    ) -> npt.NDArray[np.uint16]:
        self.queries.append(message)
        return self.blocks.popleft()
