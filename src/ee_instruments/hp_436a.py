"""HP 436A power meter, by its HP-IB program codes (option 022).

A Connection: the meter reports no errors and has nothing to wait for.
Program codes are single characters, sent with no terminator; each
reading is a 14-byte output message, read by count.  Opening sends a
device clear; closing returns the meter to its front panel (local()).

A reading that does not come within the resource's timeout raises
NoReading.  TimeoutError is for a zero or a reading that did not settle
within the time given, which callers catch to skip a point.  A reading
whose status is not "measurement valid" (under or over range, a zero in
progress), or whose mode is not the one asked for, raises InvalidReading,
which carries the status and the mode: reading() for any message,
read_with_settling_dBm() for the settled one.  Bytes that are not an
output message raise BadMessage, which carries them.

Tried on a 436A (address 13) through an 82357A, with no sensor and with
an 8482A on the meter's POWER REF:

- every output message came in 14 bytes read by count and parsed: each
  mode, auto range and ranges 1 to 5, each rate but hold, the cal factor
  disabled and the front panel's.  In free run a read gets the next
  message with nothing sent;
- with no sensor: dBm reads under range (`SID 7000E-00`), reading() and
  read_with_settling_dBm() raise InvalidReading, and zero_meter() raises
  TimeoutError;
- on the reference, not zeroed and CAL ADJ not set:
  read_with_settling_dBm() answered -0.82, -0.83 and -0.83 dBm in 1.3 s
  and 0.4 s, and watts read 0.827 mW; reading() of a mode not the
  meter's raises InvalidReading;
- a triggered reading just after a range was forced is not settled: 6.42,
  -2.58 and 7.76 dBm, marked valid, before -0.83 again;
- the cal factor disabled read 0.845 mW where the front panel's, 98%,
  read 0.863 mW;
- the reference off: zero_meter() took 5 s, and watts read -10 nW after,
  -22 uW before;
- the meter answers a serial poll with a byte that is its message's
  first, 0x53 with no sensor.

Not tried: that the meter is in local after close; the gateway through
pyvisa (it was used there with python-vxi11); bench/hp_436a.py.
"""

import time
from dataclasses import dataclass
from enum import IntEnum
from typing import Self

from ee_instruments.scpi import Connection

# The bench's meter, behind its gateway.
DEFAULT_RESOURCE = "TCPIP::e5810a::gpib0,13::INSTR"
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


class NoReading(RuntimeError):
    """The meter sent no output message within the resource's timeout."""


class BadMessage(ValueError):
    """What the meter sent is not an output message."""

    def __init__(self, message: bytes) -> None:
        super().__init__(f"not a 436A output message: {message!r}")
        self.message = message


class InvalidReading(RuntimeError):
    """The meter's output message is not a valid measurement in the mode
    asked for.  `status` and `mode` are the message's."""

    def __init__(
        self,
        resource_name: str,
        status: "HP436A.StatusOutput",
        mode: "HP436A.ModeOutput",
        wanted: "HP436A.ModeOutput | None",
    ) -> None:
        asked = "" if wanted is None else f", {wanted.name} asked"
        super().__init__(
            f"{resource_name}: status {status.name}, mode {mode.name}{asked}"
        )
        self.status = status
        self.mode = mode


class HP436A(Connection):
    class Range(IntEnum):
        Auto = ord("9")
        Range1 = ord("1")  # Most sensitive
        Range2 = ord("2")
        Range3 = ord("3")
        Range4 = ord("4")
        Range5 = ord("5")  # Least sensitive

    class Mode(IntEnum):
        Watt = ord("A")
        dBRel = ord("B")
        dBRef = ord("C")
        dBm = ord("D")
        AutoZero = ord("Z")

    class CalFactor(IntEnum):
        Disable = ord("+")  # 100%
        FrontPanel = ord("-")

    class Rate(IntEnum):
        Hold = ord("H")
        TriggerWithSettling = ord("T")
        TriggerImmediate = ord("I")
        FreeRunMaxRate = ord("R")
        FreeRunWithSettling = ord("V")

    class StatusOutput(IntEnum):
        MeasurementValid = ord("P")
        WattsModeUnderRange = ord("Q")
        OverRange = ord("R")
        UnderRangeOndB = ord("S")
        AutoZeroNormalRange1 = ord("T")
        AutoZeroNormalOtherRanges = ord("U")
        AutoZeroError = ord("V")
        AutoZeroUnknownW = ord("W")

    class RangeOutput(IntEnum):
        Range1 = ord("I")  # Most sensitive
        Range2 = ord("J")
        Range3 = ord("K")
        Range4 = ord("L")
        Range5 = ord("M")  # Least sensitive

    class ModeOutput(IntEnum):
        Watt = ord("A")
        dBRel = ord("B")
        dbRef = ord("C")
        dBm = ord("D")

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

    def _write_byte(self, b: int) -> None:
        self.write_bytes(bytes([b]))

    def _read(self) -> bytes:
        try:
            return self.read_bytes(MESSAGE_LENGTH)
        except TimeoutError as error:
            raise NoReading(self.resource_name) from error

    def zero_meter(self, *, timeout_s: float = 20.0) -> None:
        timeout_at = time.time() + timeout_s
        # Following Figure 3-8 of 436A Power Meter Operating and Service Manual.
        while True:
            if time.time() >= timeout_at:
                raise TimeoutError()
            self.write_bytes(b"Z1T")
            if abs(self._reading().mantissa) <= 2:
                break
        while True:
            if time.time() >= timeout_at:
                raise TimeoutError()
            self.write_bytes(b"9+AI")
            if self._reading().status < self.StatusOutput.AutoZeroNormalRange1:
                break

    def read_with_settling_dBm(self, *, timeout_s: float = 100.0) -> float:
        """A reading in dBm, once two in a row are within one count.  Raises
        TimeoutError if none are in time, InvalidReading if the settled one
        is not a valid measurement in dBm.  A reading on the way that is
        not valid (the meter changing range) is not an error."""
        timeout_at = time.time() + timeout_s
        # Following Figure 3-8 of 436A Power Meter Operating and Service Manual.
        self.write_bytes(b"9D+V")
        last = self._reading()
        while True:
            if time.time() >= timeout_at:
                raise TimeoutError()
            self.write_bytes(b"9D+V")
            if last.range == self.RangeOutput.Range1:
                time.sleep(4.0)
            settled = self._reading()
            if abs(last.mantissa - settled.mantissa) <= 1:
                self._check(settled, self.ModeOutput.dBm)
                return settled.value
            last = settled

    def set_range(self, range: Range) -> None:
        self._write_byte(range.value)

    def set_mode(self, mode: Mode) -> None:
        self._write_byte(mode.value)

    def set_cal_factor(self, cal_factor: CalFactor) -> None:
        self._write_byte(cal_factor.value)

    def set_rate(self, rate: Rate) -> None:
        self._write_byte(rate.value)

    def reading(self, *, mode: "HP436A.ModeOutput | None" = None) -> "Reading":
        """The next output message, parsed.  Raises InvalidReading unless
        its status is "measurement valid" and, with `mode`, it is in that
        mode."""
        reading = self._reading()
        self._check(reading, mode)
        return reading

    def _reading(self) -> "Reading":
        """The next output message, parsed, whatever its status."""
        return self.ParseMessage(self._read())

    def _check(self, reading: "Reading", mode: "HP436A.ModeOutput | None") -> None:
        if reading.status != self.StatusOutput.MeasurementValid or mode not in (
            None,
            reading.mode,
        ):
            raise InvalidReading(self.resource_name, reading.status, reading.mode, mode)

    @classmethod
    def ParseMessage(cls, b: bytes) -> "Reading":
        """An output message's fields: a status, range and mode character,
        a signed four-digit mantissa, "E", a signed two-digit exponent, CR
        LF.  Raises BadMessage for anything else."""
        if (
            len(b) != MESSAGE_LENGTH
            or b[EXPONENT_AT - 1 : EXPONENT_AT + 1] != EXPONENT_MARK
            or b[TERMINATOR_AT:] != TERMINATOR
        ):
            raise BadMessage(b)
        try:
            status = cls.StatusOutput(b[0])
            range_ = cls.RangeOutput(b[1])
            mode = cls.ModeOutput(b[2])
            mantissa = float(b[MANTISSA_AT : EXPONENT_AT - 1])
            exponent = float(b[EXPONENT_AT:TERMINATOR_AT])
        except ValueError as error:
            raise BadMessage(b) from error
        return Reading(
            value=mantissa * (10**exponent),
            status=status,
            range=range_,
            mode=mode,
            mantissa=mantissa,
            exponent=exponent,
        )


@dataclass(frozen=True)
class Reading:
    """A parsed output message."""

    # The measurement, mantissa * 10**exponent, in the mode's unit.
    value: float
    status: HP436A.StatusOutput
    range: HP436A.RangeOutput
    mode: HP436A.ModeOutput
    # The four digits displayed, signed, and the power of ten they take.
    mantissa: float
    exponent: float
