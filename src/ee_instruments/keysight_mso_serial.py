"""Packets from a Keysight InfiniiVision serial decode, saved as CSV.

The scope's Lister saves one row per decoded byte, with the columns
`Time`, `Rx` and `Tx` (and others, not read).  A byte is two hex digits in
`Rx` or `Tx`.  Consecutive bytes in one direction are one packet; a row
with neither, or a byte in the other direction, ends it.  A row with both
is printed alone, with its time.

    uv run keysight_mso_serial scope_0.csv
"""

import argparse
import csv
import sys
from collections.abc import Iterable, Iterator, Mapping

from ee_instruments import cli

# The Lister's column names.
_TIME = "Time"
_RX = "Rx"
_TX = "Tx"


def packets(rows: Iterable[Mapping[str, str | None]]) -> Iterator[str]:
    """Yield a line per packet, `RX: 00 08` or `TX: CD 00`, from Lister rows."""
    # The bytes of the packet being built, and its direction ("RX" or "TX").
    pending: list[str] = []
    direction = ""
    for row in rows:
        rx = (row.get(_RX) or "").strip()
        tx = (row.get(_TX) or "").strip()
        here = "RX" if rx and not tx else "TX" if tx and not rx else ""
        if pending and here != direction:
            yield f"{direction}: {' '.join(pending)}"
            pending = []
        if rx and tx:
            time = (row.get(_TIME) or "N/A").strip()
            yield f"BOTH at {time}: Rx={rx}, Tx={tx}"
        elif here:
            direction = here
            pending.append(rx or tx)
    if pending:
        yield f"{direction}: {' '.join(pending)}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Print the RX and TX packets in a serial decode Lister CSV."
    )
    parser.add_argument("csv", help="the Lister CSV the scope saved")
    args = parser.parse_args(argv)
    with open(args.csv, newline="") as csv_file:
        for line in packets(csv.DictReader(csv_file)):
            print(line)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
