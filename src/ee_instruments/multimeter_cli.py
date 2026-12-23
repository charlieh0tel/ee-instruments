"""The multimeters' command line: the core verbs every member's command
has, defined once, here (issue #301).

    COMMAND ... read [--count N] [--timeout S]
    COMMAND ... status

`add_verbs()` adds them to a command's verbs.  Each opens the meter by the
command's opener and acts on it as a `Dmm`.

`read` sets the triggering, immediate, one trigger of `--count` readings
(by default 1) at the meter's automatic delay, then takes them by `READ?`
and prints each on a line, in the function's units.  `--timeout` is how
long to wait for them all, by default the model's `TIMEOUT_S`.  A count
past the model's limit is refused by its driver before anything is sent.

`status` prints the function and its settings as the meter has them: its
range and whether it is auto ranged, and its integration time where it has
one, or for frequency and period its aperture; autozero, the input
terminals and the triggering.
"""

import argparse
from collections.abc import Callable
from contextlib import AbstractContextManager

from ee_instruments.dmm import COUNTED, Dmm, Function
from ee_instruments.units import SI_EPILOG, si_number

# Opens the meter a verb acts on, given the command's arguments.
MeterOpener = Callable[[argparse.Namespace], AbstractContextManager[Dmm]]
# What a verb does with the meter.
Act = Callable[[Dmm, argparse.Namespace], None]

# The core verbs, as add_verbs() adds them.
VERBS = ("read", "status")
# A function's range's unit, as status prints it.
UNITS = {
    Function.DC_VOLTS: "V",
    Function.AC_VOLTS: "V",
    Function.DC_CURRENT: "A",
    Function.AC_CURRENT: "A",
    Function.RESISTANCE: "ohm",
    Function.FOUR_WIRE_RESISTANCE: "ohm",
}


def _read(meter: Dmm, args: argparse.Namespace) -> None:
    meter.configure_trigger(samples=args.count)
    for value in meter.read_values(timeout_s=args.timeout):
        print(repr(value))


def _status(meter: Dmm, args: argparse.Namespace) -> None:
    function = meter.function()
    print(f"function: {function.name.lower()}")
    if function in COUNTED:
        print(f"aperture: {meter.aperture_s(function):g} s")
    else:
        print(f"range: {meter.range_(function):g} {UNITS[function]}")
        print(f"auto range: {'on' if meter.auto_range(function) else 'off'}")
    if function in meter.NPLC_FUNCTIONS:
        print(f"nplc: {meter.nplc(function):g}")
    print(f"autozero: {'on' if meter.autozero() else 'off'}")
    print(f"terminals: {meter.terminals().name.lower()}")
    trigger = meter.trigger_state()
    print(f"trigger source: {trigger.source.name.lower()}")
    print(f"trigger count: {trigger.count}")
    print(f"samples: {trigger.samples}")
    print(f"auto delay: {'on' if trigger.auto_delay else 'off'}")
    print(f"trigger delay: {trigger.delay_s:g} s")


def _runner(open_meter: MeterOpener, act: Act) -> Callable[[argparse.Namespace], None]:
    """A verb's `run`: open the meter, then do `act` with it."""

    def run(args: argparse.Namespace) -> None:
        with open_meter(args) as meter:
            act(meter, args)

    return run


def add_verbs(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    open_meter: MeterOpener,
) -> None:
    """The core verbs, each with its `run` default, which opens the meter by
    `open_meter` and acts on it."""
    verb = verbs.add_parser(
        "read",
        help="trigger the meter once for --count readings and print them, one a line",
        epilog=SI_EPILOG,
    )
    verb.add_argument("--count", type=int, default=1, metavar="N")
    verb.add_argument(
        "--timeout",
        type=si_number,
        metavar="S",
        help="for all the readings (default: the model's)",
    )
    verb.set_defaults(run=_runner(open_meter, _read))
    verb = verbs.add_parser(
        "status", help="print the function, its settings and the triggering"
    )
    verb.set_defaults(run=_runner(open_meter, _status))
