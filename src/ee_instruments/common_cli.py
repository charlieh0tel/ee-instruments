"""The verbs every instrument's command has whatever its class, defined
once, here.

    COMMAND ... identify
    COMMAND ... errors
    COMMAND ... reset
    COMMAND ... preset

`add_verbs()` adds them to a command's verbs.  `identify` prints the
instrument's identity; `errors` prints the errors read, and so cleared,
when the connection opened, then those queued since.  `reset` sends `*RST`,
and an instrument without it has no `reset`.  `preset` sends `SYST:PRES`, or
what an instrument with a language of its own has for it, and one with
neither has no `preset`.  Every command has `status` too, but what it prints
is the model's, or its class's builder's.
"""

import argparse
from collections.abc import Callable
from typing import Any, Protocol

from ee_instruments.cli import print_errors, print_identity
from ee_instruments.scpi import ScpiInstrument

# The verbs every command has, as add_verbs() adds them.
VERBS = ("identify", "errors")
# Those an instrument has if it takes the command.
RESET_VERB = "reset"
PRESET_VERB = "preset"
IDENTIFY_HELP = "print the *IDN? answer"
ERRORS_HELP = "print and empty the error queue"
RESET_HELP = "the default settings (*RST)"
PRESET_HELP = "the preset settings (SYST:PRES)"


class _Presettable(Protocol):
    def preset(self) -> None: ...


def _reset(instrument: ScpiInstrument, args: argparse.Namespace) -> None:
    instrument.reset()


def _preset(instrument: _Presettable, args: argparse.Namespace) -> None:
    instrument.preset()


def add_verbs(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    *,
    run: Callable[[argparse.Namespace], None] | None = None,
    identify: Callable[[Any, argparse.Namespace], None] = print_identity,
    identify_help: str = IDENTIFY_HELP,
    errors_help: str = ERRORS_HELP,
    reset_help: str | None = RESET_HELP,
    preset_help: str | None = None,
) -> None:
    """The verbs, each with its `act` default, called with the instrument
    and the arguments.  `run` is their `run` default, for a command whose
    verbs open the instrument themselves; `identify` is what the identify
    verb does.  The helps are for a model whose verb does something of its
    own; `reset_help` or `preset_help` None leaves that verb out."""
    added: list[tuple[str, Callable[[Any, argparse.Namespace], None], str | None]] = [
        ("identify", identify, identify_help),
        ("errors", print_errors, errors_help),
        (RESET_VERB, _reset, reset_help),
        (PRESET_VERB, _preset, preset_help),
    ]
    for name, act, summary in added:
        if summary is None:
            continue
        verb = verbs.add_parser(name, help=summary)
        verb.set_defaults(act=act)
        if run is not None:
            verb.set_defaults(run=run)
