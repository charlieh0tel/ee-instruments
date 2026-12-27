"""The power supplies' command line: the core verbs every member's command
has, defined once, here.

    COMMAND ... set --voltage V --current A [--channel NAME]
    COMMAND ... measure [--channel NAME]
    COMMAND ... output on|off [--channel NAME]
    COMMAND ... status

`add_verbs()` adds them to a command's verbs.  Each acts on the open supply
as a `PowerSupply`.  `--channel` is there, and required, on a supply of
several channels; `output` has none where the channels switch together.

`set` programs the voltage and the current limit, and leaves the output on
or off.  `measure` prints the measured voltage, V, and current, A.
`status` prints whether the output is on, and each channel's limits and
measured voltage and current.
"""

import argparse
from collections.abc import Callable
from typing import Any

from ee_instruments import cli
from ee_instruments.power_supply import Limits, PowerSupply
from ee_instruments.units import SI_EPILOG, si_number

# What a verb does with the open supply.
Act = Callable[[Any, argparse.Namespace], None]

# The core verbs, as add_verbs() adds them.
VERBS = ("set", "measure", "output", "status")


def _channel(supply: PowerSupply, args: argparse.Namespace) -> str | None:
    """The supply's name for `--channel`; None without one."""
    if args.channel is None:
        return None
    return {channel.lower(): channel for channel in supply.RANGES}[args.channel]


def _set(supply: PowerSupply, args: argparse.Namespace) -> None:
    supply.set_limits(
        Limits(voltage_v=args.voltage, current_a=args.current),
        channel=_channel(supply, args),
    )


def _measure(supply: PowerSupply, args: argparse.Namespace) -> None:
    measured = supply.measure(channel=_channel(supply, args))
    print(f"{measured.voltage_v:g} {measured.current_a:g}")


def _output(supply: PowerSupply, args: argparse.Namespace) -> None:
    supply.set_output(cli.ON_OFF[args.state], channel=_channel(supply, args))


def on_off(on: bool) -> str:
    """A switch as status prints it."""
    return "on" if on else "off"


def _status(supply: PowerSupply, args: argparse.Namespace) -> None:
    if supply.SWITCHED_TOGETHER:
        print(f"output: {on_off(supply.output())}")
    for channel in supply.RANGES:
        limits = supply.limits(channel=channel)
        measured = supply.measure(channel=channel)
        switch = (
            ""
            if supply.SWITCHED_TOGETHER
            else f"; output {on_off(supply.output(channel=channel))}"
        )
        print(
            f"{channel.lower()}: set {limits.voltage_v:g} V, {limits.current_a:g} A;"
            f" measured {measured.voltage_v:g} V, {measured.current_a:g} A{switch}"
        )


def add_verbs(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    model: type[PowerSupply],
    *,
    more_status: Act | None = None,
) -> None:
    """The core verbs, each with its `act` default, called with the open
    supply and the arguments, for a supply with `model`'s channels.
    `more_status` prints what the model's status adds, after the rest."""
    channels = [channel.lower() for channel in model.RANGES]

    def status(supply: PowerSupply, args: argparse.Namespace) -> None:
        _status(supply, args)
        if more_status is not None:
            more_status(supply, args)

    def add(
        name: str, act: Act, summary: str, *, channel: bool
    ) -> argparse.ArgumentParser:
        verb = verbs.add_parser(name, help=summary, epilog=SI_EPILOG)
        verb.set_defaults(act=act, channel=None)
        if channel and len(channels) > 1:
            verb.add_argument("--channel", choices=channels, required=True)
        return verb

    verb = add(
        "set",
        _set,
        "program the voltage and current limit; the output stays on or off",
        channel=True,
    )
    verb.add_argument("--voltage", type=si_number, required=True, metavar="V")
    verb.add_argument("--current", type=si_number, required=True, metavar="A")
    add(
        "measure",
        _measure,
        "print the measured voltage, V, and current, A",
        channel=True,
    )
    verb = add(
        "output",
        _output,
        "turn every channel's output on or off"
        if model.SWITCHED_TOGETHER
        else "turn the output on or off",
        channel=not model.SWITCHED_TOGETHER,
    )
    verb.add_argument("state", choices=cli.ON_OFF)
    add(
        "status",
        status,
        "print whether the output is on, and the limits and measured voltage"
        " and current",
        channel=False,
    )
