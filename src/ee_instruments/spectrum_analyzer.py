"""A swept spectrum analyzer, whatever its command language.

A Sweep is one to set up: the frequencies, as a center and span or a start
and stop, the reference level, the detector, and the attenuation, bandwidths
and sweep time, each a value or left to the analyzer.  It refuses, when
made, frequencies that are no sweep; a model gives its limits as class data,
checked before anything is sent.  A driver of several models gives the
widest's there, and its instance those of the model it finds itself to be.
`take_sweep()` takes one sweep and waits for it, with a bound; `find_peak()`,
`read_marker()`, `read_noise_marker()` and `trace()` read what that sweep
left.

A tracking generator, a source that follows the sweep, is a part some
analyzers have and some of a model lack (an option).
`has_tracking_generator()` says whether this one has it: by default not.
`set_tracking_generator()` turns its output on or off,
`set_tracking_generator_level()` sets its level, checked against the model's
`TRACKING_GENERATOR_LEVEL_RANGE_DBM` before anything is sent, and
`tracking_generator()` reads its state; each raises `NoTrackingGenerator` on
an analyzer without one.  Neither setter does the other's work: a caller
that wants no more than a level at the output sets the level first, then
turns the output on, and may turn it off at any time.  A model with one
gives the range and `has_tracking_generator()`, `_set_tracking_generator()`,
`_set_tracking_generator_level()` and `_tracking_generator()`.  One whose
generator's displayed level can be offset, for a loss or a gain after it,
gives `TRACKING_GENERATOR_OFFSET_RANGE_DB` and the two hooks of
`set_tracking_generator_offset()` and `tracking_generator_offset()`.

Normalization shows the trace less a stored one, the thru: `store_thru()`
stores the trace as it, `set_normalization()` turns it on or off,
`set_normalized_reference()` places the normalized trace's reference, a
level in dB at a position up the display, and `normalization()` reads it.
A model that normalizes gives `NORMALIZED_REFERENCE_LEVEL_RANGE_DB`,
`NORMALIZED_REFERENCE_POSITION_RANGE`, the position's measure
(`NORMALIZED_REFERENCE_POSITION_UNIT`: divisions on one, percent on
another) and the hooks; on any other each raises `NoNormalization`.
With normalization on, a trace and a marker are a ratio, `AmplitudeUnit.DB`;
the unit follows the state at once, and the trace held may not until the
next sweep (`take_sweep()`), which `set_normalization()` does not take.
`normalized_trace_at_limit()` says whether the trace held is at the highest
value the model holds, on one that reads a normalized trace low above it.
"""

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum
from typing import Self

from ee_instruments.units import check_range


class Detector(StrEnum):
    """What a trace point shows of the signal during its part of the sweep."""

    # The peak, and on noise the positive and negative peaks alternately.
    NORMAL = "normal"
    POSITIVE_PEAK = "positive-peak"
    NEGATIVE_PEAK = "negative-peak"
    # The value at one instant.
    SAMPLE = "sample"
    # The average over the point's part of the sweep.
    AVERAGE = "average"
    # The peak weighted by how often it comes, as CISPR 16 has it.
    QUASI_PEAK = "quasi-peak"


class AmplitudeUnit(StrEnum):
    """What an amplitude read from the analyzer is in."""

    DBM = "dBm"
    DBMV = "dBmV"
    DBUV = "dBuV"
    DBUA = "dBuA"
    # A ratio: a normalized trace, the trace less the stored thru.
    DB = "dB"
    VOLT = "V"
    WATT = "W"


@dataclass(frozen=True, kw_only=True)
class CenterSpan:
    """Frequencies to sweep, as a center and a span.  A span of 0 is zero
    span: the amplitude at the center against time.  Raises ValueError for
    a negative span."""

    center_hz: float
    span_hz: float

    def __post_init__(self) -> None:
        if self.span_hz < 0:
            raise ValueError(f"span {self.span_hz} Hz is negative")

    @property
    def start_hz(self) -> float:
        return self.center_hz - self.span_hz / 2

    @property
    def stop_hz(self) -> float:
        return self.center_hz + self.span_hz / 2


@dataclass(frozen=True, kw_only=True)
class StartStop:
    """Frequencies to sweep, as a start and a stop.  Raises ValueError
    unless the stop is above the start; zero span is a CenterSpan."""

    start_hz: float
    stop_hz: float

    def __post_init__(self) -> None:
        if not self.start_hz < self.stop_hz:
            raise ValueError(
                f"stop {self.stop_hz} Hz not above start {self.start_hz} Hz"
            )

    @property
    def span_hz(self) -> float:
        return self.stop_hz - self.start_hz


@dataclass(frozen=True, kw_only=True)
class Sweep:
    """A sweep to set up.  None leaves a setting to the analyzer, which
    then couples it to the others."""

    frequency: CenterSpan | StartStop
    # The top of the display.
    reference_level_dBm: float
    detector: Detector
    # Input attenuation.
    attenuation_dB: int | None = None
    resolution_bandwidth_hz: float | None = None
    video_bandwidth_hz: float | None = None
    sweep_time_s: float | None = None
    # The log display's dB a division; None leaves it as it is.
    division_dB: int | None = None


@dataclass(frozen=True, kw_only=True)
class SweepState:
    """The sweep as the analyzer has it, whether it or a Sweep chose each
    value."""

    start_hz: float
    stop_hz: float
    # In `unit`.
    reference_level: float
    unit: AmplitudeUnit
    detector: Detector
    attenuation_dB: float
    resolution_bandwidth_hz: float
    video_bandwidth_hz: float
    sweep_time_s: float

    @property
    def center_hz(self) -> float:
        return (self.start_hz + self.stop_hz) / 2

    @property
    def span_hz(self) -> float:
        return self.stop_hz - self.start_hz


@dataclass(frozen=True, kw_only=True)
class MarkerState:
    """A marker's place on the trace."""

    frequency_hz: float
    # In `unit`.
    amplitude: float
    unit: AmplitudeUnit


@dataclass(frozen=True, kw_only=True)
class Trace:
    """A trace: amplitudes at points evenly spaced from the start frequency
    to the stop, both included.  In zero span the two are equal and the
    points are evenly spaced over the sweep time."""

    start_hz: float
    stop_hz: float
    # In `unit`, in the order swept.
    amplitudes: tuple[float, ...]
    unit: AmplitudeUnit

    @property
    def frequencies_hz(self) -> tuple[float, ...]:
        """Each point's frequency."""
        intervals = max(len(self.amplitudes) - 1, 1)
        step = (self.stop_hz - self.start_hz) / intervals
        return tuple(self.start_hz + i * step for i in range(len(self.amplitudes)))


@dataclass(frozen=True, kw_only=True)
class TrackingGeneratorState:
    """The tracking generator as the analyzer has it."""

    # Whether its output is on; None where the analyzer has no query for
    # it.
    on: bool | None
    level_dBm: float


class NoTrackingGenerator(RuntimeError):
    """The analyzer has no tracking generator."""


@dataclass(frozen=True, kw_only=True)
class Normalization:
    """The normalization as the analyzer has it."""

    on: bool
    reference_level_dB: float
    # From the bottom of the display, in the model's measure
    # (NORMALIZED_REFERENCE_POSITION_UNIT).
    reference_position: float


class NoNormalization(RuntimeError):
    """The analyzer does not normalize."""


class SpectrumAnalyzer(ABC):
    """A swept analyzer of one input."""

    # The limits, a model's as class data; an instance may have narrower ones.
    # Lowest and highest frequency a sweep may reach, Hz.
    FREQUENCY_RANGE_HZ: tuple[float, float]
    # The least span other than zero span, Hz.
    MIN_SPAN_HZ: float
    # Lowest and highest reference level, dBm.
    REFERENCE_LEVEL_RANGE_DBM: tuple[float, float]
    # The highest reference level over the input attenuation, dB: the
    # analyzer lowers a higher one, with no error.  Infinite for a model
    # with no such limit.
    MAX_REFERENCE_OVER_ATTENUATION_DB: float = math.inf
    # The detectors there are.
    DETECTORS: tuple[Detector, ...]
    # The input attenuator's steps, dB.
    ATTENUATIONS_DB: tuple[int, ...]
    # The bandwidths there are, Hz.
    RESOLUTION_BANDWIDTHS_HZ: tuple[float, ...]
    VIDEO_BANDWIDTHS_HZ: tuple[float, ...]
    # The log display's scales, dB a division.
    DIVISIONS_DB: tuple[int, ...]
    # Shortest and longest sweep time, seconds: over a span, and in zero
    # span.
    SWEEP_TIME_RANGE_S: tuple[float, float]
    ZERO_SPAN_SWEEP_TIME_RANGE_S: tuple[float, float]
    # Whether read_noise_marker() takes a sweep itself; if not, it reads the
    # trace the last sweep left.
    NOISE_MARKER_SWEEPS: bool = False
    # Lowest and highest level of the tracking generator, dBm; None for a
    # model that never has one.
    TRACKING_GENERATOR_LEVEL_RANGE_DBM: tuple[float, float] | None = None
    # Lowest and highest offset of its displayed level, dB; None for a
    # model whose generator has none.
    TRACKING_GENERATOR_OFFSET_RANGE_DB: tuple[float, float] | None = None
    # Lowest and highest level, dB, and position of the normalized trace's
    # reference; None for a model that does not normalize.
    NORMALIZED_REFERENCE_LEVEL_RANGE_DB: tuple[float, float] | None = None
    NORMALIZED_REFERENCE_POSITION_RANGE: tuple[float, float] | None = None
    # What the position is in, from the bottom of the display.
    NORMALIZED_REFERENCE_POSITION_UNIT: str = ""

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
        """The analyzer's default settings, whatever is chosen at its front
        panel."""

    @abstractmethod
    def _set_sweep(self, sweep: Sweep) -> None: ...

    @abstractmethod
    def sweep(self) -> SweepState:
        """The sweep as the analyzer has it."""

    @abstractmethod
    def take_sweep(self, *, timeout_s: float | None = None) -> None:
        """Take one sweep and wait for it, `timeout_s` at most; None is the
        sweep time and a margin.  Raises TimeoutError for a sweep not done
        in time, as when its trigger never comes."""

    @abstractmethod
    def find_peak(self) -> MarkerState:
        """Put the marker on the highest point of the trace and read it."""

    @abstractmethod
    def read_marker(self, *, frequency_hz: float) -> MarkerState:
        """Put the marker at a frequency of the trace and read it; it goes
        to the nearest trace point, whose frequency is the one read."""

    @abstractmethod
    def read_noise_marker(self, *, frequency_hz: float) -> MarkerState:
        """As `read_marker()`, the amplitude being the noise there in a
        1 Hz bandwidth as the analyzer's own noise marker works it out,
        for a trace taken with the sample detector.  A model whose noise
        marker reads only a sweep taken with it on takes that sweep
        itself, and says so (`NOISE_MARKER_SWEEPS`)."""

    @abstractmethod
    def trace(self) -> Trace:
        """The trace as the last sweep left it."""

    def check_sweep(self, sweep: Sweep) -> None:
        """Raises ValueError for a sweep outside the model's limits.  What
        depends on other settings, as the least reference level on the
        attenuation, is left to the analyzer."""
        frequency = sweep.frequency
        low, high = self.FREQUENCY_RANGE_HZ
        if not low <= frequency.start_hz <= frequency.stop_hz <= high:
            raise ValueError(
                f"sweep from {frequency.start_hz} to {frequency.stop_hz} Hz not"
                f" within {low} to {high}"
            )
        zero_span = frequency.span_hz == 0
        if not zero_span and frequency.span_hz < self.MIN_SPAN_HZ:
            raise ValueError(
                f"span {frequency.span_hz} Hz below {self.MIN_SPAN_HZ}, and not 0"
            )
        check_range(
            "reference level",
            sweep.reference_level_dBm,
            self.REFERENCE_LEVEL_RANGE_DBM,
            unit="dBm",
        )
        if sweep.detector not in self.DETECTORS:
            raise ValueError(
                f"detector {sweep.detector}: not one of {', '.join(self.DETECTORS)}"
            )
        for name, value, allowed in (
            ("attenuation", sweep.attenuation_dB, self.ATTENUATIONS_DB),
            (
                "resolution bandwidth",
                sweep.resolution_bandwidth_hz,
                self.RESOLUTION_BANDWIDTHS_HZ,
            ),
            ("video bandwidth", sweep.video_bandwidth_hz, self.VIDEO_BANDWIDTHS_HZ),
            ("log scale", sweep.division_dB, self.DIVISIONS_DB),
        ):
            if value is not None and value not in allowed:
                raise ValueError(f"{name} {value}: not one of {allowed}")
        if sweep.sweep_time_s is not None:
            check_range(
                "sweep time",
                sweep.sweep_time_s,
                self.ZERO_SPAN_SWEEP_TIME_RANGE_S
                if zero_span
                else self.SWEEP_TIME_RANGE_S,
                unit="s",
            )

    def check_marker(self, frequency_hz: float) -> None:
        """Raises ValueError for a marker frequency the model has not got."""
        check_range("marker", frequency_hz, self.FREQUENCY_RANGE_HZ, unit="Hz")

    def set_sweep(self, sweep: Sweep) -> None:
        """Raises ValueError outside the model's limits, before anything is
        sent."""
        self.check_sweep(sweep)
        self._set_sweep(sweep)

    def has_tracking_generator(self) -> bool:
        """Whether this analyzer has a tracking generator, which may be
        asked of it; by default it has none."""
        return False

    def _set_tracking_generator(self, on: bool) -> None:
        raise NotImplementedError

    def _set_tracking_generator_level(self, level_dBm: float) -> None:
        raise NotImplementedError

    def _tracking_generator(self) -> TrackingGeneratorState:
        raise NotImplementedError

    def require_tracking_generator(self) -> None:
        """Raises NoTrackingGenerator on an analyzer without one."""
        if not self.has_tracking_generator():
            raise NoTrackingGenerator("the analyzer has no tracking generator")

    def check_tracking_generator_level(self, level_dBm: float) -> None:
        """Raises NoTrackingGenerator for a model that never has a tracking
        generator, ValueError for a level outside the model's range.
        Nothing is sent."""
        limits = self.TRACKING_GENERATOR_LEVEL_RANGE_DBM
        if limits is None:
            raise NoTrackingGenerator(
                f"{type(self).__name__} has no tracking generator"
            )
        check_range("tracking generator level", level_dBm, limits, unit="dBm")

    def set_tracking_generator(self, *, on: bool) -> None:
        """Turn the tracking generator's output on or off, at the level it
        has.  Raises NoTrackingGenerator on an analyzer without one,
        before anything is set."""
        self.require_tracking_generator()
        self._set_tracking_generator(on)

    def set_tracking_generator_level(self, *, level_dBm: float) -> None:
        """Set the tracking generator's level; its output stays on or off.
        Raises ValueError outside the model's range and NoTrackingGenerator
        on an analyzer without one, before anything is set."""
        self.check_tracking_generator_level(level_dBm)
        self.require_tracking_generator()
        self._set_tracking_generator_level(level_dBm)

    def tracking_generator(self) -> TrackingGeneratorState:
        """The tracking generator as the analyzer has it.  Raises
        NoTrackingGenerator on an analyzer without one."""
        self.require_tracking_generator()
        return self._tracking_generator()

    def _set_tracking_generator_offset(self, offset_dB: float) -> None:
        raise NotImplementedError

    def _tracking_generator_offset(self) -> float:
        raise NotImplementedError

    def check_tracking_generator_offset(self, offset_dB: float) -> None:
        """Raises NoTrackingGenerator for a model whose tracking generator
        has no offset, or that has none, ValueError for an offset outside
        the model's range.  Nothing is sent."""
        limits = self.TRACKING_GENERATOR_OFFSET_RANGE_DB
        if limits is None:
            raise NoTrackingGenerator(
                f"{type(self).__name__} has no tracking generator offset"
            )
        check_range("tracking generator offset", offset_dB, limits, unit="dB")

    def set_tracking_generator_offset(self, *, offset_dB: float) -> None:
        """What the tracking generator's displayed level is offset by, for
        a loss or a gain after it.  Raises ValueError outside the model's
        range and NoTrackingGenerator on an analyzer without one, before
        anything is set."""
        self.check_tracking_generator_offset(offset_dB)
        self.require_tracking_generator()
        self._set_tracking_generator_offset(offset_dB)

    def tracking_generator_offset(self) -> float:
        """The offset, dB.  Raises NoTrackingGenerator on an analyzer
        without a tracking generator, or whose generator has no offset."""
        if self.TRACKING_GENERATOR_OFFSET_RANGE_DB is None:
            raise NoTrackingGenerator(
                f"{type(self).__name__} has no tracking generator offset"
            )
        self.require_tracking_generator()
        return self._tracking_generator_offset()

    def _store_thru(self) -> None:
        raise NotImplementedError

    def _set_normalization(self, on: bool) -> None:
        raise NotImplementedError

    def _set_normalized_reference(
        self, *, level_dB: float | None, position: float | None
    ) -> None:
        raise NotImplementedError

    def _normalization(self) -> Normalization:
        raise NotImplementedError

    def _normalized_trace_at_limit(self) -> bool:
        return False

    def require_normalization(self) -> None:
        """Raises NoNormalization on a model that does not normalize."""
        if self.NORMALIZED_REFERENCE_LEVEL_RANGE_DB is None:
            raise NoNormalization(f"{type(self).__name__} does not normalize")

    def check_normalized_reference(
        self, *, level_dB: float | None = None, position: float | None = None
    ) -> None:
        """Raises NoNormalization on a model that does not normalize,
        ValueError for a level or a position outside the model's range.
        Nothing is sent."""
        self.require_normalization()
        levels = self.NORMALIZED_REFERENCE_LEVEL_RANGE_DB
        positions = self.NORMALIZED_REFERENCE_POSITION_RANGE
        if level_dB is not None and levels is not None:
            check_range("normalized reference level", level_dB, levels, unit="dB")
        if position is not None and positions is not None:
            check_range(
                "normalized reference position",
                position,
                positions,
                unit=self.NORMALIZED_REFERENCE_POSITION_UNIT,
            )

    def store_thru(self) -> None:
        """Store the trace as the thru normalization subtracts, over the
        one stored.  No sweep is taken."""
        self.require_normalization()
        self._store_thru()

    def set_normalization(self, *, on: bool) -> None:
        """Normalization on or off: on, the trace shown is the trace less
        the stored thru, at the normalized reference.  No sweep is taken,
        and the trace held may not match until the next one, while the
        unit a trace and a marker are given in follows at once: on the
        8560E and the Siglent a marker then read the trace as it was
        before, turned on or off."""
        self.require_normalization()
        self._set_normalization(on)

    def set_normalized_reference(
        self, *, level_dB: float | None = None, position: float | None = None
    ) -> None:
        """The normalized trace's reference: its level, dB, and its
        position from the bottom of the display, in the model's measure;
        None leaves one as it is.  Raises as `check_normalized_reference()`
        does, before anything is set."""
        self.check_normalized_reference(level_dB=level_dB, position=position)
        if level_dB is not None or position is not None:
            self._set_normalized_reference(level_dB=level_dB, position=position)

    def normalization(self) -> Normalization:
        """The normalization as the analyzer has it."""
        self.require_normalization()
        return self._normalization()

    def normalized_trace_at_limit(self) -> bool:
        """Whether the trace held, normalized, is at the highest value the
        model holds, past the top of the screen, above which it reads low,
        with no error.  False on a model that does not read it low there.
        No sweep is taken."""
        self.require_normalization()
        return self._normalized_trace_at_limit()
