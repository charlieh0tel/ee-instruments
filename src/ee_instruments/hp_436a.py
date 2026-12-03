"""HP 436A power meter, by its HP-IB program codes (option 022).

A Connection: the meter reports no errors and has nothing to wait for.
Program codes are single characters, sent with no terminator; each
reading is a 14-byte output message, read by count.  Opening sends a
device clear; closing returns the meter to its front panel (local()).

A reading that does not come within the resource's timeout raises
NoReading.  TimeoutError is for a zero or a reading that did not settle
within the time given, which callers catch to skip a point.

Used on a meter through an E5810A gateway with python-vxi11; this
connection, through pyvisa, is not tried on one.  To check: open, zero,
settled readings and close (bench/hp_436a.py); that the meter is in local
after close; that a reading read by count of 14 comes as before.
"""

import sys
import time
from enum import IntEnum
from typing import Self

from ee_instruments.scpi import Connection

# Bytes of an output message.
MESSAGE_LENGTH = 14


class NoReading(RuntimeError):
    """The meter sent no output message within the resource's timeout."""


class HP436A(Connection):
    # Nothing here settles, so open makes the one link, as before.
    ABORT_CHANNEL = False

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

    def zero_meter(self, timeout_seconds: float = 20.0) -> None:
        timeout_at = time.time() + timeout_seconds
        # Following Figure 3-8 of 436A Power Meter Operating and Service Manual.
        while True:
            if time.time() >= timeout_at:
                raise TimeoutError()
            self.write_bytes(b"Z1T")
            (_, _, _, _, mantissa, _) = self.reading()
            if abs(mantissa) <= 2:
                break
        while True:
            if time.time() >= timeout_at:
                raise TimeoutError()
            self.write_bytes(b"9+AI")
            (_, status, _, _, _, _) = self.reading()
            if status < self.StatusOutput.AutoZeroNormalRange1:
                break

    def read_with_settling_dBm(self, timeout_seconds: float = 100.0) -> float:
        timeout_at = time.time() + timeout_seconds
        # Following Figure 3-8 of 436A Power Meter Operating and Service Manual.
        self.write_bytes(b"9D+V")
        (_, _, range_, _, mantissa, _) = self.reading()
        while True:
            last_mantissa = mantissa
            if time.time() >= timeout_at:
                raise TimeoutError()
            self.write_bytes(b"9D+V")
            if range_ == self.RangeOutput.Range1:
                time.sleep(4.0)
            (value, _, range_, _, mantissa, _) = self.reading()
            if abs(last_mantissa - mantissa) <= 1:
                return value

    def set_range(self, range: Range) -> None:
        self._write_byte(range.value)

    def set_mode(self, mode: Mode) -> None:
        self._write_byte(mode.value)

    def set_cal_factor(self, cal_factor: CalFactor) -> None:
        self._write_byte(cal_factor.value)

    def set_rate(self, rate: Rate) -> None:
        self._write_byte(rate.value)

    def reading(self) -> "Reading":
        """The next output message, parsed."""
        return self.ParseMessage(self._read())

    @classmethod
    def ParseMessage(cls, b: bytes) -> "Reading":
        try:
            assert len(b) == MESSAGE_LENGTH
            status = cls.StatusOutput(b[0])
            range_ = cls.RangeOutput(b[1])
            mode = cls.ModeOutput(b[2])
            assert b[8] == ord("E")
            assert b[9] == ord("-")
            mantissa = float(b[3:8])
            exponent = float(b[9:12])
            value = mantissa * (10**exponent)
            assert b[12] == ord("\r")
            assert b[13] == ord("\n")
            return (value, status, range_, mode, mantissa, exponent)
        except:
            print(f"failed to parse {b!r}", file=sys.stderr)
            raise


# A parsed output message: (value, status, range, mode, mantissa, exponent).
Reading = tuple[
    float,
    HP436A.StatusOutput,
    HP436A.RangeOutput,
    HP436A.ModeOutput,
    float,
    float,
]
