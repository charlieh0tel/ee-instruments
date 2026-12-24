"""The spectrum analyzers' command line: the tracking generator's verb, which
the command of each analyzer that can have one adds, defined once, here.

    COMMAND ... tracking-generator on|off [--level DBM]

`add_tracking_generator()` adds it to a command's verbs and returns its
parser, to which the command adds its action.  `check_tracking_generator()`
refuses, before the analyzer is opened, a level outside the model's range.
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

from ee_instruments import cli
from ee_instruments.spectrum_analyzer import SpectrumAnalyzer

# The verb, as add_tracking_generator() adds it.
VERB = "tracking-generator"
# Before each name print_tracking_generator() prints.
PREFIX = "tracking_generator_"
# What print_tracking_generator() prints for a value the analyzer has no
# query for.
NO_QUERY = "no query"


def add_tracking_generator(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> argparse.ArgumentParser:
    """The tracking-generator verb, with its state and `--level`; its
    parser, for the command's action."""
    verb = verbs.add_parser(
        VERB,
        help="turn the tracking generator's output on or off; with --level,"
        " set its level first when turning it on",
    )
    verb.add_argument("state", choices=cli.ON_OFF)
    verb.add_argument("--level", type=float, metavar="DBM")
    return verb


def check_tracking_generator(
    analyzer: type[SpectrumAnalyzer], args: argparse.Namespace
) -> None:
    """Raises ValueError for a `--level` outside the model's range, and
    NoTrackingGenerator for a model that never has one.  Nothing is
    opened."""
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
    PREFIX, NO_QUERY for one the analyzer cannot be asked; nothing for an
    analyzer without one."""
    if not analyzer.has_tracking_generator():
        return
    state = dataclasses.asdict(analyzer.tracking_generator())
    for name, value in state.items():
        print(f"{PREFIX}{name}: {NO_QUERY if value is None else value}")
