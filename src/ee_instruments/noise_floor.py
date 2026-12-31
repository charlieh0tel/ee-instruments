"""A spectrum analyzer's own noise floor under a run of `phase_noise`: the
run's sweeps taken again with the analyzer's input terminated.

# Method

`measure()` resets the analyzer and takes each decade's sweeps again as
the run's file has them (`sweep()`): the span its traces were of, the
resolution and video bandwidths, the reference level, the detector, the
sweep time, the run's attenuation, and as many sweeps as the run took.  It
refuses a trace not of the run's span and number of points.  Each point of
the run is then of the same trace points of the floor's sweeps
(`phase_noise.bins()` of the run's trace), and its floor is their mean in
dB, corrected to 1 Hz as `phase_noise.reduce()` corrects the run's, against
the carrier the decade was against: so a point's floor and its reading are
alike in every way but the carrier.

A floor with a trace point it averages pinned at the display's bottom
edge, or their mean a few trace steps from it
(`AnalyzerNoise.clipped()`) is clipped, as `danl` takes a reading there:
it reads high.  It is kept as a bound, the floor at or below it
(`Point.bounded`).  An attenuation below `phase_noise.MIN_ATTENUATION_DB`
is refused if anything in the analyzer's band would be above
`phase_noise.max_mixer_dBm()`
at the mixer through it (`phase_noise.check_band()`).

# Use

`flag()` puts a floor in place of the displayed noise in a run's analyzer
noise: at each point the floor covers, the analyzer's own noise is the
greater of the floor and the specified noise sideband, and the point is
flagged `phase_noise.Flag.ANALYZER_NOISE` within
`phase_noise.ANALYZER_MARGIN_DB` of it, as `phase_noise.reduce()` flags
one; where that is a bound of the floor, `phase_noise.Flag.ANALYZER_BOUND`
too.  A reading itself never changes.  Where the floor has no point, the
run's analyzer noise stays as it was reduced with.

`noise_floor_file` writes a `Floor` as a JSON file and reads it back.
"""

import dataclasses
import math
import re
import statistics
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime

from ee_instruments import phase_noise
from ee_instruments.phase_noise import AnalyzerNoise, Decade, Run
from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    SpectrumAnalyzer,
    StartStop,
    Sweep,
    Trace,
)


@dataclass(frozen=True, kw_only=True)
class Point:
    """The floor at a point of the run."""

    # The run's point's, which together say which it is: a point at the end
    # of a decade has the offset of the next decade's first.
    offset_hz: float
    resolution_bandwidth_hz: float
    # The floor's sweeps' mean in dB over the point's trace points,
    # corrected to 1 Hz, against the carrier the decade was against.
    floor_dBc_Hz: float
    # Whether it is a bound, the floor at or below it: the trace points it
    # averages were clipped (`AnalyzerNoise.clipped()`).
    bounded: bool


@dataclass(frozen=True, kw_only=True)
class Floor:
    """A measurement with what made it: what `noise_floor_file` saves.
    Raises ValueError for no points, points not by rising offset, two of
    one offset and bandwidth, a floor that is not finite, or a SHA-256 not
    of the form."""

    when: datetime
    # The analyzer's model and options as it names them, its serial number
    # and its firmware's revision.
    identity: str
    serial_number: str
    firmware: str
    # The run's file's name, without its directory, when the run was
    # measured, and the SHA-256 of the file's bytes, in hex, which says
    # which run it is.
    run_file: str
    run_when: datetime
    run_sha256: str
    # By rising offset; a point at the end of a decade is before the next
    # decade's first, of its offset.
    points: tuple[Point, ...]

    def __post_init__(self) -> None:
        if not re.fullmatch(phase_noise.SHA256_PATTERN, self.run_sha256):
            raise ValueError(f"{self.run_sha256!r} is not a SHA-256 in hex")
        if not self.points:
            raise ValueError("a floor has a point")
        for point in self.points:
            if not math.isfinite(point.floor_dBc_Hz):
                raise ValueError(f"the floor at {point.offset_hz} Hz is not finite")
        for before, point in zip(self.points, self.points[1:], strict=False):
            if not before.offset_hz <= point.offset_hz:
                raise ValueError(
                    f"a point at {point.offset_hz} Hz after {before.offset_hz} Hz:"
                    " not by rising offset"
                )
        if len(self.levels()) != len(self.points):
            raise ValueError("two points of one offset and bandwidth")

    def levels(self) -> dict[tuple[float, float], Point]:
        """Each point, by its offset and resolution bandwidth."""
        return {
            (point.offset_hz, point.resolution_bandwidth_hz): point
            for point in self.points
        }

    def plotted(self, file: str) -> phase_noise.PlottedFloor:
        """This, read from a file of the name given, as
        `phase_noise.plot()` draws it."""
        return phase_noise.PlottedFloor(
            source=f"{file}, {self.when.isoformat(sep=' ')}",
            levels={
                at: (point.floor_dBc_Hz, point.bounded)
                for at, point in self.levels().items()
            },
        )

    def stale(self) -> bool:
        """Whether this and its run were measured more than
        `phase_noise.MAX_AGE` apart: warned of, and used still."""
        return phase_noise.stale(self.when, self.run_when)


def sweep(decade: Decade, attenuation_dB: int) -> Sweep:
    """A decade's sweep as the run took it."""
    first = decade.traces[0]
    return Sweep(
        frequency=StartStop(start_hz=first.start_hz, stop_hz=first.stop_hz),
        reference_level_dBm=decade.reference_level_dBm,
        detector=decade.detector,
        attenuation_dB=attenuation_dB,
        resolution_bandwidth_hz=decade.resolution_bandwidth_hz,
        video_bandwidth_hz=decade.video_bandwidth_hz,
        # An SSA3000X Plus answers 0 s of an FFT sweep, whose time is not set.
        sweep_time_s=decade.sweep_time_s or None,
    )


def check(analyzer: SpectrumAnalyzer, run: Run) -> None:
    """Raises ValueError for a run without its decades' traces, or one the
    analyzer could not sweep again."""
    measurement = run.measurement
    if not measurement.decades:
        raise ValueError("the run's file has no decades' traces to sweep again")
    for decade in measurement.decades:
        if not decade.traces:
            raise ValueError(f"the decade from {decade.offset_hz:g} Hz has no traces")
        analyzer.check_sweep(sweep(decade, measurement.attenuation_dB))


def reduce(
    decade: Decade,
    floor: Sequence[Trace],
    *,
    noise: AnalyzerNoise,
    points_per_decade: int,
) -> list[Point]:
    """The floor at each point of a decade of the run, of the floor's
    sweeps' traces.  Raises ValueError for a trace not in dBm or not of the
    run's span and number of points.  A floor with a trace point it
    averages pinned at the display's bottom edge is a bound."""
    run_trace = decade.trace
    for trace in floor:
        if trace.unit is not AmplitudeUnit.DBM:
            raise ValueError(f"the trace is in {trace.unit}, not dBm")
        shape = (trace.start_hz, trace.stop_hz, len(trace.amplitudes))
        expected = (run_trace.start_hz, run_trace.stop_hz, len(run_trace.amplitudes))
        if shape != expected:
            raise ValueError(
                f"a trace from {shape[0]} to {shape[1]} Hz of {shape[2]} points,"
                f" not the run's from {expected[0]} to {expected[1]} Hz of"
                f" {expected[2]}"
            )
    carrier = decade.carrier
    bandwidth_hz = decade.resolution_bandwidth_hz
    correction = noise.correction_dB(bandwidth_hz) - carrier.level_dBm
    points = []
    for found in phase_noise.bins(
        run_trace,
        carrier=carrier,
        decade_hz=decade.offset_hz,
        bandwidth_hz=bandwidth_hz,
        noise=noise,
        points_per_decade=points_per_decade,
    ):
        samples = [
            trace.amplitudes[at]
            for trace in floor
            for at in found.averaged or found.members
        ]
        points.append(
            Point(
                offset_hz=found.offset_hz,
                resolution_bandwidth_hz=bandwidth_hz,
                floor_dBc_Hz=statistics.fmean(samples) + correction,
                bounded=noise.clipped(samples, decade.reference_level_dBm),
            )
        )
    return points


def measure(
    analyzer: SpectrumAnalyzer, noise: AnalyzerNoise, run: Run
) -> Iterator[Point]:
    """Preset the analyzer and take the run's sweeps again, its input
    terminated, yielding the floor at each point of the run a decade at a
    time; the analyzer is left as the last sweep set it, in single sweep.
    Raises ValueError, before anything is sent, for what `check()` refuses;
    after the reset, before a sweep is set, for an attenuation below
    `phase_noise.MIN_ATTENUATION_DB` that `phase_noise.check_band()`
    refuses; and for what `reduce()` refuses."""
    check(analyzer, run)
    measurement = run.measurement
    attenuation_dB = measurement.attenuation_dB
    analyzer.reset()
    if attenuation_dB < phase_noise.MIN_ATTENUATION_DB:
        phase_noise.check_band(analyzer, attenuation_dB)
    for decade in measurement.decades:
        phase_noise.take(analyzer, sweep(decade, attenuation_dB))
        traces = [analyzer.trace()]
        for _ in decade.traces[1:]:
            analyzer.take_sweep()
            traces.append(analyzer.trace())
        yield from reduce(
            decade,
            traces,
            noise=noise,
            points_per_decade=run.settings.points_per_decade,
        )


def flag(run: Run, floor: Floor, noise: AnalyzerNoise) -> tuple[Run, list[float]]:
    """A run with its analyzer noise of the floor where the floor has the
    point, and the offsets of the points it has not.  Only each point's
    analyzer noise, `Flag.ANALYZER_NOISE` and `Flag.ANALYZER_BOUND` change."""
    floors = floor.levels()
    measurement = run.measurement
    points, uncovered = [], []
    for point in measurement.points:
        floor_point = floors.get((point.offset_hz, point.resolution_bandwidth_hz))
        if floor_point is None or not measurement.decades:
            uncovered.append(point.offset_hz)
            points.append(point)
            continue
        decade = phase_noise.decade_of_point(measurement, point)
        sideband = noise.sideband_dBc_Hz(point.offset_hz, decade.carrier.frequency_hz)
        own, bounded = phase_noise.own_noise(
            sideband, floor_point.floor_dBc_Hz, bounded=floor_point.bounded
        )
        flags = point.flags - phase_noise.ANALYZER_FLAGS
        flags |= phase_noise.analyzer_flags(point.noise_dBc_Hz, own, bounded=bounded)
        points.append(dataclasses.replace(point, analyzer_dBc_Hz=own, flags=flags))
    flagged = dataclasses.replace(measurement, points=tuple(points))
    return dataclasses.replace(run, measurement=flagged), uncovered
