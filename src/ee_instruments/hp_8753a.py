"""HP 8753A 300 kHz to 3 GHz vector network analyzer, by its HP-IB mnemonics:
its limits, kits and memories.  The language and the class are
`ee_instruments.hp_8753`'s, and pages are of the manual named there.

`HP8753A.read_memory()` reads the EEPROM or the battery-backed CMOS RAM with
PEEL and PEEK as the revision 1.00 firmware has them.  The EEPROM's 2048
bytes are one to an even address from 0xA0000, the low byte of what is
read; the RAM's 8192 words are at 0x60000 to 0x63FFF, the high byte first.

As a command, `hp_8753a VERB`: the verbs of `hp_8753.run_command()`, and
`dump-eeprom` and `dump-ram`.

# Testing

.. include:: ../../docs/testing/hp_8753a.md
   :start-line: 2
"""

import argparse
import sys
from pathlib import Path

from ee_instruments import cli
from ee_instruments.hp_8753 import (
    HP8753,
    WORD_BYTES,
    CalKit,
    Memory,
    dump_memory,
    run_command,
)

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_8753a"

# The EEPROM, 2048 bytes: byte i is at 0xA0000 + 2 * i, an address with
# (address & 0x1E0000) == 0xA0000 making PEEK read the EEPROM, and only
# the low byte of what is read is its.  Bytes 0x7F3 to 0x7F5 are the
# option mask, inverted, in three copies; the last ten are the serial
# number.
EEPROM = Memory(name="EEPROM", addresses=range(0xA0000, 0xA1000, 2), word_bytes=1)
# The serial number in an EEPROM dump: 10 ASCII characters.
EEPROM_SERIAL = slice(0x7F6, 0x800)
# The battery-backed CMOS RAM, 8192 words, the high byte at the even
# address.  0x601C0 to 0x610FF are the firmware's task stacks, which
# change as it runs.
CMOS_RAM = Memory(
    name="CMOS RAM", addresses=range(0x60000, 0x64000, 2), word_bytes=WORD_BYTES
)


class HP8753A(HP8753):
    # Appendix A's ranges.
    FREQUENCY_RANGE_HZ = (300e3, 3e9)
    POWER_RANGE_DBM = (-10.0, 25.0)
    POINTS = (3, 11, 26, 51, 101, 201, 401, 801, 1601)
    IF_BANDWIDTHS_HZ = (10, 30, 100, 300, 1000, 3000)
    SWEEP_TIME_RANGE_S = (0.01, 86400.0)
    AVERAGING_FACTOR_RANGE = (0, 999)
    # Page 7-8.
    MAX_LIMIT_SEGMENTS = 15
    # Page 11-33.
    REGISTERS = range(1, 6)
    # Appendix A.  Page 5-12 has the user kit as CALKUSEK; appendix A and
    # the example on p. 11-25 have CALKUSED.
    KITS = {
        CalKit.MM_7: "CALK7MM",
        CalKit.MM_3_5: "CALK35MM",
        CalKit.N_50: "CALKN50",
        CalKit.N_75: "CALKN75",
        CalKit.USER: "CALKUSED",
    }
    GUIDED_KITS = tuple(KITS)
    MEMORIES = (EEPROM, CMOS_RAM)


def _dump_ram(vna: HP8753A, args: argparse.Namespace) -> None:
    dump_memory(vna, args.file, CMOS_RAM)


def _dump_eeprom(vna: HP8753A, args: argparse.Namespace) -> None:
    """The serial number field is printed as a check of the read: no
    query reads the serial number."""
    serial = dump_memory(vna, args.file, EEPROM)[EEPROM_SERIAL]
    if serial.isascii() and serial.decode("ascii").isprintable():
        print(f"serial number field: {serial.decode('ascii')}")
    else:
        print(
            f"serial number field is not {len(serial)} printable ASCII"
            f" characters ({serial.hex()}): the read may be wrong"
        )


def _add_verbs(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> None:
    verb = verbs.add_parser(
        "dump-eeprom",
        help="write the EEPROM, 2 KiB, read a byte at a time, and print the"
        " serial number in it (2048 messages and answers)",
    )
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_dump_eeprom)
    verb = verbs.add_parser(
        "dump-ram",
        help="write the battery-backed CMOS RAM, 16 KiB, read a word at a time"
        " (8192 messages and answers)",
    )
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_dump_ram)


def main(argv: list[str] | None = None) -> int:
    return run_command(
        argv,
        analyzer=HP8753A,
        section=CONFIG_SECTION,
        description="An HP 8753A network analyzer, by HP-IB.  Settings are"
        " of the active channel.",
        add_verbs=_add_verbs,
    )


if __name__ == "__main__":
    sys.exit(cli.run(main))
