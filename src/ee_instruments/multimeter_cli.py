"""The multimeters' command line: the core verbs every member's command
has, defined once, here (issue #301).

    COMMAND ... configure FUNCTION [--range R] [--nplc N] [--aperture S]
    COMMAND ... read [--count N] [--timeout S]
    COMMAND ... status

`add_verbs()` adds them to a command's verbs.  Each opens the meter by the
command's opener and acts on it as a `Dmm`.  A model with settings of its
own gives `add_verbs()` its `status`, which prints them after
`print_status()`'s; one with a function that is not a `Function` prints
that function itself, then `print_common()`'s.

`configure` selects FUNCTION (`FUNCTIONS`) and sets its range, in the
function's units (left out, auto range), its integration time in
power-line cycles, or for frequency and period its aperture (gate time);
NPLC and aperture left out stay as the meter has them.  A setting the
function or the model lacks is refused by the driver before anything is
sent.

`read` sets the triggering, immediate, one trigger of `--count` readings
(by default 1) at the meter's automatic delay, then takes them by `READ?`
and prints each on a line, in the function's units, `none` for an overload.
`--timeout` is how long to wait for them all, by default the model's
`TIMEOUT_S`.  A count past the model's limit is refused by its driver
before anything is sent.

`status` prints the function and its settings as the meter has them: its
range and whether it is auto ranged, and its integration time where it has
one, or for frequency and period its aperture; autozero, the input
terminals and the triggering.
"""

import argparse
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import TypeVar

from ee_instruments import cli
from ee_instruments.dmm import COUNTED, Dmm, Function
from ee_instruments.units import SI_EPILOG, si_number

# A command's model.
D = TypeVar("D", bound=Dmm)
# Opens the meter a verb acts on, given the command's arguments.
MeterOpener = Callable[[argparse.Namespace], AbstractContextManager[D]]
# What a verb does with the meter.
Act = Callable[[D, argparse.Namespace], None]

# The core verbs, as add_verbs() adds them.
VERBS = ("configure", "read", "status")
# A function by its name on the command line.
FUNCTIONS = cli.choices(Function)
# A function's range's unit, as status prints it.
UNITS = {
    Function.DC_VOLTS: "V",
    Function.AC_VOLTS: "V",
    Function.DC_CURRENT: "A",
    Function.AC_CURRENT: "A",
    Function.RESISTANCE: "ohm",
    Function.FOUR_WIRE_RESISTANCE: "ohm",
}


def _configure(meter: Dmm, args: argparse.Namespace) -> None:
    meter.configure(
        FUNCTIONS[args.function],
        range_=args.range,
        nplc=args.nplc,
        aperture_s=args.aperture,
    )


def shown(value: float | None) -> str:
    """A reading as the command prints it."""
    return "none" if value is None else repr(value)


def _read(meter: Dmm, args: argparse.Namespace) -> None:
    meter.configure_trigger(samples=args.count)
    for value in meter.read_values(timeout_s=args.timeout):
        print(shown(value))


def print_function(meter: Dmm) -> None:
    """The function selected and its settings."""
    function = meter.function()
    print(f"function: {function.name.lower()}")
    if function in COUNTED:
        print(f"aperture: {meter.aperture_s(function):g} s")
    else:
        print(f"range: {meter.range_(function):g} {UNITS[function]}")
        print(f"auto range: {'on' if meter.auto_range(function) else 'off'}")
    if function in meter.NPLC_FUNCTIONS:
        print(f"nplc: {meter.nplc(function):g}")


def print_common(meter: Dmm) -> None:
    """What the meter has whatever its function: autozero, the input
    terminals and the triggering."""
    print(f"autozero: {'on' if meter.autozero() else 'off'}")
    print(f"terminals: {meter.terminals().name.lower()}")
    trigger = meter.trigger_state()
    print(f"trigger source: {trigger.source.name.lower()}")
    print(f"trigger count: {trigger.count}")
    print(f"samples: {trigger.samples}")
    print(f"auto delay: {'on' if trigger.auto_delay else 'off'}")
    print(f"trigger delay: {trigger.delay_s:g} s")


def print_status(meter: Dmm, args: argparse.Namespace) -> None:
    """What `status` prints of any meter."""
    print_function(meter)
    print_common(meter)


def _runner(
    open_meter: MeterOpener[D], act: Act[D]
) -> Callable[[argparse.Namespace], None]:
    """A verb's `run`: open the meter, then do `act` with it."""

    def run(args: argparse.Namespace) -> None:
        with open_meter(args) as meter:
            act(meter, args)

    return run


def add_verbs(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    open_meter: MeterOpener[D],
    *,
    status: Act[D] | None = None,
) -> None:
    """The core verbs, each with its `run` default, which opens the meter by
    `open_meter` and acts on it; `status` is what the status verb does, None
    for print_status()."""
    verb = verbs.add_parser(
        "configure",
        help="select a function and set its range, NPLC or aperture",
        epilog=SI_EPILOG,
    )
    verb.add_argument("function", choices=FUNCTIONS)
    verb.add_argument(
        "--range",
        type=si_number,
        metavar="R",
        help="in the function's units (default: auto range)",
    )
    verb.add_argument(
        "--nplc", type=float, metavar="N", help="integration time, power-line cycles"
    )
    verb.add_argument(
        "--aperture", type=si_number, metavar="S", help="frequency's or period's"
    )
    verb.set_defaults(run=_runner(open_meter, _configure))
    verb = verbs.add_parser(
        "read",
        help="trigger the meter once for --count readings and print them, one a"
        " line; none for an overload",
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
    verb.set_defaults(run=_runner(open_meter, status or print_status))
