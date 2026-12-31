"""The verbs every instrument's command has whatever its class, defined
once, here.

    COMMAND ... identify
    COMMAND ... errors
    COMMAND ... query QUERY...
    COMMAND ... send MESSAGE...
    COMMAND ... clear
    COMMAND ... reset
    COMMAND ... preset

`add_verbs()` adds them to a command's verbs.  `identify` prints the
instrument's identity; `errors` prints the errors read, and so cleared,
when the connection opened, then those queued since.

`query` sends each QUERY as given, in the instrument's own language, and
prints its answer on a line; one that gets no answer times out.  `send`
sends each MESSAGE and prints nothing; one with a `?` outside quotes is
refused, nothing sent, as its answer would be taken for the next one's.
Each then reads the errors, and fails if there are any.  Nothing is checked
against the instrument's ranges.

`clear` sends `*CLS`, which empties the status registers and the error
queue; `reset` sends `*RST`; an instrument with a language of its own has
neither.  `preset` sends `SYST:PRES`, or
what an instrument with a language of its own has for it, and one with
neither has no `preset`.  Every command has `status` too, but what it prints
is the model's, or its class's builder's.

`add_grab()` adds the `grab [FILE]` of an instrument that gives its screen as
a picture.  One that plots it has ee_instruments.hpgl's.
"""

import argparse
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from ee_instruments.cli import print_errors, print_identity
from ee_instruments.scpi import MessageInstrument, ScpiInstrument

# The verbs every command has, as add_verbs() adds them.
VERBS = ("identify", "errors", "query", "send")
# Those an instrument has if it takes the command.
CLEAR_VERB = "clear"
RESET_VERB = "reset"
PRESET_VERB = "preset"
IDENTIFY_HELP = "print the *IDN? answer"
ERRORS_HELP = "print and empty the error queue"
CLEAR_HELP = "empty the status registers and the error queue (*CLS)"
RESET_HELP = "the default settings (*RST)"
PRESET_HELP = "the preset settings (SYST:PRES)"
# A quoted string in a message.
_QUOTED = re.compile(r"""(['"]).*?\1""")


class _Presettable(Protocol):
    def preset(self) -> None: ...


def _query(instrument: MessageInstrument, args: argparse.Namespace) -> None:
    for query in args.queries:
        print(instrument.query(query))
    instrument.check_errors("query refused")


def _send(instrument: MessageInstrument, args: argparse.Namespace) -> None:
    for message in args.messages:
        if "?" in _QUOTED.sub("", message):
            raise ValueError(f"send: {message} is a query; use the query verb")
    for message in args.messages:
        instrument.write(message)
    instrument.check_errors("message refused")


def _clear(instrument: ScpiInstrument, args: argparse.Namespace) -> None:
    instrument.clear_status()


def _reset(instrument: ScpiInstrument, args: argparse.Namespace) -> None:
    instrument.reset()


def _preset(instrument: _Presettable, args: argparse.Namespace) -> None:
    instrument.preset()


def add_grab(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    screenshot: Callable[[Any], bytes],
) -> None:
    """The `grab` verb, which writes the PNG `screenshot` reads from the
    instrument."""

    def grab(instrument: object, args: argparse.Namespace) -> None:
        png = screenshot(instrument)
        if args.file is None:
            sys.stdout.buffer.write(png)
        else:
            args.file.write_bytes(png)

    verb = verbs.add_parser("grab", help="write a screenshot, a PNG")
    verb.add_argument("file", nargs="?", type=Path, help="default: standard output")
    verb.set_defaults(act=grab)


def add_verbs(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    *,
    run: Callable[[argparse.Namespace], None] | None = None,
    identify: Callable[[Any, argparse.Namespace], None] = print_identity,
    identify_help: str = IDENTIFY_HELP,
    errors_help: str = ERRORS_HELP,
    clear_help: str | None = CLEAR_HELP,
    reset_help: str | None = RESET_HELP,
    preset_help: str | None = None,
) -> None:
    """The verbs, each with its `act` default, called with the instrument
    and the arguments.  `run` is their `run` default, for a command whose
    verbs open the instrument themselves; `identify` is what the identify
    verb does.  The helps are for a model whose verb does something of its
    own; `clear_help`, `reset_help` or `preset_help` None leaves that verb
    out."""
    added: list[tuple[str, Callable[[Any, argparse.Namespace], None], str | None]] = [
        ("identify", identify, identify_help),
        ("errors", print_errors, errors_help),
        ("query", _query, "send queries and print each answer on a line"),
        ("send", _send, "send messages that have no answer"),
        (CLEAR_VERB, _clear, clear_help),
        (RESET_VERB, _reset, reset_help),
        (PRESET_VERB, _preset, preset_help),
    ]
    for name, act, summary in added:
        if summary is None:
            continue
        verb = verbs.add_parser(name, help=summary)
        if name == "query":
            verb.add_argument("queries", nargs="+", metavar="QUERY")
        elif name == "send":
            verb.add_argument("messages", nargs="+", metavar="MESSAGE")
        verb.set_defaults(act=act)
        if run is not None:
            verb.set_defaults(run=run)
