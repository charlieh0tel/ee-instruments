"""The signal generators' command line: the core verbs every member's command
has, defined once, here (issue #301).

    COMMAND ... set [--frequency HZ] [--level DBM]
    COMMAND ... output on|off
    COMMAND ... fm --rate HZ --deviation HZ
    COMMAND ... fm --external ac|dc --deviation HZ
    COMMAND ... fm --off
    COMMAND ... preset

`add_verbs()` adds them to a command's verbs.  Each makes the generator by
the command's maker, checks the arguments, then opens it and acts on it as
a `SignalGenerator`; what is refused here is refused before it is opened.

`set` sets the frequency, the level, or both, frequency first; each is
checked against the model's range, the level against its step as well
(`check_power()`), and given both, the level against the model's specified
maximum at that frequency (`check_power_at()`).  The output is left to
the generator: it stays on or off, but for a level on one whose level's
command turns it on (hp_8662a).

`fm` frequency modulates from the internal source at `--rate`, with
`--deviation`; a rate the model's source cannot make is refused by its
driver.  `fm --external` takes the external input in its place, AC or DC
coupled, where 1 V peak gives the deviation.  `fm --off` turns FM off, and
takes none of these.  `preset` is the
generator's preset, output off.

`status` is no core verb: the HP 8662A and 8663A read no settings back,
and theirs prints a status message.
"""

import argparse
from collections.abc import Callable

from ee_instruments import cli
from ee_instruments.signal_generator import Coupling, SignalGenerator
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

# The external input's couplings, as `fm --external` takes them.
COUPLINGS = {coupling.value.lower(): coupling for coupling in Coupling}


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


def _set(generator: SignalGenerator, args: argparse.Namespace) -> None:
    if args.frequency is not None:
        generator.set_frequency(args.frequency)
    if args.level is not None:
        generator.set_power(args.level)


def _output(generator: SignalGenerator, args: argparse.Namespace) -> None:
    generator.set_output(cli.ON_OFF[args.state])


def _check_fm(generator: SignalGenerator, args: argparse.Namespace) -> None:
    sources = [value for value in (args.rate, args.external) if value is not None]
    if args.off:
        if sources or args.deviation is not None:
            raise ValueError("fm: --off takes no --rate, --external or --deviation")
    elif len(sources) != 1 or args.deviation is None:
        raise ValueError("fm: give --rate or --external, and --deviation; or --off")


def _fm(generator: SignalGenerator, args: argparse.Namespace) -> None:
    if args.off:
        generator.set_fm_off()
    elif args.external is not None:
        generator.set_external_fm(
            deviation_hz=args.deviation, coupling=COUPLINGS[args.external]
        )
    else:
        generator.set_fm(rate_hz=args.rate, deviation_hz=args.deviation)


def _preset(generator: SignalGenerator, args: argparse.Namespace) -> None:
    generator.preset()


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
) -> None:
    """The core verbs, each with its `run` default, which makes the
    generator by `make_generator`, checks, opens it and acts on it."""
    verb = verbs.add_parser(
        "set", help="set the frequency, the level or both", epilog=SI_EPILOG
    )
    verb.add_argument("--frequency", type=si_number, metavar="HZ")
    verb.add_argument("--level", type=float, metavar="DBM")
    verb.set_defaults(run=_runner(make_generator, _check_set, _set))
    verb = verbs.add_parser("output", help="turn the output on or off")
    verb.add_argument("state", choices=cli.ON_OFF)
    verb.set_defaults(run=_runner(make_generator, _unchecked, _output))
    verb = verbs.add_parser(
        "fm",
        help="frequency modulate from the internal source or an external one, or"
        " turn FM off",
        epilog=SI_EPILOG,
    )
    verb.add_argument(
        "--rate", type=si_number, metavar="HZ", help="the internal source's"
    )
    verb.add_argument(
        "--external",
        choices=COUPLINGS,
        help="from the external input, coupled so; 1 V peak gives the deviation",
    )
    verb.add_argument("--deviation", type=si_number, metavar="HZ")
    verb.add_argument("--off", action="store_true", help="turn FM off")
    verb.set_defaults(run=_runner(make_generator, _check_fm, _fm))
    verb = verbs.add_parser("preset", help="the generator's preset, output off")
    verb.set_defaults(run=_runner(make_generator, _unchecked, _preset))
