"""A fake HP 8753A behind a fake pyvisa resource, for tests."""

from collections import deque

import pyvisa
from pyvisa.constants import StatusCode

NO_ERRORS = '0,"NO ERRORS"'
SYNTAX_ERROR = '8,"SYNTAX ERROR"'
# The event status register's syntax error bit.
SYNTAX_BIT = 32
# The array formats: the one at power on, binary, and the ASCII one.
DEFAULT_FORM = "FORM1"
ASCII_FORM = "FORM4"
# The output command that is binary whatever the format.
LEARN_STRING = "OUTPLEAS"
# What a binary block starts with.
BLOCK_MARK = b"#A"
# What selects a measurement (appendix A, MEAS).
MEASUREMENTS = ("S11", "S21", "S12", "S22", "AR", "BR", "AB", "MEASA", "MEASB", "MEASR")
# What begins a calibration, and reads as 1 for the one in use.
CALIBRATIONS = ("CALIRESP", "CALIRAI", "CALIS111", "CALIS221", "CALIFUL2", "CALIONE2")
# What begins the editing of the frequency list and of a limit table.
EDIT_LIST = "EDITLIST"
EDIT_LIMITS = "EDITLIML"
# What selects the EEPROM, of an address's bits, and the value that does:
# PEEK then loads only the low byte.
EEPROM_SELECT = 0x1E0000
EEPROM_SELECTED = 0x0A0000
# A byte's and a word's highest value, and a word's sign bit.
BYTE_MASK = 0xFF
WORD_MASK = 0xFFFF
WORD_SIGN = 0x8000
# The mnemonics that are interrogated and answer 1 or 0 (appendix A; TESS
# from appendix B), 0 until `answers` says otherwise.  One that answers a
# number has no answer until `answers` holds it.
FLAGS = frozenset(
    {
        *MEASUREMENTS,
        *("LOGM", "PHAS", "DELA", "SMIC", "POLA", "LINM", "REAL", "SWR"),
        *("LINFREQ", "LOGFREQ", "LISFREQ", "POWS", "CWTIME"),
        *("AVERO", "CORR", "CONT", "TESS", "PSOFT", "LIMILINE", "LIMITEST"),
        *("CALK7MM", "CALK35MM", "CALKN50", "CALKN75", "CALKUSED"),
        *CALIBRATIONS,
        *("BANDPASS", "LOWPIMPU", "LOWPSTEP", "GATEO", "TIMDTRAN"),
        *("GATSMINI", "GATSNORM", "GATSWIDE", "GATSMAXI"),
    }
)


def _points(segment: list[str]) -> int:
    """A frequency list segment's points: POIN's, or one frequency's."""
    for command in segment:
        if command.startswith("POIN "):
            return int(command.split()[1])
    return 1


class Fake8753A:
    """Takes messages of commands ended by semicolons.

    `MNEMONIC?` is answered from `answers`, by mnemonic; a FLAGS mnemonic
    not there answers 0, and any other raises AssertionError: the driver
    asked what the manual has no answer for, or the test set none.  An
    `OUTP...` command outputs each message of its `outputs` entry, or, in
    another format than FORM4, its `blocks` entry if it has one; OUTPLEAS
    outputs its `blocks` entry in any format.  OPC?
    answers 1 at the next command that is not a query.  A command starting
    When `calibrations` is not None, calibrations are by parameter
    (p. 5-9): CORR? and a calibration type's query answer for the
    measurement selected, whatever `answers` holds.  A command starting
    with one of `unknown` queues a syntax error and sets its status bit,
    which a device clear clears.  One starting with a key of `refused`
    queues that key's error.  One in `silent` outputs nothing and never
    completes.  A message starting with one of `stalled` is not taken:
    its write times out.  EDITLIST and EDITLIML edit `tables`, a segment
    being the commands between its SADD and its SDON; SEDI of a number
    above the last segment's edits the last, and SEDI? answers the number
    of the segment edited, 1 in an empty table, where SDEL does nothing; EDITDONE of the
    frequency list makes POIN? answer its points in all.  One in `effects`
    changes `answers` when it is done.  A
    message written as bytes is commands, then, from the first `#A`, a
    block, kept in `received`.  PEEL sets an address, made even; PEEK
    latches the word of `memory` there, sign-extended, or its low byte at
    an EEPROM address, or the `peeked` entry of the address; OUTPACTI
    outputs what was latched as a 24-character number.  POKE is never
    taken: AssertionError.
    """

    def __init__(self) -> None:
        self.timeout = 2000.0
        self.read_termination = ""
        self.write_termination = ""
        # Every message written, in order.
        self.written: list[str] = []
        # The resource's timeout, ms, when each message was written.
        self.timeouts: list[float] = []
        # The block of each message written as bytes, in order.
        self.received: list[bytes] = []
        # Replies waiting to be read.
        self.output: deque[str] = deque()
        # Bytes waiting to be read by count.
        self.raw = bytearray()
        # Mnemonic -> what its query answers.
        self.answers: dict[str, str] = {}
        # Output command -> the messages it outputs.
        self.outputs: dict[str, list[str]] = {}
        # Output command -> the bytes it outputs in a binary form.
        self.blocks: dict[str, bytes] = {}
        # The measurement selected, S11 after a preset (table A-1).
        self.measurement = "S11"
        # Measurement -> the calibration that corrects it; None for
        # correction as `answers` has it.
        self.calibrations: dict[str, str] | None = None
        # The array format last set.
        self.form = DEFAULT_FORM
        self.errors: deque[str] = deque()
        # The event status register.
        self.status = 0
        self.unknown: set[str] = set()
        # Mnemonic -> the error a command starting with it queues.
        self.refused: dict[str, str] = {}
        self.silent: set[str] = set()
        self.stalled: set[str] = set()
        # Command -> the answers it changes.
        self.effects: dict[str, dict[str, str]] = {}
        # What is edited, EDITLIST or EDITLIML; None for neither.
        self.editing: str | None = None
        # Table -> its segments, each the commands that defined it.
        self.tables: dict[str, list[list[str]]] = {EDIT_LIST: [], EDIT_LIMITS: []}
        # The index of the segment edited, in the table edited.
        self.segment = 0
        # Bus address -> the 16-bit word there, unsigned.
        self.memory: dict[int, int] = {}
        # Bus address -> what OUTPACTI answers after a PEEK there, in
        # place of the memory's word.
        self.peeked: dict[int, str] = {}
        # The address PEEL last set; None for none yet.
        self.address: int | None = None
        # What PEEK last latched for OUTPACTI; None for nothing yet.
        self.active: str | None = None
        # OPC? has been sent and the command it waits for has not.
        self.waiting = False
        self.clears = 0
        self.closed = False

    def write(self, message: str) -> int:
        assert message.endswith(";"), message
        self.written.append(message)
        self.timeouts.append(self.timeout)
        if any(message.startswith(start) for start in self.stalled):
            raise pyvisa.errors.VisaIOError(StatusCode.error_timeout)
        for command in filter(None, message.split(";")):
            self._do(command)
        return len(message)

    def write_raw(self, message: bytes) -> int:
        commands, mark, block = message.partition(BLOCK_MARK)
        self.write(commands.decode("ascii"))
        self.received.append(mark + block)
        return len(message)

    def _peek(self) -> str:
        """What PEEK latches: the word at the address PEEL set."""
        assert self.address is not None, "PEEK with no PEEL before it"
        if self.address in self.peeked:
            return self.peeked[self.address]
        word = self.memory[self.address]
        if self.address & EEPROM_SELECT == EEPROM_SELECTED:
            value = word & BYTE_MASK
        else:
            value = (word & WORD_MASK) - (2 * WORD_SIGN if word & WORD_SIGN else 0)
        return f"{value:24.15E}"

    def _do(self, command: str) -> None:
        assert not command.startswith("POKE"), "POKE writes memory: never sent"
        if command in self.silent:
            self.waiting = False
        elif command == "OPC?":
            self.waiting = True
        elif command == "ESR?":
            self.output.append(str(self.status))
            self.status &= SYNTAX_BIT
        elif command.endswith("?"):
            self.output.append(self._answer(command[:-1]))
        elif command == "OUTPERRO":
            self.output.append(self.errors.popleft() if self.errors else NO_ERRORS)
        elif command == "OUTPACTI":
            assert self.active is not None, "OUTPACTI with no PEEK before it"
            self.output.append(self.active)
        elif command in self.blocks and (
            self.form != ASCII_FORM or command == LEARN_STRING
        ):
            self.raw += self.blocks[command]
        elif command.startswith("OUTP") and command not in self.unknown:
            self.output.extend(self.outputs[command])
        else:
            if command.startswith("FORM"):
                self.form = command
            if command in MEASUREMENTS:
                self.measurement = command
            if command.startswith("PEEL "):
                self.address = int(command.split()[1]) & ~1
            if command == "PEEK":
                self.active = self._peek()
            self._edit(command)
            if any(command.startswith(mnemonic) for mnemonic in self.unknown):
                self.errors.append(SYNTAX_ERROR)
                self.status |= SYNTAX_BIT
            self.errors.extend(
                error
                for mnemonic, error in self.refused.items()
                if command.startswith(mnemonic)
            )
            self.answers.update(self.effects.get(command, {}))
            if self.waiting:
                self.output.append("1")
            self.waiting = False

    def _edit(self, command: str) -> None:
        """A table's editing, as p. 3-11 and 7-12 have it."""
        if command in self.tables:
            self.editing, self.segment = command, 0
        if self.editing is None:
            return
        table = self.tables[self.editing]
        if command == "EDITDONE":
            if self.editing == EDIT_LIST:
                self.answers["POIN"] = str(sum(map(_points, table)))
            self.editing = None
        elif command == "SADD":
            table.append([])
            self.segment = len(table) - 1
        elif command.startswith("SEDI "):
            self.segment = min(int(command.split()[1]), max(len(table), 1)) - 1
        elif command == "SDEL":
            del table[self.segment : self.segment + 1]
            self.segment = min(self.segment, max(len(table), 1) - 1)
        elif command != "SDON" and self.segment < len(table):
            table[self.segment].append(command)

    def _answer(self, mnemonic: str) -> str:
        if self.calibrations is not None:
            calibration = self.calibrations.get(self.measurement)
            if mnemonic == "CORR":
                return str(int(calibration is not None))
            if mnemonic in CALIBRATIONS:
                return str(int(calibration == mnemonic))
        if mnemonic in self.answers:
            return self.answers[mnemonic]
        if mnemonic == "SEDI":
            assert self.editing is not None, "SEDI? with no table edited"
            return f"{self.segment + 1:.15E}"
        assert mnemonic in FLAGS, f"{mnemonic}? has no answer"
        return "0"

    def read(self) -> str:
        if not self.output:
            raise pyvisa.errors.VisaIOError(StatusCode.error_timeout)
        return self.output.popleft() + "\n"

    def read_bytes(self, count: int) -> bytes:
        if len(self.raw) < count:
            raise pyvisa.errors.VisaIOError(StatusCode.error_timeout)
        taken, self.raw = bytes(self.raw[:count]), self.raw[count:]
        return taken

    def clear(self) -> None:
        self.clears += 1
        self.output.clear()
        self.raw.clear()
        self.waiting = False
        self.status &= ~SYNTAX_BIT

    def close(self) -> None:
        self.closed = True
