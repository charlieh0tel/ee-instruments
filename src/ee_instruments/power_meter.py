"""A power meter, whatever its command language.

`PowerMeter` is what the sensor calibration, `measure_power` and the
8560E's flatness measurement use of one.  Every reading is in dBm with no
cal factor applied: the callers correct by the sensor's own
(rf_sensor.corrected_dBm()), so a meter that corrects as well would correct
twice.  `check_uncorrected()` raises `CorrectionOn` on one that does.
"""

from typing import ClassVar, Protocol, Self, runtime_checkable


class NoReading(RuntimeError):
    """The meter answered no reading in time."""


class InvalidReading(RuntimeError):
    """The meter answered, and marks the reading not a valid measurement:
    under or over range, not zeroed, a unit not asked for."""


class CorrectionOn(RuntimeError):
    """The meter applies a correction of its own to its readings."""


class PowerMeter(Protocol):
    """A power meter with one sensor, open in a `with`."""

    # What sets the meter's gain on POWER REF by the label's REF CF.
    REFERENCE_ADJUSTMENT: ClassVar[str]

    def __enter__(self) -> Self: ...

    def __exit__(self, *args: object) -> None: ...

    def set_dBm(self) -> None:
        """Set the meter to read in dBm at whatever level."""

    def check_uncorrected(self) -> None:
        """Raises CorrectionOn if the meter corrects its readings."""

    def zero_meter(self) -> None:
        """Zero, with no power at the sensor.  Raises TimeoutError if it
        is not done in time."""

    def read_with_settling_dBm(self) -> float:
        """A settled reading, in dBm whatever set_dBm() left.  Raises
        TimeoutError if none settles in time, NoReading or
        InvalidReading."""


@runtime_checkable
class ReferenceSwitch(Protocol):
    """A meter whose POWER REF output is turned on and off remotely."""

    def set_reference_output(self, on: bool) -> None: ...
