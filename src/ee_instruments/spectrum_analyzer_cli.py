"""The spectrum analyzers' command line: the core verbs every member's
command has, defined once, here (issue #301).

    COMMAND ... sweep --center HZ --span HZ | --start HZ --stop HZ
                      [--reference-level DBM] [--detector DETECTOR]
                      [--attenuation DB] [--rbw HZ] [--vbw HZ]
                      [--sweep-time S] [--timeout S]
    COMMAND ... peak
    COMMAND ... marker HZ [--noise]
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
and an amplitude in the analyzer's unit.  `trace` writes the trace as CSV,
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

`print_tracking_generator()` is for a command's `status`: it prints the
generator's state, a line for each value, on an analyzer that has one, and
nothing on one that has not.
"""

import argparse
import dataclasses
import sys
from collections.abc import Callable
from pathlib import Path

from ee_instruments import cli
from ee_instruments.spectrum_analyzer import (
    CenterSpan,
    Detector,
    MarkerState,
    SpectrumAnalyzer,
    StartStop,
    Sweep,
)
from ee_instruments.units import si_number

# What a verb refuses of the analyzer before it is opened (`check_analyzer`),
# and what it does with it once open (`act`).
Check = Callable[[SpectrumAnalyzer, argparse.Namespace], None]
Act = Callable[[SpectrumAnalyzer, argparse.Namespace], None]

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
    print(f"{marker.frequency_hz:.1f} Hz {marker.amplitude} {marker.unit}{per}")


def peak(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    print_marker(analyzer.find_peak())


def check_marker(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    analyzer.check_marker(args.frequency)


def marker(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    """The trace at a frequency, or with --noise the noise there in 1 Hz."""
    if args.noise:
        print_marker(analyzer.read_noise_marker(frequency_hz=args.frequency), "/Hz")
    else:
        print_marker(analyzer.read_marker(frequency_hz=args.frequency))


def trace(analyzer: SpectrumAnalyzer, args: argparse.Namespace) -> None:
    """The trace as CSV: a frequency and an amplitude a line."""
    read = analyzer.trace()
    lines = [f"frequency_hz,amplitude_{read.unit}"]
    lines += [
        f"{frequency_hz:.1f},{amplitude}"
        for frequency_hz, amplitude in zip(
            read.frequencies_hz, read.amplitudes, strict=True
        )
    ]
    text = "\n".join(lines) + "\n"
    if args.file is None:
        sys.stdout.write(text)
    else:
        args.file.write_text(text, encoding="ascii")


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
    asked; nothing for an analyzer without one."""
    if not analyzer.has_tracking_generator():
        return
    state = dataclasses.asdict(analyzer.tracking_generator())
    for name, value in state.items():
        print(
            f"{TRACKING_GENERATOR_PREFIX}{name}: {NO_QUERY if value is None else value}"
        )
