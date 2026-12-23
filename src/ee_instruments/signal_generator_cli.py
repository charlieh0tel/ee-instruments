"""The signal generators' command line: the core verbs every member's command
has, defined once, here (issue #301).

    COMMAND ... set [--frequency HZ] [--level DBM]
    COMMAND ... output on|off
    COMMAND ... fm --rate HZ --deviation HZ
    COMMAND ... fm --off
    COMMAND ... preset

`add_verbs()` adds them to a command's verbs.  Each makes the generator by
the command's maker, checks the arguments, then opens it and acts on it as
a `SignalGenerator`; what is refused here is refused before it is opened.

`set` sets the frequency, the level, or both, frequency first; each is
checked against the model's range, the level against its step as well
(`check_power()`), and given both, the level against the model's specified
maximum at that frequency (`check_power_at()`).  The
output stays on or off; on a generator added with `set_starts` (hp_8662a,
whose level's code turns the output on) set needs `--level` and turns the
output on, and `output on` is refused: set turns it on.

`fm` frequency modulates from the internal source at `--rate`, with
`--deviation`; a rate the model's source cannot make is refused by its
driver.  `fm --off` turns FM off, and takes neither.  `preset` is the
generator's preset, output off.

`status` is no core verb: the HP 8662A and 8663A read no settings back,
and theirs prints a status message.
"""

import argparse
from collections.abc import Callable

from ee_instruments import cli
from ee_instruments.signal_generator import SignalGenerator
from ee_instruments.units import SI_EPILOG, check_range, si_number

# Makes the generator a verb acts on, not opened, given the command's
# arguments.
GeneratorMaker = Callable[[argparse.Namespace], SignalGenerator]
# What a verb checks before the generator is opened, and what it does with
# it once open.
Check = Callable[[SignalGenerator, argparse.Namespace], None]
Act = Callable[[SignalGenerator, argparse.Namespace], None]

# The core verbs, as add_verbs() adds them.
VERBS = ("set", "output", "fm", "preset")

# The set verb's help: of a generator whose set leaves the output as it
# is, and of one whose set turns it on.
SET_HELP = "set the frequency, the level or both; the output stays on or off"
SET_STARTS_HELP = "set the frequency and the level, and turn the output on"


def _check_set(generator: SignalGenerator, args: argparse.Namespace) -> None:
    if args.frequency is None and args.level is None:
        raise ValueError("set: give --frequency, --level or both")
    if args.frequency is not None:
        check_range(
            "frequency", args.frequency, generator.FREQUENCY_RANGE_HZ, unit="Hz"
        )
    if args.level is not None:
        generator.check_power(args.level)
    if args.frequency is not None and args.level is not None:
        generator.check_power_at(power_dBm=args.level, frequency_hz=args.frequency)


def _check_set_starts(generator: SignalGenerator, args: argparse.Namespace) -> None:
    if args.level is None:
        raise ValueError("set: give --level, which the output turns on at")
    _check_set(generator, args)


def _set(generator: SignalGenerator, args: argparse.Namespace) -> None:
    if args.frequency is not None:
        generator.set_frequency(args.frequency)
    if args.level is not None:
        generator.set_power(args.level)


def _set_and_start(generator: SignalGenerator, args: argparse.Namespace) -> None:
    _set(generator, args)
    generator.set_output(True)


def _check_output_starts(generator: SignalGenerator, args: argparse.Namespace) -> None:
    if cli.ON_OFF[args.state]:
        raise ValueError("output on: set --level turns the output on")


def _output(generator: SignalGenerator, args: argparse.Namespace) -> None:
    generator.set_output(cli.ON_OFF[args.state])


def _check_fm(generator: SignalGenerator, args: argparse.Namespace) -> None:
    given = args.rate is not None or args.deviation is not None
    if args.off and given:
        raise ValueError("fm: --off takes no --rate or --deviation")
    if not args.off and (args.rate is None or args.deviation is None):
        raise ValueError("fm: give --rate and --deviation, or --off")


def _fm(generator: SignalGenerator, args: argparse.Namespace) -> None:
    if args.off:
        generator.set_fm_off()
    else:
        generator.set_fm(rate_hz=args.rate, deviation_hz=args.deviation)


def _preset(generator: SignalGenerator, args: argparse.Namespace) -> None:
    generator.system_preset()


def _unchecked(generator: SignalGenerator, args: argparse.Namespace) -> None:
    """For a verb with nothing to check before opening."""


def _runner(
    make: GeneratorMaker, check: Check, act: Act
) -> Callable[[argparse.Namespace], None]:
    """A verb's `run`: make the generator, `check`, open it, then do `act`
    with it."""

    def run(args: argparse.Namespace) -> None:
        generator = make(args)
        check(generator, args)
        with generator:
            act(generator, args)

    return run


def add_verbs(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    make_generator: GeneratorMaker,
    *,
    set_starts: bool = False,
) -> None:
    """The core verbs, each with its `run` default, which makes the
    generator by `make_generator`, checks, opens it and acts on it.
    `set_starts` says the generator's level turns the output on: set needs
    `--level` and turns the output on, and `output on` is refused."""
    verb = verbs.add_parser(
        "set", help=SET_STARTS_HELP if set_starts else SET_HELP, epilog=SI_EPILOG
    )
    verb.add_argument("--frequency", type=si_number, metavar="HZ")
    verb.add_argument("--level", type=float, metavar="DBM")
    verb.set_defaults(
        run=_runner(make_generator, _check_set_starts, _set_and_start)
        if set_starts
        else _runner(make_generator, _check_set, _set)
    )
    verb = verbs.add_parser("output", help="turn the output on or off")
    verb.add_argument("state", choices=cli.ON_OFF)
    verb.set_defaults(
        run=_runner(
            make_generator, _check_output_starts if set_starts else _unchecked, _output
        )
    )
    verb = verbs.add_parser(
        "fm",
        help="frequency modulate from the internal source, or turn FM off",
        epilog=SI_EPILOG,
    )
    verb.add_argument("--rate", type=si_number, metavar="HZ")
    verb.add_argument("--deviation", type=si_number, metavar="HZ")
    verb.add_argument("--off", action="store_true", help="turn FM off")
    verb.set_defaults(run=_runner(make_generator, _check_fm, _fm))
    verb = verbs.add_parser("preset", help="the generator's preset, output off")
    verb.set_defaults(run=_runner(make_generator, _unchecked, _preset))
