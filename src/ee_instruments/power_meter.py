"""A power meter, whatever its command language.

`PowerMeter` is what the sensor calibration, `measure_power` and the
8560E's flatness measurement use of one.  Readings are in dBm, as the meter
gives them; `corrections()` says what it corrects them by, and
`meter_correction.uncorrected()` has it not.
"""

from dataclasses import dataclass
from typing import ClassVar, Protocol, Self, runtime_checkable

from ee_instruments.rf_sensor import PERCENT


class NoReading(RuntimeError):
    """The meter answered no reading in time."""


class InvalidReading(RuntimeError):
    """The meter answered, and marks the reading not a valid measurement:
    under or over range, not zeroed, a unit not asked for."""


class CorrectionOn(RuntimeError):
    """The meter applies a correction to its readings that the caller cannot
    use."""


@dataclass(frozen=True, kw_only=True)
class Corrections:
    """What a meter corrects its readings by."""

    # The cal factor in use: with a sensor table on, the table's at the
    # meter's frequency, or one set since.
    cal_factor_percent: float
    # The names of the sensor calibration table and the frequency dependent
    # offset table that are on; None if off.
    sensor_table: str | None = None
    offset_table: str | None = None
    # None if off.
    channel_offset_dB: float | None = None
    display_offset_dB: float | None = None
    duty_cycle_percent: float | None = None

    def described(self) -> list[str]:
        """Each correction in words; empty if there is none."""
        found = []
        if self.sensor_table is not None:
            found.append(f"the sensor calibration table {self.sensor_table} is on")
        if self.offset_table is not None:
            found.append(
                f"the frequency dependent offset table {self.offset_table} is on"
            )
        if self.channel_offset_dB is not None:
            found.append(f"a channel offset of {self.channel_offset_dB:g} dB is on")
        if self.display_offset_dB is not None:
            found.append(f"a display offset of {self.display_offset_dB:g} dB is on")
        if self.duty_cycle_percent is not None:
            found.append(f"a duty cycle of {self.duty_cycle_percent:g}% is on")
        if self.cal_factor_percent != PERCENT:
            found.append(
                f"the cal factor is {self.cal_factor_percent:g}%, not {PERCENT:g}%"
            )
        return found


class PowerMeter(Protocol):
    """A power meter with one sensor, open in a `with`."""

    # What sets the meter's gain on POWER REF by the label's REF CF.
    REFERENCE_ADJUSTMENT: ClassVar[str]

    def __enter__(self) -> Self: ...

    def __exit__(self, *args: object) -> None: ...

    def set_dBm(self) -> None:
        """Set the meter to read in dBm at whatever level."""

    def corrections(self) -> Corrections:
        """What the meter corrects its readings by."""

    def zero_meter(self) -> None:
        """Zero, with no power at the sensor.  Raises TimeoutError if it
        is not done in time."""

    def read_with_settling_dBm(self) -> float:
        """A settled reading, in dBm whatever set_dBm() left.  Raises
        TimeoutError if none settles in time, NoReading or
        InvalidReading."""


@runtime_checkable
class CalFactorMeter(Protocol):
    """A meter whose cal factors, and the sensor calibration table they can
    be from, are set remotely.  Cal factors are in %."""

    def cal_factor(self) -> float: ...

    def set_cal_factor(self, percent: float) -> None: ...

    def reference_cal_factor(self) -> float: ...

    def set_reference_cal_factor(self, percent: float) -> None: ...

    def set_sensor_table_on(self, on: bool) -> None:
        """Turning a table on sets both cal factors to its own."""

    def clear(self) -> None:
        """End what the meter is doing and drop what it has to say."""

    def clear_errors(self) -> list[str]:
        """Drop the errors it holds, and return them."""


@runtime_checkable
class ReferenceSwitch(Protocol):
    """A meter whose POWER REF output is turned on and off remotely."""

    def set_reference_output(self, on: bool) -> None: ...
