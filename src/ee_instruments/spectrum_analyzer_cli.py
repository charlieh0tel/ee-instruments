"""The spectrum analyzers' command line: the core verbs every member's
command has, defined once, here (issue #301).

    COMMAND ... sweep --center HZ --span HZ | --start HZ --stop HZ
                      [--reference-level DBM] [--detector DETECTOR]
                      [--attenuation DB] [--rbw HZ] [--vbw HZ]
                      [--sweep-time S] [--timeout S]
    COMMAND ... peak
    COMMAND ... marker HZ [--noise [--count N]]
    COMMAND ... trace [FILE]

and the tracking generator's verb, which the command of each analyzer that
can have one adds:

    COMMAND ... tracking-generator on|off [--level DBM]

`add_verbs()` adds them to a command's verbs.  Each has an `act`, what it
does with a `SpectrumAnalyzer` once open, and `sweep` and `marker` a
`check_analyzer`, what they refuse of the analyzer not yet opened: the
command's `main` calls the one, opens the analyzer and calls the other.

`sweep` sets a sweep, takes it and prints its peak; what `--attenuation`,
`--rbw`, `--vbw` and `--sweep-time` leave out is left to the analyzer.
`peak` prints the highest point of the trace, `marker` the trace at a
frequency, or with `--noise` the noise there in 1 Hz, each as a frequency
and an amplitude in the analyzer's unit.  With `--noise --count N` it is the
mean in dB of N readings, each of a fresh sweep (`noise_marker.average()`),
followed by a line with the count and one with the readings' standard
deviation, `none` for one reading; `--count` without `--noise`, or below 1,
is refused before the analyzer is opened.  `trace` writes the trace as CSV,
a frequency and an amplitude a line.  A sweep or a marker outside the
model's limits (`check_sweep()`, `check_marker()`) is refused before the
analyzer is opened.

`identify`, `errors`, `status` and `preset` are each command's own.

`add_tracking_generator()` adds the tracking generator's verb to a
command's verbs, with its `act` and its `check_analyzer`,
`check_tracking_generator()`, which refuses, before the analyzer is opened,
a level outside the model's range.
`set_tracking_generator()` acts: `off` turns the output off, then sets the
level if one is given; `on` sets the level if one is given, then turns the
output on, so the output is never on at a level not asked for.  An analyzer
without a tracking generator refuses the verb (`NoTrackingGenerator`).

    COMMAND ... power-offset DB
    COMMAND ... store-thru
    COMMAND ... normalize on|off [--reference-level DB]
                                 [--reference-position POSITION]

`add_power_offset()` adds the verb that offsets the generator's displayed
level, and `add_normalization()` those of the normalization: `store-thru`
stores the trace as the thru, then takes a sweep, as the 8560E's manual does
(`store_thru()` takes none), and `normalize` shows the trace less it, the
reference set after off and before on, its position in the model's measure.
Where `normalize` changes the state, or sets the reference with
normalization on, it takes a sweep right after, so that the trace held is of
that state; otherwise it takes none.  `normalize on` then warns, on standard
error, of a trace past the top of the screen, at the highest value the model
holds, above which it reads low (`normalized_trace_at_limit()`); the
settings stand.
What is outside the model's ranges is refused before the analyzer is opened.

`print_tracking_generator()` and `print_normalization()` are for a command's
`status`: the generator's state and its offset, a line for each value, on an
analyzer that has one, and the normalization on a model that normalizes;
nothing otherwise.
"""

import argparse
import dataclasses
import sys
from collections.abc import Callable
from pathlib import Path

from ee_instruments import cli, noise_marker
from ee_instruments.spectrum_analyzer import (
    CenterSpan,
    Detector,
    MarkerState,
    SpectrumAnalyzer,
    StartStop,
    Sweep,
    Trace,
)
from ee_instruments.units import si_number

# What a verb refuses of the analyzer before it is opened (`check_analyzer`),
# and what it does with it once open (`act`).
Check = Callable[[SpectrumAnalyzer, argparse.Namespace], None]
Act = Callable[[SpectrumAnalyzer, argparse.Namespace], None]

# After the unit of the noise in 1 Hz.
NOISE_PER = "/Hz"
# The core verbs, as add_verbs() adds them.
VERBS = ("sweep", "peak", "marker", "trace")
# The detector of a sweep, unless told.
DEFAULT_DETECTOR = Detector.NORMAL
# The reference level of a sweep, unless told, dBm.
DEFAULT_REFERENCE_LEVEL_DBM = 0.0
# The tracking generator's verb, as add_tracking_generator() adds it.
TRACKING_GENERATOR_VERB = "tracking-generator"
# Before each name print_tracking_generator() prints.
TRACKING_GENERATOR_PREFIX = "tracking_generator_"
# The verb that offsets the tracking generator's displayed level, and the
# normalization's verbs, as add_power_offset() and add_normalization() add
# them.
POWER_OFFSET_VERB = "power-offset"
NORMALIZATION_VERBS = ("store-thru", "normalize")
# Before each name print_normalization() prints.
NORMALIZATION_PREFIX = "normalization_"
# What normalize warns of, where normalized_trace_at_limit().
AT_LIMIT = (
    "the normalized trace goes past the top of the screen and may read low:"
    " raise --reference-level or lower --reference-position"
)
# Decimals of a mean and a standard deviation, dB.
AVERAGE_DECIMALS = 2
# What print_noise_average() prints for the spread of one reading.
NO_SPREAD = "none"
# What print_tracking_generator() prints for a value the analyzer has no
# query for.
NO_QUERY = "no query"


def frequency(args: argparse.Namespace) -> CenterSpan | StartStop:
    """The sweep's frequencies from --center and --span or --start and
    --stop; raises ValueError for neither pair or a mix."""
    ends, middle = (args.start, args.stop), (args.center, args.span)
    if all(v is not None for v in middle) and all(v is None for v in ends):
        return CenterSpan(center_hz=args.center, span_hz=args.span)
    if all(v is not None for v in ends) and all(v is None for v in middle):
        return StartStop(start_hz=args.start, stop_hz=args.stop)
    raise ValueError("give --center and --span, or --start and --stop")


def sweep_of(args: argparse.Namespace) -> Sweep:
    """The sweep the sweep verb's arguments ask for."""
    return Sweep(
        frequency=frequency(args),
        reference_level_dBm=args.reference_level,
        detector=args.detector,
        attenuation_dB=args.attenuation,
        resolution_bandwidth_hz=args.rbw,
        video_bandwidth_hz=args.vbw,
        sweep_time_s=args.sweep_time,
    )


def check_sweep(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    analyzer.check_sweep(sweep_of(args))


def sweep(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    """Set a sweep, take it, and print its peak."""
    analyzer.set_sweep(sweep_of(args))
    analyzer.take_sweep(timeout_s=args.timeout)
    peak(analyzer, args)


def print_marker(marker: MarkerState, per: str = "") -> None:
    """A marker on a line; an amplitude of -0.0 as 0.0."""
    print(f"{marker.frequency_hz:.1f} Hz {marker.amplitude + 0.0} {marker.unit}{per}")


def peak(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    print_marker(analyzer.find_peak())


def check_marker(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    """Raises ValueError for a frequency the model has not got, and for a
    --count without --noise or below 1.  Nothing is sent."""
    analyzer.check_marker(args.frequency)
    if args.count is not None:
        if not args.noise:
            raise ValueError("--count is of --noise's readings: give --noise")
        noise_marker.check_count(args.count)


def print_noise_average(average: noise_marker.NoiseMarkerAverage) -> None:
    """The mean as a marker's line, then the count and the spread."""
    mean = average.mean
    print_marker(
        dataclasses.replace(mean, amplitude=round(mean.amplitude, AVERAGE_DECIMALS)),
        NOISE_PER,
    )
    print(f"count {average.count}")
    deviation = average.standard_deviation_dB
    print(
        "standard deviation "
        + (NO_SPREAD if deviation is None else f"{deviation:.{AVERAGE_DECIMALS}f} dB")
    )


def marker(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    """The trace at a frequency, or with --noise the noise there in 1 Hz,
    with --count the mean of that many readings."""
    if args.count is not None:
        print_noise_average(
            noise_marker.average(
                analyzer, frequency_hz=args.frequency, count=args.count
            )
        )
    elif args.noise:
        print_marker(analyzer.read_noise_marker(frequency_hz=args.frequency), NOISE_PER)
    else:
        print_marker(analyzer.read_marker(frequency_hz=args.frequency))


def write_trace(read: Trace, file: Path | None) -> None:
    """A trace as CSV, a frequency and an amplitude a line, to a file, or
    for None to standard output."""
    lines = [f"frequency_hz,amplitude_{read.unit}"]
    lines += [
        f"{frequency_hz:.1f},{amplitude + 0.0}"
        for frequency_hz, amplitude in zip(
            read.frequencies_hz, read.amplitudes, strict=True
        )
    ]
    text = "\n".join(lines) + "\n"
    if file is None:
        sys.stdout.write(text)
    else:
        file.write_text(text, encoding="ascii")


def trace(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    write_trace(analyzer.trace(), args.file)


def add_sweep_arguments(
    verb: argparse.ArgumentParser, model: type[SpectrumAnalyzer]
) -> None:
    """The arguments `sweep_of()` reads, and `--timeout`."""
    for name in ("center", "span", "start", "stop"):
        verb.add_argument(f"--{name}", type=si_number, metavar="HZ")
    verb.add_argument(
        "--reference-level",
        type=float,
        default=DEFAULT_REFERENCE_LEVEL_DBM,
        metavar="DBM",
    )
    verb.add_argument(
        "--detector",
        type=Detector,
        choices=model.DETECTORS,
        default=DEFAULT_DETECTOR,
    )
    verb.add_argument("--attenuation", type=int, metavar="DB", help="default: auto")
    verb.add_argument("--rbw", type=si_number, metavar="HZ", help="default: auto")
    verb.add_argument("--vbw", type=si_number, metavar="HZ", help="default: auto")
    verb.add_argument("--sweep-time", type=si_number, metavar="S", help="default: auto")
    verb.add_argument(
        "--timeout",
        type=si_number,
        metavar="S",
        help="default: the sweep time and 10 s",
    )


def add_verbs(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    model: type[SpectrumAnalyzer],
) -> dict[str, argparse.ArgumentParser]:
    """The core verbs, each with its `act` default and, for `sweep` and
    `marker`, its `check_analyzer`; `--detector` takes the detectors of
    `model`.  Their parsers by verb, for a command that adds to one or
    gives it another `act`."""
    added = {}
    verb = verbs.add_parser("sweep", help="set a sweep, take it, print its peak")
    add_sweep_arguments(verb, model)
    verb.set_defaults(act=sweep, check_analyzer=check_sweep)
    added["sweep"] = verb
    verb = verbs.add_parser("peak", help="print the highest point of the trace")
    verb.set_defaults(act=peak)
    added["peak"] = verb
    verb = verbs.add_parser("marker", help="print the trace at a frequency")
    verb.add_argument("frequency", type=si_number, metavar="HZ")
    verb.add_argument(
        "--noise",
        action="store_true",
        help="the noise there in 1 Hz, by the analyzer's noise marker: for a"
        " trace taken with the sample detector",
    )
    verb.add_argument(
        "--count",
        type=int,
        metavar="N",
        help="with --noise: N readings, each of a fresh sweep, their mean in dB"
        " and standard deviation (default: one reading, as it is)",
    )
    verb.set_defaults(act=marker, check_analyzer=check_marker)
    added["marker"] = verb
    verb = verbs.add_parser("trace", help="write the trace as CSV")
    verb.add_argument("file", nargs="?", type=Path, help="default: standard output")
    verb.set_defaults(act=trace)
    added["trace"] = verb
    return added


def add_tracking_generator(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> argparse.ArgumentParser:
    """The tracking-generator verb, with its state and `--level`, its
    `act` and its `check_analyzer`; its parser."""
    verb = verbs.add_parser(
        TRACKING_GENERATOR_VERB,
        help="turn the tracking generator's output on or off; with --level,"
        " set its level first when turning it on",
    )
    verb.add_argument("state", choices=cli.ON_OFF)
    verb.add_argument("--level", type=float, metavar="DBM")
    verb.set_defaults(
        act=set_tracking_generator, check_analyzer=check_tracking_generator
    )
    return verb


def check_tracking_generator(
    analyzer: SpectrumAnalyzer, args: argparse.Namespace
) -> None:
    """Raises ValueError for a `--level` outside the model's range, and
    NoTrackingGenerator for a model that never has one.  Nothing is
    sent."""
    if args.level is not None:
        analyzer.check_tracking_generator_level(args.level)


def set_tracking_generator(
    analyzer: SpectrumAnalyzer, args: argparse.Namespace
) -> None:
    """The verb's action on an open analyzer: off before a level, a level
    before on."""
    on = cli.ON_OFF[args.state]
    if not on:
        analyzer.set_tracking_generator(on=False)
    if args.level is not None:
        analyzer.set_tracking_generator_level(level_dBm=args.level)
    if on:
        analyzer.set_tracking_generator(on=True)


def print_tracking_generator(analyzer: SpectrumAnalyzer) -> None:
    """The tracking generator's state, each value on a line named with
    TRACKING_GENERATOR_PREFIX, NO_QUERY for one the analyzer cannot be
    asked, then its offset where the model has one; nothing for an
    analyzer without a tracking generator."""
    if not analyzer.has_tracking_generator():
        return
    state = dataclasses.asdict(analyzer.tracking_generator())
    if analyzer.TRACKING_GENERATOR_OFFSET_RANGE_DB is not None:
        state["offset_dB"] = analyzer.tracking_generator_offset()
    for name, value in state.items():
        print(
            f"{TRACKING_GENERATOR_PREFIX}{name}: {NO_QUERY if value is None else value}"
        )


def check_power_offset(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    analyzer.check_tracking_generator_offset(args.offset)


def set_power_offset(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    analyzer.set_tracking_generator_offset(offset_dB=args.offset)


def add_power_offset(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> argparse.ArgumentParser:
    """The power-offset verb, with its `act` and its `check_analyzer`; its
    parser."""
    verb = verbs.add_parser(
        POWER_OFFSET_VERB,
        help="offset the tracking generator's displayed level, for a loss or"
        " a gain after it",
    )
    verb.add_argument("offset", type=float, metavar="DB")
    verb.set_defaults(act=set_power_offset, check_analyzer=check_power_offset)
    return verb


def store_thru(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    """Store the trace held, then take a sweep."""
    analyzer.store_thru()
    analyzer.take_sweep()


def check_normalize(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    analyzer.check_normalized_reference(
        level_dB=args.reference_level, position=args.reference_position
    )


def normalize(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    """Off before the reference, the reference before on; a sweep after
    what changes the trace, so that the trace held is of the settings.  On,
    a warning of a trace at the model's limit."""
    on = cli.ON_OFF[args.state]
    level_dB, position = args.reference_level, args.reference_position
    changes = analyzer.normalization().on != on
    if not on:
        if changes:
            analyzer.set_normalization(on=False)
            analyzer.take_sweep()
        analyzer.set_normalized_reference(level_dB=level_dB, position=position)
        return
    analyzer.set_normalized_reference(level_dB=level_dB, position=position)
    if changes:
        analyzer.set_normalization(on=True)
    if changes or level_dB is not None or position is not None:
        analyzer.take_sweep()
    if analyzer.normalized_trace_at_limit():
        print(f"warning: {AT_LIMIT}", file=sys.stderr)


def add_normalization(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    model: type[SpectrumAnalyzer],
    *,
    store_thru_help: str = "store the trace as the thru normalization subtracts,"
    " over the one stored, then take a sweep",
) -> dict[str, argparse.ArgumentParser]:
    """The store-thru and normalize verbs, each with its `act`, normalize
    with its `check_analyzer`; `--reference-position` is in the measure of
    `model`.  Their parsers by verb."""
    added = {}
    store, toggle = NORMALIZATION_VERBS
    verb = verbs.add_parser(store, help=store_thru_help)
    verb.set_defaults(act=store_thru)
    added[store] = verb
    verb = verbs.add_parser(
        toggle,
        help="turn normalization on or off: the trace less the stored thru",
    )
    verb.add_argument("state", choices=cli.ON_OFF)
    verb.add_argument("--reference-level", type=float, metavar="DB")
    verb.add_argument(
        "--reference-position",
        type=float,
        metavar=model.NORMALIZED_REFERENCE_POSITION_UNIT.upper(),
        help="from the bottom of the display",
    )
    verb.set_defaults(act=normalize, check_analyzer=check_normalize)
    added[toggle] = verb
    return added


def print_normalization(analyzer: SpectrumAnalyzer) -> None:
    """The normalization, each value on a line named with
    NORMALIZATION_PREFIX; nothing for a model that does not normalize."""
    if analyzer.NORMALIZED_REFERENCE_LEVEL_RANGE_DB is None:
        return
    for name, value in dataclasses.asdict(analyzer.normalization()).items():
        print(f"{NORMALIZATION_PREFIX}{name}: {value}")
