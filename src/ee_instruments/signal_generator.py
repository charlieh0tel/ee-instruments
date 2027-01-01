"""A signal generator, whatever its command language.

`CwSource` is what makes a sine at a frequency and a level, and
`SignalGenerator` one that has FM as well.

SCPI models (the SMB100A) build on `ScpiInstrument` as well; the HP 8662A and
8663A speak HP-IB program codes.  Each model gives its frequency and power
ranges, and its power step if its driver rounds to one, as class data,
checked here before anything is sent.  A model whose specified maximum level
depends on the frequency gives it by `max_power_dBm()`; `check_power_at()`
checks a level against it as well, for a caller that knows the frequency,
since a level is set on its own.

`set_power()` turns the output on on a model whose level's code does
(hp_8662a: it has no other).  A caller that needs the output off until
all is set sets the level last, just before `set_output(True)`, and one
that needs it off after a level turns it off (`set_output(False)`).
"""

import math
from abc import ABC, abstractmethod
from enum import StrEnum
from typing import ClassVar, Self

from ee_instruments.units import check_range

# How far from a whole number of steps a level may be, in steps, and still
# be on one: float error, as in -139.9 / 0.1.
STEP_TOLERANCE = 1e-6


class Coupling(StrEnum):
    """An external modulation input's."""

    AC = "AC"
    DC = "DC"


class CwSource(ABC):
    """A sine's source: frequency, power and output on or off."""

    # Lowest and highest settable frequency, Hz, and power, dBm.
    FREQUENCY_RANGE_HZ: ClassVar[tuple[float, float]]
    POWER_RANGE_DBM: ClassVar[tuple[float, float]]
    # The step of the level a model's command carries, dB, where the driver
    # rounds to it: a level between steps is refused, not rounded.  None
    # where the level is sent as given.
    POWER_STEP_DB: ClassVar[float | None] = None

    def __enter__(self) -> Self:
        return self.open()

    def __exit__(self, *args: object) -> None:
        self.close()

    @abstractmethod
    def open(self) -> Self: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def reset(self) -> None:
        """Clear the instrument's interface or state."""

    @abstractmethod
    def preset(self) -> None:
        """The instrument's preset settings, output off."""

    @abstractmethod
    def set_output(self, on: bool) -> None: ...

    @abstractmethod
    def _set_frequency(self, frequency_hz: float) -> None: ...

    @abstractmethod
    def _set_power(self, power_dBm: float) -> None: ...

    def set_frequency(self, frequency_hz: float) -> None:
        """Raises ValueError outside the model's range."""
        check_range("frequency", frequency_hz, self.FREQUENCY_RANGE_HZ, unit="Hz")
        self._set_frequency(frequency_hz)

    @classmethod
    def max_power_dBm(cls, frequency_hz: float) -> float:
        """The highest level the model is specified for at a frequency in its
        range, dBm: by default the top of POWER_RANGE_DBM."""
        return cls.POWER_RANGE_DBM[1]

    @classmethod
    def check_power(cls, power_dBm: float) -> None:
        """Raises ValueError for a level outside the model's range, or
        between the steps of one that has them (`POWER_STEP_DB`)."""
        check_range("power", power_dBm, cls.POWER_RANGE_DBM, unit="dBm")
        step = cls.POWER_STEP_DB
        if step is None:
            return
        steps = power_dBm / step
        if not math.isclose(steps, round(steps), abs_tol=STEP_TOLERANCE):
            raise ValueError(f"power {power_dBm} dBm not a multiple of {step} dB")

    @classmethod
    def check_power_at(cls, *, power_dBm: float, frequency_hz: float) -> None:
        """Raises ValueError for a frequency outside the model's range, a
        level as check_power() does, or a level above `max_power_dBm()` at
        the frequency.  Nothing is sent."""
        check_range("frequency", frequency_hz, cls.FREQUENCY_RANGE_HZ, unit="Hz")
        cls.check_power(power_dBm)
        if power_dBm > (most := cls.max_power_dBm(frequency_hz)):
            raise ValueError(
                f"power {power_dBm} dBm above the {most} dBm specified at"
                f" {frequency_hz} Hz"
            )

    def set_power(self, power_dBm: float) -> None:
        """Raises ValueError as check_power() does."""
        self.check_power(power_dBm)
        self._set_power(power_dBm)


class SignalGenerator(CwSource):
    """A CW source with FM."""

    @abstractmethod
    def set_fm(self, *, rate_hz: float, deviation_hz: float) -> None:
        """FM from the internal modulation source.  Raises ValueError for a
        rate the model's source cannot make."""

    @abstractmethod
    def set_external_fm(
        self, *, deviation_hz: float, coupling: Coupling = Coupling.AC
    ) -> None:
        """FM from the external modulation input, where 1 V peak gives the
        deviation.  That is the voltage at the input, whose impedance the
        model's driver gives."""

    @abstractmethod
    def set_fm_off(self) -> None:
        """FM off."""
