"""What the instruments' command lines share."""

import argparse

from ee_instruments.scpi import MessageInstrument


def print_errors(instrument: MessageInstrument, args: argparse.Namespace) -> None:
    """The errors verb: those read, and so cleared, when the connection
    opened, then those queued since, each once."""
    for error in dict.fromkeys([*instrument.errors_at_open, *instrument.errors()]):
        print(error)
