"""HP 8753A 300 kHz to 3 GHz vector network analyzer, by its HP-IB mnemonics.

Not tried on an instrument: written from the Operating and Programming
Manual, 08753-99001, July 1988 (third_party/hp/), chapter 11 and its
appendixes A (key select codes) and B (HP-IB only commands).  Pages below
are that manual's.

The language is not SCPI.  A command is a key's mnemonic, a number or ON
or OFF after it where it takes one, and a semicolon; `?` after a mnemonic
reads it (p. 11-14).  Numbers are sent without an exponent, which the
manual's valid characters (p. 11-11) do not include.

- wait() is `OPC?;NOOP;`: OPC? before one of the commands that can be
  waited for, of which NOOP is one, answers 1 when it is done (p. 11-13,
  table 11-1).  preset() and sweep() wait the same way on PRES, SING and
  NUMG, for no longer than a time given.
- errors() reads the error queue with OUTPERRO until it answers error 0
  (p. 11-32), then the event status register with ESR?, and reports its
  query, execution and syntax error bits (table 11-5).  A syntax error is
  cleared only by a device clear (p. 11-9), which errors() then sends.
- data() is `FORM2;OUTPDATA;`: the active channel's trace, error
  corrected if correction is on, a real and an imaginary part a point,
  before the display format is applied (p. 11-28, appendix B).  FORM2 is
  binary: `#A`, a two-byte count of the bytes that follow, then IEEE
  32-bit floating point numbers, 8 bytes a point (p. 11-16), which
  pyvisa's block reader does not take.  The header is read, then the
  bytes it counts, then a device clear empties the output buffer
  (p. 11-9).  `FORM4;OUTPDATA;`, ASCII with no header (p. 11-16), is
  the fallback: data(binary=False), or `binary_data` false.  The format
  stays as data() set it; OUTPLIML is FORM4 whatever it is (appendix B).
- frequencies_hz() is worked out from the start, stop, number of points
  and sweep type read back: the 8753A has no command for the list.  In a
  list frequency sweep it is the first of the four numbers a point that
  OUTPLIML gives (appendix B).
- plot() is OUTPPLOT, the display as HP-GL for a plotter, read to its
  end (p. 11-37, 11-38); there is no bitmap dump.  ee_instruments.hpgl
  draws it.
- set_frequency_list() defines the frequency list and selects the list
  sweep, by the edit list keys (p. 11-18): EDITLIST, then SADD, the
  segment's STAR, STOP and POIN (CWFREQ for one frequency) and SDON a
  segment, then EDITDONE and LISFREQ.  A list has 30 segments and 1632
  points at most (p. 3-10) and is common to both channels.  No command
  empties the list or reads its length, so the caller says how many
  segments it has, to be deleted first (`SEDI 1;SDEL;` each); a preset
  empties it (table A-1).
- set_power_sweep() and set_cw_time_sweep() select POWS or CWTIME before
  CWFREQ, which would itself select the CW time sweep (p. 3-5).  In a
  power sweep STAR and STOP are powers, dBm (p. 3-10); in a CW time sweep
  the points are evenly apart over the sweep time (p. 3-10), and the
  preset's start time is 0 (table A-1).  stimulus_values() is then each
  point's dBm or seconds, worked out from STAR?, STOP? and POIN?;
  frequencies_hz() refuses both sweeps, and so does the Touchstone file.
- save_register() and recall_register() are SAVEn and RECAn, n from 1 to
  5, each waited for (table 11-1).  A register holds the instrument
  state with its frequency list, limit tables and titles, in memory kept
  72 hours at least without power; a calibration that is on and the
  memory traces are saved with it in memory lost at power off (p. 10-1,
  10-2, 11-33).  A recall leaves the active channel not known.
- The learn string, the state as one block (OUTPLEAS, INPULEAS;
  p. 11-33), is not read or written here: it is in FORM1, binary behind
  a header, which this driver cannot read.
- set_limit_table() replaces the active channel's limit table by the
  edit limits keys (p. 11-19, 11-20): EDITLIML, then SADD, the segment's
  type (LIMTSL, LIMTFL or LIMTSP), LIMS, LIMU, LIML and SDON a segment,
  then EDITDONE.  A table has 15 segments at most (p. 7-8); as with the
  frequency list, the caller says how many it has.  A limit is within
  +/-500 of the format's unit (appendix A, note 3); the stimulus value,
  in the sweep's unit, is left to the analyzer to refuse.
- limit_results() is OUTPLIML, a point's stimulus value, result (1 pass,
  0 fail, -1 not tested) and upper and lower limits (appendix B);
  limit_at_marker() is OUTPLIMM, the same at the active marker.
  OUTPLIMF, the failed points only, is not read: nothing says how many
  it sends.  limit_failed() is ESB?, event status register B, bits 3
  and 4 (p. 11-20), which latch a failure and which reading clears; the
  two are not told apart, since table 11-5 has bit 3 as channel 1 and
  figure 11-6 has it as channel 2.
- S11, S21, S12 and S22 switch an HP 85046A/B S-parameter test set, which
  TESS? reports (appendix B).  With another test set S12 and S22 are for
  a device reversed by hand (p. 4-5), so measure_each() refuses forward
  and reverse parameters together without one.

Settings are for the active channel, which set_channel() selects and no
query reads.  Calibration is not done here; set_correction() turns an
existing one on or off (CORR, appendix A).

channel() is the active channel as this driver last made it, not as the
analyzer reports it: 1 after preset() (table A-1), what set_channel() set,
and None when not known, as on open or after recall_register().  The
front panel can change it unseen.

The manual does not say, so to check on an instrument:
- whether the answer to OUTPERRO is one message, number then text, and
  what separates them; errors() takes the first number in what it reads;
- what separates the numbers of an ASCII array, and whether each line ends
  the message; arrays are read message by message until all the numbers
  are in, and split wherever a number ends;
- of a binary array: the byte order of the length and of the numbers,
  taken as high byte first, an HP 9000 series 200 or 300 computer's, for
  which the manual's programs are written (p. 11-29, lines 860 to 870);
  whether the length of a FORM2 array counts bytes, as FORM1's is said
  to (p. 11-16); whether EOI or a line feed ends it; whether the
  gateway hands over the 4 bytes of the header and leaves the rest to
  be read; and whether the device clear after it disturbs anything;
- whether a query sent after settings is answered only once they are
  done, as wait() assumes of `OPC?;NOOP;`;
- whether an unknown mnemonic queues an error or only sets the syntax
  error bit, and whether reading ESR clears that bit;
- whether OUTPPLOT asks the plotter anything before it sends, and how
  long a plot takes: ARRAY_TIMEOUT_S bounds it;
- what SEAMAX, SEAMIN and OUTPMARK do with no marker on;
- whether OUTPLIML answers with limit testing off, and with how many
  points, in a list frequency sweep;
- whether the reads on open, which find the analyzer with nothing to say,
  leave anything but a queued error behind;
- what SDEL does to an empty frequency list, and whether SEDI of a segment
  there is not queues an error; whether POIN? in a list sweep answers the
  list's total (p. 3-4 says the points displayed are the total);
- whether STAR? and STOP? answer dBm in a power sweep and seconds, from 0
  to the sweep time, in a CW time sweep, as appendix A's note 2 has their
  ranges; whether a power sweep can go down, which set_power_sweep()
  refuses; whether STAR above the stop it replaces is taken;
- what RECAn of a register never saved does, and how long a save or a
  recall with a calibration takes: REGISTER_WAIT_S bounds each;
- which of event status register B's bits 3 and 4 is which channel's
  limit failure; whether OUTPLIMM answers four numbers, and what with no
  marker on; whether LIMTSL, LIMTFL and LIMTSP are taken while a segment
  is edited, as the example of p. 11-20 sends them, and whether a
  stimulus value outside the sweep queues an error.

As a command, `hp_8753a VERB`: see main().
"""

import argparse
import math
import re
import struct
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Self, TypeVar

import pyvisa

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
    Codec,
    InstrumentError,
    MessageInstrument,
    Parameter,
)
from ee_instruments.touchstone import ports_of, touchstone

# The address it ships with (p. 11-8).
FACTORY_ADDRESS = 16
# Behind the bench's HP-IB gateway.
DEFAULT_RESOURCE = f"TCPIP::e5810a::gpib0,{FACTORY_ADDRESS}::INSTR"
# What the command takes when not told: the preset's (table A-1).
PRESET_POINTS = 201
PRESET_POWER_DBM = 0.0
PRESET_IF_BANDWIDTH_HZ = 3000
# How long the command waits for a sweep when not told.
SWEEP_WAIT_S = 60.0
# What ends a command (p. 11-12).
TERMINATOR = ";"
# The error number OUTPERRO answers when the queue is empty (p. 11-32).
NO_ERROR = 0
# Event status register bit -> the error it reports (table 11-5).
EVENT_ERRORS = {4: "query error", 16: "execution error", 32: "syntax error"}
SYNTAX_ERROR = "syntax error"
# What OPC? answers when the command after it is done (p. 11-13).
COMPLETE = 1
# A command that does nothing and can be waited for (table 11-1).
NO_OPERATION = "NOOP"
PRESET = "PRES"
# How long a preset may take.
PRESET_WAIT_S = 30.0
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

# An enumeration with a mnemonic a member.
E = TypeVar("E", bound=StrEnum)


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


def stimulus_commands(stimulus: Stimulus) -> list[str]:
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
    time_s = FASTEST_S if stimulus.sweep_time_s is None else stimulus.sweep_time_s
    return [*sent, SWEEP_TIME_S.command(time_s)]


def numbers(text: str) -> list[float]:
    """Every number in an answer, however they are separated."""
    return [float(number) for number in NUMBER.findall(text)]


# What a binary array starts with (p. 11-16).
BLOCK_MARK = b"#A"
# A binary array's header: the mark, then the number of bytes that follow
# as a 16-bit integer (p. 11-16).  The manual does not give the byte
# order: high byte first is assumed, here and in BLOCK_POINT.
BLOCK_HEADER = struct.Struct(">2sH")
# A FORM2 point: a real and an imaginary part (p. 11-16).
BLOCK_POINT = struct.Struct(">ff")


def block_size(header: bytes) -> int:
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


def block_points(block: bytes) -> list[complex]:
    """A FORM2 array, header and all, as complex numbers.  Raises
    ValueError for a bad header, for more or fewer bytes after it than it
    counts, and for a count that is not of whole points."""
    header, payload = block[: BLOCK_HEADER.size], block[BLOCK_HEADER.size :]
    size = block_size(header)
    if len(payload) != size:
        raise ValueError(f"block of {len(payload)} bytes, not the {size} of its header")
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


def list_frequencies_hz(segments: Sequence[ListSegment]) -> list[float]:
    """The frequencies a list sweep of these segments measures: every
    segment's, in order of frequency, one given twice measured twice
    (p. 3-10)."""
    return sorted(hz for segment in segments for hz in segment.frequencies_hz())


def frequency_list_commands(
    segments: Sequence[ListSegment], *, existing: int = 0
) -> list[str]:
    """What replaces a frequency list of `existing` segments and selects
    the list sweep (p. 11-18).  A segment added is a copy of another
    (p. 3-11), so each is given its ends and its points."""
    sent = [EDIT_LIST, *DELETE_FIRST * existing]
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


def _sweep_time_command(sweep_time_s: float | None) -> str:
    return SWEEP_TIME_S.command(FASTEST_S if sweep_time_s is None else sweep_time_s)


def power_sweep_commands(sweep: PowerSweep) -> list[str]:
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


def cw_time_commands(sweep: CwTimeSweep) -> list[str]:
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
REGISTER_WAIT_S = 30.0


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


def limit_table_commands(
    segments: Sequence[LimitSegment], *, existing: int = 0
) -> list[str]:
    """What replaces a limit table of `existing` segments (p. 11-20).  A
    segment added is a copy of another (p. 7-12), so each is given its
    type and values; the upper limit before the lower, which then is
    never above it."""
    sent = [EDIT_LIMITS, *DELETE_FIRST * existing]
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


def limit_points(found: Sequence[float]) -> list[LimitPoint]:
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

    def _cleared(self) -> None:
        self.write("CLES")

    def write(self, command: str) -> None:
        super().write(command + TERMINATOR)

    @contextmanager
    def _timeout(self, seconds: float) -> Iterator[None]:
        """The resource's timeout, for what is done within."""
        resource = self._resource()
        saved, resource.timeout = resource.timeout, seconds * MS_PER_S
        try:
            yield
        finally:
            resource.timeout = saved

    def _complete(self, command: str, wait_s: float) -> None:
        """Send a command that can be waited for (table 11-1) and wait for
        it.  Raises TimeoutError, after a device clear, if it is not done
        within `wait_s`: the analyzer may then still be at it."""
        with self._timeout(wait_s):
            try:
                answer = self.query(f"OPC?{TERMINATOR}{command}")
            except TimeoutError:
                self.settle()
                raise
        if numbers(answer) != [COMPLETE]:
            raise ValueError(f"{self.resource_name}: OPC? answered {answer!r}")

    def wait(self) -> None:
        self._complete(NO_OPERATION, self.TIMEOUT_S)

    def errors(self) -> list[str]:
        """Empty the error queue and read the event status register;
        returns the queue's entries, then the register's error bits.  A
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
        self._complete(PRESET, PRESET_WAIT_S)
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
        self.set(*stimulus_commands(stimulus))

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

    def _sweep(self, *, wait_s: float, count: int) -> None:
        """One sweep is SING; more are NUMG, which restarts averaging
        (p. 3-8).  Either leaves the analyzer holding.  Raises InstrumentError
        if the analyzer reports an error."""
        if count > MAX_SWEEPS:
            raise ValueError(f"{count} sweeps: more than {MAX_SWEEPS}")
        self._complete(SINGLE if count == 1 else GROUPS.command(count), wait_s)
        self.check_errors("sweep failed")

    def _numbers(self, command: str, count: int) -> list[float]:
        """What a command outputs, `count` numbers in one message or
        several.  Raises TimeoutError, after a device clear, if they stop
        coming; ValueError for more numbers than expected."""
        found: list[float] = []
        with self._timeout(ARRAY_TIMEOUT_S):
            self.write(command)
            while len(found) < count:
                try:
                    found += numbers(self.read())
                except TimeoutError as error:
                    self.settle()
                    raise TimeoutError(
                        f"{self.resource_name}: {command}: {len(found)} of"
                        f" {count} numbers"
                    ) from error
        if len(found) != count:
            raise ValueError(
                f"{self.resource_name}: {command}: {len(found)} numbers, not {count}"
            )
        return found

    # Whether data() reads in binary when not told.
    binary_data = True

    def _block(self, command: str) -> bytes:
        """What a command outputs in a binary form, header and all: the
        header is read, then the bytes it counts, 65535 at most.  A device
        clear follows, which empties the output buffer (p. 11-9), whatever
        the analyzer sends after the array.  Raises TimeoutError, after a
        device clear, if the bytes stop coming; ValueError, after one, for
        a bad header."""
        with self._timeout(ARRAY_TIMEOUT_S):
            self.write(command)
            try:
                header = self.read_bytes(BLOCK_HEADER.size)
                block = header + self.read_bytes(block_size(header))
            except TimeoutError as error:
                self.settle()
                raise TimeoutError(
                    f"{self.resource_name}: {command}: block cut short"
                ) from error
            except ValueError as error:
                self.clear()
                raise ValueError(f"{self.resource_name}: {command}: {error}") from error
        self.clear()
        return block

    def data(self, *, binary: bool | None = None) -> list[complex]:
        """As NetworkAnalyzer's, read in binary (FORM2) or in ASCII
        (FORM4); as `binary_data` says when not told.  Raises ValueError
        for a binary array that is malformed or not of the sweep's points."""
        count = self.get(POINT_COUNT)
        if self.binary_data if binary is None else binary:
            command = f"{BINARY_FORMAT}{TERMINATOR}{OUTPUT_DATA}"
            points = block_points(self._block(command))
            if len(points) != count:
                raise ValueError(
                    f"{self.resource_name}: {command}: {len(points)} points,"
                    f" not {count}"
                )
            return points
        found = self._numbers(f"{ASCII_FORMAT}{TERMINATOR}{OUTPUT_DATA}", 2 * count)
        return [complex(*pair) for pair in zip(found[::2], found[1::2], strict=True)]

    def frequencies_hz(self) -> list[float]:
        """Raises ValueError in a power or CW time sweep, which has one
        frequency."""
        state = self.stimulus()
        if state.sweep is Sweep.LIST:
            found = self._numbers(OUTPUT_LIMITS, LIMIT_FIELDS * state.points)
            return found[::LIMIT_FIELDS]
        return spaced(state.sweep, state.start, state.stop, state.points)

    def measure_each(
        self, measurements: Sequence[Measurement], *, wait_s: float, count: int = 1
    ) -> list[list[complex]]:
        """As NetworkAnalyzer's.  Raises RuntimeError for forward and
        reverse S-parameters together with no S-parameter test set: the
        device has to be reversed by hand between them."""
        reverse = [m in REVERSE for m in measurements]
        if any(reverse) and not all(reverse) and not self.test_set():
            raise RuntimeError(
                f"{self.resource_name}: no S-parameter test set to reverse the device"
            )
        return super().measure_each(measurements, wait_s=wait_s, count=count)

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
        with self._timeout(ARRAY_TIMEOUT_S):
            try:
                return self.query(OUTPUT_PLOT)
            except TimeoutError:
                self.settle()
                raise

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

    def set_frequency_list(
        self, segments: Sequence[ListSegment], *, existing: int = 0
    ) -> None:
        """Replace the frequency list, which both channels share, and
        select the list sweep.  `existing` is how many segments the list
        has, deleted first: none after a preset; no query reads it.
        Raises ValueError outside the analyzer's limits, before anything
        is sent."""
        self.check_frequency_list(segments)
        if not 0 <= existing <= MAX_LIST_SEGMENTS:
            raise ValueError(
                f"{existing} existing segments: not from 0 to {MAX_LIST_SEGMENTS}"
            )
        self.set(*frequency_list_commands(segments, existing=existing))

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
        least, most = self.POWER_RANGE_DBM
        for power_dbm in powers_dbm:
            if not least <= power_dbm <= most:
                raise ValueError(f"power {power_dbm} dBm not from {least} to {most}")
        if points not in self.POINTS:
            raise ValueError(f"{points} points: not one of {sorted(self.POINTS)}")
        if if_bandwidth_hz not in self.IF_BANDWIDTHS_HZ:
            raise ValueError(
                f"IF bandwidth {if_bandwidth_hz} Hz: not one of"
                f" {sorted(self.IF_BANDWIDTHS_HZ)}"
            )
        shortest, longest = self.SWEEP_TIME_RANGE_S
        if sweep_time_s is not None and not shortest <= sweep_time_s <= longest:
            raise ValueError(
                f"sweep time {sweep_time_s} s not from {shortest} to {longest}"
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
        self.set(*power_sweep_commands(sweep))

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
        self.set(*cw_time_commands(sweep))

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
        error, TimeoutError if it is not done in REGISTER_WAIT_S."""
        self._check_register(register)
        self._complete(f"{SAVE_REGISTER}{register}", REGISTER_WAIT_S)
        self.check_errors("save failed")

    def recall_register(self, register: int) -> None:
        """Make an internal register's state the analyzer's; the active
        channel is then not known.  Raises as save_register() does."""
        self._check_register(register)
        self._channel = None
        self._complete(f"{RECALL_REGISTER}{register}", REGISTER_WAIT_S)
        self.check_errors("recall failed")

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

    def set_limit_table(
        self, segments: Sequence[LimitSegment], *, existing: int = 0
    ) -> None:
        """Replace the active channel's limit table; no segments empty
        it.  `existing` is how many segments the table has, deleted
        first: none after a preset; no query reads it.  Raises ValueError
        outside the analyzer's limits, before anything is sent."""
        self.check_limit_table(segments)
        if not 0 <= existing <= MAX_LIMIT_SEGMENTS:
            raise ValueError(
                f"{existing} existing segments: not from 0 to {MAX_LIMIT_SEGMENTS}"
            )
        self.set(*limit_table_commands(segments, existing=existing))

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
        return limit_points(self._numbers(OUTPUT_LIMITS, LIMIT_FIELDS * count))

    def limit_at_marker(self) -> LimitPoint:
        """The limit test at the active marker."""
        (point,) = limit_points(self._numbers(OUTPUT_LIMIT_AT_MARKER, LIMIT_FIELDS))
        return point

    def limit_failed(self) -> bool:
        """Whether a limit test has failed, on either channel, since
        this was last asked: event status register B latches it, and
        reading the register clears all of it."""
        return bool(self.get(EVENT_STATUS_B) & LIMIT_FAILED)

    def channel(self) -> int | None:
        """The active channel as last made here, by preset() or
        set_channel(); None when not known, as after recall_register().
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


def comments(
    *,
    identity: str,
    when: datetime,
    stimulus: StimulusState,
    measurements: Sequence[Measurement],
    averaging: AveragingState,
    correction: bool,
) -> list[str]:
    """A Touchstone file's comment lines: the instrument, the date and the
    settings its data were taken with."""
    averaged = f"factor {averaging.factor}" if averaging.on else "off"
    corrected = "on" if correction else "off"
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
    for error in vna.errors():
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
    channel = "not known" if vna.channel() is None else vna.channel()
    print(f"active channel as last set here: {channel}")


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
    vna.sweep(wait_s=args.wait, count=args.count)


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


def _grab(vna: HP8753A, args: argparse.Namespace) -> None:
    """The raw HP-GL is written first: it is kept even if it cannot be
    drawn."""
    hpgl = vna.plot(softkeys=args.softkeys)
    if args.hpgl is not None:
        args.hpgl.write_text(hpgl, encoding="ascii")
    picture = svg(hpgl)
    if args.file is None:
        sys.stdout.write(picture)
    else:
        args.file.write_text(picture, encoding="ascii")


def _touchstone(vna: HP8753A, args: argparse.Namespace) -> None:
    """One port is the measurement given; two are the four S-parameters,
    each from its own sweep, in a Touchstone file's order."""
    ports = args.ports if args.ports is not None else ports_of(args.file.suffix)
    measurements = TWO_PORT if ports == 2 else (args.measurement,)
    vna.binary_data = not args.ascii
    frequencies_hz = vna.frequencies_hz()
    traces = vna.measure_each(measurements, wait_s=args.wait, count=args.count)
    described = comments(
        identity=vna.identity(),
        when=datetime.now(UTC),
        stimulus=vna.stimulus(),
        measurements=measurements,
        averaging=vna.averaging(),
        correction=vna.correction(),
    )
    args.file.write_text(
        touchstone(frequencies_hz, traces, comments=described), encoding="ascii"
    )


def _list_segment(text: str) -> ListSegment:
    """A list-sweep segment as the command takes it: HZ, or
    START:STOP:POINTS."""
    fields = text.split(":")
    try:
        if len(fields) == 1:
            return ListSegment.cw(float(text))
        start_hz, stop_hz, points = fields
        return ListSegment(
            start_hz=float(start_hz), stop_hz=float(stop_hz), points=int(points)
        )
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r}: {error}") from error


def _list_sweep(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_frequency_list(args.segments, existing=args.existing)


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


def _limit_segment(text: str) -> LimitSegment:
    """A limit segment as the command takes it:
    STIMULUS:UPPER:LOWER[:TYPE]."""
    fields = text.split(":")
    try:
        stimulus, upper, lower = (float(field) for field in fields[:3])
        (limit_type,) = fields[3:] or [LimitType.SLOPING]
        return LimitSegment(
            stimulus=stimulus, upper=upper, lower=lower, type=LimitType(limit_type)
        )
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r}: {error}") from error


def _limit_table(vna: HP8753A, args: argparse.Namespace) -> None:
    vna.set_limit_table(args.segments, existing=args.existing)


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An HP 8753A network analyzer, by HP-IB.  Settings are"
        " of the active channel."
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
    verb = verbs.add_parser("errors", help="print and empty the error queue")
    verb.set_defaults(act=_errors)
    verb = verbs.add_parser("preset", help="the preset state")
    verb.set_defaults(act=_preset)
    verb = verbs.add_parser("state", help="print the settings read back")
    verb.set_defaults(act=_state)

    verb = verbs.add_parser(
        "stimulus", help="set a frequency sweep, by its ends or center and span"
    )
    for name in ("start", "stop", "center", "span"):
        verb.add_argument(f"--{name}", type=float, metavar="HZ")
    verb.add_argument("--points", type=int, default=PRESET_POINTS)
    verb.add_argument("--power", type=float, default=PRESET_POWER_DBM, metavar="DBM")
    verb.add_argument(
        "--if-bandwidth", type=int, default=PRESET_IF_BANDWIDTH_HZ, metavar="HZ"
    )
    verb.add_argument(
        "--sweep-time", type=float, metavar="S", help="default: the fastest"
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
    verb.add_argument("--at", type=float, metavar="HZ", help="put --marker here")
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
    verb.set_defaults(act=_touchstone)
    sweepers.append(verb)
    for verb in sweepers:
        verb.add_argument(
            "--count", type=int, default=1, help="sweeps, as for averaging"
        )
        verb.add_argument(
            "--wait",
            type=float,
            default=SWEEP_WAIT_S,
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
    verb.add_argument(
        "--existing",
        type=int,
        default=0,
        metavar="N",
        help="segments the list has, deleted first (default %(default)s,"
        " as after a preset)",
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
        verb.add_argument("--cw", type=float, required=True, metavar="HZ")
        verb.add_argument("--points", type=int, default=PRESET_POINTS)
        verb.add_argument(
            "--if-bandwidth", type=int, default=PRESET_IF_BANDWIDTH_HZ, metavar="HZ"
        )
        verb.add_argument(
            "--sweep-time", type=float, metavar="S", help="default: the fastest"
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
    verb.add_argument(
        "--existing",
        type=int,
        default=0,
        metavar="N",
        help="segments the table has, deleted first (default %(default)s,"
        " as after a preset)",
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

    args = parser.parse_args(argv)
    with HP8753A(pyvisa.ResourceManager("@py"), args.analyzer) as vna:
        args.act(vna, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
