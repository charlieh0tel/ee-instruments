"""HP 34970A data acquisition / switch unit, by SCPI: what is in it and what
it is doing; and its status cleared, reset and preset.  Nothing else here
changes a setting, starts or stops a scan, or moves a relay.

Pages are the User's Guide's, 34970-90003, edition 4.

Opening sends no device clear, which would end a scan in progress (p. 302),
and no `*CLS`, which would empty the alarm queue (p. 291): a scan can run for
days, and every command opens the instrument.  It reads the error queue until
empty.  An answer left unread from before stays in the output buffer, and the
next query queues -410 in place of its own answer (p. 308); opening drops one
such answer and logs it.

The command has common_cli's verbs, `clear`, `reset` and `preset` among them,
and:

    hp_34970a ... status
    hp_34970a ... cycles [RELAY...]

`status` prints the modules, the internal DMM, the scan, the readings and
alarms held, and the calibration's count, message and security.  Its queries
clear nothing: it reads condition registers, not event registers
(pp. 287-290).

`cycles` prints the relay cycle counts (p. 147): of each RELAY, as `103`, or
with none, of the internal DMM's three relays and every relay of the modules
that `MODULES` lists.

`clear`, `reset` and `preset` erase what the instrument holds:

- `clear` (`*CLS`): the event registers, the error queue and the alarm queue
  (p. 291).  The queue is the only record of an alarm outside a scan
  (p. 122).
- `reset` (`*RST`): the stored readings, each channel's minimum, maximum and
  average, and the scan list (p. 160); the scaling (p. 120) and the alarm
  limits (p. 125).
- `preset` (`SYSTem:PRESet`): the stored readings, and the minimum, maximum
  and average.  The scan list, the scaling and the alarm limits stay
  (p. 161).

`reset` and `preset` both stop the monitor and reset the modules: channels
open, an RF multiplexer's 11 and 21 selected, digital ports inputs, the
totalizer 0, DACs 0 V (pp. 160, 161).  Neither clears the alarm queue
(p. 126) or the error queue (p. 142), changes the stored states (pp. 160,
161), or enables or disables the internal DMM (p. 145).  The guide does not
say what either does while a scan runs.

`CALibration?` performs a calibration (p. 292), though it has the form of a
query.  Nothing here sends it, and `query` must not be given it.  No
documented command reads the calibration constants.

A channel or relay is a number, slot then two digits: 103 is 03 of the
module in slot 100.

# Testing

.. include:: ../../docs/testing/hp_34970a.md
   :start-line: 2
"""

import argparse
import logging
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntFlag, StrEnum
from typing import Self

from ee_instruments import cli, common_cli
from ee_instruments.idn import parse_idn
from ee_instruments.scpi import (
    BOOL,
    ERROR_QUERY,
    FLOAT,
    INT,
    Codec,
    Parameter,
    PresetInstrument,
    keyword,
    reading,
)
from ee_instruments.units import arguments

logger = logging.getLogger(__name__)

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_34970a"

# The slots, as commands name them.
SLOTS = (100, 200, 300)
# The internal DMM's relays, in the order of their counts (p. 294).
DMM_RELAYS = ("K102", "K103", "K104")

# An error queue's entry: -113,"Undefined header" (p. 268).
_ERROR = re.compile(r'[+-]?\d+,".*"')
# A definite-length block holding a channel list: #214(@101,102,103), and
# #13(@) for none (p. 228).
_BLOCK = re.compile(r"#(\d)(\d+)")
_LIST = re.compile(r"\(@((?:\d{3}(?:,\d{3})*)?)\)")


def _format_channels(channels: tuple[int, ...]) -> str:
    return f"(@{','.join(str(channel) for channel in channels)})"


def _parse_channels(answer: str) -> tuple[int, ...]:
    """A channel list's block; raises ValueError for anything else."""
    header = _BLOCK.match(answer)
    if header is None:
        raise ValueError(f"not a block: {answer!r}")
    start = 2 + int(header[1])
    length, text = answer[2:start], answer[start:]
    if length != str(len(text)) or (found := _LIST.fullmatch(text)) is None:
        raise ValueError(f"not a channel list's block: {answer!r}")
    return tuple(int(channel) for channel in found[1].split(",") if channel)


# Sent as a list, answered as a block.
CHANNELS: Codec[tuple[int, ...]] = Codec(_format_channels, _parse_channels)


class TriggerSource(StrEnum):
    """What starts each sweep of a scan (p. 228)."""

    BUS = "BUS"
    IMMEDIATE = "IMMediate"
    EXTERNAL = "EXTernal"
    ALARM_1 = "ALARm1"
    ALARM_2 = "ALARm2"
    ALARM_3 = "ALARm3"
    ALARM_4 = "ALARm4"
    TIMER = "TIMer"


class Operation(IntFlag):
    """Bits of the Standard Operation condition register (p. 285)."""

    SCANNING = 1 << 4


class Questionable(IntFlag):
    """Bits of the Questionable Data condition register (p. 280)."""

    MEMORY_OVERFLOW = 1 << 12


class AlarmStatus(IntFlag):
    """The Alarm condition register's one bit (p. 284)."""

    # The guide names it Queue Empty: 1 is not empty.
    QUEUED = 1 << 4


SCAN_LIST = Parameter(header="ROUT:SCAN", codec=CHANNELS)
TRIGGER_SOURCE = Parameter(header="TRIG:SOUR", codec=keyword(TriggerSource))
TRIGGER_TIMER = Parameter(header="TRIG:TIM", codec=FLOAT)
TRIGGER_COUNT = Parameter(header="TRIG:COUN", codec=FLOAT)
MONITOR = Parameter(header="ROUT:MON:STAT", codec=BOOL)
STORED = Parameter(header="DATA:POIN", codec=INT)
OPERATION = Parameter(header="STAT:OPER:COND", codec=INT)
QUESTIONABLE = Parameter(header="STAT:QUES:COND", codec=INT)
ALARM = Parameter(header="STAT:ALAR:COND", codec=INT)
DMM_INSTALLED = Parameter(header="INST:DMM:INST", codec=BOOL)
DMM_ENABLED = Parameter(header="INST:DMM", codec=BOOL)
CALIBRATION_COUNT = Parameter(header="CAL:COUN", codec=INT)
CALIBRATION_SECURED = Parameter(header="CAL:SEC:STAT", codec=BOOL)


@dataclass(frozen=True)
class Module:
    """A plug-in module's kind."""

    description: str
    # The channels' two digits.
    channels: tuple[int, ...]
    # The two digits of the relays with a cycle count: the channels', then
    # the backplane's and the banks'.
    relays: tuple[int, ...]


def _module(
    description: str, channels: Sequence[int], *others: int, relays: bool = True
) -> Module:
    """A module with a relay for each channel, and `others`; none if not
    `relays`."""
    counted = (*channels, *others) if relays else ()
    return Module(description, tuple(channels), counted)


_RF_CHANNELS = (*range(11, 15), *range(21, 25))

# Each module by its model (pp. 163-177).  The 34901A's switches 93 to 95,
# its shunts' and current channels', are left out: the guide gives counts for
# the channel, backplane and bank relays.
MODULES = {
    "34901A": _module("20-Channel Multiplexer", range(1, 23), 96, 97, 98, 99),
    "34902A": _module("16-Channel Multiplexer", range(1, 17), 97, 98, 99),
    "34903A": _module("20-Channel Actuator", range(1, 21)),
    # Row, then column.
    "34904A": _module(
        "4x8 Matrix Switch",
        [10 * row + column for row in range(1, 5) for column in range(1, 9)],
    ),
    "34905A": _module("Dual 4-Channel RF Multiplexer, 50 ohm", _RF_CHANNELS, 98, 99),
    "34906A": _module("Dual 4-Channel RF Multiplexer, 75 ohm", _RF_CHANNELS, 98, 99),
    # Digital ports 01 and 02, totalizer 03, DACs 04 and 05: no relay.
    "34907A": _module("Multifunction Module", range(1, 6), relays=False),
    # Channels n and n+20 are one relay, with one count (p. 147).
    "34908A": _module("40-Channel Single-Ended Multiplexer", range(1, 41), 98, 99),
}


@dataclass(frozen=True)
class Slot:
    """What a slot answers for."""

    # One of SLOTS.
    number: int
    # The answer to SYSTem:CTYPe?.  The guide does not give an empty
    # slot's.
    answer: str
    # None if the answer names none of MODULES: an empty slot, or a module
    # not known here.
    module: Module | None

    def __str__(self) -> str:
        if self.module is None:
            return f"empty or not known: {self.answer}"
        identity = parse_idn(self.answer)
        return f"{identity.model} {self.module.description}, {identity.firmware}"


@dataclass(frozen=True)
class ScanState:
    """The scan list, its triggering, and what is held of the last scan."""

    scanning: bool
    channels: tuple[int, ...]
    source: TriggerSource
    # From a sweep's start to the next's, with TriggerSource.TIMER.
    interval_s: float
    # Sweeps of the scan list; None for no end.
    sweeps: int | None
    monitoring: bool
    # The readings in memory.
    stored: int
    # Readings were lost: the newest overwrite the oldest (p. 74).
    overflowed: bool
    # An alarm waits in the alarm queue.
    alarms: bool


class HP34970A(PresetInstrument):
    CLEAR_ON_OPEN = False

    def open(self) -> Self:
        """Open, read the errors left from before (`errors_at_open`), and
        send nothing else (the module's note)."""
        super().open()
        with self._closed_on_failure():
            first = self.query(ERROR_QUERY)
            if _ERROR.fullmatch(first) is None:
                logger.warning("%s: dropped stale output %r", self.resource_name, first)
            elif INT.parse(first.split(",", 1)[0]):
                logger.info("%s: cleared queued error %s", self.resource_name, first)
                self.errors_at_open = [first]
            self.errors_at_open += self.clear_errors()
        return self

    def reset(self) -> None:
        """*RST, the factory's settings; raises ScpiError if it was refused.
        Not waited for by *OPC?: *OPC waits for the end of a scan in progress,
        which may never come (p. 295)."""
        self.write("*RST")
        self.check_errors("reset refused")

    def slots(self) -> list[Slot]:
        """What is in each slot, in order."""
        return [self._slot(number) for number in SLOTS]

    def _slot(self, number: int) -> Slot:
        answer = self.query(f"SYST:CTYP? {number}")
        try:
            module = MODULES.get(parse_idn(answer).model)
        except ValueError:
            module = None
        return Slot(number, answer, module)

    def dmm_installed(self) -> bool:
        return self.get(DMM_INSTALLED)

    def dmm_enabled(self) -> bool:
        return self.get(DMM_ENABLED)

    def scan_state(self) -> ScanState:
        """The scan as it is; nothing is cleared, and a scan goes on."""
        sweeps = reading(self.get(TRIGGER_COUNT))
        return ScanState(
            scanning=bool(self.get(OPERATION) & Operation.SCANNING),
            channels=self.get(SCAN_LIST),
            source=self.get(TRIGGER_SOURCE),
            interval_s=self.get(TRIGGER_TIMER),
            sweeps=None if sweeps is None else round(sweeps),
            monitoring=self.get(MONITOR),
            stored=self.get(STORED),
            overflowed=bool(self.get(QUESTIONABLE) & Questionable.MEMORY_OVERFLOW),
            alarms=bool(self.get(ALARM) & AlarmStatus.QUEUED),
        )

    def calibration_count(self) -> int:
        """How many calibration points were stored, the DAC channels' too;
        65535 is followed by 0 (p. 159)."""
        return self.get(CALIBRATION_COUNT)

    def calibration_message(self) -> str:
        return self.query("CAL:STR?").strip().strip('"')

    def calibration_secured(self) -> bool:
        return self.get(CALIBRATION_SECURED)

    def dmm_cycles(self) -> dict[str, int]:
        """The cycle count of each of DMM_RELAYS."""
        counts = self._counts("DIAG:DMM:CYCL?", len(DMM_RELAYS))
        return dict(zip(DMM_RELAYS, counts, strict=True))

    def relay_cycles(self, relays: Sequence[int]) -> dict[int, int]:
        """Each relay's cycle count.  Reads the slots first, and raises
        ValueError, the counts not asked for, for a relay its slot's module
        lacks."""
        modules = {slot.number: slot.module for slot in self.slots()}
        for relay in relays:
            number = relay % 100
            module = modules.get(relay - number)
            if module is None or number not in module.relays:
                raise ValueError(f"no relay {relay} with a cycle count")
        if not relays:
            return {}
        query = f"DIAG:REL:CYCL? {CHANNELS.format(tuple(relays))}"
        return dict(zip(relays, self._counts(query, len(relays)), strict=True))

    def _counts(self, query: str, number: int) -> list[int]:
        """The answer's integers; raises ValueError unless `number` of
        them."""
        answer = self.query(query)
        try:
            counts = [INT.parse(count) for count in answer.split(",")]
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error
        if len(counts) != number:
            raise ValueError(
                f"{self.resource_name}: {query} answered {len(counts)} counts,"
                f" not {number}: {answer!r}"
            )
        return counts


def _on_instrument(args: argparse.Namespace) -> None:
    """Open the instrument and do the verb's `act` with it."""
    resource = cli.resource(args.resource, args, section=CONFIG_SECTION)
    with HP34970A.at(resource) as instrument:
        args.act(instrument, args)


def _yes_no(state: bool) -> str:
    return "yes" if state else "no"


def _dmm(instrument: HP34970A) -> str:
    if not instrument.dmm_installed():
        return "not installed"
    return "enabled" if instrument.dmm_enabled() else "disabled"


def _status(instrument: HP34970A, args: argparse.Namespace) -> None:
    for slot in instrument.slots():
        print(f"slot {slot.number}: {slot}")
    print(f"internal DMM: {_dmm(instrument)}")
    scan = instrument.scan_state()
    print(f"scanning: {_yes_no(scan.scanning)}")
    print(f"scan list: {','.join(str(c) for c in scan.channels) or 'empty'}")
    print(f"trigger source: {scan.source.name.lower()}")
    if scan.source is TriggerSource.TIMER:
        print(f"interval: {scan.interval_s:g} s")
    print(f"sweeps: {'no end' if scan.sweeps is None else scan.sweeps}")
    print(f"monitor: {'on' if scan.monitoring else 'off'}")
    print(f"readings stored: {scan.stored}")
    print(f"readings lost: {_yes_no(scan.overflowed)}")
    print(f"alarms queued: {_yes_no(scan.alarms)}")
    print(f"calibration count: {instrument.calibration_count()}")
    print(f"calibration message: {instrument.calibration_message()}")
    secured = instrument.calibration_secured()
    print(f"calibration: {'secured' if secured else 'unsecured'}")


def _cycles(instrument: HP34970A, args: argparse.Namespace) -> None:
    relays: list[int] = args.relays
    if not relays:
        if instrument.dmm_installed():
            for name, count in instrument.dmm_cycles().items():
                print(f"internal DMM {name}: {count}")
        relays = [
            slot.number + relay
            for slot in instrument.slots()
            if slot.module is not None
            for relay in slot.module.relays
        ]
    for relay, count in instrument.relay_cycles(relays).items():
        print(f"{relay}: {count}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An HP 34970A data acquisition / switch unit, by SCPI."
    )
    cli.add_config_argument(parser)
    cli.add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    common_cli.add_verbs(
        verbs,
        run=_on_instrument,
        clear_help="erase the alarm queue; empty the event registers and the error"
        " queue (*CLS)",
        reset_help="the factory's settings: erases the stored readings, the scan"
        " list, the scaling and the alarm limits, and resets the modules (channels"
        " open, DACs 0 V); keeps the alarm queue (*RST)",
        preset_help="erases the stored readings and resets the modules (channels"
        " open, DACs 0 V); keeps the scan list, the scaling, the alarm limits and"
        " the alarm queue (SYST:PRES)",
    )
    verb = verbs.add_parser(
        "status",
        help="the modules, the internal DMM, the scan, the readings and alarms"
        " held, and the calibration's count, message and security",
    )
    verb.set_defaults(run=_on_instrument, act=_status)
    verb = verbs.add_parser("cycles", help="the relays' cycle counts")
    verb.add_argument(
        "relays",
        nargs="*",
        type=int,
        metavar="RELAY",
        help="slot and two digits, as 103 (default: the internal DMM's, and"
        " every module's)",
    )
    verb.set_defaults(run=_on_instrument, act=_cycles)
    args = parser.parse_args(arguments(argv))
    args.run(args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
