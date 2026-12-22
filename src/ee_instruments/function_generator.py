"""A function generator, whatever its command language.

A Waveform is one to make: a function, the load it drives, and its
frequency, amplitude, offset and duty cycle.  It refuses, when made, what its
function lacks; a model gives its limits as class data, checked before
anything is sent.  `set_output()` turns the output on or off, as a
`SignalGenerator`'s does, and `output()` says which it is.
"""

import math
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, Self

from ee_instruments.units import check_range


class Function(StrEnum):
    """An output function, as SCPI names it."""

    SINE = "SINusoid"
    SQUARE = "SQUare"
    TRIANGLE = "TRIangle"
    RAMP = "RAMP"
    NOISE = "NOISe"
    # A level, set by the offset.
    DC = "DC"
    # The arbitrary waveform selected.
    USER = "USER"


# The functions with no frequency.
APERIODIC = frozenset({Function.NOISE, Function.DC})


class Unit(StrEnum):
    """What an amplitude is in, as SCPI names it."""

    VPP = "VPP"
    VRMS = "VRMS"
    DBM = "DBM"


class Load(StrEnum):
    """The termination the amplitude and offset are for, as SCPI takes it;
    the output's own impedance is 50 ohm."""

    FIFTY = "50"
    HIGH_IMPEDANCE = "INFinity"

    @property
    def factor(self) -> int:
        """How many times the level into 50 ohm the load sees."""
        return 2 if self is Load.HIGH_IMPEDANCE else 1


@dataclass(frozen=True, kw_only=True)
class Waveform:
    """A waveform to make, into `load`.  Raises ValueError for what the
    function lacks or needs."""

    function: Function
    load: Load
    # None for noise and DC, which have none.
    frequency_hz: float | None = None
    # In `unit`; None for DC, whose level is the offset.
    amplitude: float | None = None
    unit: Unit = Unit.VPP
    offset_v: float = 0.0
    # A square wave's time high, percent of the period; None is the
    # model's default.
    duty_cycle_pct: float | None = None

    def __post_init__(self) -> None:
        periodic = self.function not in APERIODIC
        if periodic and self.frequency_hz is None:
            raise ValueError(f"{self.function}: needs a frequency")
        if not periodic and self.frequency_hz is not None:
            raise ValueError(f"{self.function}: no frequency")
        level = self.function is Function.DC
        if level and self.amplitude is not None:
            raise ValueError(f"{self.function}: no amplitude; set the offset")
        if not level and self.amplitude is None:
            raise ValueError(f"{self.function}: needs an amplitude")
        if self.duty_cycle_pct is not None and self.function is not Function.SQUARE:
            raise ValueError(f"{self.function}: no duty cycle")


@dataclass(frozen=True, kw_only=True)
class WaveformState:
    """The waveform as the generator has it.  The frequency, amplitude and
    duty cycle are what it holds even for a function that ignores them."""

    function: Function
    load: Load
    frequency_hz: float
    # In `unit`.
    amplitude: float
    unit: Unit
    offset_v: float
    duty_cycle_pct: float


class FunctionGenerator(ABC):
    """A source of waveforms."""

    # Each periodic function's highest frequency, Hz; one the model lacks is
    # left out.
    MAX_FREQUENCY_HZ: ClassVar[Mapping[Function, float]]
    # The lowest frequency of every periodic function, Hz.
    MIN_FREQUENCY_HZ: ClassVar[float]
    # Lowest and highest amplitude, volts peak to peak into 50 ohm; a high
    # impedance sees twice these.
    AMPLITUDE_RANGE_VPP: ClassVar[tuple[float, float]]

    def __enter__(self) -> Self:
        return self.open()

    def __exit__(self, *args: object) -> None:
        self.close()

    @abstractmethod
    def open(self) -> Self: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def _set_waveform(self, waveform: Waveform) -> None: ...

    @abstractmethod
    def waveform(self) -> WaveformState:
        """The waveform as the generator has it."""

    @abstractmethod
    def set_output(self, on: bool) -> None: ...

    @abstractmethod
    def output(self) -> bool:
        """Whether the output is on."""

    def check_waveform(self, waveform: Waveform) -> None:
        """Raises ValueError for a waveform outside the model's limits, or
        an offset that is not finite.  An amplitude in volts RMS or dBm is
        left to the generator: its limits depend on the waveform."""
        function = waveform.function
        if not math.isfinite(waveform.offset_v):
            raise ValueError(f"offset {waveform.offset_v} V: not finite")
        if function not in APERIODIC and function not in self.MAX_FREQUENCY_HZ:
            raise ValueError(f"{function}: not a function of this model")
        if waveform.frequency_hz is not None:
            check_range(
                f"{function}: frequency",
                waveform.frequency_hz,
                (self.MIN_FREQUENCY_HZ, self.MAX_FREQUENCY_HZ[function]),
                unit="Hz",
            )
        least, most = (v * waveform.load.factor for v in self.AMPLITUDE_RANGE_VPP)
        if waveform.amplitude is None:
            if abs(waveform.offset_v) > most / 2:
                raise ValueError(f"level {waveform.offset_v} V beyond {most / 2} V")
        elif waveform.unit is Unit.VPP:
            check_range("amplitude", waveform.amplitude, (least, most), unit="Vpp")
            if abs(waveform.offset_v) + waveform.amplitude / 2 > most / 2:
                raise ValueError(
                    f"offset {waveform.offset_v} V with {waveform.amplitude} Vpp"
                    f" peaks beyond {most / 2} V"
                )

    def set_waveform(self, waveform: Waveform) -> None:
        """Raises ValueError outside the model's limits, before anything is
        sent."""
        self.check_waveform(waveform)
        self._set_waveform(waveform)
