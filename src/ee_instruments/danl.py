"""A spectrum analyzer's displayed average noise level (DANL), measured
with its input terminated: its own noise, in dBm in 1 Hz with no
attenuation, at each frequency of a grid it is tuned to, through each of
a set of resolution bandwidths and at each of a grid of reference levels.

# Method

`measure()` resets the analyzer and, at each frequency of `grid()`
kept clear of the frequency reference's harmonics
(`clear_of_harmonics()`), each resolution bandwidth and each reference
level, the lowest first, takes a sweep of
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
reference level of the grid, each a level at the mixer, the reference
level less the attenuation it was taken with: the IF gain is against the
signal at the mixer.  `phase_noise` takes, for a decade, the noise at the
decade's level at the mixer, as "The analyzer's own noise" below says.  A
reading of
which any trace point the marker averages (`phase_noise.marker_points()`,
of the sweep's trace, read after the marker) is pinned at the display's
bottom edge, or whose mean is a few trace steps from it
(`AnalyzerNoise.clipped()`), where the analyzer holds a level
below the screen, is clipped: it reads high, and lower than that is not
to be read.  It is kept as a bound, the reading itself, the noise at or
below it (`Point.bounded`); against it a reading of `phase_noise` is
flagged as against a measured noise, which is conservative.  A trace
point in the bottom division above the edge is not: log-detected noise
dips 10 to 20 dB below its mean.  A lower
reference level or a wider resolution bandwidth brings the noise up the
display.  One with a trace point at the reference level is not noise,
and is refused.

With the input terminated the analyzer still shows residual responses,
discrete lines of its own, on the harmonics of its 10 MHz frequency
reference: on the bench's 8560E, -120.3 dBm on 300 MHz, through 10 Hz at
-80 dBm, where the noise is about -140 (docs/testing/hp_8560e.md).  A
reading on one is of the line, not the noise.  So a frequency of the grid
within `HARMONIC_CLEARANCE_SPANS` of the widest bandwidth's sweep's span
of a harmonic, or half the harmonics' spacing if less, is moved that far
from it, on its own side unless that leaves the grid's range, then on
the other; a range with neither side in it is refused, before anything is
sent.  A frequency moved onto another is measured once.  A line may stand
elsewhere still: a reading with one among the trace points it averages,
as `phase_noise` finds a spur (`phase_noise.find_spurs()` and
`phase_noise.spur_points()`), is read again `RESIDUAL_RETRY_SPANS` of its
sweep's span lower, and if one stands there too, it is kept, flagged
(`Point.residual`): the noise is at or below it, a bound to `phase_noise`
as a clipped reading is.  Each is logged.  Where each reading was taken
is kept with it (`Point.measured_hz`).

An attenuation below `phase_noise.MIN_ATTENUATION_DB` is refused, as
`phase_noise.measure()` refuses one, if anything in the analyzer's band
would be above `phase_noise.max_mixer_dBm()` at the mixer through it
(`phase_noise.check_band()`): which also catches an input with a strong
signal at it, not terminated.  A weaker one reads as noise: only the user
can say the input is terminated.

`danl_file` writes a `Danl` as a JSON file and reads it back.  A file has
no traces, but `with_held_bounds()` finds from its readings those whose
mean is by the edge.

# The analyzer's own noise

`analyzer_noise()` puts a measurement in place of the specified displayed
noise of an `AnalyzerNoise`, for `phase_noise`
(`phase_noise.MeasuredDisplayedNoise`).  A decade takes the noise
measured through its own resolution bandwidth: the bench's 8560E reads
the noise in 1 Hz flat with the bandwidth within about 1.5 dB clear of
the reference's harmonics, and a residual line stands out in the narrow
ones (docs/testing/hp_8560e.md).  At
a decade's reference level less its attenuation, the level at the mixer,
it takes the noise along the line between the two levels measured either
side, each less the measurement's attenuation (`mixer_levels_dBm()`), a
bound if either is; below the lowest, the lowest's, which reads the
higher noise; above the highest, the greater of the highest's and the
specified.  Between two frequencies measured it takes the greater of the
two, which holds from the one up to the next, as the specification's
steps hold.  Steps, not a line between points in the log of the
frequency: they are the form the specification's figures already have,
and a band switch is a step a line would spread over a grid's interval;
the greater, so that a point of `phase_noise` is flagged rather than
not.  Below the first point, above the last, or through a bandwidth not
measured, the specified holds.  `covers()` says whether a range of tuned
frequencies, through a bandwidth and at a reference level at the mixer,
is all within the measured.

# Plot

`plot()` draws a measurement as `phase_noise.plot()` draws a run, needing
the same extra.  On the left, the noise against the tuned frequency, a
line for each resolution bandwidth, at one reference level, with the
specified displayed noise.  On the right, the noise against the
reference level, or the level at the mixer with attenuation, the mean in
dB over the frequencies for each bandwidth.  A reading clipped or of a
residual line is a bound, the noise at or below it, and drawn hollow.
So is a mean of readings any of which is a bound: each reading is at or
above its noise, so the mean is at or above theirs, the bound
conservative as the lookup's is.
"""

import dataclasses
import itertools
import logging
import math
import operator
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ee_instruments import phase_noise, plots
from ee_instruments.phase_noise import AnalyzerNoise, MeasuredDisplayedNoise
from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    CenterSpan,
    Detector,
    SpectrumAnalyzer,
    Sweep,
)

logger = logging.getLogger(__name__)

# The span swept about each frequency, in resolution bandwidths: the 33
# trace points of 601 an 8560E's noise marker averages span 5 of them.
SPAN_PER_RESOLUTION_BANDWIDTH = 100.0
# The grid's least frequency, unless told, for bandwidths to 1 kHz: a span
# of 1 kHz bandwidths about it is clear of 0 Hz, where the first LO's
# feedthrough is.  For wider ones it is a span of the widest
# (`least_start_hz()`).
DEFAULT_START_HZ = 100e3
# The grid's density, unless told: on the bench's 8560E a survey of the
# default bandwidths and reference levels takes about 10 minutes at one
# point a decade.
DEFAULT_POINTS_PER_DECADE = 3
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
# The analyzer's frequency reference, Hz, whose harmonics carry residual
# responses: lines the analyzer shows with its input terminated.
REFERENCE_HZ = 10e6
# How far a frequency measured is kept from a harmonic of REFERENCE_HZ, in
# spans of the widest bandwidth's sweep: several, so that the sweep and
# the line's skirt are apart.  At most half REFERENCE_HZ, which through the
# widest default bandwidth, a span of 3 MHz, is 1.67 spans.
HARMONIC_CLEARANCE_SPANS = 3.0
# How far below a frequency a reading with a line by its noise marker is
# read again, in its sweep's span: the marker averages the trace points
# within about 0.03 of it, so the line is clear of them.
RESIDUAL_RETRY_SPANS = 0.25
# A plot's size in inches, two panels side by side.
PLOT_SIZE_IN = (13.0, 5.5)
# How far apart the plot's right panel draws the bandwidths' marks at one
# level, dB, so that they do not hide one another.
PLOT_DODGE_DB = 0.6
# A mark's size on the plot, points.
PLOT_MARK_SIZE = 6.0
# What separates the model from the options in an analyzer's identity.
IDENTITY_SEPARATOR = ","


@dataclass(frozen=True, kw_only=True)
class Settings:
    """What a measurement was asked for."""

    # The grid: from start_hz, points_per_decade to a decade, to stop_hz,
    # before it is kept clear of the reference's harmonics.
    start_hz: float
    stop_hz: float
    points_per_decade: int
    # Each frequency is measured through each, by rising bandwidth, Hz, and
    # at each reference level, by rising level, dBm.
    resolution_bandwidths_hz: tuple[float, ...]
    reference_levels_dBm: tuple[float, ...]
    attenuation_dB: int


@dataclass(frozen=True, kw_only=True)
class Point:
    """The noise at one frequency."""

    # The grid's frequency, clear of the reference's harmonics: where the
    # noise is taken to be, and each reading is taken unless read again.
    frequency_hz: float
    # Where the analyzer was tuned for each reading, Hz, in the order of
    # noise_dBm_Hz: frequency_hz, or off it for one read again off a line.
    measured_hz: tuple[tuple[float, ...], ...]
    # The noise marker's reading less the attenuation, dBm in 1 Hz with
    # none, through each of the settings' resolution bandwidths, in their
    # order, at each of their reference levels, in theirs.
    noise_dBm_Hz: tuple[tuple[float, ...], ...]
    # For each, whether it is a bound, the noise at or below it: the trace
    # points the reading averages were clipped (`AnalyzerNoise.clipped()`).
    bounded: tuple[tuple[bool, ...], ...]
    # For each, whether a discrete line stood among the trace points the
    # reading averages, read again off it too: the noise is at or below it.
    residual: tuple[tuple[bool, ...], ...]


@dataclass(frozen=True, kw_only=True)
class Danl:
    """A measurement with what made it: what `danl_file` saves.  Raises
    ValueError for no points, no resolution bandwidth or no reference
    level, a frequency or a bandwidth not above 0, points, bandwidths or
    reference levels not rising, a point without a level, a frequency
    measured, a bound's flag and a residual's for each bandwidth and
    reference level, a level that is not finite, or a frequency measured
    not finite or not above 0."""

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
        bandwidths = self.settings.resolution_bandwidths_hz
        if not bandwidths:
            raise ValueError("a DANL has a resolution bandwidth")
        if bandwidths[0] <= 0:
            raise ValueError(f"resolution bandwidth {bandwidths[0]} Hz not above 0")
        for lower, bandwidth in zip(bandwidths, bandwidths[1:], strict=False):
            if not lower < bandwidth:
                raise ValueError(
                    f"resolution bandwidth {bandwidth} Hz after {lower}: not rising"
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
        shape = (len(bandwidths), len(levels))
        for point in self.points:
            at = f"at {point.frequency_hz} Hz"
            for name, table in (
                ("levels", point.noise_dBm_Hz),
                ("frequencies measured", point.measured_hz),
                ("bounds' flags", point.bounded),
                ("residuals' flags", point.residual),
            ):
                found = (len(table), *{len(row) for row in table})
                if found != shape:
                    raise ValueError(
                        f"{name} {at} not one for each of {shape[0]} resolution"
                        f" bandwidths and {shape[1]} reference levels"
                    )
            if not all(map(math.isfinite, itertools.chain(*point.noise_dBm_Hz))):
                raise ValueError(f"noise {point.noise_dBm_Hz} {at} not finite")
            if not all(
                math.isfinite(measured_hz) and measured_hz > 0
                for measured_hz in itertools.chain(*point.measured_hz)
            ):
                raise ValueError(
                    f"frequencies measured {point.measured_hz} {at} not finite"
                    " and above 0"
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


def clear_of_harmonics(
    frequencies_hz: Sequence[float], *, span_hz: float
) -> list[float]:
    """Frequencies, rising, each within the clearance of a harmonic of
    `REFERENCE_HZ` (`HARMONIC_CLEARANCE_SPANS` of `span_hz`, or half
    `REFERENCE_HZ` if less) moved that far from it: on its own side, unless
    that leaves the range of the frequencies given, then on the other.  Two
    moved onto one are one.  Raises ValueError for a frequency with neither
    side in the range: none measured is outside the range asked for."""
    clearance_hz = min(HARMONIC_CLEARANCE_SPANS * span_hz, REFERENCE_HZ / 2)
    low_hz, high_hz = min(frequencies_hz), max(frequencies_hz)
    moved = set()
    for frequency_hz in frequencies_hz:
        harmonic_hz = round(frequency_hz / REFERENCE_HZ) * REFERENCE_HZ
        if harmonic_hz > 0 and abs(frequency_hz - harmonic_hz) < clearance_hz:
            above, below = harmonic_hz + clearance_hz, harmonic_hz - clearance_hz
            first, other = (
                (above, below) if frequency_hz >= harmonic_hz else (below, above)
            )
            sides = [side for side in (first, other) if low_hz <= side <= high_hz]
            if not sides:
                raise ValueError(
                    f"{frequency_hz:g} Hz is within {clearance_hz:g} Hz of the"
                    f" frequency reference's harmonic at {harmonic_hz:g} Hz, and"
                    f" nothing that far from it is from {low_hz:g} to"
                    f" {high_hz:g} Hz: a wider range or narrower bandwidths"
                )
            frequency_hz = sides[0]
        moved.add(frequency_hz)
    return sorted(moved)


def sweep(
    frequency_hz: float,
    settings: Settings,
    *,
    bandwidth_hz: float,
    reference_level_dBm: float,
) -> Sweep:
    """The sweep the noise at a frequency is read in, through a resolution
    bandwidth and at a reference level."""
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
    model: SpectrumAnalyzer | type[SpectrumAnalyzer], *, resolution_bandwidth_hz: float
) -> float:
    """The highest frequency whose sweep a model of analyzer has."""
    span_hz = resolution_bandwidth_hz * SPAN_PER_RESOLUTION_BANDWIDTH
    return model.FREQUENCY_RANGE_HZ[1] - span_hz / 2


def default_reference_levels_dBm(
    model: SpectrumAnalyzer | type[SpectrumAnalyzer], *, attenuation_dB: int
) -> tuple[float, ...]:
    """Those of `DEFAULT_REFERENCE_LEVELS_DBM` the analyzer has at an
    attenuation."""
    highest = attenuation_dB + model.MAX_REFERENCE_OVER_ATTENUATION_DB
    return tuple(level for level in DEFAULT_REFERENCE_LEVELS_DBM if level <= highest)


def least_start_hz(bandwidths_hz: Sequence[float]) -> float:
    """The least frequency, unless told, whose sweep through the widest
    of the bandwidths is clear of 0 Hz: `DEFAULT_START_HZ`, or a span of the
    widest, the sweep's lower end half a span above 0 Hz."""
    return max(DEFAULT_START_HZ, max(bandwidths_hz) * SPAN_PER_RESOLUTION_BANDWIDTH)


def decade_bandwidths_hz(
    model: SpectrumAnalyzer | type[SpectrumAnalyzer], noise: AnalyzerNoise
) -> tuple[float, ...]:
    """The resolution bandwidths `phase_noise` sweeps its decades with,
    from `phase_noise.MIN_OFFSET_HZ` to `phase_noise.MAX_OFFSET_HZ`, by
    rising bandwidth."""
    return tuple(
        sorted(
            {
                phase_noise.resolution_bandwidth_hz(
                    decade_hz, bandwidths_hz=model.RESOLUTION_BANDWIDTHS_HZ, noise=noise
                )
                for decade_hz in phase_noise.decades(
                    min_offset_hz=phase_noise.MIN_OFFSET_HZ,
                    max_offset_hz=phase_noise.MAX_OFFSET_HZ,
                )
            }
        )
    )


def analyzer_noise(noise: AnalyzerNoise, measured: Danl) -> AnalyzerNoise:
    """`noise` with its displayed noise measured where `measured` has it:
    a reading clipped or of a residual line a bound."""
    return dataclasses.replace(
        noise,
        measured=MeasuredDisplayedNoise(
            frequencies_hz=tuple(point.frequency_hz for point in measured.points),
            resolution_bandwidths_hz=measured.settings.resolution_bandwidths_hz,
            mixer_levels_dBm=mixer_levels_dBm(measured),
            noise_dBm_Hz=tuple(point.noise_dBm_Hz for point in measured.points),
            bounded=tuple(
                tuple(
                    tuple(map(operator.or_, bounds, residuals))
                    for bounds, residuals in zip(
                        point.bounded, point.residual, strict=True
                    )
                )
                for point in measured.points
            ),
        ),
    )


def mixer_levels_dBm(measured: Danl) -> tuple[float, ...]:
    """The reference levels measured at, less the attenuation: at the
    mixer."""
    settings = measured.settings
    return tuple(
        phase_noise.mixer_level_dBm(level, settings.attenuation_dB)
        for level in settings.reference_levels_dBm
    )


def covers(
    measured: Danl,
    *,
    low_hz: float,
    high_hz: float,
    resolution_bandwidth_hz: float,
    mixer_level_dBm: float,
) -> bool:
    """Whether the frequencies from `low_hz` to `high_hz`, through a
    resolution bandwidth and at a reference level at the mixer, are all
    within the measured: from its first point to its last, through a
    bandwidth measured, and at or below its highest level at the mixer."""
    points = measured.points
    return (
        any(
            math.isclose(measured_hz, resolution_bandwidth_hz)
            for measured_hz in measured.settings.resolution_bandwidths_hz
        )
        and points[0].frequency_hz <= low_hz
        and high_hz <= points[-1].frequency_hz
        and mixer_level_dBm <= mixer_levels_dBm(measured)[-1]
    )


def _frequencies(settings: Settings) -> list[float]:
    """The grid's frequencies, clear of the reference's harmonics."""
    return clear_of_harmonics(
        grid(
            start_hz=settings.start_hz,
            stop_hz=settings.stop_hz,
            points_per_decade=settings.points_per_decade,
        ),
        span_hz=max(settings.resolution_bandwidths_hz) * SPAN_PER_RESOLUTION_BANDWIDTH,
    )


def check(analyzer: SpectrumAnalyzer, settings: Settings) -> None:
    """Raises ValueError for a measurement that is not one or that the
    analyzer could not sweep."""
    if settings.attenuation_dB < phase_noise.MIN_ATTENUATION_DB:
        analyzer.check_sweep(phase_noise.band_sweep(analyzer))
    for frequency_hz in _frequencies(settings):
        for bandwidth_hz in settings.resolution_bandwidths_hz:
            for level in settings.reference_levels_dBm:
                analyzer.check_sweep(
                    sweep(
                        frequency_hz,
                        settings,
                        bandwidth_hz=bandwidth_hz,
                        reference_level_dBm=level,
                    )
                )


def measure(
    analyzer: SpectrumAnalyzer, noise: AnalyzerNoise, settings: Settings
) -> Iterator[Point]:
    """Preset the analyzer and measure its noise at each frequency of the
    grid, through each resolution bandwidth and at each reference level, a
    point a frequency as it is read; the
    analyzer is left as the last sweep set it, in single sweep.  Raises
    ValueError, before anything is sent, for what `check()` refuses; after
    the reset, before the attenuation is set, for one below
    `phase_noise.MIN_ATTENUATION_DB` that `phase_noise.check_band()`
    refuses; while measuring, for a trace point at the reference level by
    the marker.  A reading with a trace point by it pinned at the display's
    bottom edge, clipped, is a bound; one with a line by it, read again off
    it, is flagged if one is there too; each has where it was read."""
    check(analyzer, settings)
    analyzer.reset()
    if settings.attenuation_dB < phase_noise.MIN_ATTENUATION_DB:
        phase_noise.check_band(analyzer, settings.attenuation_dB)
    for frequency_hz in _frequencies(settings):
        readings = [
            [
                _read(analyzer, noise, settings, frequency_hz, bandwidth_hz, level)
                for level in settings.reference_levels_dBm
            ]
            for bandwidth_hz in settings.resolution_bandwidths_hz
        ]
        yield Point(
            frequency_hz=frequency_hz,
            measured_hz=tuple(
                tuple(reading.frequency_hz for reading in row) for row in readings
            ),
            noise_dBm_Hz=tuple(
                tuple(reading.level_dBm - settings.attenuation_dB for reading in row)
                for row in readings
            ),
            bounded=tuple(
                tuple(reading.bounded for reading in row) for row in readings
            ),
            residual=tuple(
                tuple(reading.residual for reading in row) for row in readings
            ),
        )


@dataclass(frozen=True, kw_only=True)
class _Reading:
    """The noise marker's reading at a frequency, as `Point` has it."""

    # Where the analyzer was tuned for it.
    frequency_hz: float
    # dBm in 1 Hz, with the attenuation.
    level_dBm: float
    bounded: bool
    residual: bool


def _read(
    analyzer: SpectrumAnalyzer,
    noise: AnalyzerNoise,
    settings: Settings,
    frequency_hz: float,
    bandwidth_hz: float,
    reference_level_dBm: float,
) -> _Reading:
    """The noise marker at a frequency, through a resolution bandwidth and
    at a reference level; with a line by it, read again
    `RESIDUAL_RETRY_SPANS` lower, and flagged if one is there too.  Logs
    each.  Raises as `_read_at()` does."""
    reading = _read_at(
        analyzer, noise, settings, frequency_hz, bandwidth_hz, reference_level_dBm
    )
    if not reading.residual:
        return reading
    moved_hz = frequency_hz - RESIDUAL_RETRY_SPANS * (
        bandwidth_hz * SPAN_PER_RESOLUTION_BANDWIDTH
    )
    where = f"{frequency_hz:g} Hz, {bandwidth_hz:g} Hz RBW, {reference_level_dBm:g} dBm"
    logger.warning(
        "%s: a line by the noise marker; read again at %g Hz", where, moved_hz
    )
    reading = _read_at(
        analyzer, noise, settings, moved_hz, bandwidth_hz, reference_level_dBm
    )
    if reading.residual:
        logger.warning(
            "%s: a line by the noise marker at %g Hz too; kept, flagged",
            where,
            moved_hz,
        )
    return reading


def _read_at(
    analyzer: SpectrumAnalyzer,
    noise: AnalyzerNoise,
    settings: Settings,
    frequency_hz: float,
    bandwidth_hz: float,
    reference_level_dBm: float,
) -> _Reading:
    """The noise marker at a frequency, through a resolution bandwidth and
    at a reference level, dBm in 1 Hz; whether it is a bound, the trace
    points it averages clipped; and whether a
    line stands among those.  Raises ValueError for one at the reference
    level, a marker more than a trace point from the frequency, or a
    reading or a trace not in dBm."""
    phase_noise.take(
        analyzer,
        sweep(
            frequency_hz,
            settings,
            bandwidth_hz=bandwidth_hz,
            reference_level_dBm=reference_level_dBm,
        ),
    )
    marker = analyzer.read_noise_marker(frequency_hz=frequency_hz)
    trace = analyzer.trace()
    for unit in (marker.unit, trace.unit):
        if unit is not AmplitudeUnit.DBM:
            raise ValueError(f"the analyzer reads in {unit}, not dBm")
    step_hz = (trace.stop_hz - trace.start_hz) / (len(trace.amplitudes) - 1)
    if abs(marker.frequency_hz - frequency_hz) > step_hz:
        raise ValueError(
            f"the noise marker read at {marker.frequency_hz:g} Hz, more than a"
            f" trace point from {frequency_hz:g}"
        )
    indexes = phase_noise.marker_indexes(trace, marker.frequency_hz, noise=noise)
    averaged = [trace.amplitudes[at] for at in indexes]
    if max(averaged) >= reference_level_dBm:
        raise ValueError(
            f"a trace point at the reference level, {reference_level_dBm:g} dBm,"
            f" by {frequency_hz:g} Hz: a signal, not noise; is the input terminated?"
        )
    # The tuned frequency as a carrier of 0 dBm, which the lines found are
    # against.
    tuned = phase_noise.Carrier(frequency_hz=frequency_hz, level_dBm=0.0)
    lines = phase_noise.spur_points(
        trace,
        phase_noise.find_spurs(trace, carrier=tuned, bandwidth_hz=bandwidth_hz),
        carrier=tuned,
        bandwidth_hz=bandwidth_hz,
        noise=noise,
    )
    return _Reading(
        frequency_hz=frequency_hz,
        level_dBm=marker.amplitude,
        bounded=noise.clipped(averaged, reference_level_dBm),
        residual=not lines.isdisjoint(indexes),
    )


def with_held_bounds(measured: Danl, *, noise: AnalyzerNoise) -> Danl:
    """`measured` with each reading whose mean on the display is
    `AnalyzerNoise.held()` a bound too; the bounds it has stay."""
    settings = measured.settings

    def bounds(point: Point) -> tuple[tuple[bool, ...], ...]:
        return tuple(
            tuple(
                bounded
                or noise.held(
                    level + settings.attenuation_dB - noise.correction_dB(bandwidth_hz),
                    reference_level_dBm,
                )
                for level, bounded, reference_level_dBm in zip(
                    levels, row, settings.reference_levels_dBm, strict=True
                )
            )
            for bandwidth_hz, levels, row in zip(
                settings.resolution_bandwidths_hz,
                point.noise_dBm_Hz,
                point.bounded,
                strict=True,
            )
        )

    return dataclasses.replace(
        measured,
        points=tuple(
            dataclasses.replace(point, bounded=bounds(point))
            for point in measured.points
        ),
    )


def _bandwidth_text(bandwidth_hz: float) -> str:
    """A resolution bandwidth as the plot's legend names it."""
    return f"{phase_noise.si_text(bandwidth_hz, 'Hz')} RBW"


def plot(
    measured: Danl,
    path: Path,
    *,
    noise: AnalyzerNoise,
    reference_level_dBm: float | None = None,
) -> None:
    """Draw a measurement as a .png or .svg, the left panel at a reference
    level measured, the lowest unless given, with `noise`'s specified
    displayed noise.  Raises as `phase_noise.check_plot()` does, and
    ValueError for a reference level not measured."""
    phase_noise.check_plot(path)
    settings = measured.settings
    levels = settings.reference_levels_dBm
    level_dBm = levels[0] if reference_level_dBm is None else reference_level_dBm
    if level_dBm not in levels:
        measured_text = ", ".join(f"{level:g}" for level in levels)
        raise ValueError(
            f"reference level {level_dBm:g} dBm not measured: {measured_text}"
        )
    from matplotlib.figure import Figure  # noqa: PLC0415

    figure = Figure(figsize=PLOT_SIZE_IN, layout="constrained")
    left, right = figure.subplots(1, 2)
    frequencies = [point.frequency_hz for point in measured.points]
    at_level = levels.index(level_dBm)
    attenuated = settings.attenuation_dB != 0
    along = mixer_levels_dBm(measured) if attenuated else levels
    bandwidths = settings.resolution_bandwidths_hz
    for at, bandwidth_hz in enumerate(bandwidths):
        color = f"C{at % phase_noise.PLOT_COLORS}"
        label = _bandwidth_text(bandwidth_hz)
        # Each point's readings through the bandwidth, and whether each is
        # a bound, by reference level.
        rows = [point.noise_dBm_Hz[at] for point in measured.points]
        bounds = [
            [a or b for a, b in zip(bounded, residual, strict=True)]
            for bounded, residual in zip(
                (point.bounded[at] for point in measured.points),
                (point.residual[at] for point in measured.points),
                strict=True,
            )
        ]
        left.plot(
            frequencies,
            [row[at_level] for row in rows],
            color=color,
            label=label,
        )
        means = [
            sum(row[level] for row in rows) / len(rows) for level in range(len(levels))
        ]
        dodged = [
            level + (at - (len(bandwidths) - 1) / 2) * PLOT_DODGE_DB for level in along
        ]
        right.plot(dodged, means, color=color, label=label)
        for axes, xs, ys, bound in (
            (
                left,
                frequencies,
                [row[at_level] for row in rows],
                [bound[at_level] for bound in bounds],
            ),
            (
                right,
                dodged,
                means,
                [any(bound[level] for bound in bounds) for level in range(len(levels))],
            ),
        ):
            for hollow in (False, True):
                marked = [
                    (x, y) for x, y, b in zip(xs, ys, bound, strict=True) if b is hollow
                ]
                if marked:
                    axes.plot(
                        *zip(*marked, strict=True),
                        linestyle="none",
                        marker="o",
                        markersize=PLOT_MARK_SIZE,
                        color=color,
                        markerfacecolor="none" if hollow else color,
                    )
    specified = dataclasses.replace(noise, measured=None)
    steps_hz = sorted(
        {frequencies[0], frequencies[-1]}
        | {
            from_hz
            for from_hz, _ in specified.displayed_noise_dBm
            if frequencies[0] < from_hz < frequencies[-1]
        }
    )
    left.plot(
        steps_hz,
        [specified.displayed_dBm_Hz(step_hz) for step_hz in steps_hz],
        drawstyle="steps-post",
        color=phase_noise.PLOT_ANALYZER_COLOR,
        linestyle=":",
        linewidth=phase_noise.PLOT_ANALYZER_WIDTH,
        label="specified",
    )
    level_name = "Mixer level" if attenuated else "Reference level"
    left.set_xscale("log")
    left.set_xlabel("Frequency (Hz)")
    left.set_ylabel("Displayed noise (dBm/Hz)")
    left.set_title(
        f"By frequency, at a reference level of {level_dBm:g} dBm,"
        f" {settings.attenuation_dB} dB of attenuation",
        fontsize="medium",
    )
    right.set_xlabel(f"{level_name} (dBm)")
    right.set_ylabel("Displayed noise, mean over frequency (dBm/Hz)")
    right.set_title(
        f"By {level_name.lower()}; hollow: a bound, clipped or of a residual line",
        fontsize="medium",
    )
    for axes in (left, right):
        axes.grid(visible=True, which="major", color="0.6")
        axes.grid(visible=True, which="minor", color="0.85")
        axes.legend(fontsize="small", loc="upper left")
    model = measured.identity.split(IDENTITY_SEPARATOR)[0]
    figure.suptitle(
        f"Displayed average noise; {model}, serial number {measured.serial_number};"
        f" {measured.when.isoformat(sep=' ', timespec='seconds')}"
    )
    plots.save(figure, path, dpi=phase_noise.PLOT_DPI)
