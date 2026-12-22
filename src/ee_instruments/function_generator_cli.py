"""The function generators' command line: the core verbs every member's
command has, defined once, here (issue #301).

    COMMAND ... set FUNCTION --load LOAD [--frequency HZ] [--amplitude A]
        [--unit UNIT] [--offset V] [--duty PCT] [--channel N]
    COMMAND ... status [--channel N]
    COMMAND ... output on|off [--channel N]

`add_verbs()` adds them to a command's verbs, `--channel` where the
generator has more than one output.  Each opens the output by the
command's opener and acts on it as a `FunctionGenerator`.

`set` makes a `Waveform` and sets it, leaving the output on or off; on a
generator added with `set_starts` (analog_discovery_3) it turns the output
on.
FUNCTION is one of `FUNCTIONS`.  `--load` (`LOADS`) is required: the
amplitude and offset are the levels that load sees.  `--frequency` is
needed for a periodic function and refused for noise and DC;
`--amplitude`, in `--unit` (`UNITS`, by default Vpp), is needed for all
but DC, whose level is `--offset`; `--duty` is a square wave's duty
cycle, percent, by default the model's.  The choices are the interface's:
what a model lacks is refused by its driver's checks, before anything is
sent.

`status` prints the waveform as the generator has it and whether the
output is on; `output on|off` turns the output on or off.
"""

import argparse
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager

from ee_instruments import cli
from ee_instruments.function_generator import (
    Function,
    FunctionGenerator,
    Load,
    Unit,
    Waveform,
)
from ee_instruments.units import SI_EPILOG, si_number

# Opens the output a verb acts on, given the command's arguments.
OutputOpener = Callable[[argparse.Namespace], AbstractContextManager[FunctionGenerator]]
# What a verb does with the output.
Act = Callable[[FunctionGenerator, argparse.Namespace], None]

# The core verbs, as add_verbs() adds them.
VERBS = ("set", "status", "output")
# A function, an amplitude's unit and a load by their names on the command
# line.
FUNCTIONS = cli.choices(Function)
UNITS = cli.choices(Unit)
# A load by its ohms, high impedance as inf, as SCPI's INFinity.
LOADS = {"50": Load.FIFTY, "inf": Load.HIGH_IMPEDANCE}
# A load's name on the command line, by load.
LOAD_NAMES = {load: name for name, load in LOADS.items()}


def _set(output: FunctionGenerator, args: argparse.Namespace) -> None:
    output.set_waveform(
        Waveform(
            function=FUNCTIONS[args.function],
            load=LOADS[args.load],
            frequency_hz=args.frequency,
            amplitude=args.amplitude,
            unit=UNITS[args.unit],
            offset_v=args.offset,
            duty_cycle_pct=args.duty,
        )
    )


def _status(output: FunctionGenerator, args: argparse.Namespace) -> None:
    state = output.waveform()
    print(f"function: {state.function.name.lower()}")
    print(f"frequency: {state.frequency_hz:g} Hz")
    print(f"amplitude: {state.amplitude:g} {state.unit.name.lower()}")
    print(f"offset: {state.offset_v:g} V")
    print(f"duty cycle: {state.duty_cycle_pct:g} %")
    print(f"load: {LOAD_NAMES[state.load]}")
    print(f"output: {'on' if output.output() else 'off'}")


def _output(output: FunctionGenerator, args: argparse.Namespace) -> None:
    output.set_output(cli.ON_OFF[args.state])


# The set verb's help: of a generator whose set leaves the output as it
# is, and of one whose set turns it on.
SET_HELP = "set a waveform; the output stays on or off"
SET_STARTS_HELP = "set a waveform and turn the output on"


def _runner(
    open_output: OutputOpener, act: Act
) -> Callable[[argparse.Namespace], None]:
    """A verb's `run`: open the output, then do `act` with it."""

    def run(args: argparse.Namespace) -> None:
        with open_output(args) as output:
            act(output, args)

    return run


def add_verbs(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    open_output: OutputOpener,
    *,
    channels: Sequence[int] = (),
    status: bool = True,
    set_starts: bool = False,
) -> None:
    """The core verbs, each with its `run` default, which opens the output
    by `open_output` and acts on it.  With more than one of `channels`,
    each takes `--channel`, by default the first.  `status` False leaves
    out the status verb, for a generator whose settings a later command
    cannot read back (analog_discovery_3).  `set_starts` says the
    generator's set turns the output on, which the set verb's help then
    says."""
    added = []
    verb = verbs.add_parser(
        "set", help=SET_STARTS_HELP if set_starts else SET_HELP, epilog=SI_EPILOG
    )
    verb.add_argument("function", choices=FUNCTIONS)
    verb.add_argument(
        "--load",
        choices=LOADS,
        required=True,
        help="the termination the amplitude and offset are for",
    )
    verb.add_argument(
        "--frequency", type=si_number, metavar="HZ", help="none for noise and DC"
    )
    verb.add_argument(
        "--amplitude", type=si_number, metavar="A", help="in --unit; none for DC"
    )
    verb.add_argument("--unit", choices=UNITS, default=Unit.VPP.name.lower())
    verb.add_argument(
        "--offset", type=si_number, default=0.0, metavar="V", help="DC's level"
    )
    verb.add_argument(
        "--duty",
        type=float,
        metavar="PCT",
        help="a square wave's duty cycle (default: the model's)",
    )
    added.append((verb, _set))
    if status:
        verb = verbs.add_parser(
            "status", help="print the waveform read back, and whether the output is on"
        )
        added.append((verb, _status))
    verb = verbs.add_parser("output", help="turn the output on or off")
    verb.add_argument("state", choices=cli.ON_OFF)
    added.append((verb, _output))
    for verb, act in added:
        if len(channels) > 1:
            verb.add_argument(
                "--channel",
                type=int,
                choices=channels,
                default=channels[0],
                help=f"the output (default {channels[0]})",
            )
        verb.set_defaults(run=_runner(open_output, act))
