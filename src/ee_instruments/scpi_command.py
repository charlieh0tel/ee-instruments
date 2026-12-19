"""Any SCPI instrument, by the commands every one takes: the `scpi`
command.

`identify` prints the `*IDN?` answer; `errors` prints the errors read, and
so cleared, when the connection opened, then those queued since.  Opening
clears the device, which aborts a measurement in progress.
"""

import argparse
import sys

from ee_instruments import cli
from ee_instruments.cli import print_errors, print_identity
from ee_instruments.scpi import ScpiInstrument


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Any SCPI instrument, by the commands every one takes."
    )
    parser.add_argument("resource", metavar="RESOURCE", help="VISA resource")
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("identify", help="print the *IDN? answer")
    verb.set_defaults(act=print_identity)
    verb = verbs.add_parser("errors", help="print and empty the error queue")
    verb.set_defaults(act=print_errors)
    args = parser.parse_args(argv)
    with ScpiInstrument.at(args.resource) as instrument:
        args.act(instrument, args)
    return 0


def run() -> int:
    """The `scpi` command's entry point: cli.run() finds a command's module
    by its name, and `scpi` is the drivers' base module."""
    return cli.run(main)


if __name__ == "__main__":
    sys.exit(run())
