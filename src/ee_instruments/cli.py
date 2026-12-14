"""What the instruments' command lines share."""

import argparse
from typing import Protocol

from ee_instruments.scpi import MessageInstrument


class Identified(Protocol):
    def identity(self) -> str: ...


def add_resource_argument(
    parser: argparse.ArgumentParser, option: str, *, default: str, whose: str = ""
) -> None:
    """An option naming the VISA resource of an instrument, `whose` if
    given, with a default."""
    owner = f"{whose}'s " if whose else ""
    parser.add_argument(
        option,
        metavar="RESOURCE",
        default=default,
        help=f"{owner}VISA resource (default {default})",
    )


def print_identity(instrument: Identified, args: argparse.Namespace) -> None:
    """The identify verb: the instrument's identity."""
    print(instrument.identity())


def print_errors(instrument: MessageInstrument, args: argparse.Namespace) -> None:
    """The errors verb: those read, and so cleared, when the connection
    opened, then those queued since, each once."""
    for error in dict.fromkeys([*instrument.errors_at_open, *instrument.errors()]):
        print(error)
