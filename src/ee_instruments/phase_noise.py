"""Single-sideband noise of a carrier against offset frequency, by a swept
spectrum analyzer: HP's direct spectrum method.

The method is that of HP's Application Note 270-2, "Automated Noise Sideband
Measurements Using the HP 8568A Spectrum Analyzer"
(third_party/hp/5952-9350.pdf), of the direct spectrum chapter of HP's "RF &
Microwave Phase Noise Measurement Seminar"
(third_party/hp/phase-noise-measurement-seminar.pdf, pp. 24 to 35) and of the
85671A Phase Noise Utility (third_party/hp/85671-90010.pdf).  Prior art
on a PC: KE5FX's PN, http://www.ke5fx.com/gpib/pn.htm.

# Method

`measure()` resets the analyzer, which leaves a 10 dB per division log scale
and dBm.  It finds the carrier near the frequency given with positive-peak
sweeps over narrowing spans (`SEARCH_SPANS_HZ`), the first at the highest
reference level, and takes the last one's peak as the carrier's frequency and
level.  The search is at the analyzer's coupled attenuation, then at the
least step that keeps the strongest peak found so far at or below
`MAX_MIXER_DBM` at the mixer and no less than `MIN_ATTENUATION_DB`, whatever
attenuation is given.  The attenuation is then fixed: the one given, refused
if it puts the carrier above `MAX_MIXER_DBM` at the mixer, or that least
step.  One given below
`MIN_ATTENUATION_DB` is refused too if anything in the analyzer's band,
swept whole at `MIN_ATTENUATION_DB` with the positive peak detector, would
be above `MAX_MIXER_DBM` at the mixer: all the input reaches the mixer,
wherever the analyzer is tuned.  An analyzer whose highest reference level
is more than 10 dB under its attenuation has that much less at the mixer
(`max_mixer_dBm()`), or the carrier would be over the top of its display.
The first LO's feedthrough at 0 Hz reads as a signal there; on the
bench's 8560E, input terminated, it is -22.7 dBm
(docs/testing/hp_8560e.md), so 0 dB is refused for it only below a limit
of -22.7 dBm at the mixer, and the limit is -10.  Pulses shorter than a
sweep point's dwell and DC at the input are not seen.

Each decade of offset, from `f` to `10 f`, is one sweep of the upper sideband
from the carrier + `f` to the carrier + `10 f`, the carrier off the screen:
the sample detector, the resolution bandwidth `resolution_bandwidth_hz()`
gives and a video bandwidth a tenth of that (`RESOLUTION_PER_VIDEO_BANDWIDTH`;
the 85671A's "medium" filtering, its guide, p. 2-2), so the video filter
averages the log display.  The resolution bandwidth is the widest the
analyzer has that is no more than `f / 10`
(`DECADE_PER_RESOLUTION_BANDWIDTH`) and through whose skirt the carrier, `f`
away, is below the display's whole range (`AnalyzerNoise.skirt_dB()`): the
carrier read through a filter's skirt is taken for noise (the seminar,
p. 32).  The reference level is
`carrier_offscreen_dB` below the carrier, which brings low noise up the
screen (AN 270-2, p. 2).  Before each decade the carrier is found again with
one narrow sweep and that frequency and level are used.

# Corrections

A trace point `P` dBm becomes `L = P - carrier + correction` dBc/Hz (the
seminar's worksheet, p. 30), where the correction is

- `-10 log10(B)`, to a 1 Hz bandwidth, `B` the noise bandwidth of the
  resolution bandwidth: the analyzer's own factor times the 3 dB bandwidth
  (`AnalyzerNoise.noise_bandwidth_factors`; the seminar, pp. 28 and 29);
- `+ LOG_DISPLAY_CORRECTION_DB`, 2.5 dB: an envelope detector after a log
  amplifier, smoothed, reads random noise that much low (the seminar, p. 30).

# Averaged sweeps

The video bandwidth smooths the trace less through some filters
(`Filter.smoothed`).  Through the others, the 8560E's digital ones, a trace
point scatters 3.5 dB rms from sweep to sweep with a 10 Hz bandwidth and
2.3 dB with 100 Hz, where single samples of noise scatter 5.6 dB, and
neighboring points are alike, so a peak of the noise in one sweep is like a
weak signal.  A decade swept with such a filter is swept `AVERAGED_SWEEPS`
times, and its trace is the mean of the sweeps' in power, point by point
(`average()`): by this module, of single sweeps, not by the analyzer's
video averaging.  Every sweep's trace is kept.

The mean in dB of readings of noise on the log display is 2.5 dB under the
dB of the noise's power, however much the video filter smoothed each
reading.  The dB of a mean of readings' powers is under it by less, and by
how much depends on how the readings scatter: 0.28 dB for 8 single samples,
1.3 dB and 2.0 dB of the bench's two bandwidths, and from 1.2 dB to 2.0 dB
along the one trace of its 10 Hz one.  So a decade's noise is not taken from its
trace where that is a mean in power: a bin's noise is the mean in dB of its
trace points in every sweep, with the 2.5 dB.  The decade's trace, the mean
in power, is what its spurs are found in and their levels are of.

The 601 points of a decade's sweeps are averaged, in dB as the video filter
averaged them, into bins evenly spaced in log offset; a bin's offset is the geometric
mean of its points', which is where a power law has the bin's mean.  The
trace points of a discrete signal are no noise and are left out
(`spur_points()`); a bin left with none has no noise value, and stays in the
result as a gap.

# Flags

Each point of the result carries what makes it doubtful:

- `Flag.ANALYZER_NOISE`: within `ANALYZER_MARGIN_DB` of the analyzer's own
  noise, as specified or with its displayed noise measured (`danl`;
  `Run.measured_noise` says which).  A reading 10 dB above the analyzer's noise is under
  0.5 dB high (AN 270-2, p. 3); one nearer is mostly the analyzer.
- `Flag.SPUR`: some of the bin's trace points are a discrete signal's
  (`find_spurs()`, after the peak criterion of AN 270-2, p. 3).  The bin's
  mean is of its other trace points; the signal's own level is a `Spur`'s.
- `Flag.TOP` and `Flag.BOTTOM`: a trace point at the reference level, or in
  the bottom division, which is less accurate (the 85671A guide, p. 2-9).
- `Flag.CARRIER_SKIRT`: the carrier through the skirt of the resolution
  bandwidth filter, by the model's filter shape, would read within
  `SKIRT_MARGIN_DB` of the point.
- `Flag.CARRIER_MOVED`: the carrier was found more than
  `CARRIER_MOVEMENT_FRACTION` of the decade's first offset from where it was
  before the last decade.  A drifting source reads high or low (the 85671A
  guide, p. 4-1; the seminar, p. 34).

# Spurs

A discrete signal is no noise, and a bin's mean, corrected as noise is, says
nothing of its level.  `find_spurs()` gives each one of a decade's trace as a
`Spur`: the trace points that stand `SPUR_CRITERION_DB` above the median of
those around them, those within a resolution bandwidth of one another taken
as one signal, and of each the highest point: its offset from the carrier and
its level against the carrier's in dBc, with none of the corrections for
noise.

The criterion is of a decade's trace, the mean of its sweeps.  In one sweep
of single samples a point in a thousand is 10 dB over the median, and with
the points of a digital bandwidth's trace alike over a few, a third of such
sweeps have one: it has the filter's shape, and is not to be told from a
weak signal.  The mean of 8 sweeps' powers is 10 dB over its median less
than once in 10^20 points, and less often yet where each sweep is partly
smoothed.

A spur's level is the trace point's: a signal between two trace points
reads low by what the filter passes less there, under 1 dB with the trace
points half a bandwidth apart or nearer.

A spur's trace points are not in a bin's mean.  They are, by
`spur_points()`, those where the spur through the resolution bandwidth
filter, by the model's filter shape (`AnalyzerNoise.skirt_dB()`), is within
`SPUR_MARGIN_DB` of the reading: there the signal is a tenth or more of what
was read.  A bin of which nothing is
left has `None` for its noise.

A signal where two decades join is on both traces.  `merge_spurs()` keeps one
reading of it, the higher: at a trace's end a signal may be cut short, and a
steady signal reads no higher than it is.  `PhaseNoise.spurs` has them by
rising offset.  The points keep their `Flag.SPUR`, and a plot writes each
spur's level by the flagged point nearest it of the decade it was read in.

# Cross-check

With `cross_check`, `measure()` also reads the analyzer's own noise marker
(`SpectrumAnalyzer.read_noise_marker()`) on each decade's trace, after the
trace is read, or on a trace of the marker's own sweep where the analyzer
takes one (`SpectrumAnalyzer.NOISE_MARKER_SWEEPS`),
`CROSS_CHECK_DECADE_FRACTION` of the way up the decade in the log of the
offset, and gives it beside this module's figure for the same
trace points, those the marker averages (`cross_check()`).  The noise
marker's corrections are the analyzer's, so the difference is a check of
`LOG_DISPLAY_CORRECTION_DB` and of the noise bandwidth in each resolution
bandwidth.  Of a decade of several sweeps the marker and this module's
figure are of the last sweep, as one sweep is corrected.  The result is the
same with it and without.

# Results

`measure()` gives a `PhaseNoise`: the carrier, the points, how each decade
was swept, with its trace as the analyzer gave it (`Decade`), and the
cross-checks.  `reduce_run()` works a run's points, spurs and integrals out
again from those traces, so a run's file answers what another criterion
would have made of it; `reflag()` works out again only the analyzer's
noise at each point and the flags it puts on it, with another
`AnalyzerNoise`.  A `Run` is that with when it was
made, the analyzer's identity, the `Settings` asked, the integrals and a
label, a line of the user's text saying what was measured;
`phase_noise_file` writes a `Run` as a JSON file and reads it back.
`as_csv()` gives the points as a table.

# Integrals

`integrals()` gives, between two offsets, the noise to carrier ratio
(the integral of `L`), the rms phase jitter (the root of twice that, in
radians) and the rms residual FM (the root of twice the integral of
`L f^2`, in hertz): AN 270-2, p. 4.  `Integrals.time_jitter_s()` is the
phase jitter as time, its radians over `2 pi` times the carrier frequency.
`L` is taken as a power law between neighboring points with a noise value,
across a point without one.  Each spur between the two offsets is then added
once, its power against the carrier's to the first integral and that times
its offset squared to the last: the totals.  `Integrals` has the totals, how
many spurs are in them and the figures without the spurs.  They assume the
noise and the spurs are all phase modulation and both sidebands alike, and
they include the analyzer's own noise.

# Limits

- The analyzer's own noise: a source quieter than the analyzer's local
  oscillator shows the analyzer (the seminar, pp. 33 to 35).
- AM and PM are not told apart: the result is their sum (AN 270-2, p. 1).
- One sideband, the upper.
- A drifting carrier: each decade is tuned from where the carrier was found
  just before it.
- The least offset is `MIN_OFFSET_HZ`; the carrier must be at least half the
  widest search span above the analyzer's lowest frequency.
- The filter's skirt is a model, the shape the analyzer's specification
  names; a real filter with a wider skirt shows as a hump where a decade
  starts, and a step where two join.

# Plot

`plot()` draws a `Run`, or several over one another, as a PNG or an SVG,
with the analyzer's own noise as two lines: its specified noise sidebands
over the offsets they are specified at, and its displayed noise where each
offset is tuned against the carrier as found before each decade, at the
run's attenuation: specified, or
as the `AnalyzerNoise` given has it measured, which the legend names by the
run's `measured_noise`.  It
needs matplotlib, which is in the `plot` extra (`uv sync --extra plot`);
`require_matplotlib()` says whether it is there.
"""

import bisect
import dataclasses
import math
import re
import statistics
import textwrap
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path

from ee_instruments import csv_comments, plots
from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    CenterSpan,
    Detector,
    MarkerState,
    SpectrumAnalyzer,
    StartStop,
    Sweep,
    Trace,
)

# The least offset measured: its decade's resolution bandwidth is 10 Hz at
# the most.
MIN_OFFSET_HZ = 100.0
# The greatest: its decade's resolution bandwidth is 100 kHz at the most,
# among those whose bandwidth accuracy is 10% (08560-90171, p. 69).
MAX_OFFSET_HZ = 10e6
# A decade's first offset over its resolution bandwidth, at the least.
DECADE_PER_RESOLUTION_BANDWIDTH = 10.0
# How far above the carrier read through the filter's skirt a reading is
# little raised by it, dB: as ANALYZER_MARGIN_DB.
SKIRT_MARGIN_DB = 10.0
# The power ratio of a filter's 3 dB bandwidth, and that bandwidth over the
# offset from its center of its 3 dB point.
HALF_POWER = 2.0
BANDWIDTH_PER_HALF = 2.0
# The resolution bandwidth over the video bandwidth: the 85671A's "medium"
# filtering (85671-90010, p. 2-2).
RESOLUTION_PER_VIDEO_BANDWIDTH = 10.0
# What a log display with an envelope detector reads random noise low by,
# dB (the seminar, p. 30).
LOG_DISPLAY_CORRECTION_DB = 2.5
# How many sweeps a decade is the mean of, where the video bandwidth does
# not smooth its trace enough.  The mean of 8 single samples is 1.6 dB rms,
# as a smoothed trace is, and one 10 dB over the median of those around it
# is then not to be met.
AVERAGED_SWEEPS = 8
# The spans the carrier is searched over, widest first; the last is the one
# it is found again in before each decade.
SEARCH_SPANS_HZ = (1e6, 100e3, 10e3, 1e3)
# The reference level above the carrier while it is searched for, dB.
SEARCH_HEADROOM_DB = 10.0
# The step a reference level is set in, as decimal places of a dB
# (08560-90171, chapter 2, "Reference Level").
REFERENCE_LEVEL_DECIMALS = 1
# The highest level at the mixer, the carrier's less the attenuation, dBm:
# where the analyzer's coupled attenuation holds a signal at the reference
# level; gain compression is under 1 dB to -5 dBm (08560-90171, p. 73).
MAX_MIXER_DBM = -10.0
# The least attenuation chosen, dB: the preset's (08560-90158, table 7-7).
MIN_ATTENUATION_DB = 10
# The carrier levels AN 270-2 calls optimum, dBm (p. 3).
OPTIMUM_CARRIER_DBM = (-10.0, 20.0)
# A carrier found this far below its first level is taken for lost, dB.
CARRIER_LOST_DB = 6.0
# The carrier's movement between decades that is flagged, as a fraction of
# the decade's first offset.
CARRIER_MOVEMENT_FRACTION = 0.1
# How far above the analyzer's own noise a reading is under 0.5 dB high, dB
# (AN 270-2, p. 3).
ANALYZER_MARGIN_DB = 10.0
# How far apart a measurement of the analyzer's own noise and a run it is
# taken for may be before that is warned of: the analyzer drifts.
MAX_AGE = timedelta(days=30)
# A SHA-256 in hex, as `MeasuredNoise` has its file's.
SHA256_PATTERN = r"[0-9a-f]{64}"
# A discrete signal stands this far above the median of the trace points
# around it, dB, taken over this many resolution bandwidths to each side.
SPUR_CRITERION_DB = 10.0
SPUR_WINDOW_BANDWIDTHS = 5.0
# How near the display's bottom edge a mean of trace points is of a level
# below the screen, in trace steps, 1 dB on the 8560E.  The bench's holds one
# 0 to 4.1 steps above the edge, with or without a point at it
# (docs/testing/hp_8560e.md); a noise trace, smoothed, spreads 1.6 dB rms.
HELD_TRACE_STEPS = 6
# Where on a decade the noise marker is read for the cross-check, as a
# fraction of the decade in the log of the offset.
CROSS_CHECK_DECADE_FRACTION = 0.5
# A trace point where a spur through the filter is no more than this
# below the reading is the spur's: a tenth of the power read or more, dB.
SPUR_MARGIN_DB = 10.0
# How many points of the result a decade gives, unless told.
POINTS_PER_DECADE = 20
# How far the carrier is put above the reference level, unless told, dB.
CARRIER_OFFSCREEN_DB = 20.0
# The first line of the result as CSV: a point's fields.
CSV_HEADER = (
    "offset_hz,noise_dBc_Hz,resolution_bandwidth_hz,trace_points,analyzer_dBc_Hz,flags"
)
# The columns a measurement with cross-checks has after those.
CROSS_CHECK_CSV_HEADER = (
    "cross_check_offset_hz,cross_check_noise_dBc_Hz,marker_dBc_Hz,difference_dB"
)
# The Unicode categories a label has no character of: control characters,
# among them the line feed and the tab, and the line and paragraph
# separators.
LABEL_REFUSED = ("Cc", "Zl", "Zp")
# How far right of a flagged point a plot writes its spur's level, in
# points; each run after the first writes its own as much higher again.
SPUR_TEXT_POINTS = 12
# What a plot may be, by its file's suffix.
PLOT_SUFFIXES = (".png", ".svg")
# A plot's size in inches, its resolution as a PNG, and the step its
# vertical limits are rounded to, dB.
PLOT_SIZE_IN = (10.0, 6.5)
PLOT_DPI = 150
PLOT_STEP_DB = 10.0
# The analyzer's own noise on a plot: gray, thin and under the runs'
# lines, so as not to be taken for one.
PLOT_ANALYZER_COLOR = "0.4"
PLOT_ANALYZER_WIDTH = 1.2
PLOT_ANALYZER_ORDER = 1.5
# How the plot marks a point of the analyzer's floor that is a bound, the
# floor at or below it: a matplotlib marker pointing down, and its size.
PLOT_BOUND_MARKER = "1"
PLOT_BOUND_SIZE = 8.0
# How many columns the legend under a plot has, and the characters a line of
# an entry is wrapped at, to fit a column.
PLOT_LEGEND_COLUMNS = 2
PLOT_LEGEND_LINE_CHARACTERS = 80
# How many colors matplotlib's cycle has, C0 to C9: a run more takes the
# first again.
PLOT_COLORS = 10
# What the plot says of the measurement, whatever the source.
PLOT_KIND = "SSB noise, AM + PM, upper sideband"
# A power law's exponent nearer zero than this integrates as a logarithm.
FLAT_EXPONENT = 1e-9
# A power ratio's decibels are this times its log; and the ratio of a decade.
DB_PER_LOG10 = 10.0
DECADE = 10.0


# Each SI prefix `si_text()` writes, by its power of ten.  ASCII only: `u`
# is micro.
SI_PREFIXES = {
    9: "G",
    6: "M",
    3: "k",
    0: "",
    -3: "m",
    -6: "u",
    -9: "n",
    -12: "p",
    -15: "f",
}
# The powers of ten between one prefix and the next.
SI_STEP = 3


def _si_exponent(value: float) -> int:
    """The power of ten of the prefix a value is written with: the
    greatest that leaves it 1 or more, within the prefixes there are."""
    if value == 0:
        return 0
    exponent = math.floor(math.log10(abs(value)) / SI_STEP) * SI_STEP
    return max(min(exponent, max(SI_PREFIXES)), min(SI_PREFIXES))


def si_text(value: float, unit: str, *, digits: int = 3) -> str:
    """A value to `digits` significant digits with an SI prefix on its
    unit, as `360 fs`."""
    exponent = _si_exponent(value)
    return f"{value / 10.0**exponent:.{digits}g} {SI_PREFIXES[exponent]}{unit}"


def frequency_text(frequency_hz: float) -> str:
    """A frequency of 1 Hz or more to the hertz, with an SI prefix:
    `299.999998 MHz`."""
    exponent = max(_si_exponent(frequency_hz), 0)
    return f"{frequency_hz / 10.0**exponent:.{exponent}f} {SI_PREFIXES[exponent]}Hz"


class Flag(StrEnum):
    """What makes a point of the result doubtful."""

    ANALYZER_NOISE = "analyzer-noise"
    # The analyzer's own noise there is a bound, its displayed noise at or
    # below it: measured clipped in the display's bottom division.
    ANALYZER_BOUND = "analyzer-bound"
    SPUR = "spur"
    TOP = "top"
    BOTTOM = "bottom"
    CARRIER_SKIRT = "carrier-skirt"
    CARRIER_MOVED = "carrier-moved"


# How the plot marks each flag: a matplotlib marker, drawn in outline, and
# its size in points.  No two are of one size, so the marks of a point with
# several flags lie one within another and each can be told.
FLAG_MARKERS = {
    Flag.ANALYZER_NOISE: ("v", 6.0),
    Flag.ANALYZER_BOUND: ("x", 4.0),
    Flag.SPUR: ("o", 15.0),
    Flag.TOP: ("^", 9.0),
    Flag.BOTTOM: ("s", 11.0),
    Flag.CARRIER_SKIRT: ("<", 13.0),
    Flag.CARRIER_MOVED: ("D", 18.0),
}
# What the plot's legend says of each.
FLAG_LEGENDS = {
    Flag.ANALYZER_NOISE: f"within {ANALYZER_MARGIN_DB:g} dB of the analyzer's noise",
    Flag.ANALYZER_BOUND: "the analyzer's noise a bound, at or below it: clipped",
    Flag.SPUR: "spur in the bin, with its level in dBc",
    Flag.TOP: "trace at the top of the display",
    Flag.BOTTOM: "trace in the bottom division",
    Flag.CARRIER_SKIRT: (
        f"within {SKIRT_MARGIN_DB:g} dB of the carrier in the filter's skirt"
    ),
    Flag.CARRIER_MOVED: "carrier moved before the decade",
}


class CarrierLostError(RuntimeError):
    """The carrier was not where it was found before."""


@dataclass(frozen=True, kw_only=True)
class Sideband:
    """An analyzer's specified noise sideband at one offset."""

    offset_hz: float
    # At carriers up to the reference frequency.
    noise_dBc_Hz: float
    # Above the reference frequency: dB added for each time the reference
    # the carrier is above it, and dB added whatever the carrier.
    slope_dB: float = 0.0
    step_dB: float = 0.0


@dataclass(frozen=True, kw_only=True)
class Filter:
    """The shape of a resolution bandwidth filter."""

    # How many synchronously tuned poles; None is a Gaussian filter.
    poles: int | None
    # Whether the video bandwidth smooths a trace taken through it enough
    # that a peak of its noise is not taken for a signal.
    smoothed: bool

    def response_dB(self, bandwidths: float) -> float:
        """What the filter passes of a signal `bandwidths` 3 dB bandwidths
        from its center, against one at its center."""
        squared = (BANDWIDTH_PER_HALF * bandwidths) ** 2
        half_dB = DB_PER_LOG10 * math.log10(HALF_POWER)
        if self.poles is None:
            return -half_dB * squared
        pole = math.pow(HALF_POWER, 1 / self.poles) - 1.0
        return -DB_PER_LOG10 * self.poles * math.log10(1.0 + pole * squared)


def stale(when: datetime, run_when: datetime) -> bool:
    """Whether a measurement of the analyzer's own noise and a run were
    measured more than `MAX_AGE` apart."""
    return abs(when - run_when) > MAX_AGE


def own_noise(
    sideband_dBc_Hz: float | None, broadband_dBc_Hz: float, *, bounded: bool
) -> tuple[float, bool]:
    """The analyzer's own noise at an offset, and whether it is a bound: the
    greater of its sideband, where there is one, and its broadband noise,
    a bound if the broadband, a bound, is the greater."""
    if sideband_dBc_Hz is None or broadband_dBc_Hz >= sideband_dBc_Hz:
        return broadband_dBc_Hz, bounded
    return sideband_dBc_Hz, False


def mixer_level_dBm(reference_level_dBm: float, attenuation_dB: float) -> float:
    """A reference level at the mixer: less the attenuation."""
    return reference_level_dBm - attenuation_dB


@dataclass(frozen=True, kw_only=True)
class MeasuredDisplayedNoise:
    """An analyzer's displayed noise as measured, its input terminated, on a
    grid of tuned frequencies, of resolution bandwidths and of reference
    levels (`danl`): dBm in 1 Hz with no attenuation, corrected as a reading
    is.  The reference level sets the IF gain against the signal at the
    mixer, so a level of the grid is the reference level less the
    attenuation it was measured with: the reference level at the mixer."""

    # By rising frequency, Hz.
    frequencies_hz: tuple[float, ...]
    # By rising bandwidth, Hz.
    resolution_bandwidths_hz: tuple[float, ...]
    # By rising level, dBm: each reference level less the attenuation.
    mixer_levels_dBm: tuple[float, ...]
    # At each frequency, in their order, through each bandwidth, in theirs,
    # the noise at each level, in theirs, and whether it is a bound, the
    # noise at or below it.
    noise_dBm_Hz: tuple[tuple[tuple[float, ...], ...], ...]
    bounded: tuple[tuple[tuple[bool, ...], ...], ...]

    def dBm_Hz(
        self,
        tuned_hz: float,
        *,
        resolution_bandwidth_hz: float,
        mixer_level_dBm: float,
    ) -> tuple[float, bool] | None:
        """The noise at a tuned frequency, through a resolution bandwidth and
        at a reference level at the mixer, and whether it is a bound.
        Between two frequencies measured, the greater of the two; at a level
        between two measured, along the line between them, a bound if either
        is; below the lowest, the lowest's; above the highest, the
        highest's, which is less than the noise there and so no bound.  None
        for a frequency below the first or above the last, or a bandwidth not
        measured."""
        frequencies = self.frequencies_hz
        if not frequencies[0] <= tuned_hz <= frequencies[-1]:
            return None
        through = self.bandwidth_at(resolution_bandwidth_hz)
        if through is None:
            return None
        below = bisect.bisect_right(frequencies, tuned_hz) - 1
        found = [
            self._at_level(row, through, mixer_level_dBm)
            for row in range(below, min(below + 2, len(frequencies)))
        ]
        highest = max(level for level, _ in found)
        return highest, any(bounded for level, bounded in found if level == highest)

    def _at_level(
        self, row: int, through: int, mixer_level_dBm: float
    ) -> tuple[float, bool]:
        """A frequency's noise through a bandwidth at a level at the mixer,
        and whether it is a bound, as `dBm_Hz()` takes it."""
        levels = self.mixer_levels_dBm
        noise = self.noise_dBm_Hz[row][through]
        bounded = self.bounded[row][through]
        if mixer_level_dBm <= levels[0]:
            return noise[0], bounded[0]
        if mixer_level_dBm > levels[-1]:
            return noise[-1], False
        above = bisect.bisect_left(levels, mixer_level_dBm)
        if levels[above] == mixer_level_dBm:
            return noise[above], bounded[above]
        fraction = (mixer_level_dBm - levels[above - 1]) / (
            levels[above] - levels[above - 1]
        )
        level = noise[above - 1] + fraction * (noise[above] - noise[above - 1])
        return level, bounded[above - 1] or bounded[above]

    def bandwidth_at(self, resolution_bandwidth_hz: float) -> int | None:
        """Where a resolution bandwidth is among those measured; None if it
        is not."""
        return next(
            (
                at
                for at, measured_hz in enumerate(self.resolution_bandwidths_hz)
                if math.isclose(measured_hz, resolution_bandwidth_hz)
            ),
            None,
        )


@dataclass(frozen=True, kw_only=True)
class AnalyzerNoise:
    """What a model of analyzer does to noise, and its own noise."""

    # A resolution bandwidth's noise bandwidth over its 3 dB bandwidth, as
    # (least resolution bandwidth in Hz, factor), the widest first.
    noise_bandwidth_factors: tuple[tuple[float, float], ...]
    # The shape of each resolution bandwidth's filter, as (least resolution
    # bandwidth in Hz, shape), the widest first.
    filters: tuple[tuple[float, Filter], ...]
    # The specified noise sidebands, by rising offset.
    sidebands: tuple[Sideband, ...]
    # The carrier frequency the sidebands are specified up to, Hz.
    sideband_reference_hz: float
    # The displayed average noise with no attenuation, in the resolution
    # bandwidth below, as (least tuned frequency in Hz, dBm), the highest
    # frequency first: as specified.
    displayed_noise_dBm: tuple[tuple[float, float], ...]
    displayed_noise_bandwidth_hz: float
    # The log display from the reference level down, and its bottom
    # division, dB.
    display_range_dB: float
    division_dB: float
    # The step between the levels a trace point can have, dB.
    trace_step_dB: float
    # How many trace points the noise marker averages, the marker's own
    # among them.
    noise_marker_points: int
    # The displayed noise as measured, in place of the specified where it
    # was measured (`danl.analyzer_noise()`); None for the specified only.
    measured: MeasuredDisplayedNoise | None = None

    def noise_bandwidth_hz(self, resolution_bandwidth_hz: float) -> float:
        """The noise bandwidth of a resolution bandwidth."""
        for least_hz, factor in self.noise_bandwidth_factors:
            if resolution_bandwidth_hz >= least_hz:
                return factor * resolution_bandwidth_hz
        raise ValueError(f"no noise bandwidth for {resolution_bandwidth_hz} Hz")

    def sweeps(self, resolution_bandwidth_hz: float) -> int:
        """How many sweeps a decade swept with a resolution bandwidth is the
        mean of: `AVERAGED_SWEEPS` where the video bandwidth does not smooth
        the trace enough, and otherwise one."""
        for least_hz, shape in self.filters:
            if resolution_bandwidth_hz >= least_hz:
                return 1 if shape.smoothed else AVERAGED_SWEEPS
        raise ValueError(f"no filter shape for {resolution_bandwidth_hz} Hz")

    def correction_dB(self, resolution_bandwidth_hz: float) -> float:
        """What is added to a noise reading in dBm, taken in a resolution
        bandwidth on the log display and smoothed or averaged in dB, to give
        dBm in 1 Hz."""
        bandwidth_hz = self.noise_bandwidth_hz(resolution_bandwidth_hz)
        return LOG_DISPLAY_CORRECTION_DB - DB_PER_LOG10 * math.log10(bandwidth_hz)

    def skirt_dB(self, resolution_bandwidth_hz: float, offset_hz: float) -> float:
        """What a resolution bandwidth's filter, tuned `offset_hz` from a
        carrier, passes of it, against the carrier's level."""
        for least_hz, shape in self.filters:
            if resolution_bandwidth_hz >= least_hz:
                return shape.response_dB(offset_hz / resolution_bandwidth_hz)
        raise ValueError(f"no filter shape for {resolution_bandwidth_hz} Hz")

    def sideband_dBc_Hz(self, offset_hz: float, carrier_hz: float) -> float | None:
        """The specified noise sideband at an offset from a carrier, between
        the offsets it is specified at as a straight line against the log
        of the offset; None outside them."""
        excess = max(carrier_hz / self.sideband_reference_hz - 1.0, 0.0)

        def at(sideband: Sideband) -> float:
            step = sideband.step_dB if excess > 0 else 0.0
            return sideband.noise_dBc_Hz + sideband.slope_dB * excess + step

        for low, high in zip(self.sidebands, self.sidebands[1:], strict=False):
            if low.offset_hz <= offset_hz <= high.offset_hz:
                along = math.log(offset_hz / low.offset_hz) / math.log(
                    high.offset_hz / low.offset_hz
                )
                return at(low) + along * (at(high) - at(low))
        return None

    def bottom_dBm(self, reference_level_dBm: float) -> float:
        """The top of the display's bottom division, below which a reading
        is less accurate (the 85671A guide, p. 2-9)."""
        return reference_level_dBm - self.display_range_dB + self.division_dB

    def clipped(self, amplitudes: Iterable[float], reference_level_dBm: float) -> bool:
        """Whether trace points show a level below the screen, which the
        analyzer holds at the display's bottom edge, the reference level
        less `display_range_dB`, or a few steps above it: one of them within
        half a `trace_step_dB` of the edge, or below it, or their mean
        `held()`.  Otherwise one in the bottom division is noise read, which
        dips well below its mean."""
        amplitudes = tuple(amplitudes)
        edge = reference_level_dBm - self.display_range_dB + self.trace_step_dB / 2
        return any(amplitude <= edge for amplitude in amplitudes) or self.held(
            statistics.fmean(amplitudes), reference_level_dBm
        )

    def held(self, mean_dBm: float, reference_level_dBm: float) -> bool:
        """Whether a mean of trace points is within HELD_TRACE_STEPS of the
        display's bottom edge: noise that near would have points at it."""
        edge = reference_level_dBm - self.display_range_dB
        return mean_dBm <= edge + HELD_TRACE_STEPS * self.trace_step_dB

    def displayed_dBm_Hz(
        self,
        tuned_hz: float,
        *,
        resolution_bandwidth_hz: float | None = None,
        mixer_level_dBm: float | None = None,
    ) -> float:
        """The displayed average noise with the analyzer tuned to a
        frequency and no attenuation, as this measurement would read it: in
        dBm in 1 Hz, corrected as a reading is (`displayed()`)."""
        return self.displayed(
            tuned_hz,
            resolution_bandwidth_hz=resolution_bandwidth_hz,
            mixer_level_dBm=mixer_level_dBm,
        )[0]

    def displayed(
        self,
        tuned_hz: float,
        *,
        resolution_bandwidth_hz: float | None = None,
        mixer_level_dBm: float | None = None,
    ) -> tuple[float, bool]:
        """`displayed_dBm_Hz()`, and whether it is a bound, the noise at or
        below it.  Measured, where `measured` has it through the bandwidth
        and at the reference level at the mixer given, the reference level
        less the attenuation (`MeasuredDisplayedNoise.dBm_Hz()`); above its
        highest level, the greater of the highest's and the specified;
        otherwise specified, no bound."""
        specified = self._specified_dBm_Hz(tuned_hz)
        if (
            self.measured is None
            or resolution_bandwidth_hz is None
            or mixer_level_dBm is None
        ):
            return specified, False
        found = self.measured.dBm_Hz(
            tuned_hz,
            resolution_bandwidth_hz=resolution_bandwidth_hz,
            mixer_level_dBm=mixer_level_dBm,
        )
        if found is None:
            return specified, False
        if mixer_level_dBm > self.measured.mixer_levels_dBm[-1]:
            return max(found[0], specified), False
        return found

    def _specified_dBm_Hz(self, tuned_hz: float) -> float:
        for least_hz, displayed in self.displayed_noise_dBm:
            if tuned_hz >= least_hz:
                correction = self.correction_dB(self.displayed_noise_bandwidth_hz)
                return displayed + correction
        raise ValueError(f"no displayed noise for {tuned_hz} Hz")

    def broadband_dBc_Hz(
        self,
        *,
        tuned_hz: float,
        carrier_dBm: float,
        attenuation_dB: float,
        resolution_bandwidth_hz: float | None = None,
        reference_level_dBm: float | None = None,
    ) -> float:
        """The displayed average noise with the analyzer tuned to a
        frequency, through a resolution bandwidth and at a reference level,
        as this measurement would read it, against the carrier."""
        return self._broadband(
            tuned_hz=tuned_hz,
            carrier_dBm=carrier_dBm,
            attenuation_dB=attenuation_dB,
            resolution_bandwidth_hz=resolution_bandwidth_hz,
            reference_level_dBm=reference_level_dBm,
        )[0]

    def _broadband(
        self,
        *,
        tuned_hz: float,
        carrier_dBm: float,
        attenuation_dB: float,
        resolution_bandwidth_hz: float | None,
        reference_level_dBm: float | None,
    ) -> tuple[float, bool]:
        """`broadband_dBc_Hz()`, and whether it is a bound."""
        displayed, bounded = self.displayed(
            tuned_hz,
            resolution_bandwidth_hz=resolution_bandwidth_hz,
            mixer_level_dBm=(
                None
                if reference_level_dBm is None
                else mixer_level_dBm(reference_level_dBm, attenuation_dB)
            ),
        )
        return displayed + attenuation_dB - carrier_dBm, bounded

    def own_dBc_Hz(
        self,
        offset_hz: float,
        *,
        carrier_hz: float,
        carrier_dBm: float,
        attenuation_dB: float,
        resolution_bandwidth_hz: float | None = None,
        reference_level_dBm: float | None = None,
    ) -> float:
        """The analyzer's own noise at an offset: the greater of its
        specified sideband, where there is one, and its displayed noise
        where it is tuned, the upper sideband, through the bandwidth and at
        the reference level (`own()`)."""
        return self.own(
            offset_hz,
            carrier_hz=carrier_hz,
            carrier_dBm=carrier_dBm,
            attenuation_dB=attenuation_dB,
            resolution_bandwidth_hz=resolution_bandwidth_hz,
            reference_level_dBm=reference_level_dBm,
        )[0]

    def own(
        self,
        offset_hz: float,
        *,
        carrier_hz: float,
        carrier_dBm: float,
        attenuation_dB: float,
        resolution_bandwidth_hz: float | None = None,
        reference_level_dBm: float | None = None,
    ) -> tuple[float, bool]:
        """`own_dBc_Hz()`, and whether it is a bound, the analyzer's noise at
        or below it: its displayed noise, the greater, is a measured
        bound."""
        broadband, bounded = self._broadband(
            tuned_hz=carrier_hz + offset_hz,
            carrier_dBm=carrier_dBm,
            attenuation_dB=attenuation_dB,
            resolution_bandwidth_hz=resolution_bandwidth_hz,
            reference_level_dBm=reference_level_dBm,
        )
        sideband = self.sideband_dBc_Hz(offset_hz, carrier_hz)
        return own_noise(sideband, broadband, bounded=bounded)


@dataclass(frozen=True, kw_only=True)
class Carrier:
    """The carrier as a positive-peak sweep found it."""

    frequency_hz: float
    level_dBm: float


@dataclass(frozen=True, kw_only=True)
class Point:
    """One point of the result: the mean of a bin of trace points."""

    # The geometric mean of the offsets of the trace points averaged, or
    # with none averaged of all the bin's.
    offset_hz: float
    # None for a bin whose trace points were all a spur's.
    noise_dBc_Hz: float | None
    # What the decade was swept with.
    resolution_bandwidth_hz: float
    # How many trace points were averaged: the bin's, less a spur's.
    trace_points: int
    # The analyzer's own specified noise there.
    analyzer_dBc_Hz: float
    flags: frozenset[Flag]


@dataclass(frozen=True, kw_only=True)
class CrossCheck:
    """The noise at one offset by this module and by the analyzer's own
    noise marker, of the same trace points."""

    offset_hz: float
    resolution_bandwidth_hz: float
    # This module's figure: the trace points' mean, corrected.
    noise_dBc_Hz: float
    # The noise marker's, against the carrier.
    marker_dBc_Hz: float

    @property
    def difference_dB(self) -> float:
        """This module's figure above the noise marker's."""
        return self.noise_dBc_Hz - self.marker_dBc_Hz


@dataclass(frozen=True, kw_only=True)
class Spur:
    """A discrete signal beside the carrier: the highest trace point of
    it."""

    # From the carrier.
    offset_hz: float
    # Against the carrier's level, as read: not corrected as noise is.
    level_dBc: float
    # What it was seen in.
    resolution_bandwidth_hz: float


def average(traces: Sequence[Trace]) -> Trace:
    """The mean of sweeps' traces in power, point by point; of one, itself.
    Raises ValueError for none, for traces not in dBm, or for traces not of
    the same frequencies and points."""
    if not traces:
        raise ValueError("no trace to average")
    first = traces[0]
    if len(traces) == 1:
        return first
    for trace in traces:
        if trace.unit is not AmplitudeUnit.DBM:
            raise ValueError(f"a trace is in {trace.unit}, not dBm")
        if (trace.start_hz, trace.stop_hz, len(trace.amplitudes)) != (
            first.start_hz,
            first.stop_hz,
            len(first.amplitudes),
        ):
            raise ValueError("the traces are not of the same sweep")
    return Trace(
        start_hz=first.start_hz,
        stop_hz=first.stop_hz,
        amplitudes=tuple(
            DB_PER_LOG10
            * math.log10(
                math.fsum(10.0 ** (level / DB_PER_LOG10) for level in levels)
                / len(levels)
            )
            for levels in zip(*(trace.amplitudes for trace in traces), strict=True)
        ),
        unit=first.unit,
    )


@dataclass(frozen=True, kw_only=True)
class Decade:
    """How one decade of offsets was swept."""

    # Its first offset.
    offset_hz: float
    # As found just before it: what it was tuned from and is against.
    carrier: Carrier
    # As the analyzer had them after the sweep was set: what was asked,
    # unless it lowered or rounded one, and the sweep time it coupled.
    resolution_bandwidth_hz: float
    video_bandwidth_hz: float
    reference_level_dBm: float
    detector: Detector
    sweep_time_s: float
    # What is on each of its points for the decade's sake: the carrier
    # having moved.
    flags: frozenset[Flag]
    # Each sweep's trace as the analyzer gave it, in the order swept.
    traces: tuple[Trace, ...]

    @property
    def trace(self) -> Trace:
        """What the decade's points and spurs are of: the sweeps' mean."""
        return average(self.traces)


@dataclass(frozen=True, kw_only=True)
class PhaseNoise:
    """A measurement."""

    # As first found.
    carrier: Carrier
    attenuation_dB: int
    # By rising offset.
    points: tuple[Point, ...]
    # One for each decade, by rising offset, if asked for.
    cross_checks: tuple[CrossCheck, ...] = ()
    # Each decade, by rising offset.
    decades: tuple[Decade, ...] = ()
    # Each discrete signal found, by rising offset.
    spurs: tuple[Spur, ...] = ()


@dataclass(frozen=True, kw_only=True)
class Integrals:
    """What `integrals()` gives."""

    # The offsets integrated between: those asked, within the points.
    low_hz: float
    high_hz: float
    # Of the noise and the spurs between the offsets.
    noise_to_carrier_dB: float
    phase_jitter_rad: float
    residual_fm_hz: float
    # How many spurs are between the offsets, and the three of the noise
    # without them: the same as above with no spur.
    spurs: int
    noise_to_carrier_without_spurs_dB: float
    phase_jitter_without_spurs_rad: float
    residual_fm_without_spurs_hz: float

    def time_jitter_s(self, carrier_hz: float) -> float:
        """The phase jitter as time, rms, at a carrier frequency."""
        return self.phase_jitter_rad / (2.0 * math.pi * carrier_hz)

    def time_jitter_without_spurs_s(self, carrier_hz: float) -> float:
        """As `time_jitter_s()`, of the noise without the spurs."""
        return self.phase_jitter_without_spurs_rad / (2.0 * math.pi * carrier_hz)


def check_label(label: str) -> None:
    """Raises ValueError for a label that is not a line of text: empty or
    blank, or with a control character or a line break in it.  Any other
    character will do, ASCII or not."""
    if not label.strip():
        raise ValueError("a label is not empty or blank")
    for character in label:
        if unicodedata.category(character) in LABEL_REFUSED:
            raise ValueError(f"a label has no {character!r}: it is one line of text")


@dataclass(frozen=True, kw_only=True)
class Settings:
    """What a measurement was asked for: `measure()`'s arguments."""

    # Where the carrier was looked for.
    carrier_hz: float
    min_offset_hz: float
    max_offset_hz: float
    points_per_decade: int
    carrier_offscreen_dB: float
    # None left it to `attenuation_for()`.
    attenuation_dB: int | None
    cross_check: bool


@dataclass(frozen=True, kw_only=True)
class MeasuredNoise:
    """A measurement of the analyzer's displayed noise, as `danl` makes and
    `danl_file` saves one, that a run's analyzer noise is of."""

    # The file's name, without its directory, when it was measured, and
    # the SHA-256 of its bytes, in hex: which file it is, edited or not.
    file: str
    when: datetime
    sha256: str

    def __post_init__(self) -> None:
        if not re.fullmatch(SHA256_PATTERN, self.sha256):
            raise ValueError(f"{self.sha256!r} is not a SHA-256 in hex")

    def stale(self, run_when: datetime) -> bool:
        """Whether this and a run were measured more than `MAX_AGE`
        apart."""
        return stale(self.when, run_when)

    def __str__(self) -> str:
        return f"{self.file}, {self.when.isoformat(sep=' ', timespec='seconds')}"


@dataclass(frozen=True, kw_only=True)
class PlottedFloor:
    """The analyzer's floor under a run, measured with its input terminated
    (`noise_floor`), as `plot()` draws it."""

    # What it is, for the legend: its file and when it was measured.
    source: str
    # By the run's points' offsets and resolution bandwidths, Hz: the
    # floor, dBc/Hz, and whether it is a bound, the floor at or below it.
    levels: Mapping[tuple[float, float], tuple[float, bool]]


@dataclass(frozen=True, kw_only=True)
class Run:
    """A measurement with what made it: what `phase_noise_file` saves."""

    when: datetime
    # The analyzer's model and options as it names them, its serial number
    # and its firmware's revision.
    identity: str
    serial_number: str
    firmware: str
    settings: Settings
    measurement: PhaseNoise
    # Of the measurement's points, if asked for.
    integrals: Integrals | None = None
    # What was measured, in the user's words, if given: `check_label()`
    # says what it may be.
    label: str | None = None
    # The measured displayed noise the analyzer's own noise is of, where
    # it was measured; None for the specified only.
    measured_noise: MeasuredNoise | None = None

    def __post_init__(self) -> None:
        if self.label is not None:
            check_label(self.label)

    @property
    def instrument(self) -> str:
        """The analyzer in a few words: its model and firmware."""
        model = self.identity.split(",", maxsplit=1)[0]
        return f"{model}, firmware {self.firmware}"


def decades(*, min_offset_hz: float, max_offset_hz: float) -> tuple[float, ...]:
    """Each decade's first offset.  Raises ValueError unless the two are
    powers of ten, from `MIN_OFFSET_HZ` to `MAX_OFFSET_HZ`, the second
    above the first."""
    for offset_hz in (min_offset_hz, max_offset_hz):
        if offset_hz <= 0 or not math.log10(offset_hz).is_integer():
            raise ValueError(f"offset {offset_hz} Hz is not a power of ten")
    if not MIN_OFFSET_HZ <= min_offset_hz < max_offset_hz <= MAX_OFFSET_HZ:
        raise ValueError(
            f"offsets {min_offset_hz} to {max_offset_hz} Hz not rising within"
            f" {MIN_OFFSET_HZ} to {MAX_OFFSET_HZ}"
        )
    first, last = round(math.log10(min_offset_hz)), round(math.log10(max_offset_hz))
    return tuple(10.0**exponent for exponent in range(first, last))


def max_mixer_dBm(analyzer: SpectrumAnalyzer | type[SpectrumAnalyzer]) -> float:
    """The highest level a carrier is put at the mixer of this analyzer:
    `MAX_MIXER_DBM`, or what is at the top of its display at the highest
    reference level its attenuation allows, if less."""
    return min(MAX_MIXER_DBM, analyzer.MAX_REFERENCE_OVER_ATTENUATION_DB)


def attenuation_for(
    level_dBm: float,
    attenuations_dB: Sequence[int],
    *,
    highest_mixer_dBm: float = MAX_MIXER_DBM,
) -> int:
    """The least attenuation, no less than `MIN_ATTENUATION_DB`, that keeps
    a carrier at or below `highest_mixer_dBm` at the mixer.  Raises ValueError
    for a carrier no step does that for."""
    for attenuation in sorted(attenuations_dB):
        if (
            attenuation >= MIN_ATTENUATION_DB
            and level_dBm - attenuation <= highest_mixer_dBm
        ):
            return attenuation
    raise ValueError(f"no attenuation for a carrier of {level_dBm} dBm")


def search_sweep(
    *,
    center_hz: float,
    span_hz: float,
    reference_level_dBm: float,
    attenuation_dB: int | None,
) -> Sweep:
    """A sweep the carrier is found in."""
    return Sweep(
        frequency=CenterSpan(center_hz=center_hz, span_hz=span_hz),
        reference_level_dBm=reference_level_dBm,
        detector=Detector.POSITIVE_PEAK,
        attenuation_dB=attenuation_dB,
    )


def resolution_bandwidth_hz(
    decade_hz: float, *, bandwidths_hz: Sequence[float], noise: AnalyzerNoise
) -> float:
    """What the decade from `decade_hz` is swept with: the widest of
    `bandwidths_hz` that is no more than a `DECADE_PER_RESOLUTION_BANDWIDTH`th
    of `decade_hz` and whose filter, `decade_hz` from the carrier, passes
    it below the display's range.  Raises ValueError if none is."""
    for bandwidth_hz in sorted(bandwidths_hz, reverse=True):
        if (
            bandwidth_hz <= decade_hz / DECADE_PER_RESOLUTION_BANDWIDTH
            and noise.skirt_dB(bandwidth_hz, decade_hz) <= -noise.display_range_dB
        ):
            return bandwidth_hz
    raise ValueError(f"no resolution bandwidth for the decade from {decade_hz} Hz")


def noise_sweep(
    *,
    carrier_hz: float,
    decade_hz: float,
    bandwidth_hz: float,
    reference_level_dBm: float,
    attenuation_dB: int,
) -> Sweep:
    """The sweep of the decade of offsets from `decade_hz`, with a
    resolution bandwidth."""
    return Sweep(
        frequency=StartStop(
            start_hz=carrier_hz + decade_hz,
            stop_hz=carrier_hz + decade_hz * DECADE,
        ),
        reference_level_dBm=reference_level_dBm,
        detector=Detector.SAMPLE,
        attenuation_dB=attenuation_dB,
        resolution_bandwidth_hz=bandwidth_hz,
        video_bandwidth_hz=bandwidth_hz / RESOLUTION_PER_VIDEO_BANDWIDTH,
    )


def check(
    analyzer: SpectrumAnalyzer,
    noise: AnalyzerNoise,
    *,
    carrier_hz: float,
    min_offset_hz: float,
    max_offset_hz: float,
    points_per_decade: int,
    carrier_offscreen_dB: float,
    attenuation_dB: int | None,
) -> None:
    """Raises ValueError for a measurement that is not one or that the
    analyzer could not sweep, as far as can be told before the carrier's
    level is known."""
    if points_per_decade < 1:
        raise ValueError(f"{points_per_decade} points per decade is not one")
    if carrier_offscreen_dB < 0:
        raise ValueError(f"carrier {carrier_offscreen_dB} dB off screen is negative")
    least, most = analyzer.REFERENCE_LEVEL_RANGE_DBM
    fixed = min(analyzer.ATTENUATIONS_DB) if attenuation_dB is None else attenuation_dB
    if fixed < MIN_ATTENUATION_DB:
        analyzer.check_sweep(band_sweep(analyzer))
    for span_hz in SEARCH_SPANS_HZ:
        analyzer.check_sweep(
            search_sweep(
                center_hz=carrier_hz,
                span_hz=span_hz,
                reference_level_dBm=most,
                attenuation_dB=None,
            )
        )
    for decade_hz in decades(min_offset_hz=min_offset_hz, max_offset_hz=max_offset_hz):
        analyzer.check_sweep(
            noise_sweep(
                carrier_hz=carrier_hz,
                decade_hz=decade_hz,
                bandwidth_hz=resolution_bandwidth_hz(
                    decade_hz,
                    bandwidths_hz=analyzer.RESOLUTION_BANDWIDTHS_HZ,
                    noise=noise,
                ),
                reference_level_dBm=least,
                attenuation_dB=fixed,
            )
        )


def take(analyzer: SpectrumAnalyzer, sweep: Sweep) -> None:
    """Set a sweep and take it."""
    analyzer.set_sweep(sweep)
    analyzer.take_sweep()


def _peak(analyzer: SpectrumAnalyzer) -> Carrier:
    marker = analyzer.find_peak()
    if marker.unit is not AmplitudeUnit.DBM:
        raise ValueError(f"the analyzer reads in {marker.unit}, not dBm")
    return Carrier(frequency_hz=marker.frequency_hz, level_dBm=marker.amplitude)


def _search_level(
    carrier: Carrier, attenuation_dB: int, highest_mixer_dBm: float
) -> float:
    """The reference level a carrier is searched for at, through an
    attenuation: `SEARCH_HEADROOM_DB` above it, but no more than puts
    `highest_mixer_dBm` at the mixer at the top of the display, the highest the
    analyzer takes; a carrier the attenuation suits is below that."""
    return min(
        round(carrier.level_dBm + SEARCH_HEADROOM_DB, REFERENCE_LEVEL_DECIMALS),
        attenuation_dB + highest_mixer_dBm,
    )


def band_sweep(analyzer: SpectrumAnalyzer) -> Sweep:
    """The analyzer's whole band, peak detected, at `MIN_ATTENUATION_DB`,
    the top of the display at the input level that puts `max_mixer_dBm()` at
    the mixer there: the highest the bench's 8560E takes at 10 dB (asked
    for 10 dB more, it set this).  A signal through 0 dB at the limit
    reads `MIN_ATTENUATION_DB` below the top."""
    low, high = analyzer.FREQUENCY_RANGE_HZ
    return Sweep(
        frequency=StartStop(start_hz=low, stop_hz=high),
        reference_level_dBm=max_mixer_dBm(analyzer) + MIN_ATTENUATION_DB,
        detector=Detector.POSITIVE_PEAK,
        attenuation_dB=MIN_ATTENUATION_DB,
    )


def check_band(analyzer: SpectrumAnalyzer, attenuation_dB: int) -> None:
    """Raises ValueError if anything in `band_sweep()` would be above
    `max_mixer_dBm()` at the mixer through `attenuation_dB`, or for a trace
    with a level that is not finite."""
    take(analyzer, band_sweep(analyzer))
    trace = analyzer.trace()
    if trace.unit is not AmplitudeUnit.DBM:
        raise ValueError(f"the analyzer reads in {trace.unit}, not dBm")
    # A NaN would pass any comparison, and could hide a level above it.
    if not all(map(math.isfinite, trace.amplitudes)):
        raise ValueError("the band's trace has a level that is not a number")
    highest = max_mixer_dBm(analyzer)
    level, at_hz = max(zip(trace.amplitudes, trace.frequencies_hz, strict=True))
    if (mixer_dBm := level - attenuation_dB) > highest:
        raise ValueError(
            f"attenuation {attenuation_dB} dB puts a signal of {level} dBm at"
            f" {at_hz:.0f} Hz at {mixer_dBm:g} dBm at the mixer, above"
            f" {highest:g}"
        )


def find_carrier(
    analyzer: SpectrumAnalyzer, *, near_hz: float, attenuation_dB: int | None
) -> tuple[Carrier, int]:
    """The carrier near a frequency, and the attenuation to measure it
    with: the one given, or the most `attenuation_for()` any search
    sweep's peak.  Each sweep after the first is at the most so far
    whatever is given, so a carrier of unknown level never meets less.
    Raises ValueError for an attenuation given that puts the carrier, or below
    `MIN_ATTENUATION_DB` anything in the band (`check_band()`), above
    `max_mixer_dBm()` at the mixer."""
    highest = max_mixer_dBm(analyzer)
    carrier = Carrier(
        frequency_hz=near_hz, level_dBm=analyzer.REFERENCE_LEVEL_RANGE_DBM[1]
    )
    reference_level: float = carrier.level_dBm
    safe: int | None = None
    for span_hz in SEARCH_SPANS_HZ:
        take(
            analyzer,
            search_sweep(
                center_hz=carrier.frequency_hz,
                span_hz=span_hz,
                reference_level_dBm=reference_level,
                attenuation_dB=safe,
            ),
        )
        carrier = _peak(analyzer)
        needed = attenuation_for(
            carrier.level_dBm, analyzer.ATTENUATIONS_DB, highest_mixer_dBm=highest
        )
        safe = needed if safe is None else max(safe, needed)
        reference_level = _search_level(carrier, safe, highest)
    assert safe is not None
    if attenuation_dB is None:
        return carrier, safe
    if (mixer_dBm := carrier.level_dBm - attenuation_dB) > highest:
        raise ValueError(
            f"attenuation {attenuation_dB} dB puts a carrier of"
            f" {carrier.level_dBm} dBm at {mixer_dBm:g} dBm at the mixer,"
            f" above {highest:g}"
        )
    if attenuation_dB < MIN_ATTENUATION_DB:
        check_band(analyzer, attenuation_dB)
    return carrier, attenuation_dB


def spurs(
    amplitudes: Sequence[float], *, window: int, criterion_dB: float = SPUR_CRITERION_DB
) -> frozenset[int]:
    """The indexes of the trace points that stand `criterion_dB` or more
    above the median of the points within `window` of them."""
    found = set()
    for at, amplitude in enumerate(amplitudes):
        around = amplitudes[max(at - window, 0) : at + window + 1]
        if amplitude - statistics.median(around) >= criterion_dB:
            found.add(at)
    return frozenset(found)


def _step_hz(trace: Trace) -> float:
    """From one trace point to the next."""
    return (trace.stop_hz - trace.start_hz) / max(len(trace.amplitudes) - 1, 1)


def _spurious(trace: Trace, bandwidth_hz: float) -> frozenset[int]:
    """`spurs()` of a trace taken with a resolution bandwidth."""
    window = math.ceil(SPUR_WINDOW_BANDWIDTHS * bandwidth_hz / _step_hz(trace))
    return spurs(trace.amplitudes, window=window)


def find_spurs(trace: Trace, *, carrier: Carrier, bandwidth_hz: float) -> list[Spur]:
    """The discrete signals of a decade's trace, taken with a resolution
    bandwidth, by rising offset: of the trace points `spurs()` finds, those
    within a resolution bandwidth of one another are one signal, and its
    highest point is the spur.  Raises ValueError for a trace that is not
    in dBm."""
    if trace.unit is not AmplitudeUnit.DBM:
        raise ValueError(f"the trace is in {trace.unit}, not dBm")
    apart = math.ceil(bandwidth_hz / _step_hz(trace))
    # Each signal's trace points' indexes.
    signals: list[list[int]] = []
    for at in sorted(_spurious(trace, bandwidth_hz)):
        if signals and at - signals[-1][-1] <= apart:
            signals[-1].append(at)
        else:
            signals.append([at])
    frequencies = trace.frequencies_hz
    found = []
    for signal in signals:
        peak = max(signal, key=lambda at: trace.amplitudes[at])
        found.append(
            Spur(
                offset_hz=frequencies[peak] - carrier.frequency_hz,
                level_dBc=trace.amplitudes[peak] - carrier.level_dBm,
                resolution_bandwidth_hz=bandwidth_hz,
            )
        )
    return found


def merge_spurs(found: Sequence[Spur]) -> tuple[Spur, ...]:
    """Spurs by rising offset, a signal read in two decades once: of two
    readings in different resolution bandwidths, no further apart than the
    wider, the higher is kept."""
    merged: list[Spur] = []
    for spur in sorted(found, key=lambda spur: spur.offset_hz):
        last = merged[-1] if merged else None
        if (
            last is not None
            and last.resolution_bandwidth_hz != spur.resolution_bandwidth_hz
            and spur.offset_hz - last.offset_hz
            <= max(last.resolution_bandwidth_hz, spur.resolution_bandwidth_hz)
        ):
            merged[-1] = max(last, spur, key=lambda spur: spur.level_dBc)
        else:
            merged.append(spur)
    return tuple(merged)


def spur_points(
    trace: Trace,
    found: Sequence[Spur],
    *,
    carrier: Carrier,
    bandwidth_hz: float,
    noise: AnalyzerNoise,
) -> frozenset[int]:
    """The indexes of the trace points that are a spur's and no noise, of
    a decade's trace and the spurs `find_spurs()` found in it: those where
    a spur at its level, through the resolution bandwidth's filter as the
    model shapes it, is within `SPUR_MARGIN_DB` of the reading."""
    theirs: set[int] = set()
    offsets = [frequency - carrier.frequency_hz for frequency in trace.frequencies_hz]
    for spur in found:
        level = spur.level_dBc + carrier.level_dBm
        for at, amplitude in enumerate(trace.amplitudes):
            passed = noise.skirt_dB(bandwidth_hz, abs(offsets[at] - spur.offset_hz))
            if level + passed >= amplitude - SPUR_MARGIN_DB:
                theirs.add(at)
    return frozenset(theirs)


@dataclass(frozen=True, kw_only=True)
class Bin:
    """The trace points a point of the result is of."""

    # The indexes of its trace points, and of those not a spur's.
    members: tuple[int, ...]
    averaged: tuple[int, ...]
    # The mean in log of the offsets of `averaged`, or of `members` where
    # that is empty.
    offset_hz: float


def bins(
    trace: Trace,
    *,
    carrier: Carrier,
    decade_hz: float,
    bandwidth_hz: float,
    noise: AnalyzerNoise,
    points_per_decade: int,
) -> list[Bin]:
    """A decade's trace, taken with a resolution bandwidth, as the trace
    points of each point of the result, by rising offset: `points_per_decade`
    bins evenly spaced in log from `decade_hz`, the spurs' trace points
    (`spur_points()`) set apart.  A bin no trace point falls in is left
    out."""
    spurious = spur_points(
        trace,
        find_spurs(trace, carrier=carrier, bandwidth_hz=bandwidth_hz),
        carrier=carrier,
        bandwidth_hz=bandwidth_hz,
        noise=noise,
    )
    # Bin -> its trace points' indexes.
    found: dict[int, list[int]] = {}
    offsets = [frequency - carrier.frequency_hz for frequency in trace.frequencies_hz]
    for at, offset_hz in enumerate(offsets):
        if offset_hz <= 0:
            continue
        along = max(math.log10(offset_hz / decade_hz), 0.0)
        bin_at = min(int(along * points_per_decade), points_per_decade - 1)
        found.setdefault(bin_at, []).append(at)
    result = []
    for _, members in sorted(found.items()):
        averaged = tuple(at for at in members if at not in spurious)
        offset_hz = math.exp(
            statistics.fmean(math.log(offsets[at]) for at in averaged or members)
        )
        result.append(
            Bin(members=tuple(members), averaged=averaged, offset_hz=offset_hz)
        )
    return result


def reduce(
    trace: Trace,
    *,
    carrier: Carrier,
    decade_hz: float,
    bandwidth_hz: float,
    attenuation_dB: int,
    reference_level_dBm: float,
    noise: AnalyzerNoise,
    points_per_decade: int = POINTS_PER_DECADE,
    flags: frozenset[Flag] = frozenset(),
    sweeps: Sequence[Trace] = (),
) -> list[Point]:
    """A decade's trace, taken with a resolution bandwidth, as points of
    the result, each also carrying `flags`.  Where the trace is the mean
    of `sweeps`, a point's noise is the mean in dB of its trace points in
    each of them, and the trace is what the spurs and the display's top
    and bottom are of.  A bin no trace point falls in
    gives no point; one whose trace points are all a spur's, by
    `spur_points()`, gives a point without a noise value.  Raises ValueError
    for a trace that is not in dBm."""
    if trace.unit is not AmplitudeUnit.DBM:
        raise ValueError(f"the trace is in {trace.unit}, not dBm")
    to_1_hz = noise.correction_dB(bandwidth_hz)
    readings = sweeps or (trace,)
    correction = to_1_hz - carrier.level_dBm
    bottom = noise.bottom_dBm(reference_level_dBm)
    frequencies_hz = trace.frequencies_hz
    points = []
    for found_bin in bins(
        trace,
        carrier=carrier,
        decade_hz=decade_hz,
        bandwidth_hz=bandwidth_hz,
        noise=noise,
        points_per_decade=points_per_decade,
    ):
        members, averaged = found_bin.members, found_bin.averaged
        offset_hz = found_bin.offset_hz
        amplitudes = [trace.amplitudes[at] for at in members]
        level = None
        if averaged:
            level = statistics.fmean(
                sweep.amplitudes[at] for sweep in readings for at in averaged
            )
            level += correction
        own, bounded = noise.own(
            offset_hz,
            carrier_hz=carrier.frequency_hz,
            carrier_dBm=carrier.level_dBm,
            attenuation_dB=attenuation_dB,
            resolution_bandwidth_hz=bandwidth_hz,
            reference_level_dBm=reference_level_dBm,
        )
        found = set(flags) | analyzer_flags(level, own, bounded=bounded)
        if len(averaged) < len(members):
            found.add(Flag.SPUR)
        # The carrier through the skirt reads as its level there does.
        nearest_hz = frequencies_hz[members[0]] - carrier.frequency_hz
        skirt = noise.skirt_dB(bandwidth_hz, nearest_hz)
        skirt += to_1_hz
        if level is not None and level - skirt < SKIRT_MARGIN_DB:
            found.add(Flag.CARRIER_SKIRT)
        if max(amplitudes) >= reference_level_dBm:
            found.add(Flag.TOP)
        if min(amplitudes) <= bottom:
            found.add(Flag.BOTTOM)
        points.append(
            Point(
                offset_hz=offset_hz,
                noise_dBc_Hz=level,
                resolution_bandwidth_hz=bandwidth_hz,
                trace_points=len(averaged),
                analyzer_dBc_Hz=own,
                flags=frozenset(found),
            )
        )
    return points


def marker_points(
    trace: Trace, frequency_hz: float, *, noise: AnalyzerNoise
) -> tuple[int, tuple[float, ...]]:
    """The trace point nearest a noise marker's frequency, and the trace
    points the marker averages: those about it, as many as there are
    within the trace."""
    found = marker_indexes(trace, frequency_hz, noise=noise)
    frequencies = trace.frequencies_hz
    at = min(found, key=lambda index: abs(frequencies[index] - frequency_hz))
    return at, tuple(trace.amplitudes[index] for index in found)


def marker_indexes(trace: Trace, frequency_hz: float, *, noise: AnalyzerNoise) -> range:
    """The indexes of the trace points a noise marker at a frequency
    averages: those about the nearest, as many as there are within the
    trace."""
    frequencies = trace.frequencies_hz
    at = min(
        range(len(frequencies)),
        key=lambda index: abs(frequencies[index] - frequency_hz),
    )
    side = (noise.noise_marker_points - 1) // 2
    return range(max(at - side, 0), min(at + side + 1, len(frequencies)))


def cross_check(
    trace: Trace,
    marker: MarkerState,
    *,
    carrier: Carrier,
    bandwidth_hz: float,
    noise: AnalyzerNoise,
) -> CrossCheck:
    """A noise marker's reading of a decade's trace beside this module's
    figure for the trace points the marker averages: those about the one
    nearest the marker's frequency, as many as there are within the trace.
    Raises ValueError unless both are in dBm."""
    for unit in (trace.unit, marker.unit):
        if unit is not AmplitudeUnit.DBM:
            raise ValueError(f"the analyzer reads in {unit}, not dBm")
    at, averaged = marker_points(trace, marker.frequency_hz, noise=noise)
    correction = noise.correction_dB(bandwidth_hz)
    return CrossCheck(
        offset_hz=trace.frequencies_hz[at] - carrier.frequency_hz,
        resolution_bandwidth_hz=bandwidth_hz,
        noise_dBc_Hz=statistics.fmean(averaged) + correction - carrier.level_dBm,
        marker_dBc_Hz=marker.amplitude - carrier.level_dBm,
    )


def _reduce_decade(
    decade: Decade,
    *,
    attenuation_dB: int,
    noise: AnalyzerNoise,
    points_per_decade: int,
) -> tuple[list[Point], list[Spur]]:
    """The points and the spurs of a decade's trace."""
    trace = decade.trace
    points = reduce(
        trace,
        carrier=decade.carrier,
        decade_hz=decade.offset_hz,
        bandwidth_hz=decade.resolution_bandwidth_hz,
        attenuation_dB=attenuation_dB,
        reference_level_dBm=decade.reference_level_dBm,
        noise=noise,
        points_per_decade=points_per_decade,
        flags=decade.flags,
        sweeps=decade.traces,
    )
    found = find_spurs(
        trace, carrier=decade.carrier, bandwidth_hz=decade.resolution_bandwidth_hz
    )
    return points, found


def analyzer_flags(
    level_dBc_Hz: float | None, own_dBc_Hz: float, *, bounded: bool
) -> set[Flag]:
    """What a point's level against the analyzer's own noise puts on it."""
    found = {Flag.ANALYZER_BOUND} if bounded else set()
    if level_dBc_Hz is not None and level_dBc_Hz - own_dBc_Hz < ANALYZER_MARGIN_DB:
        found.add(Flag.ANALYZER_NOISE)
    return found


# The flags `analyzer_flags()` puts on a point.
ANALYZER_FLAGS = frozenset({Flag.ANALYZER_NOISE, Flag.ANALYZER_BOUND})


def reflag(run: Run, noise: AnalyzerNoise) -> Run:
    """A run with each point's analyzer noise and the flags it puts on the
    point worked out again with `noise`, of the decade the point is of, and
    nothing else: its levels, spurs and other flags are as saved.  Raises
    ValueError for a run without decades, whose settings it needs."""
    measurement = run.measurement
    if not measurement.decades:
        raise ValueError(
            "no decades, whose carrier, bandwidth and reference level its"
            " analyzer noise is of"
        )
    points = []
    for point in measurement.points:
        decade = decade_of_point(measurement, point)
        own, bounded = noise.own(
            point.offset_hz,
            carrier_hz=decade.carrier.frequency_hz,
            carrier_dBm=decade.carrier.level_dBm,
            attenuation_dB=measurement.attenuation_dB,
            resolution_bandwidth_hz=decade.resolution_bandwidth_hz,
            reference_level_dBm=decade.reference_level_dBm,
        )
        flags = point.flags - ANALYZER_FLAGS
        flags |= analyzer_flags(point.noise_dBc_Hz, own, bounded=bounded)
        points.append(
            dataclasses.replace(point, analyzer_dBc_Hz=own, flags=frozenset(flags))
        )
    return dataclasses.replace(
        run, measurement=dataclasses.replace(measurement, points=tuple(points))
    )


def decade_of_point(measurement: PhaseNoise, point: Point) -> Decade:
    """The decade a point is of: the last from at or below it swept through
    its bandwidth, which a point at the end a decade shares with the next is
    of, or else `decade_of()`'s."""
    found = decade_of(measurement, point.offset_hz)
    assert found is not None
    return next(
        (
            decade
            for decade in reversed(measurement.decades)
            if decade.offset_hz <= point.offset_hz
            and math.isclose(
                decade.resolution_bandwidth_hz, point.resolution_bandwidth_hz
            )
        ),
        found,
    )


def reduce_run(run: Run, noise: AnalyzerNoise) -> Run:
    """A run with its points, spurs and integrals worked out again from its
    decades' traces, as `measure()` worked them out: the same, of a run
    this module's own code made, and what a changed criterion or filter
    shape gives, of any.  The integrals are between the offsets the run's
    were; the cross-checks are left as they were read."""
    measurement = run.measurement
    points: list[Point] = []
    signals: list[Spur] = []
    for decade in measurement.decades:
        reduced, found = _reduce_decade(
            decade,
            attenuation_dB=measurement.attenuation_dB,
            noise=noise,
            points_per_decade=run.settings.points_per_decade,
        )
        points += reduced
        signals += found
    spurs = merge_spurs(signals)
    integrated = run.integrals and integrals(
        points, low_hz=run.integrals.low_hz, high_hz=run.integrals.high_hz, spurs=spurs
    )
    return dataclasses.replace(
        run,
        measurement=dataclasses.replace(measurement, points=tuple(points), spurs=spurs),
        integrals=integrated,
    )


def measure(
    analyzer: SpectrumAnalyzer,
    noise: AnalyzerNoise,
    *,
    carrier_hz: float,
    min_offset_hz: float = MIN_OFFSET_HZ,
    max_offset_hz: float,
    points_per_decade: int = POINTS_PER_DECADE,
    carrier_offscreen_dB: float = CARRIER_OFFSCREEN_DB,
    attenuation_dB: int | None = None,
    cross_check_marker: bool = False,
) -> PhaseNoise:
    """Preset the analyzer and measure the noise of the carrier near
    `carrier_hz` over whole decades of offset; the analyzer is left as the
    last sweep set it, in single sweep.  With `cross_check_marker` the
    noise marker is read on each decade's trace too, which changes nothing
    else of the result.

    Raises ValueError, before anything is sent, for what `check()` refuses,
    and after the carrier is found for a reference level the analyzer has
    not got, a carrier no attenuation suits or an attenuation given that
    puts it above `max_mixer_dBm()` at the mixer; CarrierLostError for a
    carrier found `CARRIER_LOST_DB` below its first level."""
    check(
        analyzer,
        noise,
        carrier_hz=carrier_hz,
        min_offset_hz=min_offset_hz,
        max_offset_hz=max_offset_hz,
        points_per_decade=points_per_decade,
        carrier_offscreen_dB=carrier_offscreen_dB,
        attenuation_dB=attenuation_dB,
    )
    analyzer.reset()
    first, fixed = find_carrier(
        analyzer, near_hz=carrier_hz, attenuation_dB=attenuation_dB
    )
    carrier, points, checks, swept = first, [], [], []
    signals: list[Spur] = []
    for decade_hz in decades(min_offset_hz=min_offset_hz, max_offset_hz=max_offset_hz):
        take(
            analyzer,
            search_sweep(
                center_hz=carrier.frequency_hz,
                span_hz=SEARCH_SPANS_HZ[-1],
                reference_level_dBm=_search_level(
                    carrier, fixed, max_mixer_dBm(analyzer)
                ),
                attenuation_dB=fixed,
            ),
        )
        before, carrier = carrier, _peak(analyzer)
        if carrier.level_dBm < first.level_dBm - CARRIER_LOST_DB:
            raise CarrierLostError(
                f"carrier of {first.level_dBm} dBm found at {carrier.level_dBm} dBm"
                f" before the decade from {decade_hz} Hz"
            )
        moved_hz = abs(carrier.frequency_hz - before.frequency_hz)
        moved = moved_hz > CARRIER_MOVEMENT_FRACTION * decade_hz
        bandwidth_hz = resolution_bandwidth_hz(
            decade_hz, bandwidths_hz=analyzer.RESOLUTION_BANDWIDTHS_HZ, noise=noise
        )
        reference_level = round(
            carrier.level_dBm - carrier_offscreen_dB, REFERENCE_LEVEL_DECIMALS
        )
        sweep = noise_sweep(
            carrier_hz=carrier.frequency_hz,
            decade_hz=decade_hz,
            bandwidth_hz=bandwidth_hz,
            reference_level_dBm=reference_level,
            attenuation_dB=fixed,
        )
        take(analyzer, sweep)
        state = analyzer.sweep()
        if state.unit is not AmplitudeUnit.DBM:
            raise ValueError(f"the analyzer reads in {state.unit}, not dBm")
        # From here on the bandwidth is the one the analyzer has, which
        # the decade records and its points are reduced by.
        bandwidth_hz = state.resolution_bandwidth_hz
        traces = [analyzer.trace()]
        for _ in range(1, noise.sweeps(bandwidth_hz)):
            analyzer.take_sweep()
            traces.append(analyzer.trace())
        decade = Decade(
            offset_hz=decade_hz,
            carrier=carrier,
            resolution_bandwidth_hz=state.resolution_bandwidth_hz,
            video_bandwidth_hz=state.video_bandwidth_hz,
            reference_level_dBm=state.reference_level,
            detector=state.detector,
            sweep_time_s=state.sweep_time_s,
            flags=frozenset({Flag.CARRIER_MOVED} if moved else ()),
            traces=tuple(traces),
        )
        swept.append(decade)
        reduced, found = _reduce_decade(
            decade,
            attenuation_dB=fixed,
            noise=noise,
            points_per_decade=points_per_decade,
        )
        points += reduced
        signals += found
        if cross_check_marker:
            offset_hz = decade_hz * DECADE**CROSS_CHECK_DECADE_FRACTION
            marker = analyzer.read_noise_marker(
                frequency_hz=carrier.frequency_hz + offset_hz
            )
            checks.append(
                cross_check(
                    # The marker's own sweep where it took one.
                    analyzer.trace() if analyzer.NOISE_MARKER_SWEEPS else traces[-1],
                    marker,
                    carrier=carrier,
                    bandwidth_hz=bandwidth_hz,
                    noise=noise,
                )
            )
    return PhaseNoise(
        carrier=first,
        attenuation_dB=fixed,
        points=tuple(points),
        cross_checks=tuple(checks),
        decades=tuple(swept),
        spurs=merge_spurs(signals),
    )


def decade_of(measurement: PhaseNoise, offset_hz: float) -> Decade | None:
    """The decade an offset is in: the last from at or below it, or the
    first; None without decades."""
    decades = measurement.decades
    if not decades:
        return None
    within = [decade for decade in decades if decade.offset_hz <= offset_hz]
    return (within or decades[:1])[-1]


def _power_law_integral(
    low_hz: float, low: float, high_hz: float, high: float, *, power: int
) -> float:
    """The integral from `low_hz` to `high_hz` of `f^power` times the power
    law through `low` at the one and `high` at the other."""
    slope = math.log(high / low) / math.log(high_hz / low_hz)
    exponent = slope + power + 1
    scale = low * low_hz**power * low_hz
    ratio = high_hz / low_hz
    if math.isclose(exponent, 0.0, abs_tol=FLAT_EXPONENT):
        return scale * math.log(ratio)
    return scale * (math.pow(ratio, exponent) - 1.0) / exponent


def integrals(
    points: Sequence[Point],
    *,
    low_hz: float,
    high_hz: float,
    spurs: Sequence[Spur] = (),
) -> Integrals:
    """The integrals of the noise from `low_hz` to `high_hz`, or as much of
    that as the points with a noise value span (AN 270-2, p. 4); a point
    without one is passed over, the noise taken as a power law between the
    points either side of it.  Each of `spurs` between the offsets
    integrated over is added once, and counted.  Raises ValueError for
    limits that do not rise or that the points span none of."""
    points = [point for point in points if point.noise_dBc_Hz is not None]
    if not low_hz < high_hz:
        raise ValueError(f"integration from {low_hz} to {high_hz} Hz does not rise")
    low_hz = max(low_hz, points[0].offset_hz) if points else low_hz
    high_hz = min(high_hz, points[-1].offset_hz) if points else high_hz
    if not points or not low_hz < high_hz:
        raise ValueError("the points span none of the integration limits")
    noise_sum = fm_sum = 0.0
    for first, second in zip(points, points[1:], strict=False):
        start_hz, stop_hz = max(first.offset_hz, low_hz), min(second.offset_hz, high_hz)
        if not start_hz < stop_hz:
            continue
        assert first.noise_dBc_Hz is not None
        assert second.noise_dBc_Hz is not None
        slope = (second.noise_dBc_Hz - first.noise_dBc_Hz) / math.log(
            second.offset_hz / first.offset_hz
        )
        start, stop = (
            10.0
            ** (
                (first.noise_dBc_Hz + slope * math.log(edge_hz / first.offset_hz))
                / DB_PER_LOG10
            )
            for edge_hz in (start_hz, stop_hz)
        )
        noise_sum += _power_law_integral(start_hz, start, stop_hz, stop, power=0)
        fm_sum += _power_law_integral(start_hz, start, stop_hz, stop, power=2)
    within = [spur for spur in spurs if low_hz <= spur.offset_hz <= high_hz]
    powers = [10.0 ** (spur.level_dBc / DB_PER_LOG10) for spur in within]
    total = noise_sum + sum(powers)
    fm_total = fm_sum + sum(
        power * spur.offset_hz**2 for power, spur in zip(powers, within, strict=True)
    )
    return Integrals(
        low_hz=low_hz,
        high_hz=high_hz,
        noise_to_carrier_dB=DB_PER_LOG10 * math.log10(total),
        phase_jitter_rad=math.sqrt(2.0 * total),
        residual_fm_hz=math.sqrt(2.0 * fm_total),
        spurs=len(within),
        noise_to_carrier_without_spurs_dB=DB_PER_LOG10 * math.log10(noise_sum),
        phase_jitter_without_spurs_rad=math.sqrt(2.0 * noise_sum),
        residual_fm_without_spurs_hz=math.sqrt(2.0 * fm_sum),
    )


def _spurs_text(count: int) -> str:
    return "1 spur" if count == 1 else f"{count} spurs"


def integrals_text(integrated: Integrals, *, carrier_hz: float) -> str:
    """The integrals of a carrier's noise in a line: the totals, and with
    a spur in them the figures without."""
    jitter_s = integrated.time_jitter_s(carrier_hz)
    text = (
        f"{integrated.low_hz:.1f} to {integrated.high_hz:.1f} Hz:"
        f" noise/carrier {integrated.noise_to_carrier_dB:.2f} dB,"
        f" phase jitter {integrated.phase_jitter_rad:.4g} rad rms,"
        f" time jitter {si_text(jitter_s, 's')} rms,"
        f" residual FM {integrated.residual_fm_hz:.4g} Hz rms"
    )
    if integrated.spurs:
        without_s = integrated.time_jitter_without_spurs_s(carrier_hz)
        text += (
            f"; without {_spurs_text(integrated.spurs)}:"
            f" {integrated.noise_to_carrier_without_spurs_dB:.2f} dB,"
            f" {integrated.phase_jitter_without_spurs_rad:.4g} rad,"
            f" {si_text(without_s, 's')},"
            f" {integrated.residual_fm_without_spurs_hz:.4g} Hz"
        )
    return text


def as_csv(measurement: PhaseNoise) -> str:
    """The points as CSV, after the revision comment, a line each: the
    offset, the noise, the resolution bandwidth, the trace points averaged,
    the analyzer's own noise and the flags, blank between them.  A point
    without a noise value has that field empty.

    A measurement with cross-checks has `CROSS_CHECK_CSV_HEADER`'s columns
    too: each cross-check's offset, this module's figure, the noise
    marker's and the difference, on the line of the point of its
    resolution bandwidth nearest it in the log of the offset, and empty on
    the others.  So the file stays one table, a line a point, and one
    without cross-checks is as it was."""
    # Point's index -> its cross-check.
    beside: dict[int, CrossCheck] = {}
    for check in measurement.cross_checks:
        decade = [
            at
            for at, point in enumerate(measurement.points)
            if point.resolution_bandwidth_hz == check.resolution_bandwidth_hz
        ]
        if decade:
            nearest = min(
                decade,
                key=lambda at: abs(
                    math.log(measurement.points[at].offset_hz / check.offset_hz)
                ),
            )
            beside[nearest] = check
    header, lines = CSV_HEADER, []
    if measurement.cross_checks:
        header = f"{CSV_HEADER},{CROSS_CHECK_CSV_HEADER}"
    for at, point in enumerate(measurement.points):
        level = "" if point.noise_dBc_Hz is None else f"{point.noise_dBc_Hz:.2f}"
        line = (
            f"{point.offset_hz:.2f},{level},"
            f"{point.resolution_bandwidth_hz:g},{point.trace_points},"
            f"{point.analyzer_dBc_Hz:.2f},{' '.join(sorted(point.flags))}"
        )
        if (reading := beside.get(at)) is not None:
            line += (
                f",{reading.offset_hz:.2f},{reading.noise_dBc_Hz:.2f},"
                f"{reading.marker_dBc_Hz:.2f},{reading.difference_dB:.2f}"
            )
        elif measurement.cross_checks:
            line += "," * len(CROSS_CHECK_CSV_HEADER.split(","))
        lines.append(line)
    return csv_comments.revision() + "\n".join([header, *lines]) + "\n"


def require_matplotlib() -> None:
    """Raises RuntimeError, saying which extra has it, unless matplotlib
    can be imported."""
    try:
        import matplotlib.figure  # noqa: F401, PLC0415
    except ImportError as error:
        raise RuntimeError(
            "a plot needs matplotlib, which is in the plot extra:"
            " uv sync --extra plot, or pip install 'ee-instruments[plot]'"
        ) from error


def check_plot(path: Path) -> None:
    """Raises ValueError for a file `plot()` could not write, RuntimeError
    without matplotlib."""
    if path.suffix.lower() not in PLOT_SUFFIXES:
        raise ValueError(f"{path}: a plot is one of {' '.join(PLOT_SUFFIXES)}")
    require_matplotlib()


def _plain(text: str) -> str:
    """Text as matplotlib draws it as it is: between two dollar signs it
    would set mathematics."""
    return text.replace("$", r"\$")


def _drawn(point: Point) -> float:
    """Where a plot has a point: nowhere, which breaks its line, for one
    without a noise value."""
    return math.nan if point.noise_dBc_Hz is None else point.noise_dBc_Hz


def _run_label(run: Run) -> str:
    """What the legend says of one run among several: its label, or
    without one its carrier, and its date; and on a line below, the
    integrals it has, briefly."""
    carrier, when = run.measurement.carrier, run.when
    named = (
        _plain(run.label)
        if run.label
        else (f"{frequency_text(carrier.frequency_hz)}, {carrier.level_dBm:.1f} dBm")
    )
    entry = f"{named}, {when.isoformat(sep=' ', timespec='minutes')}"
    if (integrated := run.integrals) is not None:
        jitter_s = integrated.time_jitter_s(carrier.frequency_hz)
        entry += (
            f"\n{integrated.low_hz:g} to {integrated.high_hz:g} Hz:"
            f" {si_text(jitter_s, 's')} rms, {integrated.phase_jitter_rad:.3g} rad,"
            f" FM {integrated.residual_fm_hz:.3g} Hz"
        )
        if integrated.spurs:
            without_s = integrated.time_jitter_without_spurs_s(carrier.frequency_hz)
            entry += (
                f"; {si_text(without_s, 's')} without {_spurs_text(integrated.spurs)}"
            )
    return entry


def plot(
    runs: Sequence[Run],
    path: Path,
    *,
    noise: AnalyzerNoise,
    floor: PlottedFloor | None = None,
) -> None:
    """Draw runs as a PNG or an SVG, by the file's suffix: each run's
    noise against the log of the offset, a line for each decade so the
    joins show and broken where a point has no noise value, and each
    flagged point marked.  The analyzer's own noise, `noise`, is two gray
    lines, as the first run has them: its specified noise sidebands,
    dashed, over the offsets they are specified at, and its displayed
    noise where each offset is tuned, against the carrier as found before
    the offset's decade, through its bandwidth, at its reference level and
    at the run's attenuation, dotted, across the plot.  With the first run's
    `floor`, the dotted line is the floor at each of its points, and the
    displayed noise at a point it has not; a point where the floor is a
    bound is marked.  The legend is under the
    plot, clear of it, each entry wrapped at `PLOT_LEGEND_LINE_CHARACTERS`.
    One run alone has its label, carrier, analyzer and date in the title
    and its integrated range shaded, with the integrals at the plot's top
    right; several are told apart in the legend, by label, or without one
    carrier, and date, each with the integrals it has on a line below, and
    the offsets any is integrated over are shaded.  Raises as `check_plot()`
    does, and ValueError for no run or a run without points."""
    check_plot(path)
    if not runs or not all(
        any(point.noise_dBc_Hz is not None for point in run.measurement.points)
        for run in runs
    ):
        raise ValueError("a plot needs a run, and points in each")
    from matplotlib.figure import Figure  # noqa: PLC0415

    alone = len(runs) == 1
    figure = Figure(figsize=PLOT_SIZE_IN, layout="constrained")
    axes = figure.subplots()
    marked: set[Flag] = set()
    for at, run in enumerate(runs):
        points, color = run.measurement.points, f"C{at % PLOT_COLORS}"
        valued = [p for p in points if p.noise_dBc_Hz is not None]
        bandwidths = sorted({point.resolution_bandwidth_hz for point in points})
        for bandwidth_hz in bandwidths:
            decade = [p for p in points if p.resolution_bandwidth_hz == bandwidth_hz]
            label = "measured" if alone else _run_label(run)
            axes.plot(
                [p.offset_hz for p in decade],
                [_drawn(p) for p in decade],
                color=color,
                marker=".",
                label=label if bandwidth_hz == bandwidths[0] else None,
            )
        for flag in Flag:
            flagged = [p for p in valued if flag in p.flags]
            if flagged:
                marker, size = FLAG_MARKERS[flag]
                axes.plot(
                    [p.offset_hz for p in flagged],
                    [_drawn(p) for p in flagged],
                    linestyle="none",
                    color=color,
                    marker=marker,
                    markerfacecolor="none",
                    markersize=size,
                    label=None if flag in marked else FLAG_LEGENDS[flag],
                )
                marked.add(flag)
        flagged = [p for p in valued if Flag.SPUR in p.flags] or valued
        for spur in run.measurement.spurs:
            # Of the decade it was read in, where two join.
            bandwidth_hz = spur.resolution_bandwidth_hz
            read = [p for p in flagged if p.resolution_bandwidth_hz == bandwidth_hz]
            beside = min(
                read or flagged,
                key=lambda p: abs(math.log(p.offset_hz / spur.offset_hz)),
            )
            # Right of the point's mark, a run's above the run's before it,
            # on white so that it reads over the lines.
            axes.annotate(
                f"{spur.level_dBc:.1f} dBc",
                xy=(beside.offset_hz, _drawn(beside)),
                xytext=(SPUR_TEXT_POINTS, SPUR_TEXT_POINTS * at),
                textcoords="offset points",
                verticalalignment="center",
                fontsize="small",
                color=color,
                bbox={"facecolor": "white", "edgecolor": "none", "pad": 1.0},
            )
    first = runs[0]
    carrier, integrated = first.measurement.carrier, first.integrals
    whose = "" if alone else ", for the first"
    # Offset -> the sideband specified there, for this carrier.
    sidebands = {
        sideband.offset_hz: level
        for sideband in noise.sidebands
        if (level := noise.sideband_dBc_Hz(sideband.offset_hz, carrier.frequency_hz))
        is not None
    }
    axes.plot(
        list(sidebands),
        list(sidebands.values()),
        color=PLOT_ANALYZER_COLOR,
        linestyle="--",
        linewidth=PLOT_ANALYZER_WIDTH,
        zorder=PLOT_ANALYZER_ORDER,
        label=f"the analyzer's specified noise sidebands{whose}",
    )
    drawn = [point for run in runs for point in run.measurement.points]
    low_hz = 10.0 ** math.floor(math.log10(min(p.offset_hz for p in drawn)))
    high_hz = 10.0 ** math.ceil(math.log10(max(p.offset_hz for p in drawn)))
    # The plot's ends and each offset where the displayed noise steps:
    # where the specified does, where each frequency measured starts and
    # just after the last, against each decade's carrier, and where each
    # decade, of its own carrier, bandwidth and reference level, starts.
    tuned_hz = [least_hz for least_hz, _ in noise.displayed_noise_dBm]
    if noise.measured is not None:
        measured_hz = noise.measured.frequencies_hz
        tuned_hz += [*measured_hz, math.nextafter(measured_hz[-1], math.inf)]
    carriers_hz = {carrier.frequency_hz} | {
        decade.carrier.frequency_hz for decade in first.measurement.decades
    }
    starts_hz = [
        *(
            frequency_hz - carrier_hz
            for frequency_hz in tuned_hz
            for carrier_hz in carriers_hz
        ),
        *(decade.offset_hz for decade in first.measurement.decades),
    ]
    steps_hz = sorted(
        {low_hz, high_hz} | {at_hz for at_hz in starts_hz if low_hz < at_hz < high_hz}
    )
    attenuation_dB = first.measurement.attenuation_dB

    def displayed(offset_hz: float) -> float:
        decade = decade_of(first.measurement, offset_hz)
        against = carrier if decade is None else decade.carrier
        return noise.broadband_dBc_Hz(
            tuned_hz=against.frequency_hz + offset_hz,
            carrier_dBm=against.level_dBm,
            attenuation_dB=attenuation_dB,
            resolution_bandwidth_hz=(
                None if decade is None else decade.resolution_bandwidth_hz
            ),
            reference_level_dBm=None if decade is None else decade.reference_level_dBm,
        )

    displayed_text = (
        "specified displayed noise"
        if first.measured_noise is None
        else (
            "displayed noise measured"
            f" ({_plain(str(first.measured_noise))}), specified outside it"
        )
    )
    # The floor's line, dBc/Hz, which the plot's limits take in.
    floor_line: list[float] = []
    if floor is None:
        axes.plot(
            steps_hz,
            [displayed(offset_hz) for offset_hz in steps_hz],
            drawstyle="steps-post",
            label=(
                f"the analyzer's {displayed_text}, at {attenuation_dB} dB of"
                f" attenuation{whose}"
            ),
            color=PLOT_ANALYZER_COLOR,
            linestyle=":",
            linewidth=PLOT_ANALYZER_WIDTH,
            zorder=PLOT_ANALYZER_ORDER,
        )
    else:
        offsets_hz = [point.offset_hz for point in first.measurement.points]
        floor_at = [
            floor.levels.get((point.offset_hz, point.resolution_bandwidth_hz))
            for point in first.measurement.points
        ]
        floor_line = [
            displayed(at_hz) if at is None else at[0]
            for at_hz, at in zip(offsets_hz, floor_at, strict=True)
        ]
        axes.plot(
            offsets_hz,
            floor_line,
            label=(
                f"the analyzer's floor measured ({_plain(floor.source)}); where it"
                f" has no point, its {displayed_text},"
                f" at {attenuation_dB} dB of attenuation{whose}"
            ),
            color=PLOT_ANALYZER_COLOR,
            linestyle=":",
            linewidth=PLOT_ANALYZER_WIDTH,
            zorder=PLOT_ANALYZER_ORDER,
        )
        bounds = [
            (at_hz, at[0])
            for at_hz, at in zip(offsets_hz, floor_at, strict=True)
            if at is not None and at[1]
        ]
        if bounds:
            axes.plot(
                *zip(*bounds, strict=True),
                linestyle="none",
                marker=PLOT_BOUND_MARKER,
                markersize=PLOT_BOUND_SIZE,
                color=PLOT_ANALYZER_COLOR,
                zorder=PLOT_ANALYZER_ORDER,
                label="the analyzer's floor a bound, at or below it: clipped",
            )
    if alone and integrated is not None:
        axes.axvspan(integrated.low_hz, integrated.high_hz, color="C0", alpha=0.1)
        jitter_s = integrated.time_jitter_s(carrier.frequency_hz)
        notes = [
            f"{integrated.low_hz:g} to {integrated.high_hz:g} Hz:",
            f"noise/carrier {integrated.noise_to_carrier_dB:.1f} dB",
            f"phase jitter {integrated.phase_jitter_rad:.3g} rad rms",
            f"time jitter {si_text(jitter_s, 's')} rms",
            f"residual FM {integrated.residual_fm_hz:.3g} Hz rms",
        ]
        if integrated.spurs:
            without_s = integrated.time_jitter_without_spurs_s(carrier.frequency_hz)
            ratio = f"{integrated.noise_to_carrier_without_spurs_dB:.1f} dB"
            jitter = f"{integrated.phase_jitter_without_spurs_rad:.3g} rad"
            fm = f"{integrated.residual_fm_without_spurs_hz:.3g} Hz"
            notes += [
                f"without {_spurs_text(integrated.spurs)}:",
                f"{ratio}, {jitter},",
                f"{si_text(without_s, 's')}, {fm}",
            ]
        # Top right, where a run's noise, falling with the offset, is least.
        axes.text(
            0.98,
            0.97,
            "\n".join(notes),
            transform=axes.transAxes,
            horizontalalignment="right",
            verticalalignment="top",
            multialignment="left",
            bbox={"facecolor": "white", "edgecolor": "0.5"},
        )
    ranges = [run.integrals for run in runs if run.integrals is not None]
    if ranges and not alone:
        axes.axvspan(
            min(integrated.low_hz for integrated in ranges),
            max(integrated.high_hz for integrated in ranges),
            color="0.5",
            alpha=0.1,
        )
    levels = [p.analyzer_dBc_Hz for p in drawn] + floor_line
    levels += [p.noise_dBc_Hz for p in drawn if p.noise_dBc_Hz is not None]
    axes.set_ylim(
        math.floor(min(levels) / PLOT_STEP_DB) * PLOT_STEP_DB,
        math.ceil(max(levels) / PLOT_STEP_DB) * PLOT_STEP_DB,
    )
    axes.set_xscale("log")
    axes.set_xlim(low_hz, high_hz)
    axes.grid(visible=True, which="major", color="0.6")
    axes.grid(visible=True, which="minor", color="0.85")
    axes.set_xlabel("Offset from carrier (Hz)")
    axes.set_ylabel("Noise (dBc/Hz)")
    title = [PLOT_KIND]
    if alone:
        if first.label is not None:
            title.append(_plain(first.label))
        title.append(
            f"carrier {frequency_text(carrier.frequency_hz)},"
            f" {carrier.level_dBm:.1f} dBm; {first.instrument};"
            f" {first.when.isoformat(sep=' ', timespec='seconds')}"
        )
    elif len({run.instrument for run in runs}) == 1:
        title.append(first.instrument)
    axes.set_title("\n".join(title), fontsize="medium")
    handles, labels = axes.get_legend_handles_labels()
    figure.legend(
        handles,
        [_wrapped(label) for label in labels],
        loc="outside lower center",
        fontsize="small",
        ncols=PLOT_LEGEND_COLUMNS,
    )
    plots.save(figure, path, dpi=PLOT_DPI)


def _wrapped(label: str) -> str:
    """A legend entry, each of its lines wrapped at
    `PLOT_LEGEND_LINE_CHARACTERS`, between words only."""
    return "\n".join(
        textwrap.fill(
            line,
            PLOT_LEGEND_LINE_CHARACTERS,
            break_long_words=False,
            break_on_hyphens=False,
        )
        for line in label.splitlines()
    )
