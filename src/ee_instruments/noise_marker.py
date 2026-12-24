"""A spectrum analyzer's noise marker averaged: `average()` takes several
readings of it, each of a fresh sweep, and gives their mean in dB, with the
count and the standard deviation.

It uses only `SpectrumAnalyzer`'s methods.  `read_noise_marker()` is one
reading; whether it takes a sweep itself, `NOISE_MARKER_SWEEPS` says, and
where it does not, `average()` takes one before each reading.

# The mean

The mean is of the readings in dB, not of their powers.  The mean in dB of
log-detected noise is 2.5 dB below its power, which the analyzer adds to
each reading: right for a mean in dB of any number of them.  A mean of the
readings' powers would read higher, by more the more they scatter.
"""

import statistics
from dataclasses import dataclass, replace

from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    MarkerState,
    SpectrumAnalyzer,
)

# The units that are no logarithm of the amplitude.
LINEAR_UNITS = frozenset({AmplitudeUnit.VOLT, AmplitudeUnit.WATT})


@dataclass(frozen=True, kw_only=True)
class NoiseMarkerAverage:
    """Readings of the noise marker, each of a sweep of its own."""

    # Where the marker was, and the mean of the readings in dB, in 1 Hz.
    mean: MarkerState
    # How many readings.
    count: int
    # The readings' sample standard deviation, one reading's scatter and not
    # the mean's; None for one reading.
    standard_deviation_dB: float | None


def check_count(count: int) -> None:
    """Raises ValueError for a count of readings below 1."""
    if count < 1:
        raise ValueError(f"{count} noise marker readings: fewer than 1")


def average(
    analyzer: SpectrumAnalyzer, *, frequency_hz: float, count: int
) -> NoiseMarkerAverage:
    """The mean of `count` readings of the noise marker at a frequency,
    each of a fresh sweep with the settings the analyzer has, bounded as
    `take_sweep()` bounds it by default.

    Raises ValueError, before anything is sent, for a count below 1 or a
    frequency the model has not got, and after a reading in volts or watts,
    which has no dB to average.  Otherwise raises as `take_sweep()` and
    `read_noise_marker()` do; the readings before a failure are dropped."""
    check_count(count)
    analyzer.check_marker(frequency_hz)
    markers: list[MarkerState] = []
    for _ in range(count):
        if not analyzer.NOISE_MARKER_SWEEPS:
            analyzer.take_sweep()
        marker = analyzer.read_noise_marker(frequency_hz=frequency_hz)
        if marker.unit in LINEAR_UNITS:
            raise ValueError(f"the analyzer reads in {marker.unit}, not in dB")
        markers.append(marker)
    amplitudes = [marker.amplitude for marker in markers]
    return NoiseMarkerAverage(
        mean=replace(markers[0], amplitude=statistics.fmean(amplitudes)),
        count=count,
        standard_deviation_dB=statistics.stdev(amplitudes) if count > 1 else None,
    )
