"""HP 436A power meter, by its HP-IB program codes (option 022).

A `Connection`: the meter reports no errors and has nothing to wait for.
Program codes are single characters, sent with no terminator; each reading
is a 14-byte output message, read by count.  HP-IB cannot set the CAL FACTOR
dial, only turn it off: `CalFactor.DISABLED`, which
`read_with_settling_dBm()` sends before each reading, has the meter read at
100% wherever the dial is.  Opening sends a device clear; closing returns
the meter to its front panel (`local()`).

A reading that does not come within the resource's timeout raises
`NoReading`.  `TimeoutError` is for a zero or a reading that did not settle
within the time given, which callers catch to skip a point.  A reading
whose status is not "measurement valid" (under or over range, a zero in
progress), or whose mode is not the one asked for, raises `InvalidReading`,
which carries the status and the mode: `reading()` for any message,
`read_with_settling_dBm()` for the settled one.  Bytes that are not an
output message raise `BadMessage`, which carries them.

# Testing

.. include:: ../../docs/testing/hp_436a.md
   :start-line: 2
"""

import re
import time
from dataclasses import dataclass
from enum import IntEnum
from typing import ClassVar, Self

from ee_instruments import power_meter
from ee_instruments.power_meter import Corrections, NoReading
from ee_instruments.scpi import Connection
from ee_instruments.units import PERCENT

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_436a"
# Bytes of an output message.
MESSAGE_LENGTH = 14
# Where in it the mantissa, the exponent (after its "E") and the terminator
# start.
MANTISSA_AT = 3
EXPONENT_AT = 9
TERMINATOR_AT = 12
# The "E" and the exponent's sign: only a minus is taken.
EXPONENT_MARK = b"E-"
TERMINATOR = b"\r\n"
# The mantissa: a sign, or a space for plus, and the four digits displayed.
MANTISSA = re.compile(rb"[ +-][0-9]{4}")
# The exponent: its minus and two digits.
EXPONENT = re.compile(rb"-[0-9]{2}")
# Time a zero, and a settled reading, may take by default.
ZERO_TIMEOUT_S = 20.0
SETTLE_TIMEOUT_S = 100.0
# Range 1 responds slowly: the wait before each further reading there.
RANGE_1_SETTLING_S = 4.0
# The display, in counts, within which the meter is zeroed, and two
# readings in a row are settled (Figure 3-8 of the 436A Operating and
# Service Manual).
ZEROED_COUNTS = 2
SETTLED_COUNTS = 1


class Range(IntEnum):
    """Range program codes."""

    AUTO = ord("9")
    RANGE_1 = ord("1")  # Most sensitive
    RANGE_2 = ord("2")
    RANGE_3 = ord("3")
    RANGE_4 = ord("4")
    RANGE_5 = ord("5")  # Least sensitive


class Mode(IntEnum):
    """Mode program codes."""

    WATT = ord("A")
    DB_REL = ord("B")
    DB_REF = ord("C")
    DBM = ord("D")
    AUTO_ZERO = ord("Z")


class CalFactor(IntEnum):
    """Cal factor program codes."""

    DISABLED = ord("+")  # 100%
    FRONT_PANEL = ord("-")


class Rate(IntEnum):
    """Measurement rate program codes."""

    HOLD = ord("H")
    TRIGGER_WITH_SETTLING = ord("T")
    TRIGGER_IMMEDIATE = ord("I")
    FREE_RUN = ord("R")
    FREE_RUN_WITH_SETTLING = ord("V")


class Status(IntEnum):
    """An output message's status character.  Those from
    `ZEROING_RANGE_1` up are a zero's."""

    VALID = ord("P")
    WATTS_UNDER_RANGE = ord("Q")
    OVER_RANGE = ord("R")
    DB_UNDER_RANGE = ord("S")
    ZEROING_RANGE_1 = ord("T")
    ZEROING_OTHER_RANGES = ord("U")
    ZERO_ERROR = ord("V")
    ZERO_UNKNOWN_W = ord("W")


# The statuses of a meter zeroing with no power applied (Table 3-4): with
# any other, a display near 0 is not a zero.
ZEROING = frozenset({Status.ZEROING_RANGE_1, Status.ZEROING_OTHER_RANGES})


class RangeOutput(IntEnum):
    """An output message's range character."""

    RANGE_1 = ord("I")  # Most sensitive
    RANGE_2 = ord("J")
    RANGE_3 = ord("K")
    RANGE_4 = ord("L")
    RANGE_5 = ord("M")  # Least sensitive


class ModeOutput(IntEnum):
    """An output message's mode character."""

    WATT = ord("A")
    DB_REL = ord("B")
    DB_REF = ord("C")
    DBM = ord("D")


# A program code of each kind.
Code = Range | Mode | CalFactor | Rate

# Figure 3-8's codes: zero on range 1; auto range in watts, at once, until
# the zero is done; auto range in dBm, settled, for a reading.
ZERO = (Mode.AUTO_ZERO, Range.RANGE_1, Rate.TRIGGER_WITH_SETTLING)
AFTER_ZERO = (Range.AUTO, CalFactor.DISABLED, Mode.WATT, Rate.TRIGGER_IMMEDIATE)
SETTLED_DBM = (Range.AUTO, Mode.DBM, CalFactor.DISABLED, Rate.FREE_RUN_WITH_SETTLING)


@dataclass(frozen=True)
class Reading:
    """A parsed output message."""

    # The measurement, mantissa * 10**exponent, in the mode's unit.
    value: float
    status: Status
    range: RangeOutput
    mode: ModeOutput
    # The four digits displayed, signed, and the power of ten they take.
    mantissa: float
    exponent: float


class BadMessage(ValueError):
    """What the meter sent is not an output message."""

    def __init__(self, message: bytes) -> None:
        super().__init__(f"not a 436A output message: {message!r}")
        self.message = message


class InvalidReading(power_meter.InvalidReading):
    """The meter's output message is not a valid measurement in the mode
    asked for.  `status` and `mode` are the message's."""

    def __init__(
        self,
        resource_name: str,
        status: Status,
        mode: ModeOutput,
        wanted: ModeOutput | None,
    ) -> None:
        asked = "" if wanted is None else f", {wanted.name} asked"
        super().__init__(
            f"{resource_name}: status {status.name}, mode {mode.name}{asked}"
        )
        self.status = status
        self.mode = mode


def parse_message(b: bytes) -> Reading:
    """An output message's fields: a status, range and mode character, a
    four-digit mantissa after its sign or a space, "E", a two-digit
    exponent after its minus, CR LF.  Raises BadMessage for anything
    else."""
    if (
        len(b) != MESSAGE_LENGTH
        or b[EXPONENT_AT - 1 : EXPONENT_AT + 1] != EXPONENT_MARK
        or b[TERMINATOR_AT:] != TERMINATOR
    ):
        raise BadMessage(b)
    digits, power = b[MANTISSA_AT : EXPONENT_AT - 1], b[EXPONENT_AT:TERMINATOR_AT]
    # Not float() alone, which also takes "1_234", " nan " and "1e+02".
    if not (MANTISSA.fullmatch(digits) and EXPONENT.fullmatch(power)):
        raise BadMessage(b)
    try:
        status = Status(b[0])
        range_ = RangeOutput(b[1])
        mode = ModeOutput(b[2])
    except ValueError as error:
        raise BadMessage(b) from error
    mantissa, exponent = float(digits), float(power)
    return Reading(
        value=mantissa * (10**exponent),
        status=status,
        range=range_,
        mode=mode,
        mantissa=mantissa,
        exponent=exponent,
    )


def _check_time(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise TimeoutError()


class HP436A(Connection):
    REFERENCE_ADJUSTMENT: ClassVar[str] = "CAL ADJ"

    def open(self) -> Self:
        super().open()
        self.clear()
        return self

    def close(self) -> None:
        try:
            if self.inst:
                self.local()
        finally:
            super().close()

    def _send(self, *codes: Code) -> None:
        self.write_bytes(bytes(codes))

    def zero_meter(self, *, timeout_s: float = ZERO_TIMEOUT_S) -> None:
        """Zero, as Figure 3-8 of the manual does, taking a display near 0
        only with a status in ZEROING.  Raises TimeoutError if not done
        within `timeout_s`."""
        deadline = time.monotonic() + timeout_s
        while True:
            _check_time(deadline)
            self._send(*ZERO)
            zero = self._reading()
            if zero.status in ZEROING and abs(zero.mantissa) <= ZEROED_COUNTS:
                break
        while True:
            _check_time(deadline)
            self._send(*AFTER_ZERO)
            if self._reading().status < Status.ZEROING_RANGE_1:
                break

    def read_with_settling_dBm(self, *, timeout_s: float = SETTLE_TIMEOUT_S) -> float:
        """A reading in dBm, once two in a row, in one mode and at one
        exponent, are within one count, as Figure 3-8 of the manual reads.
        Raises TimeoutError if none are in time, InvalidReading if the
        settled one is not a valid measurement in dBm.  A reading on the
        way that is not valid (the meter changing range) is not an error."""
        deadline = time.monotonic() + timeout_s
        self._send(*SETTLED_DBM)
        last = self._reading()
        while True:
            _check_time(deadline)
            self._send(*SETTLED_DBM)
            if last.range == RangeOutput.RANGE_1:
                time.sleep(RANGE_1_SETTLING_S)
            settled = self._reading()
            # Counts compare only at one power of ten and in one mode.
            same = (last.mode, last.exponent) == (settled.mode, settled.exponent)
            if same and abs(last.mantissa - settled.mantissa) <= SETTLED_COUNTS:
                self._check(settled, ModeOutput.DBM)
                return settled.value
            last = settled

    def set_dBm(self) -> None:
        """Auto range, dBm, the cal factor at 100%."""
        self.set_range(Range.AUTO)
        self.set_mode(Mode.DBM)
        self.set_cal_factor(CalFactor.DISABLED)

    def corrections(self) -> Corrections:
        """None, and nothing is asked: read_with_settling_dBm() sends
        CalFactor.DISABLED before each reading, which has the meter read at
        100% whatever its CAL FACTOR dial is at."""
        return Corrections(cal_factor_percent=PERCENT)

    def set_range(self, range_: Range) -> None:
        self._send(range_)

    def set_mode(self, mode: Mode) -> None:
        self._send(mode)

    def set_cal_factor(self, cal_factor: CalFactor) -> None:
        self._send(cal_factor)

    def set_rate(self, rate: Rate) -> None:
        self._send(rate)

    def reading(self, *, mode: ModeOutput | None = None) -> Reading:
        """The next output message, parsed.  Raises InvalidReading unless
        its status is "measurement valid" and, with `mode`, it is in that
        mode."""
        reading = self._reading()
        self._check(reading, mode)
        return reading

    def _reading(self) -> Reading:
        """The next output message, parsed, whatever its status."""
        try:
            message = self.read_bytes(MESSAGE_LENGTH)
        except TimeoutError as error:
            raise NoReading(self.resource_name) from error
        return parse_message(message)

    def _check(self, reading: Reading, mode: ModeOutput | None) -> None:
        if reading.status != Status.VALID or mode not in (None, reading.mode):
            raise InvalidReading(self.resource_name, reading.status, reading.mode, mode)
