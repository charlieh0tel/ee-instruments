"""The spectrum analyzers' noise verbs, defined once, here.

    COMMAND ... measure-phase-noise FILE --carrier HZ ...
    COMMAND ... plot-phase-noise FILE... PLOT ...
    COMMAND ... measure-floor RUN OUT
    COMMAND ... measure-danl FILE ...
    COMMAND ... plot-danl FILE PICTURE ...

`add_verbs()` adds them to the command of an analyzer whose noise is known, a
`NoiseInstrument`.  A verb has an `act`, what it does with the analyzer once
open, and most a `check`, what they refuse before it is opened; the `plot-`
verbs have an `offline` alone, and open none.

`measure-phase-noise` is `phase_noise.measure()`, `measure-floor`
`noise_floor.measure()` and `measure-danl` `danl.measure()`; each writes a
JSON file, never over a file there.  Settings refused leave the analyzer as
it was; after a measurement, also one that failed or was interrupted, it is
reset (`_reset_after()`), not to be left at 0 dB.
"""

import argparse
import contextlib
import dataclasses
import functools
import hashlib
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Generic, TypeVar

import pyvisa

from ee_instruments import (
    danl,
    danl_file,
    noise_floor,
    noise_floor_file,
    phase_noise,
    phase_noise_file,
)
from ee_instruments.output_files import check_apart, write_new
from ee_instruments.phase_noise import AnalyzerNoise, MeasuredNoise
from ee_instruments.scpi import InstrumentError
from ee_instruments.spectrum_analyzer import SpectrumAnalyzer
from ee_instruments.units import numbers, si_number, si_numbers

# The analyzer the verbs are of.
A = TypeVar("A", bound=SpectrumAnalyzer)
# What a file is read as.
V = TypeVar("V")

# Before a printed level that is a bound, the noise at or below it.
BOUND_MARK = "<="
# The greatest offset measure-phase-noise measures unless told.
DEFAULT_MAX_OFFSET_HZ = 1e6


@dataclass(frozen=True, kw_only=True)
class Described:
    """Which analyzer it is, as a measurement's file has it."""

    # The model, and after a comma its options.
    identity: str
    serial_number: str
    firmware: str


@dataclass(frozen=True, kw_only=True)
class NoiseInstrument(Generic[A]):
    """What the noise verbs need of a command's analyzer."""

    # Its limits, for the verbs' help.
    model: type[A]
    # Asks an open analyzer which it is.  Raises ValueError for one whose
    # noise is not known; nothing is set.
    describe: Callable[[A], Described]
    # The noise specified of the analyzer of an identity and a serial
    # number, as a file has them.  Raises ValueError for one not known.
    own_noise: Callable[[str, str], AnalyzerNoise]


@contextlib.contextmanager
def _reset_after(analyzer: SpectrumAnalyzer) -> Iterator[None]:
    """Reset the analyzer after the block, whether it ends, fails or is
    interrupted, so that it is not left as a measurement set it (at 0 dB,
    the mixer unguarded).  After a block that failed, a reset that fails
    too is printed to stderr and the block's error raised."""
    try:
        yield
    except BaseException:
        try:
            analyzer.reset()
        except (InstrumentError, pyvisa.errors.Error, OSError) as error:
            print(f"preset after the failure failed too: {error}", file=sys.stderr)
        raise
    analyzer.reset()


def _checkphasenoise(args: argparse.Namespace) -> None:
    """Refuse, before the analyzer is opened, a run's file there already,
    offsets and integration limits that are none, an output that is the
    DANL file or another output, and a plot that could not be written;
    without matplotlib that ends the command with its message."""
    check_apart([args.file, args.csv, args.plot], [args.danl])
    if args.file.exists():
        raise FileExistsError(f"{args.file}: there already, not written over")
    phase_noise.decades(min_offset_hz=args.min_offset, max_offset_hz=args.max_offset)
    if args.label is not None:
        phase_noise.check_label(args.label)
    if args.integrate is not None:
        low_hz, high_hz = args.integrate
        if not args.min_offset <= low_hz < high_hz <= args.max_offset:
            raise ValueError(
                f"integration from {low_hz} to {high_hz} Hz not rising within the"
                " offsets measured"
            )
    if args.plot is not None:
        phase_noise.check_plot(args.plot)
    args.measured = None if args.danl is None else _read_danl(args.danl)


def _read(file: Path, parse: Callable[[str], V]) -> tuple[V, str]:
    """A file's text, ASCII, as `parse` reads it, its refusal named with
    the file, and the SHA-256 of its bytes, in hex: which file it is,
    edited or not."""
    data = file.read_bytes()
    try:
        return parse(data.decode("ascii")), hashlib.sha256(data).hexdigest()
    except (UnicodeDecodeError, ValueError) as error:
        raise ValueError(f"{file}: {error}") from error


def _read_danl(file: Path) -> tuple[danl.Danl, MeasuredNoise]:
    """A DANL file, and what says which it is."""
    measured, sha256 = _read(file, danl_file.parse)
    return measured, MeasuredNoise(file=file.name, when=measured.when, sha256=sha256)


def _check_serial(file: Path, of: str, serial_number: str) -> None:
    """Raises ValueError for a file of another analyzer than the serial
    number's."""
    if of != serial_number:
        raise ValueError(f"{file}: of serial number {of}, not {serial_number}")


def _analyzer_noise(
    specified: AnalyzerNoise,
    serial_number: str,
    read: tuple[danl.Danl, MeasuredNoise] | None,
    run_when: datetime,
) -> tuple[AnalyzerNoise, MeasuredNoise | None]:
    """The specified noise of a serial number, and with a DANL file, as
    `_read_danl()` read it, its displayed noise as measured, and what says
    so; a file measured more than `phase_noise.MAX_AGE` from the run is
    warned of on stderr.  Raises ValueError for a file of another serial
    number."""
    if read is None:
        return specified, None
    measured, which = read
    if measured.serial_number != serial_number:
        raise ValueError(
            f"{which.file}: of serial number {measured.serial_number}, not"
            f" {serial_number}"
        )
    if which.stale(run_when):
        print(
            f"warning: {which.file}: measured {which.when.isoformat(sep=' ')}, more"
            f" than {phase_noise.MAX_AGE.days} days from the run's"
            f" {run_when.isoformat(sep=' ')}: used still",
            file=sys.stderr,
        )
    return danl.analyzer_noise(specified, measured), which


def _warn_uncovered(
    measured: danl.Danl | None, measurement: phase_noise.PhaseNoise
) -> None:
    """Warn on stderr of each decade tuned, through a resolution bandwidth
    or at a reference level at the mixer, outside a DANL file's, where the
    specified displayed noise is taken."""
    if measured is None:
        return
    first, last = measured.points[0], measured.points[-1]
    highest = danl.mixer_levels_dBm(measured)[-1]
    for decade in measurement.decades:
        low_hz = decade.carrier.frequency_hz + decade.offset_hz
        high_hz = low_hz + decade.offset_hz * (phase_noise.DECADE - 1)
        level = decade.reference_level_dBm
        mixer = phase_noise.mixer_level_dBm(level, measurement.attenuation_dB)
        bandwidth_hz = decade.resolution_bandwidth_hz
        if not danl.covers(
            measured,
            low_hz=low_hz,
            high_hz=high_hz,
            resolution_bandwidth_hz=bandwidth_hz,
            mixer_level_dBm=mixer,
        ):
            bandwidths = ",".join(
                f"{measured_hz:g}"
                for measured_hz in measured.settings.resolution_bandwidths_hz
            )
            print(
                f"warning: the decade from {decade.offset_hz:g} Hz, tuned to"
                f" {low_hz:.1f} to {high_hz:.1f} Hz through {bandwidth_hz:g} Hz"
                f" at a reference level of {level:g} dBm, {mixer:g} dBm at the"
                f" mixer, is not all within the displayed noise measured from"
                f" {first.frequency_hz:g} to {last.frequency_hz:g} Hz through"
                f" {bandwidths} Hz at up to {highest:g} dBm at the mixer: the"
                " specified is taken outside it, and above its levels the"
                " greater of the specified and its highest's",
                file=sys.stderr,
            )


def _now() -> datetime:
    """The time now, in the local zone, to the second, as a file has it."""
    return datetime.now().astimezone().replace(microsecond=0)


def _measurephasenoise(
    instrument: NoiseInstrument[A], analyzer: A, args: argparse.Namespace
) -> None:
    """Measure; print the carrier, how many points carry each flag, each
    spur, the cross-checks and the integrals asked for; write the run as JSON, and
    the CSV and the plot asked for.  Integrals the points measured do not
    allow raise ValueError after the run is written, without them.  With
    --danl, the analyzer's displayed noise is the file's, refused unless of
    this analyzer."""
    described = instrument.describe(analyzer)
    when = _now()
    noise, measured_noise = _analyzer_noise(
        instrument.own_noise(described.identity, described.serial_number),
        described.serial_number,
        args.measured,
        when,
    )
    settings = phase_noise.Settings(
        carrier_hz=args.carrier,
        min_offset_hz=args.min_offset,
        max_offset_hz=args.max_offset,
        points_per_decade=args.points_per_decade,
        carrier_offscreen_dB=args.carrier_offscreen,
        attenuation_dB=args.attenuation,
        cross_check=args.cross_check,
    )
    # Before the block that presets: settings refused change nothing.
    phase_noise.check(
        analyzer,
        noise,
        carrier_hz=settings.carrier_hz,
        min_offset_hz=settings.min_offset_hz,
        max_offset_hz=settings.max_offset_hz,
        points_per_decade=settings.points_per_decade,
        carrier_offscreen_dB=settings.carrier_offscreen_dB,
        attenuation_dB=settings.attenuation_dB,
    )
    with _reset_after(analyzer):
        measurement = phase_noise.measure(
            analyzer,
            noise,
            carrier_hz=settings.carrier_hz,
            min_offset_hz=settings.min_offset_hz,
            max_offset_hz=settings.max_offset_hz,
            points_per_decade=settings.points_per_decade,
            carrier_offscreen_dB=settings.carrier_offscreen_dB,
            attenuation_dB=settings.attenuation_dB,
            cross_check_marker=settings.cross_check,
        )
    carrier = measurement.carrier
    print(
        f"carrier {carrier.frequency_hz:.1f} Hz {carrier.level_dBm} dBm,"
        f" attenuation {measurement.attenuation_dB} dB"
    )
    if measured_noise is not None:
        print(f"the analyzer's displayed noise: {_noise_text(measured_noise)}")
        _warn_uncovered(args.measured[0], measurement)
    if measurement.attenuation_dB != 0:
        print(
            f"warning: {measurement.attenuation_dB} dB of attenuation, not 0:"
            f" the analyzer's own noise is {measurement.attenuation_dB} dB higher"
            " against the carrier; "
            + (
                f"--attenuation 0 puts it at {carrier.level_dBm} dBm at the mixer"
                if carrier.level_dBm <= phase_noise.max_mixer_dBm(analyzer)
                else "the carrier is too strong for 0 dB"
            ),
            file=sys.stderr,
        )
    low_dBm, high_dBm = phase_noise.OPTIMUM_CARRIER_DBM
    if not low_dBm <= carrier.level_dBm <= high_dBm:
        print(f"carrier not from {low_dBm:g} to {high_dBm:g} dBm, the optimum")
    flagged = Counter(flag for point in measurement.points for flag in point.flags)
    for flag in sorted(flagged):
        print(f"{flag}: {flagged[flag]} of {len(measurement.points)} points")
    for spur in measurement.spurs:
        print(
            f"spur at {spur.offset_hz:.1f} Hz: {spur.level_dBc:.1f} dBc,"
            f" in a {spur.resolution_bandwidth_hz:g} Hz bandwidth"
        )
    for check in measurement.cross_checks:
        print(
            f"cross-check at {check.offset_hz:.1f} Hz,"
            f" {check.resolution_bandwidth_hz:g} Hz bandwidth:"
            f" {check.noise_dBc_Hz:.2f} dBc/Hz, noise marker"
            f" {check.marker_dBc_Hz:.2f}, difference {check.difference_dB:+.2f} dB"
        )
    integrated = None
    # Why the integrals asked for were not made, once the run is written.
    not_integrated: ValueError | None = None
    if args.integrate is not None:
        low_hz, high_hz = args.integrate
        try:
            integrated = phase_noise.integrals(
                measurement.points,
                low_hz=low_hz,
                high_hz=high_hz,
                spurs=measurement.spurs,
            )
        except ValueError as error:
            # The points measured with a noise value span none of the
            # limits: the run is what there is, and is kept.
            not_integrated = error
        else:
            print(
                phase_noise.integrals_text(integrated, carrier_hz=carrier.frequency_hz)
            )
    run = phase_noise.Run(
        when=when,
        identity=described.identity,
        serial_number=described.serial_number,
        firmware=described.firmware,
        settings=settings,
        measurement=measurement,
        integrals=integrated,
        label=args.label,
        measured_noise=measured_noise,
    )
    text = phase_noise_file.as_json(run)
    write_new(args.file, text.encode("ascii"))
    if args.csv is not None:
        args.csv.write_text(phase_noise.as_csv(measurement), encoding="ascii")
    if args.plot is not None:
        phase_noise.plot([run], args.plot, noise=noise)
    if not_integrated is not None:
        raise ValueError(
            f"not integrated: {not_integrated}; the run is in {args.file},"
            " without integrals"
        )


def _noise_text(measured_noise: MeasuredNoise | None) -> str:
    """Which displayed noise the analyzer's own noise is of."""
    return "specified" if measured_noise is None else f"measured, {measured_noise}"


def _plotphasenoise(instrument: NoiseInstrument[A], args: argparse.Namespace) -> None:
    """Draw saved runs, each with the label given for it and integrated
    between the offsets given, which prints its integrals; no analyzer is
    opened.  The analyzer's displayed noise is the --danl file's, refused
    unless of each run's analyzer, or else the specified; a run whose file
    has the other is flagged again with it (`phase_noise.reflag()`), which
    stderr says.  A --floor file, refused unless of one of the runs, by
    the SHA-256 of its file, and its analyzer, flags that run's points
    against its floor in place of the displayed noise (`noise_floor.flag()`);
    stderr says so, and of a floor measured more than `phase_noise.MAX_AGE`
    from its run or without each of its points.  Two floors of a run are
    refused."""
    *files, picture = args.files
    if not files:
        raise ValueError("give a run's file, or several, then the plot's")
    check_apart([picture], [*files, args.danl, *(args.floor or ())])
    measured = None if args.danl is None else _read_danl(args.danl)
    floors = {path: _read(path, noise_floor_file.parse)[0] for path in args.floor or ()}
    phase_noise.check_plot(picture)
    labels = args.label or [None] * len(files)
    if len(labels) != len(files):
        raise ValueError(f"{len(labels)} labels for {len(files)} runs")
    for label in filter(None, labels):
        phase_noise.check_label(label)
    runs: list[phase_noise.Run] = []
    # The first run's floor, which the plot draws.
    plotted = None
    # The floors of a run plotted.
    used: set[Path] = set()
    for file, label in zip(files, labels, strict=True):
        run, sha256 = _read(file, phase_noise_file.parse)
        noise, measured_noise = _analyzer_noise(
            instrument.own_noise(run.identity, run.serial_number),
            run.serial_number,
            measured,
            run.when,
        )
        if run.measured_noise != measured_noise:
            print(
                f"{file}: flagged again with the displayed noise"
                f" {_noise_text(measured_noise)}, in place of"
                f" {_noise_text(run.measured_noise)}",
                file=sys.stderr,
            )
            try:
                run = phase_noise.reflag(run, noise)
            except ValueError as error:
                raise ValueError(f"{file}: {error}") from error
            run = dataclasses.replace(run, measured_noise=measured_noise)
        _warn_uncovered(None if measured is None else measured[0], run.measurement)
        found = [path for path, floor in floors.items() if floor.run_sha256 == sha256]
        if len(found) > 1:
            raise ValueError(f"{found[1]}: of the run {file}, as {found[0]} is")
        for path in found:
            floor = floors[path]
            _check_serial(path, floor.serial_number, run.serial_number)
            run = _floored(run, path, floor, noise, measured_noise)
            if not runs:
                plotted = floor.plotted(path.name)
            used.add(path)
        if label is not None:
            run = dataclasses.replace(run, label=label)
        if args.integrate is not None:
            low_hz, high_hz = args.integrate
            try:
                integrated = phase_noise.integrals(
                    run.measurement.points,
                    low_hz=low_hz,
                    high_hz=high_hz,
                    spurs=run.measurement.spurs,
                )
            except ValueError as error:
                raise ValueError(f"{file}: {error}") from error
            carrier_hz = run.measurement.carrier.frequency_hz
            text = phase_noise.integrals_text(integrated, carrier_hz=carrier_hz)
            print(f"{file}: {text}")
            run = dataclasses.replace(run, integrals=integrated)
        runs.append(run)
    for path, floor in floors.items():
        if path in used:
            continue
        raise ValueError(
            f"{path}: of the run {floor.run_file}, {floor.run_when.isoformat()},"
            " not one of those plotted"
        )
    first = runs[0]
    noise, _ = _analyzer_noise(
        instrument.own_noise(first.identity, first.serial_number),
        first.serial_number,
        measured,
        first.when,
    )
    phase_noise.plot(runs, picture, noise=noise, floor=plotted)


def _floored(
    run: phase_noise.Run,
    path: Path,
    floor: noise_floor.Floor,
    noise: AnalyzerNoise,
    measured_noise: MeasuredNoise | None,
) -> phase_noise.Run:
    """A run flagged against a floor of it, which stderr says, with a
    warning of a stale floor and of the points it has not."""
    print(
        f"{floor.run_file}: the analyzer's noise is the floor {path} measured"
        f" {floor.when.isoformat(sep=' ')}",
        file=sys.stderr,
    )
    if floor.stale():
        print(
            f"warning: {path}: measured {floor.when.isoformat(sep=' ')}, more than"
            f" {phase_noise.MAX_AGE.days} days from its run's"
            f" {floor.run_when.isoformat(sep=' ')}: used still",
            file=sys.stderr,
        )
    flagged, uncovered = noise_floor.flag(run, floor, noise)
    if uncovered:
        print(
            f"warning: {path}: no floor at {len(uncovered)} of the run's points,"
            f" offsets {min(uncovered):g} to {max(uncovered):g} Hz: the displayed"
            f" noise {_noise_text(measured_noise)} is taken there",
            file=sys.stderr,
        )
    return flagged


def _plotdanl(instrument: NoiseInstrument[A], args: argparse.Namespace) -> None:
    """Draw a saved measurement, with the specified displayed noise of its
    analyzer, by its serial number; no analyzer is opened."""
    check_apart([args.picture], [args.file])
    phase_noise.check_plot(args.picture)
    measured, _ = _read_danl(args.file)
    danl.plot(
        measured,
        args.picture,
        noise=instrument.own_noise(measured.identity, measured.serial_number),
        reference_level_dBm=args.reference_level,
    )


def _checkdanl(args: argparse.Namespace) -> None:
    """Refuse, before the analyzer is opened, a file there already.  The
    grid is checked once the analyzer is open, before anything is set
    (`danl.check()`): without --rbws its bandwidths are of the analyzer's
    noise, by its serial number."""
    if args.file.exists():
        raise FileExistsError(f"{args.file}: there already, not written over")


def _checkfloor(args: argparse.Namespace) -> None:
    """Refuse, before the analyzer is opened, a file there already and a
    run's file not of the form."""
    if args.out.exists():
        raise FileExistsError(f"{args.out}: there already, not written over")
    args.measured_run, args.run_sha256 = _read(args.run, phase_noise_file.parse)


def _measurefloor(
    instrument: NoiseInstrument[A], analyzer: A, args: argparse.Namespace
) -> None:
    """Measure the floor under a run, refused unless of its analyzer, print
    each point beside the run's reading as it is read, and write the
    measurement as JSON."""
    run = args.measured_run
    described = instrument.describe(analyzer)
    _check_serial(args.run, run.serial_number, described.serial_number)
    when = _now().astimezone(UTC)
    readings = {
        (point.offset_hz, point.resolution_bandwidth_hz): point.noise_dBc_Hz
        for point in run.measurement.points
    }
    specified = instrument.own_noise(described.identity, described.serial_number)
    print("offset: floor, the run's reading, dBc/Hz")
    points = []
    # Before the block that presets: a run refused changes nothing.
    noise_floor.check(analyzer, run)
    with _reset_after(analyzer):
        for point in noise_floor.measure(analyzer, specified, run):
            reading = readings.get((point.offset_hz, point.resolution_bandwidth_hz))
            text = "none" if reading is None else f"{reading:.2f}"
            mark = BOUND_MARK if point.bounded else ""
            print(f"{point.offset_hz:.1f} Hz: {mark}{point.floor_dBc_Hz:.2f}, {text}")
            points.append(point)
    floor = noise_floor.Floor(
        when=when,
        identity=described.identity,
        serial_number=described.serial_number,
        firmware=described.firmware,
        run_file=args.run.name,
        run_when=run.when,
        run_sha256=args.run_sha256,
        points=tuple(points),
    )
    text = noise_floor_file.as_json(floor)
    write_new(args.out, text.encode("ascii"))


def _measuredanl(
    instrument: NoiseInstrument[A], analyzer: A, args: argparse.Namespace
) -> None:
    """Measure the displayed noise, print each point beside the
    specification's as it is read, and write the measurement as JSON."""
    described = instrument.describe(analyzer)
    when = _now().astimezone(UTC)
    specified = instrument.own_noise(described.identity, described.serial_number)
    bandwidths = tuple(
        sorted(set(args.rbws or danl.decade_bandwidths_hz(analyzer, specified)))
    )
    widest = bandwidths[-1]
    settings = danl.Settings(
        start_hz=danl.least_start_hz(bandwidths) if args.start is None else args.start,
        stop_hz=(
            danl.highest_hz(analyzer, resolution_bandwidth_hz=widest)
            if args.stop is None
            else args.stop
        ),
        points_per_decade=args.points_per_decade,
        resolution_bandwidths_hz=bandwidths,
        reference_levels_dBm=tuple(
            sorted(
                set(
                    args.reference_levels
                    or danl.default_reference_levels_dBm(
                        analyzer, attenuation_dB=args.attenuation
                    )
                )
            )
        ),
        attenuation_dB=args.attenuation,
    )
    levels = " ".join(f"{level:g}" for level in settings.reference_levels_dBm)
    # Before the block that presets: settings refused change nothing.
    danl.check(analyzer, settings)
    # Raises ValueError for a start below what is specified.
    specified.displayed_dBm_Hz(settings.start_hz)
    print(f"dBm/Hz at reference levels {levels} dBm")
    with _reset_after(analyzer):
        points = list(
            _printed(danl.measure(analyzer, specified, settings), settings, specified)
        )
    measured = danl.Danl(
        when=when,
        identity=described.identity,
        serial_number=described.serial_number,
        firmware=described.firmware,
        settings=settings,
        points=tuple(points),
    )
    text = danl_file.as_json(measured)
    write_new(args.file, text.encode("ascii"))


def _printed(
    points: Iterable[danl.Point], settings: danl.Settings, specified: AnalyzerNoise
) -> Iterator[danl.Point]:
    """Each point, printed as it is read, beside the specification's."""
    for point in points:
        for bandwidth_hz, row, bounds, residuals in zip(
            settings.resolution_bandwidths_hz,
            point.noise_dBm_Hz,
            point.bounded,
            point.residual,
            strict=True,
        ):
            readings = " ".join(
                f"{BOUND_MARK if bounded or residual else ''}{level:.2f}"
                for level, bounded, residual in zip(row, bounds, residuals, strict=True)
            )
            print(
                f"{point.frequency_hz:.1f} Hz, {bandwidth_hz:g} Hz RBW: {readings},"
                f" specified {specified.displayed_dBm_Hz(point.frequency_hz):.2f}"
            )
        yield point


def _danl_argument(verb: argparse.ArgumentParser) -> None:
    verb.add_argument(
        "--danl",
        type=Path,
        metavar="FILE",
        help="the analyzer's displayed noise as measure-danl measured it, of"
        " the same serial number, in place of the specified, which is taken"
        " outside its frequencies, bandwidths and reference levels",
    )


# argparse's own name for what add_subparsers() returns.
def add_verbs(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    instrument: NoiseInstrument[A],
) -> None:
    """Add the noise verbs to a command's verbs."""
    highest_mixer = phase_noise.max_mixer_dBm(instrument.model)
    levels = danl.default_reference_levels_dBm(
        instrument.model, attenuation_dB=danl.DEFAULT_ATTENUATION_DB
    )
    verb = verbs.add_parser(
        "measure-phase-noise",
        help="preset, measure a carrier's single-sideband noise against offset"
        " and write the run as JSON",
    )
    verb.add_argument("file", type=Path, help="the run, JSON; not written over")
    verb.add_argument("--csv", type=Path, metavar="FILE", help="the points as CSV too")
    verb.add_argument(
        "--label",
        metavar="TEXT",
        help="what is measured, a line of text: saved with the run, and in"
        " its plot's title and legend",
    )
    verb.add_argument(
        "--carrier",
        type=si_number,
        required=True,
        metavar="HZ",
        help="within half the widest search span,"
        f" {phase_noise.SEARCH_SPANS_HZ[0] / 2:g} Hz",
    )
    verb.add_argument(
        "--min-offset",
        type=si_number,
        default=phase_noise.MIN_OFFSET_HZ,
        metavar="HZ",
        help="a power of ten (default %(default)g)",
    )
    verb.add_argument(
        "--max-offset",
        type=si_number,
        default=DEFAULT_MAX_OFFSET_HZ,
        metavar="HZ",
        help="a power of ten (default %(default)g)",
    )
    verb.add_argument(
        "--points-per-decade",
        type=int,
        default=phase_noise.POINTS_PER_DECADE,
        metavar="N",
        help="default %(default)s",
    )
    verb.add_argument(
        "--carrier-offscreen",
        type=float,
        default=phase_noise.CARRIER_OFFSCREEN_DB,
        metavar="DB",
        help="the reference level below the carrier (default %(default)g)",
    )
    verb.add_argument(
        "--attenuation",
        type=int,
        metavar="DB",
        help="default: the least that keeps the carrier at"
        f" {highest_mixer:g} dBm or less at the mixer; one that"
        " does not is refused, and below"
        f" {phase_noise.MIN_ATTENUATION_DB} dB one that puts anything in the"
        " band above that",
    )
    verb.add_argument(
        "--integrate",
        type=si_number,
        nargs=2,
        metavar=("LOW_HZ", "HIGH_HZ"),
        help="print the noise/carrier ratio, phase jitter and residual FM"
        " between two offsets",
    )
    verb.add_argument(
        "--cross-check",
        action="store_true",
        help="read the analyzer's noise marker in each decade too, and print it"
        " beside this command's figure for the same trace points",
    )
    verb.add_argument(
        "--plot",
        type=Path,
        metavar="FILE",
        help="draw the result too, a .png or .svg (needs the plot extra)",
    )
    _danl_argument(verb)
    verb.set_defaults(
        act=functools.partial(_measurephasenoise, instrument), check=_checkphasenoise
    )
    verb = verbs.add_parser(
        "plot-phase-noise",
        help="draw runs measure-phase-noise saved, one over another, as a .png"
        " or .svg (needs the plot extra); the analyzer is not opened",
    )
    verb.add_argument(
        "files",
        nargs="+",
        type=Path,
        metavar="FILE",
        help="each run's JSON file, then the plot's file",
    )
    verb.add_argument(
        "--label",
        action="append",
        metavar="TEXT",
        help="a label for a run in place of its file's: once for each run, in"
        " the files' order",
    )
    verb.add_argument(
        "--integrate",
        type=si_number,
        nargs=2,
        metavar=("LOW_HZ", "HIGH_HZ"),
        help="integrate each run between two offsets in place of what its file"
        " has: print the noise/carrier ratio, jitter and residual FM, and"
        " draw them",
    )
    _danl_argument(verb)
    verb.add_argument(
        "--floor",
        type=Path,
        action="append",
        metavar="FILE",
        help="the analyzer's floor under a run as measure-floor measured it,"
        " what that run's points are flagged against in place of the displayed"
        " noise; once for each run it is given for",
    )
    verb.set_defaults(offline=functools.partial(_plotphasenoise, instrument))
    verb = verbs.add_parser(
        "measure-floor",
        help="preset, take a run's sweeps again with the input terminated,"
        " print the floor at each of its points beside its reading and write"
        " it as JSON",
    )
    verb.add_argument("run", type=Path, help="the run's JSON file")
    verb.add_argument("out", type=Path, help="the floor, JSON; not written over")
    verb.set_defaults(
        act=functools.partial(_measurefloor, instrument), check=_checkfloor
    )
    verb = verbs.add_parser(
        "measure-danl",
        help="preset, measure the displayed average noise level, the input"
        " terminated, by the noise marker at each frequency of a grid, through"
        " each resolution bandwidth and at each reference level, print"
        " it beside the specification's and write it as JSON",
    )
    verb.add_argument("file", type=Path, help="the measurement, JSON; not written over")
    verb.add_argument(
        "--start",
        type=si_number,
        metavar="HZ",
        help=f"default {danl.DEFAULT_START_HZ:g}, or a span of the widest"
        " bandwidth if that is more",
    )
    verb.add_argument(
        "--stop",
        type=si_number,
        metavar="HZ",
        help="default: the analyzer's highest frequency less half the widest span",
    )
    verb.add_argument(
        "--points-per-decade",
        type=int,
        default=danl.DEFAULT_POINTS_PER_DECADE,
        metavar="N",
        help="default %(default)s",
    )
    verb.add_argument(
        "--rbws",
        type=si_numbers,
        metavar="HZ,...",
        help="each frequency is measured through each, in a span"
        f" {danl.SPAN_PER_RESOLUTION_BANDWIDTH:g} times it (default: those"
        " measure-phase-noise sweeps its decades with)",
    )
    verb.add_argument(
        "--reference-levels",
        type=numbers,
        metavar="DBM,...",
        help="each frequency is measured at each; a reading with a trace point"
        " pinned at the display's bottom edge, clipped, is kept as a bound"
        " (default: those of "
        + ",".join(f"{level:g}" for level in danl.DEFAULT_REFERENCE_LEVELS_DBM)
        + f" the attenuation allows, to {levels[-1]:g} at"
        f" {danl.DEFAULT_ATTENUATION_DB} dB)",
    )
    verb.add_argument(
        "--attenuation",
        type=int,
        default=danl.DEFAULT_ATTENUATION_DB,
        metavar="DB",
        help="the reading less it is saved (default %(default)s, the"
        f" specification's); below {phase_noise.MIN_ATTENUATION_DB} dB it is"
        " refused if anything in the band would be above"
        f" {highest_mixer:g} dBm at the mixer",
    )
    verb.set_defaults(act=functools.partial(_measuredanl, instrument), check=_checkdanl)
    verb = verbs.add_parser(
        "plot-danl",
        help="draw a measurement measure-danl saved as a .png or .svg (needs the"
        " plot extra): the noise by frequency at one reference level, and by"
        " reference level; the analyzer is not opened",
    )
    verb.add_argument("file", type=Path, help="the measurement, JSON")
    verb.add_argument("picture", type=Path, help="the plot, .png or .svg")
    verb.add_argument(
        "--reference-level",
        type=float,
        metavar="DBM",
        help="the one drawn by frequency, of those measured (default: the lowest)",
    )
    verb.set_defaults(offline=functools.partial(_plotdanl, instrument))
