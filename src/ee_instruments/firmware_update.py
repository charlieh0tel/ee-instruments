"""Send a firmware file to a SCPI instrument, as Keysight's take it.

`Updatable.update()` sends the file's bytes, as they are, as an IEEE 488.2
definite-length block after a command, by default `SYSTem:UPDate`: the
form Keysight gives for its instruments' `.upd` files.  The command is not
in the 33500 Series guide (33500-90901); its error list has the firmware
download's errors, 791 to 800.

Nothing is read after the file is sent: the instrument may be programming
its flash or restarting.  Ask it for its identity once it is back.
"""

import argparse
import sys
from pathlib import Path

from ee_instruments import cli
from ee_instruments.scpi import ScpiInstrument, definite_block

# The command a Keysight instrument takes a firmware file after.
UPDATE_COMMAND = "SYSTem:UPDate"
# How long sending the file may take, seconds.
SEND_TIMEOUT_S = 600.0


def update_message(command: str, firmware: bytes) -> bytes:
    """`command`, a space, then `firmware` in a definite-length block,
    then a newline.  Raises ValueError for no firmware."""
    if not firmware:
        raise ValueError("no firmware: the file is empty")
    return f"{command} ".encode("ascii") + definite_block(firmware) + b"\n"


class Updatable(ScpiInstrument):
    """Any SCPI instrument, to send firmware to."""

    def update(
        self,
        *,
        firmware: bytes,
        command: str = UPDATE_COMMAND,
        timeout_s: float = SEND_TIMEOUT_S,
    ) -> None:
        """Send `firmware` after `command`, within `timeout_s`.  Raises
        ValueError, with nothing sent, for no firmware."""
        message = update_message(command, firmware)
        with self._timeout(timeout_s):
            self.write_bytes(message)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Send a firmware file to a SCPI instrument, in a"
        " definite-length block after a command; nothing is read after."
    )
    parser.add_argument("resource", metavar="RESOURCE", help="VISA resource")
    parser.add_argument("file", type=Path, help="the firmware, as .upd")
    parser.add_argument(
        "--command",
        default=UPDATE_COMMAND,
        help=f"what the block follows (default {UPDATE_COMMAND})",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=SEND_TIMEOUT_S,
        metavar="S",
        help=f"for sending the file, seconds (default {SEND_TIMEOUT_S:g})",
    )
    args = parser.parse_args(argv)
    firmware = args.file.read_bytes()
    with Updatable.at(args.resource) as instrument:
        print(f"was: {instrument.identity()}")
        instrument.update(
            firmware=firmware, command=args.command, timeout_s=args.timeout
        )
    print(f"sent {len(firmware)} bytes from {args.file}")
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
