"""Any SCPI instrument, by the commands every one takes: the `scpi`
command.

`identify` prints the `*IDN?` answer; `errors` prints the errors read, and
so cleared, when the connection opened, then those queued since; `status`
prints the status byte, `*STB?`, and the bits set, by the names IEEE 488.2
and SCPI give them (`STATUS_BITS`).  Opening clears the device, which
aborts a measurement in progress, and reads the error queue.
"""

import argparse
import sys

from ee_instruments import cli
from ee_instruments.cli import print_errors, print_identity
from ee_instruments.scpi import ScpiInstrument

# The status byte's bits IEEE 488.2 (MAV, ESB, MSS) and SCPI (EAV, the
# error/event queue not empty; QUES and OPER, the questionable and operation
# status summaries) name, by bit number; bits 0 and 1 are the instrument's.
STATUS_BITS = {2: "EAV", 3: "QUES", 4: "MAV", 5: "ESB", 6: "MSS", 7: "OPER"}
# The bits of a status byte.
STATUS_BYTE_BITS = range(8)


def _status(instrument: ScpiInstrument, args: argparse.Namespace) -> None:
    byte = int(instrument.query("*STB?"))
    named = [
        STATUS_BITS.get(bit, f"bit {bit}")
        for bit in STATUS_BYTE_BITS
        if byte >> bit & 1
    ]
    print(f"status byte: {byte} ({', '.join(named) or 'no bit set'})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Any SCPI instrument, by the commands every one takes."
    )
    cli.add_resource_argument(parser, "--resource", section=None)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("identify", help="print the *IDN? answer")
    verb.set_defaults(act=print_identity)
    verb = verbs.add_parser("errors", help="print and empty the error queue")
    verb.set_defaults(act=print_errors)
    verb = verbs.add_parser("status", help="print the status byte and its bits set")
    verb.set_defaults(act=_status)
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
