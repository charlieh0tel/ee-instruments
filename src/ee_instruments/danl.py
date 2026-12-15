"""A spectrum analyzer's displayed average noise level (DANL), measured
with its input terminated: its own noise, in dBm in 1 Hz with no
attenuation, at each frequency of a grid it is tuned to and at each of a
grid of reference levels.

# Method

`measure()` presets the analyzer and, at each frequency of `grid()` and
each reference level, the lowest first, takes a sweep of
`SPAN_PER_RESOLUTION_BANDWIDTH` resolution bandwidths centered on it with
the sample detector, a video bandwidth a
`phase_noise.RESOLUTION_PER_VIDEO_BANDWIDTH`th of the resolution
bandwidth, as `phase_noise` sweeps a decade, and the attenuation given;
then reads the analyzer's noise marker at the frequency
(`SpectrumAnalyzer.read_noise_marker()`).  The marker's reading is the mean
of the trace points about it, corrected by the analyzer for the log display
and the noise bandwidth, in 1 Hz: what `phase_noise` makes of the same
trace points with `LOG_DISPLAY_CORRECTION_DB` and the noise bandwidth, its
cross-check the difference.  Less the attenuation, it is the noise at the
input with none, as the specification gives it.

The reference level sets the analyzer's IF gain, and so where the noise is
on the display and how much of it is the IF's own: the bench's 8560E read
1.2 dB more at -40 dBm than at -60, and 2.5 dB more at -30
(docs/testing/hp_8560e.md).  So each frequency is measured at every
reference level of the grid, and `phase_noise` takes, for a decade, the
least of them at or above the decade's.  A reading in the display's
bottom division, the reading less the analyzer's corrections
(`displayed_dBm()`) at or below `AnalyzerNoise.bottom_dBm()`, is clipped:
noise there reads high, and lower than that is not to be read.  It is kept
as a bound, the bottom division's top with the corrections, the noise at
or below it (`Point.bounded`); against it a reading of `phase_noise` is
flagged as against a measured noise, which is conservative.  A lower
reference level or a wider resolution bandwidth brings the noise up the
display.

An attenuation below `phase_noise.MIN_ATTENUATION_DB` is refused, as
`phase_noise.measure()` refuses one, if anything in the analyzer's band
would be above `phase_noise.MAX_MIXER_DBM` at the mixer through it
(`phase_noise.check_band()`): which also catches an input with a strong
signal at it, not terminated.  A weaker one reads as noise: only the user
can say the input is terminated.

`danl_file` writes a `Danl` as a JSON file and reads it back.
"""

import math
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

from ee_instruments import phase_noise
from ee_instruments.phase_noise import AnalyzerNoise
from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    CenterSpan,
    Detector,
    SpectrumAnalyzer,
    Sweep,
)

# The span swept about each frequency, in resolution bandwidths: the 33
# trace points of 601 an 8560E's noise marker averages span 5 of them.
SPAN_PER_RESOLUTION_BANDWIDTH = 100.0
# The grid's least frequency, unless told: a span of 1 kHz bandwidths
# about it is clear of 0 Hz, where the first LO's feedthrough is.
DEFAULT_START_HZ = 100e3
DEFAULT_POINTS_PER_DECADE = 10
# The resolution bandwidth, unless told: a filter the video bandwidth
# smooths a trace through (`phase_noise.AnalyzerNoise.filters`).
DEFAULT_RESOLUTION_BANDWIDTH_HZ = 1e3
# The reference levels, unless told, dBm: about those a run of `phase_noise`
# is at, a carrier's level less `phase_noise.CARRIER_OFFSCREEN_DB` (-30 dBm
# for a carrier of -10 dBm), and below.  At -60 dBm, 0 dB and 1 kHz, the
# bench's 8560E read -150 to -151 dBm/Hz, -122 dBm on the display
# (docs/testing/hp_8560e.md).
DEFAULT_REFERENCE_LEVELS_DBM = (-60.0, -50.0, -40.0, -30.0, -20.0, -10.0)
# The attenuation, unless told: the specification's.
DEFAULT_ATTENUATION_DB = 0
# How near, as a fraction, a frequency of the grid is taken for its last.
GRID_TOLERANCE = 1e-9


@dataclass(frozen=True, kw_only=True)
class Settings:
    """What a measurement was asked for."""

    # The grid: from start_hz, points_per_decade to a decade, to stop_hz.
    start_hz: float
    stop_hz: float
    points_per_decade: int
    resolution_bandwidth_hz: float
    # Each frequency is measured at each, by rising level, dBm.
    reference_levels_dBm: tuple[float, ...]
    attenuation_dB: int


@dataclass(frozen=True, kw_only=True)
class Point:
    """The noise at one frequency."""

    # Where the analyzer was tuned.
    frequency_hz: float
    # The noise marker's reading less the attenuation, dBm in 1 Hz with
    # none, at each of the settings' reference levels, in their order.
    noise_dBm_Hz: tuple[float, ...]
    # For each, whether it is a bound, the noise at or below it: the
    # reading was in the display's bottom division, clipped.
    bounded: tuple[bool, ...]


@dataclass(frozen=True, kw_only=True)
class Danl:
    """A measurement with what made it: what `danl_file` saves.  Raises
    ValueError for no points or no reference level, a frequency not above
    0, points not by rising frequency or reference levels not rising, a
    point without a level and a bound's flag for each reference level, or a
    level that is not finite."""

    when: datetime
    # The analyzer's model and options as it names them, its serial number
    # and its firmware's revision.
    identity: str
    serial_number: str
    firmware: str
    settings: Settings
    # By rising frequency.
    points: tuple[Point, ...]

    def __post_init__(self) -> None:
        levels = self.settings.reference_levels_dBm
        if not levels:
            raise ValueError("a DANL has a reference level")
        for lower, level in zip(levels, levels[1:], strict=False):
            if not lower < level:
                raise ValueError(
                    f"reference level {level} dBm after {lower}: not rising"
                )
        if not self.points:
            raise ValueError("a DANL has a point")
        if self.points[0].frequency_hz <= 0:
            raise ValueError(f"frequency {self.points[0].frequency_hz} Hz not above 0")
        for before, point in zip(self.points, self.points[1:], strict=False):
            if not before.frequency_hz < point.frequency_hz:
                raise ValueError(
                    f"frequency {point.frequency_hz} Hz after {before.frequency_hz}:"
                    " not by rising frequency"
                )
        for point in self.points:
            if len(point.noise_dBm_Hz) != len(levels):
                raise ValueError(
                    f"{len(point.noise_dBm_Hz)} levels at {point.frequency_hz} Hz,"
                    f" not one for each of {len(levels)} reference levels"
                )
            if len(point.bounded) != len(levels):
                raise ValueError(
                    f"{len(point.bounded)} bounds' flags at {point.frequency_hz} Hz,"
                    f" not one for each of {len(levels)} reference levels"
                )
            if not all(map(math.isfinite, point.noise_dBm_Hz)):
                raise ValueError(
                    f"noise {point.noise_dBm_Hz} at {point.frequency_hz} Hz not finite"
                )


def grid(*, start_hz: float, stop_hz: float, points_per_decade: int) -> list[float]:
    """The frequencies measured: from `start_hz`, `points_per_decade` evenly
    spaced in the log to a decade, and `stop_hz`.  Raises ValueError unless
    `0 < start_hz < stop_hz` and `points_per_decade` is 1 or more."""
    if points_per_decade < 1:
        raise ValueError(f"{points_per_decade} points per decade is not one")
    if not 0 < start_hz < stop_hz:
        raise ValueError(f"frequencies {start_hz} to {stop_hz} Hz not rising from 0")
    steps = math.log10(stop_hz / start_hz) * points_per_decade
    frequencies = [
        start_hz * phase_noise.DECADE ** (step / points_per_decade)
        for step in range(math.floor(steps + GRID_TOLERANCE) + 1)
    ]
    if math.isclose(frequencies[-1], stop_hz, rel_tol=GRID_TOLERANCE):
        frequencies[-1] = stop_hz
    else:
        frequencies.append(stop_hz)
    return frequencies


def sweep(
    frequency_hz: float, settings: Settings, *, reference_level_dBm: float
) -> Sweep:
    """The sweep the noise at a frequency is read in, at a reference
    level."""
    bandwidth_hz = settings.resolution_bandwidth_hz
    return Sweep(
        frequency=CenterSpan(
            center_hz=frequency_hz,
            span_hz=bandwidth_hz * SPAN_PER_RESOLUTION_BANDWIDTH,
        ),
        reference_level_dBm=reference_level_dBm,
        detector=Detector.SAMPLE,
        attenuation_dB=settings.attenuation_dB,
        resolution_bandwidth_hz=bandwidth_hz,
        video_bandwidth_hz=bandwidth_hz / phase_noise.RESOLUTION_PER_VIDEO_BANDWIDTH,
    )


def highest_hz(
    model: type[SpectrumAnalyzer], *, resolution_bandwidth_hz: float
) -> float:
    """The highest frequency whose sweep a model of analyzer has."""
    span_hz = resolution_bandwidth_hz * SPAN_PER_RESOLUTION_BANDWIDTH
    return model.FREQUENCY_RANGE_HZ[1] - span_hz / 2


def displayed_dBm(
    noise_dBm_Hz: float, *, noise: AnalyzerNoise, resolution_bandwidth_hz: float
) -> float:
    """Where a noise marker's reading, in 1 Hz, is on the log display: the
    reading less the corrections the analyzer added to it."""
    return noise_dBm_Hz - noise.correction_dB(resolution_bandwidth_hz)


def _frequencies(settings: Settings) -> list[float]:
    return grid(
        start_hz=settings.start_hz,
        stop_hz=settings.stop_hz,
        points_per_decade=settings.points_per_decade,
    )


def check(analyzer: SpectrumAnalyzer, settings: Settings) -> None:
    """Raises ValueError for a measurement that is not one or that the
    analyzer could not sweep."""
    if settings.attenuation_dB < phase_noise.MIN_ATTENUATION_DB:
        analyzer.check_sweep(phase_noise.band_sweep(analyzer))
    for frequency_hz in _frequencies(settings):
        for level in settings.reference_levels_dBm:
            analyzer.check_sweep(
                sweep(frequency_hz, settings, reference_level_dBm=level)
            )


def measure(
    analyzer: SpectrumAnalyzer, noise: AnalyzerNoise, settings: Settings
) -> Iterator[Point]:
    """Preset the analyzer and measure its noise at each frequency of the
    grid and each reference level, a point a frequency as it is read; the
    analyzer is left as the last sweep set it, in single sweep.  Raises
    ValueError, before anything is sent, for what `check()` refuses; after
    the preset, before the attenuation is set, for one below
    `phase_noise.MIN_ATTENUATION_DB` that `phase_noise.check_band()`
    refuses.  A reading in the display's bottom division (`displayed_dBm()`),
    clipped, is a bound."""
    check(analyzer, settings)
    analyzer.preset()
    if settings.attenuation_dB < phase_noise.MIN_ATTENUATION_DB:
        phase_noise.check_band(analyzer, settings.attenuation_dB)
    for frequency_hz in _frequencies(settings):
        readings = [
            _read(analyzer, noise, settings, frequency_hz, level)
            for level in settings.reference_levels_dBm
        ]
        yield Point(
            frequency_hz=frequency_hz,
            noise_dBm_Hz=tuple(
                level - settings.attenuation_dB for level, _ in readings
            ),
            bounded=tuple(bounded for _, bounded in readings),
        )


def _read(
    analyzer: SpectrumAnalyzer,
    noise: AnalyzerNoise,
    settings: Settings,
    frequency_hz: float,
    reference_level_dBm: float,
) -> tuple[float, bool]:
    """The noise marker at a frequency and a reference level, dBm in 1 Hz,
    and whether it is a bound: for a reading in the display's bottom
    division, the division's top with the marker's corrections."""
    phase_noise.take(
        analyzer, sweep(frequency_hz, settings, reference_level_dBm=reference_level_dBm)
    )
    marker = analyzer.read_noise_marker(frequency_hz=frequency_hz)
    if marker.unit is not AmplitudeUnit.DBM:
        raise ValueError(f"the analyzer reads in {marker.unit}, not dBm")
    shown = displayed_dBm(
        marker.amplitude,
        noise=noise,
        resolution_bandwidth_hz=settings.resolution_bandwidth_hz,
    )
    bottom = noise.bottom_dBm(reference_level_dBm)
    if shown <= bottom:
        return marker.amplitude + bottom - shown, True
    return marker.amplitude, False
