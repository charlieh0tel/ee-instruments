"""HP 8753D 30 kHz to 3 GHz (6 GHz with Option 006) vector network analyzer,
with its test set built in, by its HP-IB mnemonics: its limits, kits and
memory.  The language and the class are `ee_instruments.hp_8753`'s.

Written from the Programmer's Guide, 08753-90256, July 1997, and the User's
Guide, 08753-90257, December 1997 (third_party/hp/): P and U below, by PDF
page.  F is 8753D V6.14 firmware analysis.  Tried on firmware 5.48: see
Testing.

- `open()` refuses an analyzer whose `IDN?` answer is of another model: an
  8753A has the same address when shipped, 16 (P 28).
- `options()` is OUTPOPTS and `serial_number()` OUTPSERN (P 31), each the
  answer as it comes, its blanks and quotes stripped; the guide gives the
  form of neither.  Each is None where the firmware refuses the command as a
  syntax error: OUTPSERN is of 5.34 and later
  (third_party/hp/8753-firmware-history.pdf), and 5.48 has no OUTPOPTS, which
  is sent only by `options()` and for a frequency above 3 GHz, refused unless
  the answer has Option 006.
- `IDN?` answers 0 for the serial number (P 31).  `identity_with_serial()`
  has OUTPSERN's in its place, where the firmware has it: what `cal-save`
  writes and `cal-restore` compares, so that another 8753D's calibration is
  refused.
- A learn string is of one firmware revision
  (third_party/hp/8753-firmware-history.pdf).  `read_state()` keeps the
  analyzer's identity with it, as `dump-state` writes (`hp_8753_state`), and
  `restore_state()` takes one of the analyzer's own model and revision, or of
  an older one that SELL selects (P 73), and refuses any other.  SELL has no
  query.  Which older revisions 5.48 has of P's is not known.
- `set_harmonic()` measures the second or third harmonic of the source's
  frequency (P 70; U 382, 383), with Option 002.  The options are not asked
  for, which 5.48 cannot answer: the analyzer refuses the command by its
  error 1, "OPTIONAL FUNCTION; NOT INSTALLED" (U 592), raised as
  `NotInstalled`.  The fundamental is from 16 MHz to the highest frequency
  over 2 or 3; beyond, the analyzer reports "BAD FREQ FOR HARMONIC OR FREQ
  OFFSET" (U 587), raised as `InstrumentError`.  Frequencies stay the
  fundamental's: `trace` and `touchstone` do not say that a harmonic was
  measured.
- `set_power_range()` holds the source in one of its eight ranges of 25 dB,
  range n from -15 - 10n to 10 - 10n dBm, or lets it choose by the power (P 62;
  U 280, 546).  The analyzer selects a range itself when it has a calibration,
  and takes no power beyond the range (U 280); whether it says so is not
  known, and no power is checked here against the range.
- `set_port_power_coupled(False)` gives each port a power of its own: POWE is
  then of the port that the measurement selected drives (U 98).
- P does not say which of PWRR?'s and PORTP?'s answers is 1: manual and
  coupled are taken from the order in which it lists them.
- `set_interpolation()` is interpolated correction: a calibration then stays on
  as the stimulus changes, in a linear, power or CW time sweep (U 339).  The
  stimulus read may then not be the calibration's, so `read_calibration()`
  refuses with it on.  The preset is off (U 640).
- `calibrate()` makes a response calibration only.  For the others the
  guide's examples send STANA after CLASS11C for the load (P 135), which
  an 8753A's sequence does not, so a kit's is refused (`GUIDED_KITS` is
  empty) until it is known.
- `read_memory()` reads the EEPROM, the program ROM and the CMOS RAM (F).
  The EEPROM is 8192 bytes, byte n the low byte of the word at
  0x500000 + 2n; bytes 3 to 12 are the serial number, and
  docs/testing/hp_8753d.md has more of the layout.  PEEL
  moves an address in no memory to the nearest one, with no error (F), so
  only `MEMORIES` are read.  Revisions other than 5.48 and 6.14 may
  have it elsewhere: `dump-eeprom` first compares the serial number there with
  OUTPSERN's, and reads no more if they differ.

As a command, `hp_8753d VERB`: the verbs of `hp_8753.run_command()`, with
the options and the serial number in `status`, the state in `dump-state` and
`restore-state` a JSON file with what it is of, and `harmonic`,
`interpolation`, `power-range`, `port-power`, `source`, `dump-eeprom`,
`dump-rom` and `dump-ram`.

# Testing

.. include:: ../../docs/testing/hp_8753d.md
   :start-line: 2
"""

import argparse
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Self

from ee_instruments import cli
from ee_instruments.calibration_file import SavedCalibration
from ee_instruments.cli import ON_OFF
from ee_instruments.hp_8753 import (
    FLAG,
    HP8753,
    LEARN_TIMEOUT_S,
    SYNTAX_ERROR,
    CalKit,
    Memory,
    NotRestorable,
    ResponseStandard,
    Switch,
    dump_memory,
    print_status,
    run_command,
)
from ee_instruments.hp_8753_state import SavedState
from ee_instruments.idn import Idn, parse_idn
from ee_instruments.scpi import Parameter
from ee_instruments.units import check_range

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_8753d"
# The model its IDN? answer has (P 31: 87NND).
MODEL = "8753D"
OUTPUT_OPTIONS = "OUTPOPTS"
OUTPUT_SERIAL = "OUTPSERN"
# The option for 6 GHz, and the highest frequency with it (U 49).
OPTION_6_GHZ = "006"
OPTION_6_GHZ_STOP_HZ = 6e9
HARMONICS_OPTION = "Option 002, harmonics"
# An option's number in OUTPOPTS's answer: 006, 1D5.
_OPTION = re.compile(r"[0-9][0-9A-Z][0-9]")

# Followed by the code of the revision learn strings are then of (P 73): the
# revision without its point, or the analyzer's own.
SELECT_LEARN = "SELL"
OWN_LEARN_REVISION = 0
# Model -> the firmware revisions SELL selects (P 73).
LEARN_REVISIONS: Mapping[str, tuple[str, ...]] = {
    "8753B": ("2.01", "3.00"),
    "8753C": ("4.01", "4.02", "4.12", "4.13"),
    "8753D": (
        *("5.00", "5.20", "5.26", "5.34", "5.36", "5.38", "5.40", "5.42"),
        *("5.46", "5.48", "6.12"),
    ),
}
# A firmware revision in IDN?'s answer (P 31: X.XX).
_REVISION = re.compile(r"(\d)\.(\d\d)")

# The EEPROM (F).
EEPROM = Memory(name="EEPROM", addresses=range(0x500000, 0x504000, 2), word_bytes=1)
# The program ROM, four EPROMs (F): 1 MB, all of it read on 5.48 too.
ROM = Memory(name="ROM", addresses=range(0, 0x100000, 2), word_bytes=2)
# The battery-backed CMOS RAM (F): 512 KB; 2 MB if EEPROM byte 0xDD is not 0,
# of which this is the first quarter.
CMOS_RAM = Memory(name="CMOS RAM", addresses=range(0x200000, 0x280000, 2), word_bytes=2)
# The bytes of the EEPROM that are the serial number, ASCII (F).
EEPROM_SERIAL = range(3, 13)


# Interpolated correction (P 50).
INTERPOLATION = Switch(header="CORI")
# The source's power ranges (P 62), each held by its PRANn.
POWER_RANGES = range(8)
AUTO_POWER_RANGE = "PWRRPAUTO"
MANUAL_POWER_RANGE = "PWRRPMAN"
POWER_RANGE_MANUAL = Parameter(header="PWRR", codec=FLAG)
# Port power coupled or not, by the first two (P 62).
PORT_POWER = {True: "PORTPCPLD", False: "PORTPUNCPLD"}
PORT_POWER_COUPLED = Parameter(header="PORTP", codec=FLAG)
# The command's words for them.
AUTO = "auto"
COUPLED = {"coupled": True, "uncoupled": False}


@dataclass(frozen=True, kw_only=True)
class PowerRangeState:
    """The source's power range as the analyzer has it."""

    # Held, not chosen by the power.
    manual: bool
    # One of POWER_RANGES.
    number: int


def _power_range(number: int) -> str:
    return f"PRAN{number}"


class Harmonic(StrEnum):
    """What is measured of the source's frequency."""

    # The fundamental.
    OFF = "off"
    SECOND = "second"
    THIRD = "third"


# P 70.
HARMONICS = {
    Harmonic.OFF: "HARMOFF",
    Harmonic.SECOND: "HARMSEC",
    Harmonic.THIRD: "HARMTHIR",
}


def _revision_code(firmware: str) -> int:
    """A firmware revision as SELL has it.  Raises ValueError for one not of
    the form X.XX."""
    if (match := _REVISION.fullmatch(firmware)) is None:
        raise ValueError(f"firmware revision {firmware!r}: not of the form X.XX")
    return int("".join(match.groups()))


def learn_revision(*, mine: Idn, theirs: Idn) -> int:
    """What SELL selects for an analyzer to take another's learn string.
    Raises ValueError for one it does not take: of a revision SELL does not
    have, or of a later one than the analyzer's."""
    if (mine.model, mine.firmware) == (theirs.model, theirs.firmware):
        return OWN_LEARN_REVISION
    if theirs.firmware in LEARN_REVISIONS.get(theirs.model, ()):
        code = _revision_code(theirs.firmware)
        if code < _revision_code(mine.firmware):
            return code
    raise ValueError(
        f"a learn string of an {theirs.model}, firmware {theirs.firmware}: not one"
        f" an {mine.model}, firmware {mine.firmware}, takes"
    )


class HP8753D(HP8753):
    # U 49; with Option 006 to OPTION_6_GHZ_STOP_HZ.
    FREQUENCY_RANGE_HZ = (30e3, 3e9)
    # U 49.  P 62 has +20, which is not the standard analyzer's.
    POWER_RANGE_DBM = (-85.0, 10.0)
    POINTS = (3, 11, 26, 51, 101, 201, 401, 801, 1601)
    # P 50.
    IF_BANDWIDTHS_HZ = (10, 30, 100, 300, 1000, 3000, 3700)
    # P 62.
    SWEEP_TIME_RANGE_S = (0.01, 86400.0)
    # P 50.
    AVERAGING_FACTOR_RANGE = (0, 999)
    # P 71.
    MAX_LIMIT_SEGMENTS = 18
    # P 66; 1 to 5 are SAVE1's to SAVE5's (P 105).  A number is of two digits
    # (P 21).
    REGISTERS = range(1, 32)
    SAVE_REGISTER = "SAVEREG{:02d}"
    RECALL_REGISTER = "RECAREG{:02d}"
    # P 52, 81.  CALK35MM is CALK35MC, the 85033C, on an 8753D.
    KITS = {
        CalKit.MM_7: "CALK7MM",
        CalKit.MM_3_5: "CALK35MC",
        CalKit.MM_3_5_D: "CALK35MD",
        CalKit.N_50: "CALKN50",
        CalKit.N_75: "CALKN75",
        CalKit.MM_2_4: "CALK24MM",
        CalKit.MM_2_92: "CALK292MM",
        CalKit.MM_2_92_K: "CALK292S",
        CalKit.TRL_3_5: "CALKTRLK",
        CalKit.USER: "CALKUSED",
    }
    GUIDED_KITS = ()
    MEMORIES = (EEPROM, ROM, CMOS_RAM)

    def open(self) -> Self:
        """As HP8753's.  Raises ValueError for an analyzer of another
        model, the connection closed again."""
        super().open()
        with self._closed_on_failure():
            self.check_identity(self.identity())
        return self

    def check_identity(self, identity: str) -> None:
        if parse_idn(identity).model != MODEL:
            raise ValueError(f"{self.resource_name}: {identity!r}: not an {MODEL}")

    def _text(self, command: str) -> str | None:
        """What a command outputs, its blanks and quotes stripped; None if the
        firmware refuses it, which takes the read's timeout.  The errors it
        queues are then read, and any queued before."""
        try:
            return self.query(command).strip().strip('"').strip()
        except TimeoutError:
            if not any(SYNTAX_ERROR in error for error in self.errors()):
                raise
            return None

    def options(self) -> str | None:
        """The options installed, as OUTPOPTS answers; None as _text()."""
        return self._text(OUTPUT_OPTIONS)

    def serial_number(self) -> str | None:
        """As OUTPSERN answers; None as _text()."""
        return self._text(OUTPUT_SERIAL)

    def identity_with_serial(self) -> str:
        """IDN?'s answer, the serial number OUTPSERN's; IDN?'s, 0, where the
        firmware gives none."""
        identity = parse_idn(self.identity())
        serial = self.serial_number() or identity.serial
        return ",".join(identity._replace(serial=serial))

    def set_harmonic(self, harmonic: Harmonic) -> None:
        """Measure a harmonic of the source's frequency, or the frequency
        itself.  Raises NotInstalled without Option 002; InstrumentError if
        the analyzer reports another error, as for a sweep whose harmonic it
        cannot receive."""
        self._set_optional(HARMONICS[harmonic], option=HARMONICS_OPTION)

    def harmonic(self) -> Harmonic:
        """What HARMOFF? answers without Option 002 is not known."""
        return self._selected(HARMONICS)

    def set_interpolation(self, on: bool) -> None:
        """Interpolated correction, on or off."""
        self.set(INTERPOLATION.command(on))

    def interpolation(self) -> bool:
        return self.get(INTERPOLATION)

    def read_calibration(
        self,
        *,
        when: datetime,
        standard: ResponseStandard | None = None,
        fixture: str | None = None,
    ) -> SavedCalibration:
        """As HP8753's.  Raises NotRestorable, before an array is read, with
        interpolated correction on."""
        if self.interpolation():
            raise NotRestorable(
                f"{self.resource_name}: interpolated correction is on: the stimulus"
                " may not be the calibration's; turn it off, and if correction then"
                " goes off, set the calibration's stimulus"
            )
        return super().read_calibration(when=when, standard=standard, fixture=fixture)

    def set_power_range(self, number: int | None) -> None:
        """Hold the source in one of POWER_RANGES, or None: let it choose by
        the power."""
        if number is None:
            self.set(AUTO_POWER_RANGE)
            return
        check_range("power range", number, (POWER_RANGES[0], POWER_RANGES[-1]))
        self.set(MANUAL_POWER_RANGE, _power_range(number))

    def power_range(self) -> PowerRangeState:
        """Raises ValueError if no range reads as selected."""
        manual = self.get(POWER_RANGE_MANUAL)
        for number in POWER_RANGES:
            if self.get(Parameter(header=_power_range(number), codec=FLAG)):
                return PowerRangeState(manual=manual, number=number)
        raise ValueError(f"{self.resource_name}: no power range selected")

    def set_port_power_coupled(self, on: bool) -> None:
        """One power for both ports, or one for each, of the active
        channel."""
        self.set(PORT_POWER[on])

    def port_power_coupled(self) -> bool:
        return self.get(PORT_POWER_COUPLED)

    def _select_learn_revision(self, code: int) -> None:
        self.set(f"{SELECT_LEARN}{code}")

    def read_state(self, *, when: datetime) -> SavedState:
        """learn_string(), of the analyzer's own revision, and what it is
        of.  Raises as learn_string() does."""
        self._select_learn_revision(OWN_LEARN_REVISION)
        return SavedState(
            identity=self.identity_with_serial(),
            when=when,
            learn_string=self.learn_string(),
        )

    def restore_state(
        self, saved: SavedState, *, timeout_s: float = LEARN_TIMEOUT_S
    ) -> None:
        """Make a state read by read_state() the analyzer's, SELL selecting
        its revision and then the analyzer's own again.  Another analyzer's
        serial number is no matter.  Raises ValueError, before anything is
        set, as learn_revision() does, and as restore_learn_string()."""
        code = learn_revision(
            mine=parse_idn(self.identity()), theirs=parse_idn(saved.identity)
        )
        self._select_learn_revision(code)
        try:
            self.restore_learn_string(saved.learn_string, timeout_s=timeout_s)
        finally:
            if code != OWN_LEARN_REVISION:
                self._select_learn_revision(OWN_LEARN_REVISION)

    def frequency_range_hz(self, *, highest_hz: float) -> tuple[float, float]:
        """To 6 GHz with Option 006.  The options are asked for only when
        `highest_hz` is above 3 GHz."""
        low, high = self.FREQUENCY_RANGE_HZ
        if highest_hz > high and OPTION_6_GHZ in _OPTION.findall(self.options() or ""):
            high = OPTION_6_GHZ_STOP_HZ
        return low, high


def _status(vna: HP8753D, args: argparse.Namespace) -> None:
    print_status(vna, args)
    options = vna.options()
    if options is None:
        print(f"options: not known, the firmware has no {OUTPUT_OPTIONS}")
    else:
        print(f"options: {options or 'none'}")
    serial = vna.serial_number()
    if serial is None:
        print(f"serial number: not known, the firmware has no {OUTPUT_SERIAL}")
    else:
        print(f"serial number: {serial}")


def _harmonic(vna: HP8753D, args: argparse.Namespace) -> None:
    if args.harmonic is None:
        print(vna.harmonic())
    else:
        vna.set_harmonic(args.harmonic)


def _interpolation(vna: HP8753D, args: argparse.Namespace) -> None:
    if args.state is None:
        print(f"interpolated correction {'on' if vna.interpolation() else 'off'}")
    else:
        vna.set_interpolation(ON_OFF[args.state])


def _power_range_argument(text: str) -> int | None:
    """AUTO, None, or a range's number."""
    if text == AUTO:
        return None
    if text not in map(str, POWER_RANGES):
        raise argparse.ArgumentTypeError(
            f"{text!r}: not {AUTO}, nor from {POWER_RANGES[0]} to {POWER_RANGES[-1]}"
        )
    return int(text)


def _set_power_range(vna: HP8753D, args: argparse.Namespace) -> None:
    vna.set_power_range(args.range)


def _port_power(vna: HP8753D, args: argparse.Namespace) -> None:
    vna.set_port_power_coupled(COUPLED[args.state])


def _source(vna: HP8753D, args: argparse.Namespace) -> None:
    print(vna.power_range())
    print(f"port power {'coupled' if vna.port_power_coupled() else 'uncoupled'}")


def _dump_state(vna: HP8753D, args: argparse.Namespace) -> None:
    saved = vna.read_state(when=datetime.now(UTC))
    with args.file.open("x", encoding="ascii") as file:
        file.write(saved.json())
    print(f"state of {saved.identity} written to {args.file}")


def _restore_state(vna: HP8753D, args: argparse.Namespace) -> None:
    saved = SavedState.parse(args.file.read_text(encoding="ascii"))
    vna.restore_state(saved, timeout_s=args.timeout)
    print(f"state of {saved.identity}, {saved.when.isoformat()}, restored")


def _dump_eeprom(vna: HP8753D, args: argparse.Namespace) -> None:
    """The EEPROM, if the serial number is where V6.14 has it."""
    serial = vna.serial_number()
    if serial is None:
        raise RuntimeError(
            f"dump-eeprom: the firmware has no {OUTPUT_SERIAL}, by which the EEPROM"
            " is known; nothing read"
        )
    words = range(EEPROM_SERIAL.start, EEPROM_SERIAL.stop)
    found = vna.read_memory(EEPROM, words=words)
    if not serial or found != serial.encode("ascii"):
        raise RuntimeError(
            f"dump-eeprom: bytes {words.start} to {words[-1]} are {found!r}, and"
            f" {OUTPUT_SERIAL} answers {serial!r}: the EEPROM is not where firmware"
            " 6.14 has it; nothing more read, nothing written"
        )
    dump_memory(vna, args.file, EEPROM)
    print(f"serial number: {serial}")


def _dump_rom(vna: HP8753D, args: argparse.Namespace) -> None:
    dump_memory(vna, args.file, ROM, resume=True)


def _dump_ram(vna: HP8753D, args: argparse.Namespace) -> None:
    """The CMOS RAM, the sweep held from the first word to the last and then
    left as it was."""
    sweeping = vna.continuous()
    vna.set_continuous(False)
    try:
        dump_memory(vna, args.file, CMOS_RAM, resume=True)
    finally:
        vna.set_continuous(sweeping)


def _add_verbs(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> None:
    verbs.choices["status"].set_defaults(act=_status)
    verbs.choices["dump-state"].set_defaults(act=_dump_state)
    verbs.choices["restore-state"].set_defaults(act=_restore_state)
    verb = verbs.add_parser(
        "harmonic",
        help="measure the second or third harmonic (Option 002) of the source's"
        " frequency, or the frequency itself; with no argument, print which",
    )
    verb.add_argument("harmonic", nargs="?", type=Harmonic, choices=list(Harmonic))
    verb.set_defaults(act=_harmonic)
    verb = verbs.add_parser(
        "interpolation",
        help="interpolated correction on or off; with no argument, print which",
    )
    verb.add_argument("state", nargs="?", choices=ON_OFF)
    verb.set_defaults(act=_interpolation)
    verb = verbs.add_parser(
        "power-range",
        help="hold the source in one of its power ranges, 0 (-15 to 10 dBm) to 7"
        " (-85 to -60 dBm), or let it choose",
    )
    verb.add_argument("range", type=_power_range_argument, metavar=f"N|{AUTO}")
    verb.set_defaults(act=_set_power_range)
    verb = verbs.add_parser(
        "port-power", help="one source power for both ports, or one for each"
    )
    verb.add_argument("state", choices=COUPLED)
    verb.set_defaults(act=_port_power)
    verb = verbs.add_parser(
        "source", help="print the power range and whether port power is coupled"
    )
    verb.set_defaults(act=_source)
    verb = verbs.add_parser(
        "dump-eeprom",
        help="write the EEPROM, 8 KiB, read a byte at a time, once the serial"
        " number in it is the analyzer's (8192 messages and answers)",
    )
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_dump_eeprom)
    verb = verbs.add_parser(
        "dump-rom",
        help="write the program ROM, 1 MiB, read a word at a time: over 4 hours; a"
        " file that is there is resumed",
    )
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_dump_rom)
    verb = verbs.add_parser(
        "dump-ram",
        help="write the CMOS RAM, 512 KiB, read a word at a time, the sweep"
        " held: over 2 hours; a file that is there is resumed",
    )
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_dump_ram)


def main(argv: list[str] | None = None) -> int:
    return run_command(
        argv,
        analyzer=HP8753D,
        section=CONFIG_SECTION,
        description="An HP 8753D network analyzer, by HP-IB.  Settings are"
        " of the active channel.",
        add_verbs=_add_verbs,
    )


if __name__ == "__main__":
    sys.exit(cli.run(main))
