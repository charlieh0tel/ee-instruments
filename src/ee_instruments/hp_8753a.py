"""HP 8753A 300 kHz to 3 GHz vector network analyzer, by its HP-IB mnemonics.

Written from the Operating and Programming Manual, 08753-99001, July 1988
(third_party/hp/), chapter 11 and its appendixes A (key select codes) and
B (HP-IB only commands).  Pages below are that manual's.

The language is not SCPI.  A command is a key's mnemonic, a number or ON
or OFF after it where it takes one, and a semicolon; `?` after a mnemonic
reads it (p. 11-14).  Numbers are sent without an exponent, which the
manual's valid characters (p. 11-11) do not include.

- `wait()` is `OPC?;NOOP;`: OPC? before one of the commands that can be waited
  for, of which NOOP is one, answers 1 when it is done (p. 11-13, table 11-1).
  `preset()` and `take_sweep()` wait the same way on PRES, SING and NUMG, for
  no longer than a time given.
- `errors()` reads the error queue with OUTPERRO until it answers error 0
  (p. 11-32), then the event status register with ESR?, and reports its
  query, execution and syntax error bits (table 11-5).  A syntax error is
  cleared only by a device clear (p. 11-9), which `errors()` then sends.
  `open()` keeps what it reads as `errors_at_open`, which the errors verb
  prints first.
- `data()` is `FORM2;OUTPDATA;`: the active channel's trace, error
  corrected if correction is on, a real and an imaginary part a point,
  before the display format is applied (p. 11-28, appendix B).  FORM2 is
  binary: `#A`, a two-byte count of the bytes that follow, then IEEE
  32-bit floating point numbers, 8 bytes a point (p. 11-16), which
  pyvisa's block reader does not take.  The header is read, then the
  bytes it counts, then a device clear empties the output buffer
  (p. 11-9).  `FORM4;OUTPDATA;`, ASCII with no header (p. 11-16), is
  the fallback: `data(binary=False)`.  The format stays as `data()` set it,
  which changes no transfer but an array's: OUTPLIML is FORM4 whatever
  it is (appendix B), and a marker's output is not an array's
  (p. 11-16).
- `frequencies_hz()` is worked out from the start, stop, number of points
  and sweep type read back: the 8753A has no command for the list.  In a
  list frequency sweep it is the first of the four numbers a point that
  OUTPLIML gives (appendix B).
- `plot()` is OUTPPLOT, the display as HP-GL for a plotter, read to its
  end (p. 11-37, 11-38); there is no bitmap dump.  ee_instruments.hpgl
  draws it.
- `set_frequency_list()` defines the frequency list and selects the list
  sweep, by the edit list keys (p. 11-18): EDITLIST, then SADD, the
  segment's STAR, STOP and POIN (CWFREQ for one frequency) and SDON a
  segment, then EDITDONE and LISFREQ.  A list has 30 segments and 1632
  points at most (p. 3-10) and is common to both channels.  No command
  empties the list, so its segments are counted and deleted first
  (`SEDI 1;SDEL;` each).  The count is `SEDI 30;SEDI?;`: SEDI of a
  number above the last segment's edits the last, and SEDI? answers its
  number; a list with none answers 1 as a list of one does, so 1 is
  deleted once, and SDEL in an empty table queues no error (seen on an
  8753A's limit table with 0, 1 and 3 segments; its frequency list
  answered 1 with none or one).  POIN? is then read, the points
  displayed being the list's total (p. 3-4), and a total that is not
  the new segments' raises: segments were left in the list.
- `set_power_sweep()` and `set_cw_time_sweep()` select POWS or CWTIME before
  CWFREQ, which would itself select the CW time sweep (p. 3-5).  In a
  power sweep STAR and STOP are powers, dBm (p. 3-10); in a CW time sweep
  the points are evenly apart over the sweep time (p. 3-10), and the
  preset's start time is 0 (table A-1).  `stimulus_values()` is then each
  point's dBm or seconds, worked out from STAR?, STOP? and POIN?;
  `frequencies_hz()` refuses both sweeps, and so does the Touchstone file.
- `save_register()` and `recall_register()` are SAVEn and RECAn, n from 1 to
  5, each waited for (table 11-1).  A register holds the instrument
  state with its frequency list, limit tables and titles, in memory kept
  72 hours at least without power; a calibration that is on and the
  memory traces are saved with it in memory lost at power off (p. 10-1,
  10-2, 11-33).  A recall leaves the active channel not known.
- `learn_string()` is OUTPLEAS, the instrument state as one block: the
  front panel settings, the frequency list and the limit tables, but no
  calibration, calibration kit, trace, memory trace or user graphics
  (p. 11-18, 11-33).  It is of a fixed length, 3000 bytes at most
  (p. 11-33), in FORM1 whatever the format set (appendix B): `#A`, a
  two-byte count, then that many bytes (p. 11-16, 11-34), read as a
  data array is and returned header and all.  `restore_learn_string()` is
  `FORM1;INPULEAS;` and the block as it was read, in one message with
  nothing after it: an array is received in the format set (p. 11-16),
  and appendix B says of INPULEAS only that it accepts the learn string.
  INPULEAS cannot be waited for (table 11-1), so `OPC?;NOOP;` follows
  it.  The active channel is then not known.
- `read_memory()` reads the EEPROM by address, a word a message:
  `PEEL n;PEEK;OUTPACTI;`.  PEEL sets an address, in decimal; PEEK
  loads the 16-bit word there, sign-extended, as the value OUTPACTI
  then outputs (appendix B: the active function's value), and becomes
  the active function on the display.  PEEL and PEEK are the revision
  1.00 firmware's, not the manual's.  The EEPROM's 2048 bytes are one
  to an even address from 0xA0000, the low byte of what is read.
  Nothing is written: the firmware's POKE is never sent.  The error
  queue is read after the first word and after the last.  The
  battery-backed CMOS RAM (`CMOS_RAM`) is not among `READABLE_MEMORY`:
  an 8753A stopped answering part way through a read of it, until its
  power was cycled.  `force=True` reads it, or any `Memory`, all the
  same, as `dump-ram --force` does, but for the firmware's task
  stacks (`CMOS_RAM_STACKS`), unless given `--stacks`: the file has
  `NOT_READ` for their bytes.  The dump verbs hold the sweep
  while they read, and leave the analyzer sweeping or holding as found.
- `set_limit_table()` replaces the active channel's limit table by the
  edit limits keys (p. 11-19, 11-20): EDITLIML, then SADD, the segment's
  type (LIMTSL, LIMTFL or LIMTSP), LIMS, LIMU, LIML and SDON a segment,
  then EDITDONE.  A table has 15 segments at most (p. 7-8); they are
  counted (`SEDI 15;SEDI?;`) and deleted first, as the frequency list's
  are.  A limit is within
  +/-500 of the format's unit (appendix A, note 3); the stimulus value,
  in the sweep's unit, is left to the analyzer to refuse.  Nothing read
  back shows a segment left in a limit table: OUTPLIML is by point, not
  by segment.
- `limit_results()` is OUTPLIML, a point's stimulus value, result (1 pass,
  0 fail, -1 not tested) and upper and lower limits (appendix B);
  `limit_at_marker()` is OUTPLIMM, the same at the active marker.
  OUTPLIMF, the failed points only, is not read: nothing says how many
  it sends.  `limit_failed()` is ESB?, event status register B, bits 3
  and 4 (p. 11-20), which latch a failure and which reading clears; the
  two are not told apart, since table 11-5 has bit 3 as channel 1 and
  figure 11-6 has it as channel 2.
- `measure_columns()` is `measure_each()` with whether error correction was
  on for each measurement, CORR? read once the measurement is selected:
  calibrations are parameter-specific, and the analyzer uses what it has
  for the parameter selected (p. 5-9).  It refuses a measurement with
  correction off, and several measurements under a calibration that is
  not a two-port one, unless told uncorrected data will do; the
  Touchstone file's comments then say which columns were corrected.
- S11, S21, S12 and S22 switch an HP 85046A/B S-parameter test set, which
  TESS? reports (appendix B).  With another test set S12 and S22 are for
  a device reversed by hand (p. 4-5), so `measure_each()` refuses forward
  and reverse parameters together without one.
- `define_kit()` defines the user calibration kit by modifying a built-in
  one, which is first selected (p. 5-28, step 1), then as the example on
  p. 11-25 goes on: MODI1, each standard by DEFS, its type and its
  values, FIXE for a load, COAX, STDD, then LABK, KITD and SAVEUSEK.
  The example itself starts from the user kit (CALKUSED, after a
  preset) and assigns every class (SPECS11A and the rest, LABES11A);
  here the classes stay the built-in kit's.  A kit file's standards are
  coaxial and its loads fixed, as the example's are.  A number
  is in basic units (p. 11-12): OFSD seconds, MINF and MAXF hertz, OFSZ
  ohms, OFSL taken to be ohm/s; C0 to C3 are in table 5-2's units, as the
  example's `C0 79.4` is.  A preset selects the 7 mm kit (table A-1), so
  `select_kit()` follows one.  A kit's label cannot be read: LABK has no
  query, and OUTPCALK is binary only.
- `calibrate()` makes a calibration as p. 11-20 lists it: the type begun
  (CALIS111 and the rest), each class called (table 11-2), a standard
  chosen with STANA or STANB where a class has one for each sex of test
  port, a two-port's three parts each closed (REFD, TRAD, ISOD), then
  SAV1, SAV2 or RESPDONE, which work the coefficients out and turn
  correction on.  One that stops part way, at a timeout, an error or
  the operator's leaving, leaves the analyzer in the sequence, which
  RESC resumes from the front panel (p. 5-11).  A class of one standard
  measures it when called; that, or the STAN, is waited for with OPC?
  (appendix A's note 1), as on p. 11-22.  The manual's text has SAVE2
  (p. 11-20); SAV2 is appendix A's and table 11-1's.  Response and
  isolation is not made: the manual gives its
  mnemonics (RAIRESP, RAIISOL, RAID) but not their order.  A calibration
  is of the stimulus it was made at (p. 5-9), and a preset clears it.
- `read_calibration()` is `FORM4;OUTPCALCnn;` for each error coefficient
  array the calibration's type has (table 11-3: one for a response, two
  for response and isolation, three for a one-port, twelve for a
  two-port), each read as a data array is, with the measurement
  selected.  `restore_calibration()` is appendix B's sequence for
  INPUCALC: the type's CALI command, each array, SAVC, then a sweep.  An
  array is of the active channel's number of points (p. 11-14), so the
  stimulus is set first; and a response or response and isolation
  calibration is of the measurement selected when it is begun (p. 5-9),
  so the file's measurement is selected before the CALI command, and
  such a calibration is refused when neither the file nor the caller
  says what it was made on.
- `set_transform()` is Option 010's transform to the time domain
  (chapter 8; appendix A, SYSTEM, Transform): the mode (BANDPASS,
  LOWPIMPU or LOWPSTEP), the window (WINDMINI, WINDNORM, WINDMAXI, or
  WINDOW and a width in seconds, its range "state dependent"), then
  TIMDTRANON or TIMDTRANOFF, then CENT and SPAN, which with the
  transform on are times (p. 8-4), within +/-1 over the frequency step
  (appendix A, note 2): they are left to the analyzer to refuse, the
  frequency step not being known with the transform on.  It refuses the
  transform on in a sweep other than the linear frequency sweep, which
  it reads first: the analyzer transforms the CW time sweep too, but to
  frequency (p. 8-22), and refuses the others (p. 12-6).  The
  preset is the transform off, bandpass, the normal window, and -20 to
  20 ns (table A-1).  `transform()` is TIMDTRAN?, which appendix A does
  not list and the analyzer answers, the mode and WINDOW?; the window
  keys are not read.  `set_low_pass_frequencies()` is SETF (p. 8-7).
  The transform of a CW time sweep, its demodulation (DEMO...) and the
  window of the memory trace (WINDUSEM) are not made.
- `set_gate()` is the gate: its shape (GATSMINI, GATSNORM, GATSWIDE,
  GATSMAXI), GATECENT and GATESPAN, then GATEOON or GATEOOFF; a negative
  span removes what is inside the gate (p. 8-21).  The center and span
  are sent, not the ends, since a negative span is a span's.  The
  preset is the gate off, normal, and -10 to 10 ns (table A-1).
- Without Option 010 the analyzer reports "OPTIONAL FUNCTION; NOT
  INSTALLED" (p. 12-4); no query says whether it is installed.  A
  setter refused with it raises `NotInstalled`, an `InstrumentError`.

Settings are for the active channel, which `set_channel()` selects and no
query reads.  `set_correction()` turns an existing calibration on or off
(CORR, appendix A).

`channel()` is the active channel as this driver last made it, not as the
analyzer reports it: 1 after `preset()` (table A-1), what `set_channel()` set,
and None when not known, as on open or after `recall_register()` or
`restore_learn_string()`.  The front panel can change it unseen.  The
command opens the analyzer anew each run, so it never knows the channel
and `state` does not print one.

A read with nothing to say queues 31, "CAUTION: ADDRESSED TO TALK WITH
NOTHING TO SAY", so `open()` makes none.

As a command, `hp_8753a VERB`: see `main()`.

# Testing

.. include:: ../../docs/testing/hp_8753a.md
   :start-line: 2
"""

import argparse
import hashlib
import logging
import math
import re
import struct
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Self

import pyvisa

from ee_instruments.calibration_file import SavedCalibration
from ee_instruments.calibration_kit import Kit, StandardType
from ee_instruments.calibration_kit import parse as parse_kit
from ee_instruments.hpgl import svg
from ee_instruments.network_analyzer import (
    REVERSE,
    TWO_PORT,
    AveragingState,
    Format,
    Measurement,
    NetworkAnalyzer,
    Stimulus,
    StimulusState,
    Sweep,
    spaced,
)
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INT,
    MAX_ERRORS,
    MS_PER_S,
    NO_ANSWER,
    NO_ERROR,
    Codec,
    E,
    InstrumentError,
    MessageInstrument,
    Parameter,
    SettingsMismatch,
    resource_manager,
)
from ee_instruments.touchstone import check_frequencies, ports_of, touchstone
from ee_instruments.units import SI_EPILOG, arguments, si_number

# The address it ships with (p. 11-8).
FACTORY_ADDRESS = 16
# Behind the bench's HP-IB gateway.
DEFAULT_RESOURCE = f"TCPIP::e5810a::gpib0,{FACTORY_ADDRESS}::INSTR"
# What the command takes when not told: the preset's (table A-1).
PRESET_POINTS = 201
PRESET_POWER_DBM = 0.0
PRESET_IF_BANDWIDTH_HZ = 3000
# How long the command waits for a sweep when not told.
SWEEP_TIMEOUT_S = 60.0
# What ends a command (p. 11-12).
TERMINATOR = ";"

# Event status register bit -> the error it reports (table 11-5).
logger = logging.getLogger(__name__)

EVENT_ERRORS = {4: "query error", 16: "execution error", 32: "syntax error"}
SYNTAX_ERROR = "syntax error"
# Error queue numbers that tell what the analyzer did with a setting it
# took, and are no refusal: 11, "CAUTION: SWEEP TIME INCREASED", which an
# 8753A queued for points and an IF bandwidth that lengthen the sweep.
# Other cautions are refusals ("CAUTION: SYNTAX ERROR" is 33).
NOTICES = frozenset({11})
# What OPC? answers when the command after it is done (p. 11-13).
COMPLETE = 1
# A command that does nothing and can be waited for (table 11-1).
NO_OPERATION = "NOOP"
PRESET = "PRES"
# How long a preset may take.
PRESET_TIMEOUT_S = 30.0
# How long each message of an array or a plot may take to come.
ARRAY_TIMEOUT_S = 60.0
# ASCII array transfers (p. 11-16).
ASCII_FORMAT = "FORM4"
# Binary array transfers: IEEE 32-bit floating point, 8 bytes a point,
# "with full resolution" (p. 11-16).  The analyzer's own format, FORM1,
# is 6 bytes a point, so FORM3's 64 bits, 16 bytes a point, hold no more.
BINARY_FORMAT = "FORM2"
OUTPUT_DATA = "OUTPDATA"
OUTPUT_ERROR = "OUTPERRO"
OUTPUT_MARKER = "OUTPMARK"
OUTPUT_LIMITS = "OUTPLIML"
OUTPUT_PLOT = "OUTPPLOT"
# OUTPLIML's numbers a point, the first the stimulus (appendix B).
LIMIT_FIELDS = 4
# OUTPMARK's numbers (appendix B).
MARKER_FIELDS = 3
SINGLE = "SING"
HOLD = "HOLD"
CONTINUOUS = "CONT"
AUTOSCALE = "AUTO"
MARKERS_OFF = "MARKOFF"
RESTART_AVERAGING = "AVERREST"
# The sweep time that asks for the fastest sweep (p. 11-17).
FASTEST_S = 0.0
# A log sweep of less than this ratio of stop to start reverts to linear:
# two octaves (p. 3-9).
MIN_LOG_RATIO = 4.0
MARKERS = range(1, 5)
CHANNELS = (1, 2)
# The active channel after a preset (table A-1).
PRESET_CHANNEL = 1
# The most sweeps NUMG takes (appendix A).
MAX_SWEEPS = 999
# A number as the analyzer writes one, its exponent of two digits at most
# so that numbers run together still part.
NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d{1,2})?")

# Mnemonics, appendix A: MEAS.
MEASUREMENTS = {
    Measurement.S11: "S11",
    Measurement.S21: "S21",
    Measurement.S12: "S12",
    Measurement.S22: "S22",
    Measurement.A_R: "AR",
    Measurement.B_R: "BR",
    Measurement.A_B: "AB",
    Measurement.A: "MEASA",
    Measurement.B: "MEASB",
    Measurement.R: "MEASR",
}
# FORMAT.
FORMATS = {
    Format.LOG_MAGNITUDE: "LOGM",
    Format.PHASE: "PHAS",
    Format.DELAY: "DELA",
    Format.SMITH: "SMIC",
    Format.POLAR: "POLA",
    Format.LINEAR_MAGNITUDE: "LINM",
    Format.REAL: "REAL",
    Format.SWR: "SWR",
}
# MENU (stimulus), sweep type.
SWEEPS = {
    Sweep.LINEAR: "LINFREQ",
    Sweep.LOG: "LOGFREQ",
    Sweep.LIST: "LISFREQ",
    Sweep.POWER: "POWS",
    Sweep.CW_TIME: "CWTIME",
}


class Search(StrEnum):
    """Where a marker search puts the active marker."""

    MAXIMUM = "max"
    MINIMUM = "min"


# MKR FCTN.
SEARCHES = {Search.MAXIMUM: "SEAMAX", Search.MINIMUM: "SEAMIN"}


def _format_decimal(value: float) -> str:
    """Without an exponent, however small or large."""
    return format(Decimal(FLOAT.format(value)), "f")


def _parse_flag(answer: str) -> bool:
    """1 or 0, in any number form."""
    number = float(answer)
    if number not in (0, 1):
        raise ValueError(f"not 0 or 1: {answer!r}")
    return bool(number)


DECIMAL = Codec(_format_decimal, float)
FLAG = Codec(BOOL.format, _parse_flag)


@dataclass(frozen=True, kw_only=True)
class Switch(Parameter[bool]):
    """A function turned on or off by ON or OFF straight after its
    mnemonic, and read as 1 or 0."""

    codec: Codec[bool] = FLAG

    def command(self, value: bool) -> str:
        return self.header + self.codec.format(value)


START = Parameter(header="STAR", codec=DECIMAL)
STOP = Parameter(header="STOP", codec=DECIMAL)
POINT_COUNT = Parameter(header="POIN", codec=INT)
POWER_DBM = Parameter(header="POWE", codec=DECIMAL)
SWEEP_TIME_S = Parameter(header="SWET", codec=DECIMAL)
IF_BANDWIDTH_HZ = Parameter(header="IFBW", codec=INT)
AVERAGING_FACTOR = Parameter(header="AVERFACT", codec=INT)
AVERAGING = Switch(header="AVERO")
CORRECTION = Switch(header="CORR")
# The softkey labels in a plot (appendix B).
PLOT_SOFTKEYS = Switch(header="PSOFT")
# Whether an 85046A/B S-parameter test set is there; read only.
TEST_SET = Parameter(header="TESS", codec=FLAG)
# Sweeping continuously, not held; read only.
SWEEPING = Parameter(header=CONTINUOUS, codec=FLAG)
# Sweeps to take, then hold.
GROUPS = Parameter(header="NUMG", codec=INT)
# The event status register, which reading clears; read only.
EVENT_STATUS = Parameter(header="ESR", codec=INT)


@dataclass(frozen=True, kw_only=True)
class MarkerState:
    """The active marker as the analyzer has it.  What `value` and
    `auxiliary` are depends on the display format (table 11-4): dB and
    nothing for log magnitude, a real and an imaginary part for a Smith
    chart."""

    value: float
    auxiliary: float
    # Hz in a frequency sweep.
    stimulus: float


def _sweep_time_command(sweep_time_s: float | None) -> str:
    """None is the fastest: SWET 0 (p. 11-17)."""
    return SWEEP_TIME_S.command(FASTEST_S if sweep_time_s is None else sweep_time_s)


@dataclass(frozen=True, kw_only=True)
class Column:
    """One measurement's trace, as a column of a Touchstone file."""

    measurement: Measurement
    # Error correction was on for this measurement when it was swept.
    corrected: bool
    points: list[complex]


class Uncorrected(RuntimeError):
    """A measurement no calibration corrects, where one was required."""


def _stimulus_commands(stimulus: Stimulus) -> list[str]:
    """A linear sweep first, in which start and stop are frequencies; a log
    sweep after its ends, since one of less than two octaves reverts to
    linear; the sweep time last, since the others lengthen it."""
    sent = [
        SWEEPS[Sweep.LINEAR],
        POINT_COUNT.command(stimulus.points),
        IF_BANDWIDTH_HZ.command(stimulus.if_bandwidth_hz),
        POWER_DBM.command(stimulus.power_dbm),
        START.command(stimulus.start_hz),
        STOP.command(stimulus.stop_hz),
    ]
    if stimulus.sweep is not Sweep.LINEAR:
        sent.append(SWEEPS[stimulus.sweep])
    return [*sent, _sweep_time_command(stimulus.sweep_time_s)]


def numbers(text: str) -> list[float]:
    """Every number in an answer, however they are separated."""
    return [float(number) for number in NUMBER.findall(text)]


def pairs(found: Sequence[float]) -> list[complex]:
    """An array's numbers, a real and an imaginary part a point, as
    complex numbers.  Raises ValueError for an odd number of them."""
    return [complex(*pair) for pair in zip(found[::2], found[1::2], strict=True)]


# What a binary array starts with (p. 11-16).
BLOCK_MARK = b"#A"
# A binary array's header: the mark, then the number of bytes that follow
# as a 16-bit integer (p. 11-16).  The manual does not give the byte
# order: high byte first is assumed, here and in BLOCK_POINT.
BLOCK_HEADER = struct.Struct(">2sH")
# A FORM2 point: a real and an imaginary part (p. 11-16).
BLOCK_POINT = struct.Struct(">ff")


def _block_size(header: bytes) -> int:
    """The number of bytes that follow a binary array's header.  Raises
    ValueError for what is not one."""
    if len(header) != BLOCK_HEADER.size:
        raise ValueError(
            f"block header of {len(header)} bytes, not {BLOCK_HEADER.size}"
        )
    mark, size = BLOCK_HEADER.unpack(header)
    if mark != BLOCK_MARK:
        raise ValueError(f"block header {header!r}: no {BLOCK_MARK!r}")
    return int(size)


def _block_payload(block: bytes) -> bytes:
    """The bytes after a binary array's header.  Raises ValueError for a
    bad header and for more or fewer bytes after it than it counts."""
    header, payload = block[: BLOCK_HEADER.size], block[BLOCK_HEADER.size :]
    size = _block_size(header)
    if len(payload) != size:
        raise ValueError(f"block of {len(payload)} bytes, not the {size} of its header")
    return payload


def _block_points(block: bytes) -> list[complex]:
    """A FORM2 array, header and all, as complex numbers.  Raises
    ValueError as _block_payload() does, and for a count that is not of
    whole points."""
    payload = _block_payload(block)
    size = len(payload)
    if size % BLOCK_POINT.size:
        raise ValueError(
            f"block of {size} bytes: not whole points of {BLOCK_POINT.size}"
        )
    return [complex(*pair) for pair in BLOCK_POINT.iter_unpack(payload)]


# The list frequency sweep (p. 3-10 to 3-13, 11-18; appendix A, MENU).
# The most segments a frequency list has, and points in all of them
# (p. 3-10).
MAX_LIST_SEGMENTS = 30
MAX_LIST_POINTS = 1632
EDIT_LIST = "EDITLIST"
# These edit a limit table as they do a frequency list (p. 11-19).
ADD_SEGMENT = "SADD"
SEGMENT_DONE = "SDON"
DELETE_SEGMENT = "SDEL"
EDIT_DONE = "EDITDONE"
# The segment edited, from 1.
SEGMENT = Parameter(header="SEDI", codec=INT)
CW_FREQUENCY_HZ = Parameter(header="CWFREQ", codec=DECIMAL)
# What deletes a table's first segment.
DELETE_FIRST = (SEGMENT.command(1), DELETE_SEGMENT)


@dataclass(frozen=True, kw_only=True)
class ListSegment:
    """A segment of a frequency list: `points` frequencies evenly from
    `start_hz` to `stop_hz`, or one frequency (p. 3-12).  Raises ValueError
    for one that goes down, or whose points do not suit its ends."""

    start_hz: float
    stop_hz: float
    points: int

    def __post_init__(self) -> None:
        if not self.start_hz <= self.stop_hz:
            raise ValueError(f"start {self.start_hz} Hz above stop {self.stop_hz} Hz")
        if self.points < 1:
            raise ValueError(f"{self.points} points: fewer than 1")
        if (self.points == 1) != (self.start_hz == self.stop_hz):
            raise ValueError(
                f"{self.points} points from {self.start_hz} to {self.stop_hz} Hz"
            )

    @classmethod
    def centered(cls, *, center_hz: float, span_hz: float, points: int) -> Self:
        """The segment of `span_hz` about `center_hz`."""
        return cls(
            start_hz=center_hz - span_hz / 2,
            stop_hz=center_hz + span_hz / 2,
            points=points,
        )

    @classmethod
    def stepped(cls, *, start_hz: float, stop_hz: float, step_hz: float) -> Self:
        """The segment in steps of `step_hz`.  Raises ValueError unless
        its span is a whole number of them."""
        if not step_hz > 0:
            raise ValueError(f"a step of {step_hz} Hz: not positive")
        steps = (stop_hz - start_hz) / step_hz
        if not math.isclose(steps, round(steps)):
            raise ValueError(
                f"{start_hz} to {stop_hz} Hz: not a whole number of steps of"
                f" {step_hz} Hz"
            )
        return cls(start_hz=start_hz, stop_hz=stop_hz, points=round(steps) + 1)

    @classmethod
    def cw(cls, frequency_hz: float) -> Self:
        """The segment of one frequency."""
        return cls(start_hz=frequency_hz, stop_hz=frequency_hz, points=1)

    def frequencies_hz(self) -> list[float]:
        if self.points == 1:
            return [self.start_hz]
        return spaced(Sweep.LINEAR, self.start_hz, self.stop_hz, self.points)


def _frequency_list_commands(segments: Sequence[ListSegment]) -> list[str]:
    """What fills a frequency list that is being edited (EDITLIST) and
    empty, and selects the list sweep (p. 11-18).  A segment added is a
    copy of another (p. 3-11), so each is given its ends and its
    points."""
    sent = []
    for segment in segments:
        sent.append(ADD_SEGMENT)
        if segment.points == 1:
            sent.append(CW_FREQUENCY_HZ.command(segment.start_hz))
        else:
            sent += [
                START.command(segment.start_hz),
                STOP.command(segment.stop_hz),
                POINT_COUNT.command(segment.points),
            ]
        sent.append(SEGMENT_DONE)
    return [*sent, EDIT_DONE, SWEEPS[Sweep.LIST]]


# The power and CW time sweeps (p. 3-5, 3-10; appendix A, MENU).
# The sweeps at one frequency.
ONE_FREQUENCY = frozenset({Sweep.POWER, Sweep.CW_TIME})
# What a sweep's stimulus values are in; Hz for the others.
STIMULUS_UNITS = {Sweep.POWER: "dBm", Sweep.CW_TIME: "s"}
FREQUENCY_UNIT = "Hz"


@dataclass(frozen=True, kw_only=True)
class PowerSweep:
    """A sweep of the source's power at one frequency, to make.  Raises
    ValueError for one that does not go up."""

    cw_hz: float
    start_dbm: float
    stop_dbm: float
    points: int
    if_bandwidth_hz: int
    # None is the fastest the analyzer can make it.
    sweep_time_s: float | None = None

    def __post_init__(self) -> None:
        if not self.start_dbm < self.stop_dbm:
            raise ValueError(
                f"start {self.start_dbm} dBm not below stop {self.stop_dbm} dBm"
            )


@dataclass(frozen=True, kw_only=True)
class CwTimeSweep:
    """A sweep of time at one frequency and power, to make: `points`
    samples evenly over the sweep time (p. 3-10)."""

    cw_hz: float
    power_dbm: float
    points: int
    if_bandwidth_hz: int
    # None is the fastest the analyzer can make it.
    sweep_time_s: float | None = None


def _power_sweep_commands(sweep: PowerSweep) -> list[str]:
    """The power sweep first: CWFREQ in another sweep selects the CW time
    sweep (p. 3-5), and STAR and STOP are then powers.  The sweep time
    last, since the others lengthen it."""
    return [
        SWEEPS[Sweep.POWER],
        CW_FREQUENCY_HZ.command(sweep.cw_hz),
        POINT_COUNT.command(sweep.points),
        IF_BANDWIDTH_HZ.command(sweep.if_bandwidth_hz),
        START.command(sweep.start_dbm),
        STOP.command(sweep.stop_dbm),
        _sweep_time_command(sweep.sweep_time_s),
    ]


def _cw_time_commands(sweep: CwTimeSweep) -> list[str]:
    """The CW time sweep first, as a power sweep's commands are; the
    sweep time last."""
    return [
        SWEEPS[Sweep.CW_TIME],
        CW_FREQUENCY_HZ.command(sweep.cw_hz),
        POINT_COUNT.command(sweep.points),
        IF_BANDWIDTH_HZ.command(sweep.if_bandwidth_hz),
        POWER_DBM.command(sweep.power_dbm),
        _sweep_time_command(sweep.sweep_time_s),
    ]


# The internal save/recall registers (p. 11-33; appendix A, SAVE/RECALL).
REGISTERS = range(1, 6)
# Each is followed by its register's number.
SAVE_REGISTER = "SAVE"
RECALL_REGISTER = "RECA"
# How long a save or a recall may take.
REGISTER_TIMEOUT_S = 30.0


# The learn string (p. 11-33, 11-34; appendix B).
OUTPUT_LEARN = "OUTPLEAS"
INPUT_LEARN = "INPULEAS"
# The format a learn string is in (appendix B), set before one is sent.
INTERNAL_FORMAT = "FORM1"
# The most bytes a learn string has after its header (p. 11-33).
MAX_LEARN_BYTES = 3000
# How long the analyzer may take over a learn string sent to it.
LEARN_TIMEOUT_S = 30.0


def _check_learn_string(block: bytes) -> None:
    """Raises ValueError for what is not a learn string as OUTPLEAS sends
    it, header and all: as _block_payload() does, and for no bytes after
    the header or more than MAX_LEARN_BYTES."""
    size = len(_block_payload(block))
    if not 0 < size <= MAX_LEARN_BYTES:
        raise ValueError(
            f"learn string of {size} bytes: not from 1 to {MAX_LEARN_BYTES}"
        )


# Memory read by address.  PEEL sets an address, in decimal, which the
# analyzer makes even; PEEK loads the 16-bit word there, sign-extended, as
# the value OUTPACTI (appendix B: the active function's value) then
# outputs, latched when PEEK runs.  PEEL and PEEK are the revision 1.00
# firmware's, not the manual's.  PEEK?
# answers only 0 or 1.  POKE, which writes, is never sent.
SET_ADDRESS = Parameter(header="PEEL", codec=INT)
LOAD_WORD = "PEEK"
OUTPUT_ACTIVE = "OUTPACTI"
# A word's bytes, and how many values it has.
WORD_BYTES = 2
WORD_VALUES = 1 << 16
# What OUTPACTI may answer for a word: sign-extended, so the upper half
# of the values reads negative; one that is not sign-extended is taken too.
WORD_ANSWERS = range(-WORD_VALUES // 2, WORD_VALUES)
# How many words read_memory() reads between two lines of its log.
PROGRESS_WORDS = 256
# How many words the dump verbs read at a time, each time saying how far
# they are.
DUMP_CHUNK_WORDS = 1024


@dataclass(frozen=True, kw_only=True)
class Memory:
    """A memory `HP8753A.read_memory()` reads, a word an address."""

    name: str
    # The bus address of each word, every one even.
    addresses: range
    # How many of a word's bytes are memory, the low ones: the rest of
    # what is read is dropped.
    word_bytes: int


# The EEPROM, 2048 bytes: byte i is at 0xA0000 + 2 * i, an address with
# (address & 0x1E0000) == 0xA0000 making PEEK read the EEPROM, and only
# the low byte of what is read is its.  Bytes 0x7F3 to 0x7F5 are the
# option mask, inverted, in three copies; the last ten are the serial
# number.
EEPROM = Memory(name="EEPROM", addresses=range(0xA0000, 0xA1000, 2), word_bytes=1)
# The serial number in an EEPROM dump: 10 ASCII characters.
EEPROM_SERIAL = slice(0x7F6, 0x800)
# The battery-backed CMOS RAM, 8192 words, the high byte at the even
# address.  Not readable: an 8753A read its first four words, then
# stopped answering within the first 1024 of a whole read, PEEK and
# 13107 (0x3333) on its display, until its power was cycled.
CMOS_RAM = Memory(
    name="CMOS RAM", addresses=range(0x60000, 0x64000, 2), word_bytes=WORD_BYTES
)
# The CMOS RAM's words that are the firmware's task stacks, 0x601C0 to
# 0x610FF (the revision 1.00 firmware's): they change as it runs, and
# most of the first 1024 words, in which a read hung an 8753A, are
# theirs.  dump-ram reads around them.
CMOS_RAM_STACKS = range(0xE0, 0x880)
# What dump-ram writes for a byte it did not read.
NOT_READ = 0xFF
# The memory read_memory() reads: what is at other addresses is not
# known, and a read there may do something.
READABLE_MEMORY = (EEPROM,)


def _parse_word(answer: str) -> bytes:
    """The word OUTPACTI answered, high byte first.  Raises ValueError
    for what is not one whole number within WORD_ANSWERS."""
    value = INT.parse(answer)
    if value not in WORD_ANSWERS:
        raise ValueError(f"not a word: {answer!r}")
    return (value % WORD_VALUES).to_bytes(WORD_BYTES, "big")


# Limit lines and limit testing (p. 7-8 to 7-15, 11-19, 11-20; appendix A,
# SYSTEM; appendix B).
# The most segments a channel's limit table has (p. 7-8).
MAX_LIMIT_SEGMENTS = 15
# Lowest and highest limit, in the display format's unit (appendix A,
# note 3).
LIMIT_RANGE = (-500.0, 500.0)
EDIT_LIMITS = "EDITLIML"
# A segment's starting stimulus value, in the sweep's unit.
LIMIT_STIMULUS = Parameter(header="LIMS", codec=DECIMAL)
UPPER_LIMIT = Parameter(header="LIMU", codec=DECIMAL)
LOWER_LIMIT = Parameter(header="LIML", codec=DECIMAL)
LIMIT_LINES = Switch(header="LIMILINE")
LIMIT_TEST = Switch(header="LIMITEST")
OUTPUT_LIMIT_AT_MARKER = "OUTPLIMM"
# Event status register B, which reading clears; read only.
EVENT_STATUS_B = Parameter(header="ESB", codec=INT)
# Its bits for a limit test failed, one a channel (p. 11-20).
LIMIT_FAILED = 8 | 16


class LimitType(StrEnum):
    """How a limit segment runs to the next one (p. 7-15)."""

    # Straight to the next segment's limits; flat if it is the last.
    SLOPING = "sloping"
    # At its own limits as far as the next segment.
    FLAT = "flat"
    # At its stimulus value only; it can end the segment before it.
    POINT = "point"


LIMIT_TYPES = {
    LimitType.SLOPING: "LIMTSL",
    LimitType.FLAT: "LIMTFL",
    LimitType.POINT: "LIMTSP",
}


class LimitResult(StrEnum):
    """What a limit test made of a point."""

    PASS = "pass"
    FAIL = "fail"
    UNTESTED = "untested"


# OUTPLIML's second number a point -> its result (appendix B).
LIMIT_RESULTS = {1: LimitResult.PASS, 0: LimitResult.FAIL, -1: LimitResult.UNTESTED}


@dataclass(frozen=True, kw_only=True)
class LimitSegment:
    """A segment of a limit table: the limits from a stimulus value, in
    the sweep's unit, as far as the next segment's (p. 7-12).  Raises
    ValueError for an upper limit below the lower: the analyzer would
    make them the same (p. 7-14)."""

    stimulus: float
    # In the display format's unit.
    upper: float
    lower: float
    # The preset's type (table A-1).
    type: LimitType = LimitType.SLOPING

    def __post_init__(self) -> None:
        if self.upper < self.lower:
            raise ValueError(f"upper limit {self.upper} below lower {self.lower}")

    @classmethod
    def about(
        cls,
        *,
        stimulus: float,
        middle: float,
        delta: float,
        type: LimitType = LimitType.SLOPING,
    ) -> Self:
        """The segment whose limits are `delta` above and below `middle`,
        as the delta limits and middle value keys enter them (p. 7-14)."""
        return cls(
            stimulus=stimulus, upper=middle + delta, lower=middle - delta, type=type
        )


@dataclass(frozen=True, kw_only=True)
class LimitPoint:
    """A point's limit test as the analyzer has it."""

    # In the sweep's unit.
    stimulus: float
    result: LimitResult
    upper: float
    lower: float


@dataclass(frozen=True, kw_only=True)
class LimitState:
    """Whether the limit lines are displayed and the trace is tested
    against them: either can be on without the other (p. 7-8)."""

    lines: bool
    test: bool


def _limit_table_commands(segments: Sequence[LimitSegment]) -> list[str]:
    """What fills a limit table that is being edited (EDITLIML) and
    empty (p. 11-20).  A segment added is a copy of another (p. 7-12), so
    each is given its type and values; the upper limit before the lower,
    which then is never above it."""
    sent = []
    for segment in segments:
        sent += [
            ADD_SEGMENT,
            LIMIT_TYPES[segment.type],
            LIMIT_STIMULUS.command(segment.stimulus),
            UPPER_LIMIT.command(segment.upper),
            LOWER_LIMIT.command(segment.lower),
            SEGMENT_DONE,
        ]
    return [*sent, EDIT_DONE]


def _limit_points(found: Sequence[float]) -> list[LimitPoint]:
    """OUTPLIML's numbers, four a point, as points.  Raises ValueError
    for a result that is not 1, 0 or -1."""
    points = []
    for stimulus, result, upper, lower in zip(
        *(found[field::LIMIT_FIELDS] for field in range(LIMIT_FIELDS)), strict=True
    ):
        if result not in LIMIT_RESULTS:
            raise ValueError(f"limit result {result}: not 1, 0 or -1")
        points.append(
            LimitPoint(
                stimulus=stimulus,
                result=LIMIT_RESULTS[int(result)],
                upper=upper,
                lower=lower,
            )
        )
    return points


def verdict(points: Sequence[LimitPoint]) -> LimitResult:
    """Fail if any point failed; pass if none did and one passed."""
    results = {point.result for point in points}
    for result in (LimitResult.FAIL, LimitResult.PASS):
        if result in results:
            return result
    return LimitResult.UNTESTED


# The time domain, Option 010: chapter 8 and appendix A, "SYSTEM,
# Transform".
TRANSFORM = Switch(header="TIMDTRAN")
# What makes the frequency sweep one a low pass transform takes (p. 8-7).
LOW_PASS_FREQUENCIES = "SETF"
# The window's impulse width, or a step's rise time; its range is "state
# dependent" (appendix A).
WINDOW_S = Parameter(header="WINDOW", codec=DECIMAL)
# The time-domain display's, with the transform on (p. 8-4).
TIME_CENTER_S = Parameter(header="CENT", codec=DECIMAL)
TIME_SPAN_S = Parameter(header="SPAN", codec=DECIMAL)
GATE = Switch(header="GATEO")
GATE_CENTER_S = Parameter(header="GATECENT", codec=DECIMAL)
GATE_SPAN_S = Parameter(header="GATESPAN", codec=DECIMAL)
# What the analyzer reports for a function of an option it does not have
# (p. 12-4), without the CAUTION before it.
NOT_INSTALLED = "OPTIONAL FUNCTION; NOT INSTALLED"


class TransformMode(StrEnum):
    """What a transform to the time domain simulates (p. 8-1)."""

    # An impulse, for a device of any band.
    BANDPASS = "bandpass"
    # An impulse or a step, from frequencies harmonically related from DC.
    LOW_PASS_IMPULSE = "low-pass-impulse"
    LOW_PASS_STEP = "low-pass-step"


TRANSFORM_MODES = {
    TransformMode.BANDPASS: "BANDPASS",
    TransformMode.LOW_PASS_IMPULSE: "LOWPIMPU",
    TransformMode.LOW_PASS_STEP: "LOWPSTEP",
}


class Window(StrEnum):
    """A window's softkey (table 8-3).  None of them can be read."""

    MINIMUM = "minimum"
    # The preset's (table A-1).
    NORMAL = "normal"
    MAXIMUM = "maximum"


WINDOWS = {
    Window.MINIMUM: "WINDMINI",
    Window.NORMAL: "WINDNORM",
    Window.MAXIMUM: "WINDMAXI",
}


class GateShape(StrEnum):
    """A gate's shape, from the narrowest to the flattest (table 8-4)."""

    MINIMUM = "minimum"
    # The preset's (table A-1).
    NORMAL = "normal"
    WIDE = "wide"
    MAXIMUM = "maximum"


GATE_SHAPES = {
    GateShape.MINIMUM: "GATSMINI",
    GateShape.NORMAL: "GATSNORM",
    GateShape.WIDE: "GATSWIDE",
    GateShape.MAXIMUM: "GATSMAXI",
}


@dataclass(frozen=True, kw_only=True)
class TimeSpan:
    """A span of time, s, by its center and its span: the time-domain
    display's or a gate's.  A gate's span can be negative, which removes
    what is inside it (p. 8-21)."""

    center_s: float
    span_s: float

    @classmethod
    def between(cls, *, start_s: float, stop_s: float) -> Self:
        """The span from `start_s` to `stop_s`."""
        return cls(center_s=(start_s + stop_s) / 2, span_s=stop_s - start_s)


@dataclass(frozen=True, kw_only=True)
class TransformState:
    """The transform as the analyzer has it."""

    on: bool
    mode: TransformMode
    # The window's impulse width, or a step's rise time.
    window_s: float


@dataclass(frozen=True, kw_only=True)
class GateState:
    """The gate as the analyzer has it."""

    on: bool
    span: TimeSpan
    shape: GateShape


class NotInstalled(InstrumentError):
    """The analyzer refused a function of an option it does not have."""


def _transform_commands(
    *,
    on: bool,
    mode: TransformMode | None,
    span: TimeSpan | None,
    window: Window | float | None,
) -> list[str]:
    """The mode before the transform is turned on, as p. 8-4 has it, and
    the window with it; the span after, when CENT and SPAN are times
    (p. 8-4).  Raises ValueError for a span with the transform off, when
    they are frequencies, a span that is not positive, and a window
    width that is not."""
    if span is not None and not on:
        raise ValueError("a time span is for the transform on")
    if span is not None and not span.span_s > 0:
        raise ValueError(f"a time span of {span.span_s} s: not positive")
    sent = [] if mode is None else [TRANSFORM_MODES[mode]]
    if isinstance(window, Window):
        sent.append(WINDOWS[window])
    elif window is not None:
        if not window > 0:
            raise ValueError(f"a window of {window} s: not positive")
        sent.append(WINDOW_S.command(window))
    sent.append(TRANSFORM.command(on))
    if span is not None:
        sent += [TIME_CENTER_S.command(span.center_s), TIME_SPAN_S.command(span.span_s)]
    return sent


def _gate_commands(
    *, on: bool, span: TimeSpan | None, shape: GateShape | None
) -> list[str]:
    """The shape and the span before the gate is turned on or off.
    Raises ValueError for a span of 0, which has no passband (p. 8-21)."""
    if span is not None and span.span_s == 0:
        raise ValueError("a gate span of 0 s")
    sent = [] if shape is None else [GATE_SHAPES[shape]]
    if span is not None:
        sent += [GATE_CENTER_S.command(span.center_s), GATE_SPAN_S.command(span.span_s)]
    return [*sent, GATE.command(on)]


# Calibration kits: p. 5-11, 5-12, 5-27 to 5-35, 11-25, 11-26 and
# appendix A, "CAL-calibration kits".


class CalKit(StrEnum):
    """A calibration kit the analyzer holds: four built in, and one the
    user defines (p. 5-11)."""

    MM_7 = "7mm"
    MM_3_5 = "3.5mm"
    N_50 = "n50"
    N_75 = "n75"
    USER = "user"


# Appendix A.  Page 5-12 has the user kit as CALKUSEK; appendix A and the
# example on p. 11-25 have CALKUSED.
KITS = {
    CalKit.MM_7: "CALK7MM",
    CalKit.MM_3_5: "CALK35MM",
    CalKit.N_50: "CALKN50",
    CalKit.N_75: "CALKN75",
    CalKit.USER: "CALKUSED",
}
STANDARD_TYPES = {
    StandardType.SHORT: "STDTSHOR",
    StandardType.OPEN: "STDTOPEN",
    StandardType.LOAD: "STDTLOAD",
    StandardType.THRU: "STDTDELA",
}
MODIFY_KIT = "MODI1"
STANDARD_DONE = "STDD"
# What the example on p. 11-25 says of each standard, and of its load.
COAXIAL = "COAX"
FIXED_LOAD = "FIXE"
LABEL_STANDARD = "LABS"
LABEL_KIT = "LABK"
KIT_DONE = "KITD"
SAVE_USER_KIT = "SAVEUSEK"
# A standard's number in its kit (p. 5-30).
STANDARD_NUMBERS = range(1, 9)
DEFINE_STANDARD = Parameter(header="DEFS", codec=INT)
# The most characters a kit's or a standard's label has (p. 5-30, 5-32).
MAX_LABEL = 10
# What a label is sent between (p. 11-25); TERMINATOR would end the command.
QUOTE = '"'
# An open's capacitance terms, lowest order first, each sent in the units
# of table 5-2, as the example on p. 11-25 does.
CAPACITANCES = tuple(Parameter(header=f"C{n}", codec=DECIMAL) for n in range(4))
# The most C0 is either way, 10e-12 F (appendix A), in table 5-2's 1e-15 F.
MAX_C0 = 10e3
# A standard's field -> its mnemonic, and the least and most it takes, in
# the basic units a number without a suffix is in (p. 11-12; appendix A).
OFFSETS = {
    "offset_delay_s": (Parameter(header="OFSD", codec=DECIMAL), -1.0, 1.0),
    "offset_loss_ohm_per_s": (Parameter(header="OFSL", codec=DECIMAL), 0.0, 1e15),
    "offset_z0_ohm": (Parameter(header="OFSZ", codec=DECIMAL), 0.1, 500.0),
    "min_frequency_hz": (Parameter(header="MINF", codec=DECIMAL), 0.0, 1e12),
    "max_frequency_hz": (Parameter(header="MAXF", codec=DECIMAL), 0.0, 1e12),
}


def _label(mnemonic: str, label: str) -> str:
    """The command that gives a label.  Raises ValueError for one too
    long, empty, or with a character that would end it."""
    if not 0 < len(label) <= MAX_LABEL:
        raise ValueError(f"label {label!r}: not of 1 to {MAX_LABEL} characters")
    if not (label.isascii() and label.isprintable()) or set(label) & {
        QUOTE,
        TERMINATOR,
    }:
        raise ValueError(f"label {label!r}: a character a label cannot have")
    return f"{mnemonic}{QUOTE}{label}{QUOTE}"


def kit_commands(kit: Kit) -> list[str]:
    """What defines a kit as the user kit: the built-in kit it modifies
    selected (p. 5-28), each standard's type and values, the kit's
    label, then the kit saved (p. 11-25).  Each standard is said to be
    coaxial, and a load fixed, as the example's are; classes are not
    sent, and stay the base kit's.  Raises
    ValueError for a base that is not a CalKit, a standard number, a
    value or a label the analyzer does not take, an open with no
    capacitance or another standard with one."""
    try:
        base = CalKit(kit.base)
    except ValueError as error:
        raise ValueError(
            f"base {kit.base!r}: not one of {', '.join(CalKit)}"
        ) from error
    sent = [KITS[base], MODIFY_KIT]
    for number, standard in sorted(kit.standards.items()):
        if number not in STANDARD_NUMBERS:
            raise ValueError(
                f"standard {number}: not from {STANDARD_NUMBERS[0]} to"
                f" {STANDARD_NUMBERS[-1]}"
            )
        sent += [DEFINE_STANDARD.command(number), STANDARD_TYPES[standard.type]]
        if (standard.type is StandardType.OPEN) != (standard.capacitance is not None):
            raise ValueError(f"standard {number}: only an open has a capacitance")
        if standard.capacitance is not None:
            if abs(standard.capacitance[0]) > MAX_C0:
                raise ValueError(f"standard {number}: c0 beyond {MAX_C0}")
            sent += [
                term.command(value)
                for term, value in zip(CAPACITANCES, standard.capacitance, strict=True)
            ]
        for field, (parameter, least, most) in OFFSETS.items():
            value = getattr(standard, field)
            if not least <= value <= most:
                raise ValueError(
                    f"standard {number}: {field} {value} not from {least} to {most}"
                )
            sent.append(parameter.command(value))
        if standard.type is StandardType.LOAD:
            sent.append(FIXED_LOAD)
        sent.append(COAXIAL)
        if standard.label is not None:
            sent.append(_label(LABEL_STANDARD, standard.label))
        sent.append(STANDARD_DONE)
    return [*sent, _label(LABEL_KIT, kit.label), KIT_DONE, SAVE_USER_KIT]


# Calibrations: p. 5-15 to 5-26, 11-20 to 11-23 and appendix A, "CAL-error
# correction, calibration".


class CalibrationType(StrEnum):
    """The calibrations there are (p. 5-16)."""

    RESPONSE = "response"
    RESPONSE_ISOLATION = "response-isolation"
    S11_ONE_PORT = "s11-1-port"
    S22_ONE_PORT = "s22-1-port"
    FULL_TWO_PORT = "full-2-port"
    ONE_PATH_TWO_PORT = "one-path-2-port"


# What begins each, and reads as 1 for the one made (appendix A; p. 11-23).
CALIBRATIONS = {
    CalibrationType.RESPONSE: "CALIRESP",
    CalibrationType.RESPONSE_ISOLATION: "CALIRAI",
    CalibrationType.S11_ONE_PORT: "CALIS111",
    CalibrationType.S22_ONE_PORT: "CALIS221",
    CalibrationType.FULL_TWO_PORT: "CALIFUL2",
    CalibrationType.ONE_PATH_TWO_PORT: "CALIONE2",
}
# What works out each one's error coefficients and turns correction on
# (p. 11-20).
SAVES = {
    CalibrationType.RESPONSE: "RESPDONE",
    CalibrationType.RESPONSE_ISOLATION: "RAID",
    CalibrationType.S11_ONE_PORT: "SAV1",
    CalibrationType.S22_ONE_PORT: "SAV1",
    CalibrationType.FULL_TWO_PORT: "SAV2",
    CalibrationType.ONE_PATH_TWO_PORT: "SAV2",
}
# The one calibration_steps() has no sequence for: p. 11-20 gives its
# classes' mnemonics but not their order or what closes its response class.
CALIBRATION_NOT_GUIDED = CalibrationType.RESPONSE_ISOLATION
# Those that take an 85046A/B S-parameter test set (table 5-1, p. 5-23).
NEED_TEST_SET = frozenset({CalibrationType.S22_ONE_PORT, CalibrationType.FULL_TWO_PORT})
# Those of the measurement selected when they are made, which has to be
# selected before they are begun; the others select their own (p. 5-9).
OF_ONE_MEASUREMENT = frozenset(
    {CalibrationType.RESPONSE, CalibrationType.RESPONSE_ISOLATION}
)
# Those of both reflection and transmission, made in three parts.
TWO_PORT_CALIBRATIONS = frozenset(
    {CalibrationType.FULL_TWO_PORT, CalibrationType.ONE_PATH_TWO_PORT}
)


class Sex(StrEnum):
    """A test port's connector: the port's, not the standard's (p. 5-12)."""

    MALE = "male"
    FEMALE = "female"


# The standard within an open or a short class of a kit with one for each
# sex of test port.  STANB is the female port's (p. 11-22); that STANA is
# the male port's is taken from there being two.
SEXED_STANDARDS = {Sex.MALE: "STANA", Sex.FEMALE: "STANB"}
# The kits whose opens and shorts are by the test port's sex (p. 5-12), and
# those with one of each.  The user kit is as the kit it was made from.
SEXED_KITS = frozenset({CalKit.N_50, CalKit.N_75})
UNSEXED_KITS = frozenset({CalKit.MM_7, CalKit.MM_3_5})


class ResponseStandard(StrEnum):
    """What a response calibration measures (p. 5-18, 5-19)."""

    SHORT = "short"
    OPEN = "open"
    THRU = "thru"


# The response class's standards, in its menu's order (figure 5-13); the
# thru is STANC on p. 11-22.
RESPONSE_STANDARDS = {
    ResponseStandard.SHORT: "STANA",
    ResponseStandard.OPEN: "STANB",
    ResponseStandard.THRU: "STANC",
}
# The standard of each reflection class, by the class's letter (appendix A).
REFLECTION_CLASSES = {"A": "open", "B": "short", "C": "load"}
# The class of a kit's only load: a type N kit has one, for either sex of
# port (p. 11-22).
LOAD_CLASS = "C"
THRU = "the thru between the two ports"
ISOLATION_LOADS = "a load to each port"


@dataclass(frozen=True, kw_only=True)
class Step:
    """One command of a calibration."""

    command: str
    # What the operator connects before it is sent; None for nothing new.
    connect: str | None = None
    # It measures a standard or works coefficients out, and is waited for
    # (table 11-1; appendix A's note 1).
    held: bool = False


def _reflection_steps(port: int, sex: Sex | None) -> list[Step]:
    """A port's open, short and load.  A class of one standard measures it
    when called; one of two calls a menu, and the standard is then chosen
    (appendix A's note 1)."""
    steps = []
    for letter, standard in REFLECTION_CLASSES.items():
        called = f"CLASS{port}{port}{letter}"
        connect = f"the {standard} to port {port}"
        if sex is None or letter == LOAD_CLASS:
            steps.append(Step(command=called, connect=connect, held=True))
        else:
            steps += [
                Step(command=called),
                Step(command=SEXED_STANDARDS[sex], connect=connect, held=True),
            ]
    return steps


def calibration_steps(
    calibration: CalibrationType,
    *,
    sex: Sex | None = None,
    port2_sex: Sex | None = None,
    standard: ResponseStandard | None = None,
    isolation: bool = False,
) -> list[Step]:
    """What is sent between a calibration's beginning and its saving
    (p. 11-20, table 11-2).  `sex` is the test port's when the kit has an
    open and a short for each, None when it has one of each; `port2_sex`
    is port 2's when not port 1's.  `standard` is what a response
    calibration measures.  `isolation` measures a two-port calibration's
    isolation with loads, where otherwise it is omitted.  Raises
    ValueError for an argument the calibration has no use for or lacks,
    and for response and isolation, whose sequence the manual does not
    give."""
    full = calibration is CalibrationType.FULL_TWO_PORT
    if calibration is CALIBRATION_NOT_GUIDED:
        raise ValueError(f"{calibration}: the manual gives no sequence for it")
    if (calibration is CalibrationType.RESPONSE) != (standard is not None):
        raise ValueError(f"{calibration}: a standard is for a response calibration")
    if calibration is CalibrationType.RESPONSE and sex is not None:
        raise ValueError(f"{calibration}: no standard is chosen by a port's sex")
    if isolation and calibration not in TWO_PORT_CALIBRATIONS:
        raise ValueError(f"{calibration}: isolation is for a two-port calibration")
    if port2_sex is not None and (sex is None or not full):
        raise ValueError(
            f"{calibration}: port 2's sex is for a full two-port calibration"
            " with port 1's"
        )
    if standard is not None:
        return [
            Step(
                command=RESPONSE_STANDARDS[standard],
                connect=f"the {standard}",
                held=True,
            )
        ]
    if calibration is CalibrationType.S11_ONE_PORT:
        return _reflection_steps(1, sex)
    if calibration is CalibrationType.S22_ONE_PORT:
        return _reflection_steps(2, sex)
    steps = [Step(command="REFL"), *_reflection_steps(1, sex)]
    if full:
        steps += _reflection_steps(2, port2_sex or sex)
    steps += [
        Step(command="REFD", held=True),
        Step(command="TRAN"),
        Step(command="FWDT", connect=THRU, held=True),
        Step(command="FWDM", held=True),
    ]
    if full:
        steps += [Step(command="REVT", held=True), Step(command="REVM", held=True)]
    steps += [Step(command="TRAD", held=True), Step(command="ISOL")]
    if isolation:
        steps.append(Step(command="FWDI", connect=ISOLATION_LOADS, held=True))
        if full:
            steps.append(Step(command="REVI", held=True))
    else:
        steps.append(Step(command="OMII"))
    return [*steps, Step(command="ISOD", held=True)]


# Saved calibrations: p. 11-14, 11-24 and appendix B.

# How many error coefficient arrays each calibration has (table 11-3); a
# one-path two-port's reverse arrays are copies of its forward ones.
COEFFICIENT_ARRAYS = {
    CalibrationType.RESPONSE: 1,
    CalibrationType.RESPONSE_ISOLATION: 2,
    CalibrationType.S11_ONE_PORT: 3,
    CalibrationType.S22_ONE_PORT: 3,
    CalibrationType.FULL_TWO_PORT: 12,
    CalibrationType.ONE_PATH_TWO_PORT: 12,
}
# Each is followed by an array's number, of two digits (appendix B).
OUTPUT_COEFFICIENTS = "OUTPCALC"
INPUT_COEFFICIENTS = "INPUCALC"
# What makes a calibration of the arrays sent (p. 11-24).
SAVE_COEFFICIENTS = "SAVC"
# What parts the numbers of an array sent.
SEPARATOR = ","


class NotRestorable(ValueError):
    """A calibration restore_calibration() could not restore."""


def _calibration_stimulus(state: StimulusState) -> Stimulus:
    """The stimulus that restores a calibration made at `state`.  Raises
    ValueError for a list, power or CW time sweep: a Stimulus is a linear
    or log sweep, and a calibration file holds no frequency list."""
    return Stimulus(
        start_hz=state.start,
        stop_hz=state.stop,
        points=state.points,
        power_dbm=state.power_dbm,
        if_bandwidth_hz=round(state.if_bandwidth_hz),
        sweep_time_s=state.sweep_time_s,
        sweep=state.sweep,
    )


def _coefficient_messages(arrays: Sequence[Sequence[complex]]) -> list[str]:
    """What sends each error coefficient array: its INPUCALC, then its
    numbers, a real and an imaginary part a point.  Raises ValueError for
    a number not finite."""
    sent = []
    for number, array in enumerate(arrays, start=1):
        parts = (part for value in array for part in (value.real, value.imag))
        sent += [
            f"{INPUT_COEFFICIENTS}{number:02d}",
            SEPARATOR.join(DECIMAL.format(part) for part in parts),
        ]
    return sent


class HP8753A(MessageInstrument, NetworkAnalyzer):
    # Appendix A's ranges.
    FREQUENCY_RANGE_HZ = (300e3, 3e9)
    POWER_RANGE_DBM = (-10.0, 25.0)
    POINTS = (3, 11, 26, 51, 101, 201, 401, 801, 1601)
    IF_BANDWIDTHS_HZ = (10, 30, 100, 300, 1000, 3000)
    SWEEP_TIME_RANGE_S = (0.01, 86400.0)
    AVERAGING_FACTOR_RANGE = (0, 999)

    # The active channel as last made here; None when not known.
    _channel: int | None = None

    # open() is this class's own.
    CLEAR_ON_OPEN = False

    def open(self) -> Self:
        """Open with a device clear, which empties the analyzer's output
        (p. 11-9), and read the errors left from before, which a setter
        would take for its own: they are kept as `errors_at_open`, and
        each is logged.  Nothing is read to drop stale output: a read
        with nothing to say queues error 31 on an 8753A and, through a
        gateway, takes the whole timeout."""
        super().open()
        with self._closed_on_failure():
            self.clear()
            # Every error read, and so cleared, when the connection opened.
            self.errors_at_open: list[str] = self.errors()
            for error in self.errors_at_open:
                logger.info("%s: cleared queued error %s", self.resource_name, error)
            self._cleared()
        return self

    def _cleared(self) -> None:
        self.write("CLES")

    def write(self, command: str) -> None:
        super().write(command + TERMINATOR)

    @contextmanager
    def _bounded(self, timeout_s: float) -> Iterator[None]:
        """The resource's timeout, for what is done within; a
        TimeoutError raised within is followed by settle(), a device
        clear, before the timeout is put back."""
        resource = self._resource()
        saved, resource.timeout = resource.timeout, timeout_s * MS_PER_S
        try:
            yield
        except TimeoutError:
            self.settle()
            raise
        finally:
            resource.timeout = saved

    def _complete(self, command: str, timeout_s: float) -> None:
        """Send a command that can be waited for (table 11-1) and wait for
        it.  Raises TimeoutError, after a device clear, if it is not done
        within `timeout_s`: the analyzer may then still be at it."""
        with self._bounded(timeout_s):
            answer = self.query(f"OPC?{TERMINATOR}{command}")
        if numbers(answer) != [COMPLETE]:
            raise ValueError(f"{self.resource_name}: OPC? answered {answer!r}")

    def wait(self) -> None:
        self._complete(NO_OPERATION, self.TIMEOUT_S)

    def errors(self) -> list[str]:
        """Empty the error queue and read the event status register;
        returns the queue's entries, then the register's error bits.  An
        entry that is a notice (NOTICES) is logged and left out.  A
        syntax error is followed by the device clear that clears it."""
        found: list[str] = []
        for _ in range(MAX_ERRORS):
            error = self.query(OUTPUT_ERROR)
            if not (number := numbers(error)):
                raise ValueError(
                    f"{self.resource_name}: {OUTPUT_ERROR} answered {error!r}"
                )
            if number[0] == NO_ERROR:
                break
            if number[0] in NOTICES:
                logger.warning("%s: %s", self.resource_name, error.strip())
                continue
            found.append(error)
        else:
            raise InstrumentError("error queue never emptied", found)
        status = self.get(EVENT_STATUS)
        events = [name for bit, name in EVENT_ERRORS.items() if status & bit]
        if SYNTAX_ERROR in events:
            self.clear()
        return found + [f"event status: {event}" for event in events]

    def identity(self) -> str:
        return self.query("IDN?")

    def preset(self) -> None:
        """The preset state (appendix A, table A-1), waited for.  It
        empties the error queue, turns correction off and leaves the
        analyzer sweeping."""
        self._channel = None
        self._complete(PRESET, PRESET_TIMEOUT_S)
        self._channel = PRESET_CHANNEL

    def test_set(self) -> bool:
        """Whether an HP 85046A/B S-parameter test set is connected."""
        return self.get(TEST_SET)

    def set_channel(self, channel: int) -> None:
        """Make a channel the active one, which every setting and reading
        here is of."""
        if channel not in CHANNELS:
            raise ValueError(f"channel {channel}: not one of {CHANNELS}")
        self._channel = None
        self.set(f"CHAN{channel}")
        self._channel = channel

    def check_stimulus(self, stimulus: Stimulus) -> None:
        """As NetworkAnalyzer's, and a log sweep's two octaves."""
        super().check_stimulus(stimulus)
        if (
            stimulus.sweep is Sweep.LOG
            and stimulus.stop_hz < MIN_LOG_RATIO * stimulus.start_hz
        ):
            raise ValueError(
                f"log sweep from {stimulus.start_hz} to {stimulus.stop_hz} Hz:"
                " less than two octaves"
            )

    def _set_stimulus(self, stimulus: Stimulus) -> None:
        self.set(*_stimulus_commands(stimulus))

    def _selected(self, mnemonics: Mapping[E, str]) -> E:
        """The member whose mnemonic reads as 1.  Raises ValueError if none
        does: something selected that is not among them."""
        for member, mnemonic in mnemonics.items():
            if self.get(Parameter(header=mnemonic, codec=FLAG)):
                return member
        raise ValueError(
            f"{self.resource_name}: none of {', '.join(mnemonics.values())} selected"
        )

    def stimulus(self) -> StimulusState:
        return StimulusState(
            sweep=self._selected(SWEEPS),
            start=self.get(START),
            stop=self.get(STOP),
            points=self.get(POINT_COUNT),
            power_dbm=self.get(POWER_DBM),
            if_bandwidth_hz=self.get(IF_BANDWIDTH_HZ),
            sweep_time_s=self.get(SWEEP_TIME_S),
        )

    def set_measurement(self, measurement: Measurement) -> None:
        self.set(MEASUREMENTS[measurement])

    def measurement(self) -> Measurement:
        """Raises ValueError for the analog input, which is not a
        Measurement."""
        return self._selected(MEASUREMENTS)

    def set_display_format(self, display_format: Format) -> None:
        self.set(FORMATS[display_format])

    def display_format(self) -> Format:
        return self._selected(FORMATS)

    def autoscale(self) -> None:
        """Fit the display's scale and reference to the trace."""
        self.set(AUTOSCALE)

    def _set_averaging(self, *, on: bool, factor: int | None) -> None:
        sent = [] if factor is None else [AVERAGING_FACTOR.command(factor)]
        self.set(*sent, AVERAGING.command(on))

    def averaging(self) -> AveragingState:
        return AveragingState(on=self.get(AVERAGING), factor=self.get(AVERAGING_FACTOR))

    def restart_averaging(self) -> None:
        self.set(RESTART_AVERAGING)

    def set_correction(self, on: bool) -> None:
        """Error correction, by a calibration the analyzer has.  Raises
        InstrumentError if it reports an error, as it may with none."""
        self.set(CORRECTION.command(on))

    def correction(self) -> bool:
        return self.get(CORRECTION)

    def set_continuous(self, on: bool) -> None:
        """Sweep continuously, or hold."""
        self.set(CONTINUOUS if on else HOLD)

    def continuous(self) -> bool:
        return self.get(SWEEPING)

    def _take_sweep(self, *, timeout_s: float, count: int) -> None:
        """One sweep is SING; more are NUMG, which restarts averaging
        (p. 3-8).  Either leaves the analyzer holding.  Raises InstrumentError
        if the analyzer reports an error."""
        if count > MAX_SWEEPS:
            raise ValueError(f"{count} sweeps: more than {MAX_SWEEPS}")
        self._complete(SINGLE if count == 1 else GROUPS.command(count), timeout_s)
        self.check_errors("sweep failed")

    def _numbers(self, command: str, count: int) -> list[float]:
        """What a command outputs, `count` numbers in one message or
        several.  Raises TimeoutError, after a device clear, if they stop
        coming; ValueError for more numbers than expected."""
        found: list[float] = []
        with self._bounded(ARRAY_TIMEOUT_S):
            self.write(command)
            while len(found) < count:
                try:
                    found += numbers(self.read())
                except TimeoutError as error:
                    raise TimeoutError(
                        f"{self.resource_name}: {command}: {len(found)} of"
                        f" {count} numbers"
                    ) from error
        if len(found) != count:
            raise ValueError(
                f"{self.resource_name}: {command}: {len(found)} numbers, not {count}"
            )
        return found

    def _block(self, command: str) -> bytes:
        """What a command outputs in a binary form, header and all: the
        header is read, then the bytes it counts, 65535 at most.  A device
        clear follows, which empties the output buffer (p. 11-9), whatever
        the analyzer sends after the array.  Raises TimeoutError, after a
        device clear, if the bytes stop coming; ValueError, after one, for
        a bad header."""
        with self._bounded(ARRAY_TIMEOUT_S):
            self.write(command)
            try:
                header = self.read_bytes(BLOCK_HEADER.size)
                block = header + self.read_bytes(_block_size(header))
            except TimeoutError as error:
                raise TimeoutError(
                    f"{self.resource_name}: {command}: block cut short"
                ) from error
            except ValueError as error:
                self.clear()
                raise ValueError(f"{self.resource_name}: {command}: {error}") from error
        self.clear()
        return block

    def data(self, *, binary: bool = True) -> list[complex]:
        """As NetworkAnalyzer's, read in binary (FORM2) or in ASCII
        (FORM4).  Raises ValueError for a binary array that is malformed
        or not of the sweep's points."""
        count = self.get(POINT_COUNT)
        if binary:
            command = f"{BINARY_FORMAT}{TERMINATOR}{OUTPUT_DATA}"
            points = _block_points(self._block(command))
            if len(points) != count:
                raise ValueError(
                    f"{self.resource_name}: {command}: {len(points)} points,"
                    f" not {count}"
                )
            return points
        return pairs(
            self._numbers(f"{ASCII_FORMAT}{TERMINATOR}{OUTPUT_DATA}", 2 * count)
        )

    def frequencies_hz(self) -> list[float]:
        """Raises ValueError in a power or CW time sweep, which has one
        frequency."""
        state = self.stimulus()
        if state.sweep is Sweep.LIST:
            found = self._numbers(OUTPUT_LIMITS, LIMIT_FIELDS * state.points)
            return found[::LIMIT_FIELDS]
        return spaced(state.sweep, state.start, state.stop, state.points)

    def measure_each(
        self,
        measurements: Sequence[Measurement],
        *,
        timeout_s: float,
        count: int = 1,
        binary: bool = True,
    ) -> list[list[complex]]:
        """As NetworkAnalyzer's, each trace read as data() reads it.
        Raises RuntimeError for forward and reverse S-parameters together
        with no S-parameter test set: the device has to be reversed by
        hand between them."""
        self._check_reversible(measurements)
        return self._measure_each(
            measurements,
            timeout_s=timeout_s,
            count=count,
            read=lambda: self.data(binary=binary),
        )

    def _check_reversible(self, measurements: Sequence[Measurement]) -> None:
        reverse = [m in REVERSE for m in measurements]
        if any(reverse) and not all(reverse) and not self.test_set():
            raise RuntimeError(
                f"{self.resource_name}: no S-parameter test set to reverse the device"
            )

    def measure_columns(
        self,
        measurements: Sequence[Measurement],
        *,
        timeout_s: float,
        count: int = 1,
        binary: bool = True,
        uncorrected: bool = False,
    ) -> list[Column]:
        """measure_each(), with whether error correction was on for each
        measurement, read once it is selected: a calibration is of the
        parameters it was made for, and the analyzer corrects only those
        (p. 5-9).

        Raises Uncorrected, unless `uncorrected` allows it, for a
        measurement with correction off, before it is swept; and, before
        any sweep, for several measurements under a calibration that is
        not a two-port one, which alone is of all four S-parameters.
        Raises RuntimeError as measure_each() does.  The last measurement
        swept stays selected: the one before is the caller's to put
        back."""
        self._check_reversible(measurements)
        columns = []
        for index, measurement in enumerate(measurements):
            self.set_measurement(measurement)
            corrected = self.correction()
            if not uncorrected:
                if not corrected:
                    raise Uncorrected(
                        f"{self.resource_name}: error correction is off for"
                        f" {measurement}"
                    )
                if index == 0 and len(measurements) > 1:
                    calibration = self.calibration_type()
                    if calibration not in TWO_PORT_CALIBRATIONS:
                        raise Uncorrected(
                            f"{self.resource_name}: a {calibration} calibration"
                            f" is not of {', '.join(measurements)}"
                        )
            self.take_sweep(timeout_s=timeout_s, count=count)
            columns.append(
                Column(
                    measurement=measurement,
                    corrected=corrected,
                    points=self.data(binary=binary),
                )
            )
        return columns

    def set_marker(self, marker: int, *, stimulus: float) -> None:
        """Turn a marker on, make it the active one and put it at a
        stimulus value, Hz in a frequency sweep."""
        if marker not in MARKERS:
            raise ValueError(f"marker {marker}: not from {MARKERS[0]} to {MARKERS[-1]}")
        self.set(Parameter(header=f"MARK{marker}", codec=DECIMAL).command(stimulus))

    def markers_off(self) -> None:
        self.set(MARKERS_OFF)

    def search(self, target: Search) -> None:
        """Move the active marker to the trace's maximum or minimum."""
        self.set(SEARCHES[target])

    def marker(self) -> MarkerState:
        value, auxiliary, stimulus = self._numbers(OUTPUT_MARKER, MARKER_FIELDS)
        return MarkerState(value=value, auxiliary=auxiliary, stimulus=stimulus)

    def plot(self, *, softkeys: bool = False) -> str:
        """The display as HP-GL, with or without the softkey labels.
        Raises TimeoutError, after a device clear, if none comes."""
        self.set(PLOT_SOFTKEYS.command(softkeys))
        with self._bounded(ARRAY_TIMEOUT_S):
            return self.query(OUTPUT_PLOT)

    def check_frequency_list(self, segments: Sequence[ListSegment]) -> None:
        """Raises ValueError for a frequency list outside the analyzer's
        limits (p. 3-10)."""
        if not 1 <= len(segments) <= MAX_LIST_SEGMENTS:
            raise ValueError(
                f"{len(segments)} segments: not from 1 to {MAX_LIST_SEGMENTS}"
            )
        low, high = self.FREQUENCY_RANGE_HZ
        for segment in segments:
            if not low <= segment.start_hz <= segment.stop_hz <= high:
                raise ValueError(
                    f"segment from {segment.start_hz} to {segment.stop_hz} Hz"
                    f" not within {low} to {high}"
                )
        if (total := sum(segment.points for segment in segments)) > MAX_LIST_POINTS:
            raise ValueError(f"{total} points: more than {MAX_LIST_POINTS}")

    def _edit(self, table: str, most: int) -> int:
        """Begin editing a table (EDIT_LIST or EDIT_LIMITS) of `most`
        segments at most; returns how many deletions empty it.  SEDI of
        a number above the last segment's edits the last, whose number
        SEDI? then answers: the table's segments, but 1 for a table with
        none, where a deletion does nothing."""
        self.write(table)
        self.write(SEGMENT.command(most))
        return self.get(SEGMENT)

    def set_frequency_list(self, segments: Sequence[ListSegment]) -> None:
        """Replace the frequency list, which both channels share, and
        select the list sweep.  The segments the list has are counted
        and deleted first.  Raises ValueError outside the analyzer's
        limits, before anything is sent; SettingsMismatch if the sweep
        does not then have the segments' points in all: segments were
        left in the list."""
        self.check_frequency_list(segments)
        commands = _frequency_list_commands(segments)
        existing = self._edit(EDIT_LIST, MAX_LIST_SEGMENTS)
        self.set(*DELETE_FIRST * existing, *commands)
        self.expect(POINT_COUNT, sum(segment.points for segment in segments))

    def _check_one_frequency(
        self,
        *,
        cw_hz: float,
        powers_dbm: Sequence[float],
        points: int,
        if_bandwidth_hz: int,
        sweep_time_s: float | None,
    ) -> None:
        """Raises ValueError for what a sweep at one frequency has outside
        appendix A's ranges."""
        low, high = self.FREQUENCY_RANGE_HZ
        if not low <= cw_hz <= high:
            raise ValueError(f"CW frequency {cw_hz} Hz not from {low} to {high}")
        self.check_source(
            powers_dbm=powers_dbm,
            points=points,
            if_bandwidth_hz=if_bandwidth_hz,
            sweep_time_s=sweep_time_s,
        )

    def set_power_sweep(self, sweep: PowerSweep) -> None:
        """Raises ValueError outside the analyzer's limits, before
        anything is sent."""
        self._check_one_frequency(
            cw_hz=sweep.cw_hz,
            powers_dbm=(sweep.start_dbm, sweep.stop_dbm),
            points=sweep.points,
            if_bandwidth_hz=sweep.if_bandwidth_hz,
            sweep_time_s=sweep.sweep_time_s,
        )
        self.set(*_power_sweep_commands(sweep))

    def set_cw_time_sweep(self, sweep: CwTimeSweep) -> None:
        """Raises ValueError outside the analyzer's limits, before
        anything is sent."""
        self._check_one_frequency(
            cw_hz=sweep.cw_hz,
            powers_dbm=(sweep.power_dbm,),
            points=sweep.points,
            if_bandwidth_hz=sweep.if_bandwidth_hz,
            sweep_time_s=sweep.sweep_time_s,
        )
        self.set(*_cw_time_commands(sweep))

    def cw_frequency_hz(self) -> float:
        """The frequency of a power or CW time sweep."""
        return self.get(CW_FREQUENCY_HZ)

    def _check_register(self, register: int) -> None:
        if register not in REGISTERS:
            raise ValueError(
                f"register {register}: not from {REGISTERS[0]} to {REGISTERS[-1]}"
            )

    def save_register(self, register: int) -> None:
        """Save the instrument state in an internal register, replacing
        what it held.  Raises InstrumentError if the analyzer reports an
        error, TimeoutError if it is not done in REGISTER_TIMEOUT_S."""
        self._check_register(register)
        self._complete(f"{SAVE_REGISTER}{register}", REGISTER_TIMEOUT_S)
        self.check_errors("save failed")

    def recall_register(self, register: int) -> None:
        """Make an internal register's state the analyzer's; the active
        channel is then not known.  Raises as save_register() does."""
        self._check_register(register)
        self._channel = None
        self._complete(f"{RECALL_REGISTER}{register}", REGISTER_TIMEOUT_S)
        self.check_errors("recall failed")

    def learn_string(self) -> bytes:
        """The instrument state as OUTPLEAS sends it, its 4-byte header
        and all (p. 11-33, 11-34): what restore_learn_string() takes.  It
        holds the settings, the frequency list and the limit tables, and
        no calibration, calibration kit, trace or memory trace.  A device
        clear follows the read.  Raises as _block() does, and ValueError
        for a block _check_learn_string() refuses."""
        block = self._block(OUTPUT_LEARN)
        try:
            _check_learn_string(block)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {OUTPUT_LEARN}: {error}"
            ) from error
        return block

    def restore_learn_string(
        self, data: bytes, *, timeout_s: float = LEARN_TIMEOUT_S
    ) -> None:
        """Make a state read by learn_string() the analyzer's: FORM1 and
        INPULEAS (appendix B), then the block as it was read, in one
        message; the active channel is then not known.  Raises
        ValueError, before anything is sent, for a block
        _check_learn_string() refuses or a timeout that is not positive;
        InstrumentError if the analyzer reports an error; TimeoutError if
        it is not done in `timeout_s`."""
        _check_learn_string(data)
        if not timeout_s > 0:
            raise ValueError(f"a timeout of {timeout_s} s: not positive")
        self._channel = None
        command = f"{INTERNAL_FORMAT}{TERMINATOR}{INPUT_LEARN}{TERMINATOR}"
        self.write_bytes(command.encode("ascii") + data)
        self._complete(NO_OPERATION, timeout_s)
        self.check_errors("learn string refused")

    def _peek(self, address: int) -> bytes:
        """The word at a bus address, high byte first: PEEL, PEEK and
        OUTPACTI in one message, and its answer read.  Raises ValueError
        for an answer _parse_word() refuses."""
        command = TERMINATOR.join(
            (SET_ADDRESS.command(address), LOAD_WORD, OUTPUT_ACTIVE)
        )
        answer = self.query(command)
        try:
            return _parse_word(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {OUTPUT_ACTIVE} at {address:#x}"
                f" answered {answer!r}"
            ) from error

    def read_memory(
        self, memory: Memory, *, words: range | None = None, force: bool = False
    ) -> bytes:
        """The bytes of `memory`, one of `READABLE_MEMORY`: all of it, or
        the words `words` counts from 0.  A word is `memory.word_bytes`
        bytes, the high one first.  Each word is `PEEL n;PEEK;OUTPACTI;`
        with n its bus address, in a message of its own, answered before
        the next is sent; the error queue is read after the first word
        and after the last.  Nothing is written to the memory.

        With `force`, any `Memory` is read, `CMOS_RAM` or one the caller
        makes: a read outside `READABLE_MEMORY` may do something, and one
        of the CMOS RAM hung an 8753A until its power was cycled.

        Raises `ValueError`, before anything is sent, for a memory that
        is not one of `READABLE_MEMORY`, unless forced, or words not
        within it, and for an answer that is not one whole number a word
        holds, naming its address; `InstrumentError` if the analyzer
        reports an error; `TimeoutError`, after a device clear, if an
        answer does not come.  Each has a note of the address it was at."""
        if not force and memory not in READABLE_MEMORY:
            raise ValueError(
                f"{memory.name} at {memory.addresses.start:#x}: not one of "
                + ", ".join(allowed.name for allowed in READABLE_MEMORY)
            )
        whole = range(len(memory.addresses))
        words = whole if words is None else words
        if (
            words.step != 1
            or not words
            or words.start not in whole
            or words[-1] not in whole
        ):
            raise ValueError(
                f"{memory.name}: words {words.start} to {words.stop} by"
                f" {words.step}: not within {whole.start} to {whole.stop}"
            )
        addresses = memory.addresses[words.start : words.stop]
        data = bytearray()
        with self._bounded(self.TIMEOUT_S):
            for count, address in enumerate(addresses, start=1):
                try:
                    data += self._peek(address)[-memory.word_bytes :]
                    if count in (1, len(addresses)):
                        self.check_errors("memory read failed")
                except (
                    TimeoutError,
                    ValueError,
                    InstrumentError,
                    pyvisa.errors.VisaIOError,
                ) as error:
                    # Which word it was at, for a read that hangs.
                    error.add_note(f"reading {memory.name} at {address:#x}")
                    raise
                if count % PROGRESS_WORDS == 0 and count != len(addresses):
                    logger.info(
                        "%s: %s: %d of %d words read",
                        self.resource_name,
                        memory.name,
                        count,
                        len(addresses),
                    )
        return bytes(data)

    def check_limit_table(self, segments: Sequence[LimitSegment]) -> None:
        """Raises ValueError for a limit table outside the analyzer's
        limits (p. 7-8, 7-13; appendix A, note 3)."""
        if len(segments) > MAX_LIMIT_SEGMENTS:
            raise ValueError(
                f"{len(segments)} segments: more than {MAX_LIMIT_SEGMENTS}"
            )
        least, most = LIMIT_RANGE
        for segment in segments:
            if not least <= segment.lower <= segment.upper <= most:
                raise ValueError(
                    f"limits {segment.lower} to {segment.upper} not within"
                    f" {least} to {most}"
                )
        stimuli = [segment.stimulus for segment in segments]
        if len(set(stimuli)) != len(stimuli):
            raise ValueError("more than one segment at a stimulus value")

    def set_limit_table(self, segments: Sequence[LimitSegment]) -> None:
        """Replace the active channel's limit table; no segments empty
        it.  The segments the table has are counted and deleted first;
        nothing read afterwards shows a segment left behind.  Raises
        ValueError outside the analyzer's limits, before anything is
        sent."""
        self.check_limit_table(segments)
        commands = _limit_table_commands(segments)
        existing = self._edit(EDIT_LIMITS, MAX_LIMIT_SEGMENTS)
        self.set(*DELETE_FIRST * existing, *commands)

    def set_limit_lines(self, on: bool) -> None:
        """Display the active channel's limit lines, or not."""
        self.set(LIMIT_LINES.command(on))

    def set_limit_test(self, on: bool) -> None:
        """Test the active channel's trace against its limits, or not."""
        self.set(LIMIT_TEST.command(on))

    def limits(self) -> LimitState:
        return LimitState(lines=self.get(LIMIT_LINES), test=self.get(LIMIT_TEST))

    def limit_results(self) -> list[LimitPoint]:
        """Each point's limit test, of the active channel's trace."""
        count = self.get(POINT_COUNT)
        return _limit_points(self._numbers(OUTPUT_LIMITS, LIMIT_FIELDS * count))

    def limit_at_marker(self) -> LimitPoint:
        """The limit test at the active marker."""
        (point,) = _limit_points(self._numbers(OUTPUT_LIMIT_AT_MARKER, LIMIT_FIELDS))
        return point

    def limit_failed(self) -> bool:
        """Whether a limit test has failed, on either channel, since
        this was last asked: event status register B latches it, and
        reading the register clears all of it."""
        return bool(self.get(EVENT_STATUS_B) & LIMIT_FAILED)

    def channel(self) -> int | None:
        """The active channel as last made here, by preset() or
        set_channel(); None when not known, as after recall_register()
        or restore_learn_string().
        Not read from the analyzer, which has no query for it: the front
        panel can change it unseen."""
        return self._channel

    def stimulus_values(self) -> list[float]:
        """Each point's stimulus value, in the sweep's unit
        (STIMULUS_UNITS): dBm in a power sweep; seconds in a CW time
        sweep; Hz, as frequencies_hz(), in the others.  In a power or CW
        time sweep they are evenly apart from the start to the stop read
        back."""
        state = self.stimulus()
        if state.sweep in ONE_FREQUENCY:
            return spaced(Sweep.LINEAR, state.start, state.stop, state.points)
        return self.frequencies_hz()

    # The time domain, Option 010.

    def _set_optional(self, *commands: str) -> None:
        """`set()`, raising `NotInstalled` for a refusal that says the
        option is not installed (p. 12-4)."""
        try:
            self.set(*commands)
        except InstrumentError as error:
            if any(NOT_INSTALLED in found.upper() for found in error.errors):
                raise NotInstalled(
                    f"{self.resource_name}: Option 010, time domain", error.errors
                ) from error
            raise

    def set_transform(
        self,
        *,
        on: bool,
        mode: TransformMode | None = None,
        span: TimeSpan | None = None,
        window: Window | float | None = None,
    ) -> None:
        """The transform to the time domain on or off; `None` leaves a
        setting as it is.  `span` is the time-domain display's, set with
        the transform on.  `window` is a `Window`, or an impulse width or
        a step's rise time, s, between theirs (p. 8-16).

        A low pass mode needs frequencies harmonically related from DC:
        if the sweep's are not, the analyzer moves them and turns
        correction off (p. 8-7).  `set_low_pass_frequencies()` before the
        calibration avoids that.

        Raises `ValueError`, before any setting is sent, for a span with
        the transform off, a span or a window width that is not
        positive, and the transform on in a sweep other than the linear
        frequency sweep: the analyzer transforms that and the CW time
        sweep only (p. 12-6), and the CW time sweep to frequency
        (p. 8-22), which this does not make.  Raises `NotInstalled`
        without Option 010; `InstrumentError` if the analyzer reports
        another error."""
        sent = _transform_commands(on=on, mode=mode, span=span, window=window)
        if on and (sweep := self._selected(SWEEPS)) is not Sweep.LINEAR:
            raise ValueError(f"the transform in a {sweep} sweep: not linear")
        self._set_optional(*sent)

    def transform(self) -> TransformState:
        """Whether the transform is on, the mode and the window width.
        TIMDTRAN? is not in appendix A; an 8753A answers it.  With the
        transform on, the time-domain display's ends are what
        `stimulus()` reads, s.  Raises `ValueError` if no mode reads as
        selected."""
        return TransformState(
            on=self.get(TRANSFORM),
            mode=self._selected(TRANSFORM_MODES),
            window_s=self.get(WINDOW_S),
        )

    def set_low_pass_frequencies(self) -> None:
        """Make the sweep's start its stop over the number of points,
        the stop as near as it can be to what it was, as a low pass
        transform needs (p. 8-7); table 8-2 has the least stop for each
        number of points.  A calibration made before is then not of the
        sweep.  Raises `NotInstalled` without Option 010;
        `InstrumentError` if the analyzer reports another error."""
        self._set_optional(LOW_PASS_FREQUENCIES)

    def set_gate(
        self,
        *,
        on: bool,
        span: TimeSpan | None = None,
        shape: GateShape | None = None,
    ) -> None:
        """The gate on or off; `None` leaves a setting as it is.  The span
        is in time whether or not the transform is on.  The analyzer has
        the gate in linear and CW time sweeps only (p. 12-6), and with
        1601 points in the bandpass mode only (table 8-4).  Raises
        `ValueError`, before anything is sent, for a span of 0;
        `NotInstalled` without Option 010; `InstrumentError` if the
        analyzer reports another error."""
        self._set_optional(*_gate_commands(on=on, span=span, shape=shape))

    def gate(self) -> GateState:
        return GateState(
            on=self.get(GATE),
            span=TimeSpan(
                center_s=self.get(GATE_CENTER_S), span_s=self.get(GATE_SPAN_S)
            ),
            shape=self._selected(GATE_SHAPES),
        )

    # Calibration kits.

    def select_kit(self, kit: CalKit) -> None:
        """Make a kit the one calibrations use.  A preset selects the 7 mm
        kit (table A-1).  Raises SettingsMismatch if the analyzer does not
        then have it selected."""
        self.set(KITS[kit])
        self.expect(Parameter(header=KITS[kit], codec=FLAG), True)

    def kit(self) -> CalKit:
        return self._selected(KITS)

    def define_kit(self, kit: Kit) -> None:
        """Define the user kit from a built-in one (kit_commands()) and
        select it.  Raises ValueError, before anything is sent, for what
        the analyzer does not take."""
        self.set(*kit_commands(kit))
        self.select_kit(CalKit.USER)

    # Calibrations.

    def calibrate(
        self,
        calibration: CalibrationType,
        *,
        prompt: Callable[[str], None],
        timeout_s: float,
        sex: Sex | None = None,
        port2_sex: Sex | None = None,
        standard: ResponseStandard | None = None,
        isolation: bool = False,
    ) -> None:
        """Make a calibration of the active channel at its stimulus, with
        the kit selected: calibration_steps(), `prompt` called with what to
        connect before each standard is measured and returning when it is,
        then the calibration saved and correction turned on.  Each
        measurement is waited for no longer than `timeout_s`.  A response
        calibration is of the measurement selected (p. 5-9).

        Raises ValueError, before anything is sent, for arguments that do
        not go together, a type N kit with no sex or a 7 mm or 3.5 mm kit
        with one; RuntimeError for a calibration that takes an S-parameter
        test set with none; TimeoutError or InstrumentError if a step does
        not finish or is refused, the analyzer then left part way through;
        SettingsMismatch if correction is not on at the end."""
        steps = calibration_steps(
            calibration,
            sex=sex,
            port2_sex=port2_sex,
            standard=standard,
            isolation=isolation,
        )
        if not timeout_s > 0:
            raise ValueError(f"a timeout of {timeout_s} s: not positive")
        if calibration is not CalibrationType.RESPONSE:
            kit = self.kit()
            if kit in SEXED_KITS and sex is None:
                raise ValueError(f"the {kit} kit: needs the test port's sex")
            if kit in UNSEXED_KITS and sex is not None:
                raise ValueError(f"the {kit} kit: has no standards by sex")
        if calibration in NEED_TEST_SET and not self.test_set():
            raise RuntimeError(
                f"{self.resource_name}: {calibration} takes an S-parameter test set"
            )
        self.write(CALIBRATIONS[calibration])
        for step in [*steps, Step(command=SAVES[calibration], held=True)]:
            if step.connect is not None:
                prompt(f"connect {step.connect}")
            if step.held:
                self._complete(step.command, timeout_s)
                self.check_errors(f"{step.command} failed")
            else:
                self.write(step.command)
        self.set(CORRECTION.command(True))
        self.expect(CORRECTION, True)

    # Saved calibrations.

    def calibration_type(self) -> CalibrationType:
        """The calibration the active channel has.  Raises ValueError if
        it has none."""
        return self._selected(CALIBRATIONS)

    def read_calibration(
        self, *, when: datetime, standard: ResponseStandard | None = None
    ) -> SavedCalibration:
        """The active channel's calibration of the measurement selected:
        its type, that measurement, the stimulus, the kit selected and
        its error coefficient arrays, read in ASCII (`FORM4;OUTPCALCnn;`,
        table 11-3).  `standard` is what a response calibration measured,
        which the analyzer does not say.  Raises RuntimeError with
        correction off: the stimulus may then not be the calibration's
        (p. 5-9); ValueError, before an array is read, for a standard
        given for a calibration that is not a response one; NotRestorable,
        before an array is read, at a stimulus restore_calibration()
        would refuse, as a list, power or CW time sweep's."""
        if not self.correction():
            raise RuntimeError(
                f"{self.resource_name}: correction is off: no calibration in use"
            )
        calibration = self.calibration_type()
        if standard is not None and calibration is not CalibrationType.RESPONSE:
            raise ValueError(f"{calibration}: a standard is for a response calibration")
        measurement = self.measurement()
        stimulus = self.stimulus()
        try:
            self.check_stimulus(_calibration_stimulus(stimulus))
        except ValueError as error:
            raise NotRestorable(
                f"{self.resource_name}: a calibration at this stimulus could"
                f" not be restored: {error}"
            ) from error
        arrays = []
        for number in range(1, COEFFICIENT_ARRAYS[calibration] + 1):
            command = f"{ASCII_FORMAT}{TERMINATOR}{OUTPUT_COEFFICIENTS}{number:02d}"
            arrays.append(tuple(pairs(self._numbers(command, 2 * stimulus.points))))
        return SavedCalibration(
            identity=self.identity(),
            when=when,
            type=calibration.value,
            kit=self.kit().value,
            stimulus=stimulus,
            arrays=tuple(arrays),
            measurement=measurement,
            standard=None if standard is None else standard.value,
        )

    def _send_arrays(self, messages: Sequence[str]) -> None:
        """Write _coefficient_messages(), each no longer than
        ARRAY_TIMEOUT_S in the taking: the analyzer holds the bus off
        while it works through its 16-character input buffer (p. 11-12),
        and a 1601-point array is some 60 kB.  Raises TimeoutError, after
        a device clear, which empties the analyzer's input buffer
        (p. 11-9), for an array not taken in that time: no calibration
        has then been made of the arrays."""
        with self._bounded(ARRAY_TIMEOUT_S):
            for header, array in zip(messages[::2], messages[1::2], strict=True):
                try:
                    self.write(header)
                    self.write(array)
                except pyvisa.errors.VisaIOError as error:
                    if error.error_code not in NO_ANSWER:
                        raise
                    raise TimeoutError(
                        f"{self.resource_name}: {header}: array not taken in"
                        f" {ARRAY_TIMEOUT_S} s; calibration not restored"
                    ) from error

    def restore_calibration(
        self,
        saved: SavedCalibration,
        *,
        timeout_s: float,
        measurement: Measurement | None = None,
    ) -> None:
        """Give the active channel a calibration read earlier (appendix B,
        INPUCALC): its stimulus set, its measurement selected, its type
        begun, each array sent in ASCII, SAVC, a sweep, then correction
        turned on.  SAVC and the sweep are each waited for no longer than
        `timeout_s`; the analyzer is left holding.  The arrays are sent in
        ASCII; FORM2 or FORM3 blocks, a fifth of the bytes, sent as the
        learn string is, are not tried.

        `measurement` is what the calibration was made on, for a file
        that does not say, as one of version 1 does not.  A response or
        response and isolation calibration is of the measurement selected
        when it is begun (p. 5-9), so it is not restored without one.

        Raises ValueError, before anything is sent, for a type that is not
        a CalibrationType, a response calibration with no measurement, a
        measurement given that is not the file's, a number of arrays that
        is not the type's, a
        stimulus the analyzer does not take, arrays not of its number of
        points, or a number not finite; RuntimeError for a type that takes
        an S-parameter test set with none; SettingsMismatch if the
        analyzer does not then have the number of points, or correction is
        not on at the end; TimeoutError as _send_arrays() does."""
        try:
            calibration = CalibrationType(saved.type)
        except ValueError as error:
            raise ValueError(
                f"calibration type {saved.type!r}: not one of"
                f" {', '.join(CalibrationType)}"
            ) from error
        if None not in (measurement, saved.measurement) and (
            measurement is not saved.measurement
        ):
            raise ValueError(
                f"measurement {measurement}: the calibration is of {saved.measurement}"
            )
        selected = saved.measurement or measurement
        if selected is None and calibration in OF_ONE_MEASUREMENT:
            raise ValueError(
                f"a {calibration} calibration is of one measurement, which the"
                " file does not say: give the measurement it was made on"
            )
        if len(saved.arrays) != COEFFICIENT_ARRAYS[calibration]:
            raise ValueError(
                f"{len(saved.arrays)} arrays: a {calibration} calibration has"
                f" {COEFFICIENT_ARRAYS[calibration]}"
            )
        state = saved.stimulus
        stimulus = _calibration_stimulus(state)
        self.check_stimulus(stimulus)
        for array in saved.arrays:
            if len(array) != state.points:
                raise ValueError(
                    f"an array of {len(array)} points: the sweep has {state.points}"
                )
        messages = _coefficient_messages(saved.arrays)
        if not timeout_s > 0:
            raise ValueError(f"a timeout of {timeout_s} s: not positive")
        if calibration in NEED_TEST_SET and not self.test_set():
            raise RuntimeError(
                f"{self.resource_name}: {calibration} takes an S-parameter test set"
            )
        self.set_stimulus(stimulus)
        self.expect(POINT_COUNT, state.points)
        if selected is not None:
            self.set_measurement(selected)
        self.write(ASCII_FORMAT)
        self.write(CALIBRATIONS[calibration])
        self._send_arrays(messages)
        self._complete(NO_OPERATION, ARRAY_TIMEOUT_S)
        self.check_errors("coefficients refused")
        self._complete(SAVE_COEFFICIENTS, timeout_s)
        self.check_errors(f"{SAVE_COEFFICIENTS} failed")
        self.take_sweep(timeout_s=timeout_s)
        self.set(CORRECTION.command(True))
        self.expect(CORRECTION, True)


def comments(
    *,
    identity: str,
    when: datetime,
    stimulus: StimulusState,
    measurements: Sequence[Measurement],
    averaging: AveragingState,
    sweeps: int,
    correction: Sequence[bool],
) -> list[str]:
    """A Touchstone file's comment lines: the instrument, the date and the
    settings its data were taken with.  `sweeps` is how many were taken
    for each measurement, said with the averaging factor: a trace is the
    average of no more sweeps than were taken.  `correction` is whether
    error correction was on for each of `measurements`: given once if
    they agree, by measurement if not."""
    taken = f"{sweeps} sweep{'' if sweeps == 1 else 's'} taken"
    averaged = f"factor {averaging.factor} ({taken})" if averaging.on else "off"
    states = ["on" if on else "off" for on in correction]
    if len(set(states)) == 1:
        corrected = states[0]
    else:
        each = zip(measurements, states, strict=True)
        corrected = ", ".join(f"{measurement} {state}" for measurement, state in each)
    swept = (
        f"{stimulus.sweep} sweep, {stimulus.start} to {stimulus.stop} Hz,"
        f" {stimulus.points} points"
    )
    source = (
        f"source power {stimulus.power_dbm} dBm, IF bandwidth"
        f" {stimulus.if_bandwidth_hz} Hz, sweep time {stimulus.sweep_time_s} s"
    )
    columns = (
        f"columns: frequency, then {' '.join(measurements)}, each from a"
        " sweep of its own"
    )
    return [
        identity,
        when.isoformat(timespec="seconds"),
        swept,
        source,
        f"averaging {averaged}, error correction {corrected}",
        columns,
    ]


def _identify(vna: HP8753A, args: argparse.Namespace) -> None:
    print(vna.identity())


def _errors(vna: HP8753A, args: argparse.Namespace) -> None:
    """The errors that were queued when the connection opened, which
    opening read and so cleared, and any queued since."""
    for error in [*vna.errors_at_open, *vna.errors()]:
        print(error)


def _preset(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.preset()


def _state(vna: HP8753A, args: argparse.Namespace) -> None:
    print(vna.stimulus())
    print(f"measurement {vna.measurement()}, format {vna.display_format()}")
    print(vna.averaging())
    print(f"correction {'on' if vna.correction() else 'off'}")
    print("sweeping" if vna.continuous() else "holding")
    print(f"S-parameter test set: {'yes' if vna.test_set() else 'no'}")


def _stimulus(vna: HP8753A, args: argparse.Namespace) -> None:
    settings = {
        "points": args.points,
        "power_dbm": args.power,
        "if_bandwidth_hz": args.if_bandwidth,
        "sweep_time_s": args.sweep_time,
        "sweep": Sweep.LOG if args.log else Sweep.LINEAR,
    }
    if args.start is not None and args.stop is not None:
        stimulus = Stimulus(start_hz=args.start, stop_hz=args.stop, **settings)
    elif args.center is not None and args.span is not None:
        stimulus = Stimulus.centered(
            center_hz=args.center, span_hz=args.span, **settings
        )
    else:
        raise SystemExit("stimulus: give --start and --stop, or --center and --span")
    vna.set_stimulus(stimulus)


def _measure(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_measurement(args.measurement)
    if args.format is not None:
        vna.set_display_format(args.format)


def _average(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_averaging(on=args.factor is not None, factor=args.factor)


def _correction(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_correction(args.state == "on")


def _channel(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_channel(args.channel)


def _trigger(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_continuous(args.mode == "continuous")


def _sweep(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.take_sweep(timeout_s=args.timeout, count=args.count)


def _autoscale(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.autoscale()


def _marker(vna: HP8753A, args: argparse.Namespace) -> None:
    if args.off:
        vna.markers_off()
        return
    if args.at is not None:
        vna.set_marker(args.marker, stimulus=args.at)
    if args.search is not None:
        vna.search(args.search)
    print(vna.marker())


# Where grab keeps a plot it cannot draw, when not told where: beside the
# picture's file, with this suffix, or this file in the working directory.
RAW_SUFFIX = ".hpgl"
RAW_PLOT = Path("hp_8753a_plot" + RAW_SUFFIX)


def _grab(vna: HP8753A, args: argparse.Namespace) -> None:
    """The raw HP-GL is written first, where asked for.  A plot that
    cannot be drawn is kept as read all the same: where asked for, or
    beside the picture's file, or in RAW_PLOT in the working directory."""
    hpgl = vna.plot(softkeys=args.softkeys)
    if args.hpgl is not None:
        args.hpgl.write_text(hpgl, encoding="ascii")
    try:
        picture = svg(hpgl)
    except ValueError as error:
        kept = args.hpgl
        if kept is None:
            kept = RAW_PLOT if args.file is None else args.file.with_suffix(RAW_SUFFIX)
            kept.write_text(hpgl, encoding="ascii")
        raise SystemExit(
            f"grab: the plot cannot be drawn ({error}); kept as read in {kept}"
        ) from error
    if args.file is None:
        sys.stdout.write(picture)
    else:
        args.file.write_text(picture, encoding="ascii")


def _touchstone(vna: HP8753A, args: argparse.Namespace) -> None:
    """One port is the measurement given; two are the four S-parameters,
    each from its own sweep, in a Touchstone file's order.  Refuses a
    measurement no calibration corrects, and a two-port file without a
    two-port calibration, unless told the data may be uncorrected: the
    comments then say which columns were corrected.  Refuses, before any
    sweep, a sweep with a frequency twice.  The analyzer is left
    sweeping or holding as it was found, on the measurement and display
    format it was found on, whether or not the sweeps succeed; a
    measurement that is not a Measurement (the analog input) is logged
    and not put back."""
    measurements = TWO_PORT if args.ports == 2 else (args.measurement,)
    frequencies_hz = vna.frequencies_hz()
    try:
        check_frequencies(frequencies_hz)
    except ValueError as error:
        raise SystemExit(
            f"touchstone: {error}: a file has each frequency once, and the"
            " sweep has one twice, as a frequency list can; nothing swept"
        ) from error
    sweeping = vna.continuous()
    display_format = vna.display_format()
    try:
        measurement: Measurement | None = vna.measurement()
    except ValueError as error:
        logger.warning("touchstone: %s: the measurement is not put back", error)
        measurement = None
    try:
        columns = vna.measure_columns(
            measurements,
            timeout_s=args.timeout,
            count=args.count,
            binary=not args.ascii,
            uncorrected=args.uncorrected,
        )
    except Uncorrected as error:
        raise SystemExit(
            f"touchstone: {error}; calibrate (cal, cal-restore or correction"
            " on), or give --uncorrected"
        ) from error
    finally:
        if measurement is not None:
            vna.set_measurement(measurement)
        vna.set_display_format(display_format)
        vna.set_continuous(sweeping)
    described = comments(
        identity=vna.identity(),
        when=datetime.now(UTC),
        stimulus=vna.stimulus(),
        measurements=measurements,
        averaging=vna.averaging(),
        sweeps=args.count,
        correction=[column.corrected for column in columns],
    )
    traces = [column.points for column in columns]
    args.file.write_text(
        touchstone(frequencies_hz, traces, comments=described), encoding="ascii"
    )


def _touchstone_ports(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """The file's number of ports, by its suffix when not given, before
    the analyzer is opened."""
    if args.ports is None:
        try:
            args.ports = ports_of(args.file.suffix)
        except ValueError as error:
            parser.error(f"touchstone: {error}; or give --ports")


def _list_segment(text: str) -> ListSegment:
    """A list-sweep segment as the command takes it: HZ, or
    START:STOP:POINTS."""
    fields = text.split(":")
    try:
        if len(fields) == 1:
            return ListSegment.cw(si_number(text))
        start_hz, stop_hz, points = fields
        return ListSegment(
            start_hz=si_number(start_hz),
            stop_hz=si_number(stop_hz),
            points=int(points),
        )
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r}: {error}") from error


def _list_sweep(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_frequency_list(args.segments)


def _power_sweep(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_power_sweep(
        PowerSweep(
            cw_hz=args.cw,
            start_dbm=args.start,
            stop_dbm=args.stop,
            points=args.points,
            if_bandwidth_hz=args.if_bandwidth,
            sweep_time_s=args.sweep_time,
        )
    )


def _cw_time(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_cw_time_sweep(
        CwTimeSweep(
            cw_hz=args.cw,
            power_dbm=args.power,
            points=args.points,
            if_bandwidth_hz=args.if_bandwidth,
            sweep_time_s=args.sweep_time,
        )
    )


def _trace(vna: HP8753A, args: argparse.Namespace) -> None:
    unit = STIMULUS_UNITS.get(vna.stimulus().sweep, FREQUENCY_UNIT)
    print(f"# stimulus ({unit}), real, imaginary")
    for value, point in zip(vna.stimulus_values(), vna.data(), strict=True):
        print(value, point.real, point.imag)


def _save_register(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.save_register(args.register)


def _recall_register(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.recall_register(args.register)


def _dump_state(vna: HP8753A, args: argparse.Namespace) -> None:
    block = vna.learn_string()
    args.file.write_bytes(block)
    print(f"learn string of {len(block)} bytes written to {args.file}")


def _restore_state(vna: HP8753A, args: argparse.Namespace) -> None:
    block = args.file.read_bytes()
    vna.restore_learn_string(block, timeout_s=args.timeout)
    print(f"learn string of {len(block)} bytes restored from {args.file}")


def _dump_memory(
    vna: HP8753A,
    file: Path,
    memory: Memory,
    *,
    force: bool = False,
    skipped: range = range(0),
) -> bytes:
    """Write a memory to a file, replacing it, and print the file's size
    and SHA-256; returns what was written.  How far the read is goes to
    standard error.  `force` is `read_memory()`'s.  The words `skipped`
    are not read: the file has `NOT_READ` for each of their bytes, so
    that a byte's place in it is its place in the memory, and which
    they are is printed.  The sweep is held while the memory is read,
    and the analyzer left sweeping or holding as it was found, whether
    or not the read succeeds."""
    total = len(memory.addresses)
    data = bytearray()
    sweeping = vna.continuous()
    vna.set_continuous(False)
    try:
        for part in (range(skipped.start), range(skipped.stop, total)):
            data += bytes([NOT_READ]) * (part.start * memory.word_bytes - len(data))
            for start in range(part.start, part.stop, DUMP_CHUNK_WORDS):
                stop = min(start + DUMP_CHUNK_WORDS, part.stop)
                data += vna.read_memory(memory, words=range(start, stop), force=force)
                print(f"{memory.name}: {stop} of {total} words", file=sys.stderr)
    finally:
        vna.set_continuous(sweeping)
    file.write_bytes(data)
    print(f"{memory.name} of {len(data)} bytes written to {file}")
    if skipped:
        first, last = memory.addresses[skipped.start], memory.addresses[skipped[-1]]
        print(
            f"not read: {first:#x} to {last + WORD_BYTES - 1:#x}, bytes"
            f" {skipped.start * memory.word_bytes:#x} to"
            f" {skipped.stop * memory.word_bytes - 1:#x} of the file, each"
            f" {NOT_READ:#04x}"
        )
    print(f"SHA-256 {hashlib.sha256(data).hexdigest()}")
    return bytes(data)


def _dump_ram(vna: HP8753A, args: argparse.Namespace) -> None:
    """Only with --force: a read of the CMOS RAM hung an 8753A.  The task
    stacks are not read unless --stacks is given."""
    if not args.force:
        raise SystemExit(
            "dump-ram: a read of the CMOS RAM hung an 8753A until its power was"
            " cycled; give --force to read it all the same"
        )
    skipped = range(0) if args.stacks else CMOS_RAM_STACKS
    _dump_memory(vna, args.file, CMOS_RAM, force=True, skipped=skipped)


def _dump_eeprom(vna: HP8753A, args: argparse.Namespace) -> None:
    """The serial number field is printed as a check of the read: no
    query reads the serial number."""
    serial = _dump_memory(vna, args.file, EEPROM)[EEPROM_SERIAL]
    if serial.isascii() and serial.decode("ascii").isprintable():
        print(f"serial number field: {serial.decode('ascii')}")
    else:
        print(
            f"serial number field is not {len(serial)} printable ASCII"
            f" characters ({serial.hex()}): the read may be wrong"
        )


def _limit_segment(text: str) -> LimitSegment:
    """A limit segment as the command takes it:
    STIMULUS:UPPER:LOWER[:TYPE]."""
    fields = text.split(":")
    try:
        stimulus, upper, lower = (si_number(field) for field in fields[:3])
        (limit_type,) = fields[3:] or [LimitType.SLOPING]
        return LimitSegment(
            stimulus=stimulus, upper=upper, lower=lower, type=LimitType(limit_type)
        )
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r}: {error}") from error


def _limit_table(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_limit_table(args.segments)


def _limit_lines(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_limit_lines(args.state == "on")


def _limit_test(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_limit_test(args.state == "on")


def _limit_results(vna: HP8753A, args: argparse.Namespace) -> None:
    """The verdict is of every point, whichever are printed."""
    state, points = vna.limits(), vna.limit_results()
    print(
        f"limit lines {'on' if state.lines else 'off'},"
        f" limit test {'on' if state.test else 'off'}: {verdict(points)}"
    )
    for point in points:
        if not args.failures or point.result is LimitResult.FAIL:
            print(point.stimulus, point.result, point.upper, point.lower)


def _window(text: str) -> Window | float:
    """A window as the command takes it: a Window's name, or seconds."""
    if text in set(Window):
        return Window(text)
    try:
        return si_number(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            f"{text!r}: not one of {', '.join(Window)}, nor seconds"
        ) from error


def _time_span(verb: str, args: argparse.Namespace) -> TimeSpan | None:
    """The span given by its ends or its center and span; None for none."""
    if args.start is not None and args.stop is not None:
        return TimeSpan.between(start_s=args.start, stop_s=args.stop)
    if args.center is not None and args.span is not None:
        return TimeSpan(center_s=args.center, span_s=args.span)
    if (args.start, args.stop, args.center, args.span) == (None,) * 4:
        return None
    raise SystemExit(f"{verb}: give --start and --stop, or --center and --span")


def _time_domain(vna: HP8753A, args: argparse.Namespace) -> None:
    """Set the transform if told on or off, then print what can be read."""
    span = _time_span("time-domain", args)
    if args.state is not None:
        vna.set_transform(
            on=args.state == "on", mode=args.mode, span=span, window=args.window
        )
    elif (args.mode, span, args.window) != (None,) * 3:
        raise SystemExit("time-domain: give on or off with the settings")
    print(vna.transform())


def _low_pass_frequencies(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_low_pass_frequencies()
    print(vna.stimulus())


def _gate(vna: HP8753A, args: argparse.Namespace) -> None:
    """Set the gate if told on or off, then print it."""
    span = _time_span("gate", args)
    if args.state is not None:
        vna.set_gate(on=args.state == "on", span=span, shape=args.shape)
    elif (span, args.shape) != (None,) * 2:
        raise SystemExit("gate: give on or off with the settings")
    print(vna.gate())


def _cal_kit(vna: HP8753A, args: argparse.Namespace) -> None:
    if (args.file is None) == (args.select is None):
        raise SystemExit("cal-kit: give a kit file or --select KIT, one of them")
    if args.select is not None:
        vna.select_kit(args.select)
    else:
        vna.define_kit(parse_kit(args.file.read_text(encoding="ascii")))
    print(f"calibration kit: {vna.kit()}")


# What the operator is told when a calibration stops part way.
CAL_UNFINISHED = (
    "No calibration was saved.  If the calibration had begun, the analyzer is"
    " still in its sequence: RESUME CAL SEQUENCE under CAL goes back to"
    " where it stopped (RESC, p. 5-11), and any standard can be measured"
    " again before the calibration is saved (p. 5-9); or run cal again from"
    " the start.  A calibration made earlier is turned on again, if the"
    " analyzer still has it, by `correction on`."
)


def _ask(message: str) -> None:
    """Ask the operator on standard error, and wait for Enter.  Raises
    EOFError if standard input has ended: nobody is there."""
    print(f"{message}, then press Enter: ", end="", file=sys.stderr, flush=True)
    if not sys.stdin.readline():
        raise EOFError("standard input has ended: no operator")


def _cal(vna: HP8753A, args: argparse.Namespace) -> None:
    """Print the stimulus and the kit the calibration is made with, then
    make it."""
    print(vna.stimulus())
    print(f"calibration kit: {vna.kit()}")
    try:
        vna.calibrate(
            args.type,
            prompt=_ask,
            timeout_s=args.timeout,
            sex=args.sex,
            port2_sex=args.port2_sex,
            standard=args.standard,
            isolation=args.isolation,
        )
    except SettingsMismatch:
        raise
    except (KeyboardInterrupt, EOFError, TimeoutError, InstrumentError) as error:
        reason = "interrupted" if isinstance(error, KeyboardInterrupt) else error
        raise SystemExit(
            f"cal: {args.type} calibration not finished: {reason}\n{CAL_UNFINISHED}"
        ) from error
    print(f"{args.type} calibration made, correction on")


def _cal_save(vna: HP8753A, args: argparse.Namespace) -> None:
    try:
        saved = vna.read_calibration(when=datetime.now(UTC), standard=args.standard)
    except NotRestorable as error:
        raise SystemExit(f"cal-save: {error}; nothing written") from error
    args.file.write_text(saved.json(), encoding="ascii")
    print(
        f"{saved.type} calibration of {saved.measurement},"
        f" {saved.stimulus.points} points, {len(saved.arrays)} arrays,"
        f" kit {saved.kit}"
    )


def _cal_restore(vna: HP8753A, args: argparse.Namespace) -> None:
    saved = SavedCalibration.parse(args.file.read_text(encoding="ascii"))
    if (
        None is saved.measurement is args.measurement
        and saved.type in OF_ONE_MEASUREMENT
    ):
        raise SystemExit(
            f"cal-restore: {args.file} does not say what its {saved.type}"
            " calibration was made on, as a file written before the"
            " measurement was saved does not, and such a calibration"
            " corrects that measurement only: give --measurement WHAT"
        )
    vna.restore_calibration(saved, timeout_s=args.timeout, measurement=args.measurement)
    print(f"{saved.type} calibration of {saved.when.isoformat()} restored,")
    print(f"correction on, kit then {saved.kit}; now {vna.stimulus()}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An HP 8753A network analyzer, by HP-IB.  Settings are"
        " of the active channel.",
        epilog=SI_EPILOG,
    )
    parser.add_argument(
        "--analyzer",
        metavar="RESOURCE",
        default=DEFAULT_RESOURCE,
        help=f"VISA resource (default {DEFAULT_RESOURCE})",
    )
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("identify", help="print the analyzer's IDN? answer")
    verb.set_defaults(act=_identify)
    verb = verbs.add_parser(
        "errors",
        help="print the errors queued when opened and since; reading empties the queue",
    )
    verb.set_defaults(act=_errors)
    verb = verbs.add_parser("preset", help="the preset state")
    verb.set_defaults(act=_preset)
    verb = verbs.add_parser("state", help="print the settings read back")
    verb.set_defaults(act=_state)

    verb = verbs.add_parser(
        "stimulus", help="set a frequency sweep, by its ends or center and span"
    )
    for name in ("start", "stop", "center", "span"):
        verb.add_argument(f"--{name}", type=si_number, metavar="HZ")
    verb.add_argument("--points", type=int, default=PRESET_POINTS)
    verb.add_argument("--power", type=float, default=PRESET_POWER_DBM, metavar="DBM")
    verb.add_argument(
        "--if-bandwidth", type=int, default=PRESET_IF_BANDWIDTH_HZ, metavar="HZ"
    )
    verb.add_argument(
        "--sweep-time", type=si_number, metavar="S", help="default: the fastest"
    )
    verb.add_argument("--log", action="store_true", help="a log sweep")
    verb.set_defaults(act=_stimulus)

    verb = verbs.add_parser("measure", help="select what is measured")
    verb.add_argument(
        "measurement", type=Measurement, choices=list(Measurement), metavar="WHAT"
    )
    verb.add_argument("--format", type=Format, choices=list(Format))
    verb.set_defaults(act=_measure)

    verb = verbs.add_parser("average", help="averaging on with a factor, or off")
    verb.add_argument(
        "factor",
        type=lambda text: None if text == "off" else int(text),
        metavar="FACTOR|off",
    )
    verb.set_defaults(act=_average)
    verb = verbs.add_parser(
        "correction", help="error correction by an existing calibration"
    )
    verb.add_argument("state", choices=["on", "off"])
    verb.set_defaults(act=_correction)
    verb = verbs.add_parser("channel", help="make a channel the active one")
    verb.add_argument("channel", type=int, choices=CHANNELS)
    verb.set_defaults(act=_channel)
    verb = verbs.add_parser("trigger", help="sweep continuously, or hold")
    verb.add_argument("mode", choices=["continuous", "hold"])
    verb.set_defaults(act=_trigger)
    verb = verbs.add_parser("sweep", help="take sweeps, wait for them, then hold")
    verb.set_defaults(act=_sweep)
    sweepers = [verb]
    verb = verbs.add_parser("autoscale", help="fit the display to the trace")
    verb.set_defaults(act=_autoscale)

    verb = verbs.add_parser(
        "marker", help="place or search with a marker, and print the active one"
    )
    verb.add_argument("--marker", type=int, choices=MARKERS, default=MARKERS[0])
    verb.add_argument("--at", type=si_number, metavar="HZ", help="put --marker here")
    verb.add_argument("--search", type=Search, choices=list(Search))
    verb.add_argument("--off", action="store_true", help="all markers off")
    verb.set_defaults(act=_marker)

    verb = verbs.add_parser("grab", help="write the display, an SVG of its plot")
    verb.add_argument("file", nargs="?", type=Path, help="default: standard output")
    verb.add_argument("--hpgl", type=Path, metavar="FILE", help="the plot as read")
    verb.add_argument("--softkeys", action="store_true", help="with softkey labels")
    verb.set_defaults(act=_grab)

    verb = verbs.add_parser(
        "touchstone", help="sweep and write a .s1p or .s2p file of S-parameters"
    )
    verb.add_argument("file", type=Path)
    verb.add_argument(
        "--ports", type=int, choices=[1, 2], help="default: by the file's suffix"
    )
    verb.add_argument(
        "--measurement",
        type=Measurement,
        choices=list(Measurement),
        default=Measurement.S11,
        help="what a one-port file is of (default %(default)s)",
    )
    verb.add_argument(
        "--ascii",
        action="store_true",
        help="read the data in ASCII (FORM4), not binary (FORM2)",
    )
    verb.add_argument(
        "--uncorrected",
        action="store_true",
        help="write the file even with error correction off",
    )
    verb.set_defaults(act=_touchstone, prepare=_touchstone_ports)
    sweepers.append(verb)
    for verb in sweepers:
        verb.add_argument(
            "--count", type=int, default=1, help="sweeps, as for averaging"
        )
        verb.add_argument(
            "--timeout",
            type=si_number,
            default=SWEEP_TIMEOUT_S,
            metavar="S",
            help="the longest to wait for them (default %(default)s)",
        )

    verb = verbs.add_parser(
        "list-sweep", help="replace the frequency list and select the list sweep"
    )
    verb.add_argument(
        "segments",
        nargs="+",
        type=_list_segment,
        metavar="SEGMENT",
        help="HZ, one frequency, or START:STOP:POINTS",
    )
    verb.set_defaults(act=_list_sweep)
    verb = verbs.add_parser(
        "power-sweep", help="set a sweep of source power at one frequency"
    )
    verb.add_argument("--start", type=float, required=True, metavar="DBM")
    verb.add_argument("--stop", type=float, required=True, metavar="DBM")
    verb.set_defaults(act=_power_sweep)
    one_frequency = [verb]
    verb = verbs.add_parser("cw-time", help="set a sweep of time at one frequency")
    verb.add_argument("--power", type=float, default=PRESET_POWER_DBM, metavar="DBM")
    verb.set_defaults(act=_cw_time)
    one_frequency.append(verb)
    for verb in one_frequency:
        verb.add_argument("--cw", type=si_number, required=True, metavar="HZ")
        verb.add_argument("--points", type=int, default=PRESET_POINTS)
        verb.add_argument(
            "--if-bandwidth", type=int, default=PRESET_IF_BANDWIDTH_HZ, metavar="HZ"
        )
        verb.add_argument(
            "--sweep-time", type=si_number, metavar="S", help="default: the fastest"
        )
    verb = verbs.add_parser(
        "trace",
        help="print the trace last swept: a point's stimulus value (Hz, dBm"
        " in a power sweep, s in a CW time sweep), real and imaginary parts",
    )
    verb.set_defaults(act=_trace)
    verb = verbs.add_parser(
        "save-register", help="save the instrument state in an internal register"
    )
    verb.set_defaults(act=_save_register)
    registers = [verb]
    verb = verbs.add_parser(
        "recall-register", help="recall the instrument state an internal register holds"
    )
    verb.set_defaults(act=_recall_register)
    registers.append(verb)
    for verb in registers:
        verb.add_argument("register", type=int, choices=REGISTERS, metavar="N")
    verb = verbs.add_parser(
        "dump-state", help="write the instrument state, the learn string as read"
    )
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_dump_state)
    verb = verbs.add_parser(
        "restore-state", help="send a dump-state file's instrument state"
    )
    verb.add_argument("file", type=Path)
    verb.add_argument(
        "--timeout",
        type=si_number,
        default=LEARN_TIMEOUT_S,
        metavar="S",
        help="the longest to wait for it (default %(default)s)",
    )
    verb.set_defaults(act=_restore_state)
    verb = verbs.add_parser(
        "dump-eeprom",
        help="write the EEPROM, 2 KiB, read a byte at a time, and print the"
        " serial number in it (2048 messages and answers)",
    )
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_dump_eeprom)
    verb = verbs.add_parser(
        "dump-ram",
        help="write the battery-backed CMOS RAM, 16 KiB, read a word at a time;"
        " it hung an 8753A, and needs --force.  The firmware's task stacks"
        f" are not read, and are {NOT_READ:#04x} in the file",
    )
    verb.add_argument("file", type=Path)
    verb.add_argument(
        "--force", action="store_true", help="read it though it may hang the analyzer"
    )
    verb.add_argument(
        "--stacks",
        action="store_true",
        help="read the task stacks too",
    )
    verb.set_defaults(act=_dump_ram)
    verb = verbs.add_parser(
        "limit-table", help="replace the active channel's limit table"
    )
    verb.add_argument(
        "segments",
        nargs="*",
        type=_limit_segment,
        metavar="SEGMENT",
        help="STIMULUS:UPPER:LOWER[:TYPE], the type one of"
        f" {', '.join(LimitType)} (default {LimitType.SLOPING}); none"
        " empties the table; after -- if one starts with a minus",
    )
    verb.set_defaults(act=_limit_table)
    verb = verbs.add_parser("limit-lines", help="display the limit lines, or not")
    verb.add_argument("state", choices=["on", "off"])
    verb.set_defaults(act=_limit_lines)
    verb = verbs.add_parser(
        "limit-test", help="test the trace against its limits, or not"
    )
    verb.add_argument("state", choices=["on", "off"])
    verb.set_defaults(act=_limit_test)
    verb = verbs.add_parser(
        "limit-results",
        help="print pass, fail or untested, then a point's stimulus value,"
        " result and upper and lower limits",
    )
    verb.add_argument(
        "--failures", action="store_true", help="only the points that failed"
    )
    verb.set_defaults(act=_limit_results)

    verb = verbs.add_parser(
        "time-domain",
        help="turn the transform (Option 010) on or off with its settings, then"
        " print its mode and window",
    )
    verb.add_argument("state", nargs="?", choices=["on", "off"])
    verb.add_argument("--mode", type=TransformMode, choices=list(TransformMode))
    verb.add_argument(
        "--window",
        type=_window,
        metavar="WINDOW",
        help=f"one of {', '.join(Window)}, or an impulse width or rise time, s",
    )
    verb.set_defaults(act=_time_domain)
    timed = [verb]
    verb = verbs.add_parser(
        "gate",
        help="turn the gate (Option 010) on or off with its settings, then print"
        " it; a negative span removes what is inside",
    )
    verb.add_argument("state", nargs="?", choices=["on", "off"])
    verb.add_argument("--shape", type=GateShape, choices=list(GateShape))
    verb.set_defaults(act=_gate)
    timed.append(verb)
    for verb in timed:
        for name in ("start", "stop", "center", "span"):
            verb.add_argument(f"--{name}", type=si_number, metavar="S")
    verb = verbs.add_parser(
        "low-pass-frequencies",
        help="make the sweep's start its stop over its points, for a low pass"
        " transform, then print the stimulus",
    )
    verb.set_defaults(act=_low_pass_frequencies)

    verb = verbs.add_parser(
        "cal-kit",
        help="define the user calibration kit from a kit file and select it,"
        " or select a kit",
    )
    verb.add_argument("file", nargs="?", type=Path, help="a kit definition, TOML")
    verb.add_argument("--select", type=CalKit, choices=list(CalKit), metavar="KIT")
    verb.set_defaults(act=_cal_kit)

    verb = verbs.add_parser(
        "cal",
        help="print the stimulus and the kit, then make a calibration,"
        " asking for each standard",
    )
    verb.add_argument(
        "type",
        type=CalibrationType,
        choices=[c for c in CalibrationType if c is not CALIBRATION_NOT_GUIDED],
        metavar="TYPE",
    )
    verb.add_argument(
        "--sex",
        type=Sex,
        choices=list(Sex),
        help="the test port's connector, for a kit with standards by it",
    )
    verb.add_argument(
        "--port2-sex", type=Sex, choices=list(Sex), help="default: as --sex"
    )
    verb.add_argument(
        "--standard",
        type=ResponseStandard,
        choices=list(ResponseStandard),
        help="what a response calibration measures",
    )
    verb.add_argument(
        "--isolation", action="store_true", help="measure isolation, with loads"
    )
    verb.add_argument(
        "--timeout",
        type=si_number,
        default=SWEEP_TIMEOUT_S,
        metavar="S",
        help="the longest to wait for each standard (default %(default)s)",
    )
    verb.set_defaults(act=_cal)

    verb = verbs.add_parser(
        "cal-save",
        help="write the calibration in use: its type, stimulus and error coefficients",
    )
    verb.add_argument("file", type=Path)
    verb.add_argument(
        "--standard",
        type=ResponseStandard,
        choices=list(ResponseStandard),
        help="what a response calibration measured, to note in the file",
    )
    verb.set_defaults(act=_cal_save)
    verb = verbs.add_parser(
        "cal-restore",
        help="set a cal-save file's stimulus, send its calibration and turn"
        " correction on",
    )
    verb.add_argument("file", type=Path)
    verb.add_argument(
        "--timeout",
        type=si_number,
        default=SWEEP_TIMEOUT_S,
        metavar="S",
        help="the longest to wait for the sweep after it (default %(default)s)",
    )
    verb.add_argument(
        "--measurement",
        type=Measurement,
        choices=list(Measurement),
        help="what the calibration was made on, for a file that does not"
        " say: a response calibration is not restored without it",
    )
    verb.set_defaults(act=_cal_restore)
    args = parser.parse_args(arguments(argv))
    if (prepare := getattr(args, "prepare", None)) is not None:
        prepare(parser, args)
    with HP8753A(resource_manager(args.analyzer), args.analyzer) as vna:
        args.act(vna, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
