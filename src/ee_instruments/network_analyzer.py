"""A vector network analyzer, whatever its command language.

A Stimulus is a frequency sweep to make: its ends, number of points, source
power, IF bandwidth and sweep time.  It refuses, when made, a sweep that is
not one; a model gives its limits as class data, checked before anything is
sent.  What is measured is a Measurement, an S-parameter or a ratio of the
receiver's inputs.

`take_sweep()` takes one sweep, or several for averaging, and waits for it no
longer than it is told to.  `data()` is then the trace as complex numbers,
one a point, at `frequencies_hz()`; `measure_each()` does that for several
measurements in turn, as a two-port Touchstone file needs.
"""

from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, Self

from ee_instruments.touchstone import TWO_PORT_ORDER
from ee_instruments.units import check_range


class Measurement(StrEnum):
    """What a trace is of.  The receiver's inputs are R, the reference, and
    A and B."""

    S11 = "S11"
    S21 = "S21"
    S12 = "S12"
    S22 = "S22"
    A_R = "A/R"
    B_R = "B/R"
    A_B = "A/B"
    A = "A"
    B = "B"
    R = "R"


# The S-parameters of a two-port, in the order of a Touchstone file's
# columns.
TWO_PORT = tuple(Measurement(name) for name in TWO_PORT_ORDER)
# Those measured with the source on port 2.
REVERSE = frozenset({Measurement.S12, Measurement.S22})
# What a one-port Touchstone file may be of: the S-parameters and the
# ratios to R.  An input alone, and A/B, are not a reflection coefficient.
ONE_PORT = (*TWO_PORT, Measurement.A_R, Measurement.B_R)


class Format(StrEnum):
    """How a trace is displayed."""

    LOG_MAGNITUDE = "log-magnitude"
    PHASE = "phase"
    DELAY = "delay"
    SMITH = "smith"
    POLAR = "polar"
    LINEAR_MAGNITUDE = "linear-magnitude"
    REAL = "real"
    SWR = "swr"


class Sweep(StrEnum):
    """What a sweep steps through."""

    LINEAR = "linear"
    LOG = "log"
    # Frequencies from a table.
    LIST = "list"
    # Source power, at one frequency.
    POWER = "power"
    # Time, at one frequency.
    CW_TIME = "cw-time"


# The sweeps over a range of frequencies, which a Stimulus can ask for.
FREQUENCY_SWEEPS = frozenset({Sweep.LINEAR, Sweep.LOG})


@dataclass(frozen=True, kw_only=True)
class Stimulus:
    """A frequency sweep to make.  Raises ValueError for a sweep of
    another kind or one that does not go up."""

    start_hz: float
    stop_hz: float
    points: int
    power_dbm: float
    if_bandwidth_hz: int
    # None is the fastest the analyzer can make it.
    sweep_time_s: float | None = None
    sweep: Sweep = Sweep.LINEAR

    def __post_init__(self) -> None:
        if self.sweep not in FREQUENCY_SWEEPS:
            raise ValueError(f"{self.sweep}: not a sweep over a frequency range")
        if not self.start_hz < self.stop_hz:
            raise ValueError(
                f"start {self.start_hz} Hz not below stop {self.stop_hz} Hz"
            )

    @classmethod
    def centered(
        cls,
        *,
        center_hz: float,
        span_hz: float,
        points: int,
        power_dbm: float,
        if_bandwidth_hz: int,
        sweep_time_s: float | None = None,
        sweep: Sweep = Sweep.LINEAR,
    ) -> Self:
        """The sweep of `span_hz` about `center_hz`."""
        return cls(
            start_hz=center_hz - span_hz / 2,
            stop_hz=center_hz + span_hz / 2,
            points=points,
            power_dbm=power_dbm,
            if_bandwidth_hz=if_bandwidth_hz,
            sweep_time_s=sweep_time_s,
            sweep=sweep,
        )


@dataclass(frozen=True, kw_only=True)
class StimulusState:
    """The stimulus as the analyzer has it."""

    sweep: Sweep
    # Hz; in a power sweep dBm, in a CW time sweep seconds.
    start: float
    stop: float
    points: int
    power_dbm: float
    if_bandwidth_hz: float
    sweep_time_s: float


@dataclass(frozen=True, kw_only=True)
class AveragingState:
    """Sweep-to-sweep averaging as the analyzer has it; the factor is
    what it holds even when off."""

    on: bool
    factor: int


def spaced(sweep: Sweep, start_hz: float, stop_hz: float, points: int) -> list[float]:
    """The frequencies of a linear or log sweep, its ends included.  Raises
    ValueError for another sweep or fewer than two points."""
    if sweep not in FREQUENCY_SWEEPS:
        raise ValueError(f"{sweep}: not a sweep over a frequency range")
    if points < 2:
        raise ValueError(f"{points} points: fewer than 2")
    steps = points - 1
    if sweep is Sweep.LOG:
        ratio = stop_hz / start_hz
        return [start_hz * ratio ** (index / steps) for index in range(points)]
    span = stop_hz - start_hz
    return [start_hz + span * index / steps for index in range(points)]


class NetworkAnalyzer(ABC):
    """A source, a receiver and the traces it makes of their ratios."""

    # Lowest and highest frequency, Hz.
    FREQUENCY_RANGE_HZ: ClassVar[tuple[float, float]]
    # Lowest and highest source power, dBm.
    POWER_RANGE_DBM: ClassVar[tuple[float, float]]
    # The numbers of points a sweep can have.
    POINTS: ClassVar[Collection[int]]
    # The IF bandwidths there are, Hz.
    IF_BANDWIDTHS_HZ: ClassVar[Collection[int]]
    # Shortest and longest sweep time that can be asked for, seconds.
    SWEEP_TIME_RANGE_S: ClassVar[tuple[float, float]]
    # Lowest and highest averaging factor.
    AVERAGING_FACTOR_RANGE: ClassVar[tuple[int, int]]

    def __enter__(self) -> Self:
        return self.open()

    def __exit__(self, *args: object) -> None:
        self.close()

    @abstractmethod
    def open(self) -> Self: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def _set_stimulus(self, stimulus: Stimulus) -> None: ...

    @abstractmethod
    def stimulus(self) -> StimulusState:
        """The stimulus as the analyzer has it."""

    @abstractmethod
    def set_measurement(self, measurement: Measurement) -> None: ...

    @abstractmethod
    def measurement(self) -> Measurement: ...

    @abstractmethod
    def set_display_format(self, display_format: Format) -> None: ...

    @abstractmethod
    def display_format(self) -> Format: ...

    @abstractmethod
    def _set_averaging(self, *, on: bool, factor: int | None) -> None: ...

    @abstractmethod
    def averaging(self) -> AveragingState: ...

    @abstractmethod
    def _take_sweep(self, *, timeout_s: float, count: int) -> None: ...

    @abstractmethod
    def frequencies_hz(self) -> list[float]:
        """The frequency of each point of the sweep, as the analyzer has
        it."""

    @abstractmethod
    def data(self) -> list[complex]:
        """The trace last swept, a ratio a point, corrected if the
        analyzer's error correction is on, whatever the display format."""

    def check_source(
        self,
        *,
        powers_dbm: Sequence[float],
        points: int,
        if_bandwidth_hz: int,
        sweep_time_s: float | None,
    ) -> None:
        """Raises ValueError for what any sweep has outside the model's
        limits: its powers, number of points, IF bandwidth or sweep
        time."""
        if points not in self.POINTS:
            raise ValueError(f"{points} points: not one of {sorted(self.POINTS)}")
        for power_dbm in powers_dbm:
            check_range("power", power_dbm, self.POWER_RANGE_DBM, unit="dBm")
        if if_bandwidth_hz not in self.IF_BANDWIDTHS_HZ:
            raise ValueError(
                f"IF bandwidth {if_bandwidth_hz} Hz: not one of"
                f" {sorted(self.IF_BANDWIDTHS_HZ)}"
            )
        if sweep_time_s is not None:
            check_range("sweep time", sweep_time_s, self.SWEEP_TIME_RANGE_S, unit="s")

    def frequency_range_hz(self, *, highest_hz: float) -> tuple[float, float]:
        """The lowest and highest frequency the analyzer has, for a check
        of one up to `highest_hz`: a model with more by an option need ask
        for its options only above FREQUENCY_RANGE_HZ."""
        return self.FREQUENCY_RANGE_HZ

    def check_stimulus(self, stimulus: Stimulus) -> None:
        """Raises ValueError for a stimulus outside the analyzer's limits."""
        low, high = self.frequency_range_hz(highest_hz=stimulus.stop_hz)
        if not low <= stimulus.start_hz < stimulus.stop_hz <= high:
            raise ValueError(
                f"sweep from {stimulus.start_hz} to {stimulus.stop_hz} Hz not"
                f" within {low} to {high}"
            )
        self.check_source(
            powers_dbm=(stimulus.power_dbm,),
            points=stimulus.points,
            if_bandwidth_hz=stimulus.if_bandwidth_hz,
            sweep_time_s=stimulus.sweep_time_s,
        )

    def set_stimulus(self, stimulus: Stimulus) -> None:
        """Raises ValueError outside the model's limits, before anything is
        sent."""
        self.check_stimulus(stimulus)
        self._set_stimulus(stimulus)

    def set_averaging(self, *, on: bool, factor: int | None = None) -> None:
        """Sweep-to-sweep averaging on or off; None leaves the factor as it
        is.  Raises ValueError for a factor outside the model's limits,
        before anything is sent."""
        if factor is not None:
            check_range("averaging factor", factor, self.AVERAGING_FACTOR_RANGE)
        self._set_averaging(on=on, factor=factor)

    def take_sweep(self, *, timeout_s: float, count: int = 1) -> None:
        """Take `count` sweeps, then hold.  Raises TimeoutError if they
        are not done within `timeout_s`, ValueError for a count or timeout that
        is not positive."""
        if count < 1:
            raise ValueError(f"{count} sweeps: fewer than 1")
        if not timeout_s > 0:
            raise ValueError(f"a timeout of {timeout_s} s: not positive")
        self._take_sweep(timeout_s=timeout_s, count=count)

    def _measure_each(
        self,
        measurements: Sequence[Measurement],
        *,
        timeout_s: float,
        count: int,
        read: Callable[[], list[complex]],
    ) -> list[list[complex]]:
        """measure_each(), each trace read by `read`."""
        traces = []
        for measurement in measurements:
            self.set_measurement(measurement)
            self.take_sweep(timeout_s=timeout_s, count=count)
            traces.append(read())
        return traces

    def measure_each(
        self, measurements: Sequence[Measurement], *, timeout_s: float, count: int = 1
    ) -> list[list[complex]]:
        """Each measurement's trace, each swept anew and waited for no
        longer than `timeout_s`.  TWO_PORT gives a Touchstone two-port
        file's columns."""
        return self._measure_each(
            measurements, timeout_s=timeout_s, count=count, read=self.data
        )
