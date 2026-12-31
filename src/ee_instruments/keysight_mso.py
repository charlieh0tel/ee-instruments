"""Keysight InfiniiVision 4000 X-Series oscilloscope (an MSO-X 4054A), by
SCPI over a raw socket.

A setter sends its commands and raises `ScpiError` if the scope queues an
error; nothing is read back, so a value the scope rounds or clamps (a scale to
three digits, an offset or a trigger level to its range) is taken without
complaint.  The getters read what the scope has.  A setup (`ChannelSetup`,
`Timebase`, `EdgeTrigger`, `GlitchTrigger`, `CanFdBus`) raises `ValueError`
when made with values the scope would not take.

`wgen_arb()` is the one setter that reads first: the waveform generator's
low level, for the order its levels go in.

What starts or stops an acquisition, starts a mask test or switches the
waveform generator's output is written without `*OPC?`, which may not answer
until an acquisition ends: over USB a query left waiting wedges the scope.
`end_acquisition()` stops the scope and waits, by status queries alone, until
it takes commands again; the acquisition mode's setters call it first.
`load_mask()` and `load_setup()` are the exceptions: each waits with `*OPC?`
after its block, though a mask's setup section, or a saved setup, can leave
the scope running with the mask test on.  On a 4054A over the network
`*OPC?` then answered.

The command's `acquire` is the oscilloscopes'
(ee_instruments.oscilloscope_cli): a single acquisition with the scope as
it is set (its channels, timebase and trigger), waiting `--timeout` for
the trigger, then each `--channel`'s record as CSV, of as near `--samples`
points as the scope can, by default every point: `nan` for one not
acquired, `-inf` and `inf` for one clipped at the bottom and the top of the
display.  A record not taken in
time is a TimeoutError, the acquisition ended.

Commands are from the Keysight InfiniiVision 4000 X-Series Oscilloscopes
Programmer's Guide (2025), third_party/agilent/.

# Testing

.. include:: ../../docs/testing/keysight_mso.md
   :start-line: 2
"""

import argparse
import logging
import math
import re
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from enum import Enum, StrEnum, auto
from pathlib import Path
from typing import Any, Literal, Self, TypeVar, cast

import numpy as np
import numpy.typing as npt
import pyvisa
from pyvisa.resources import MessageBasedResource

from ee_instruments import cli, common_cli, oscilloscope_cli
from ee_instruments.cli import add_resource_argument
from ee_instruments.sampled import FloatArray, Waveform
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    FLOATS,
    INFINITY,
    INT,
    Codec,
    Mismatch,
    Parameter,
    PresetInstrument,
    SettingsMismatch,
    keyword,
    same_keyword,
    same_text,
)
from ee_instruments.scpi_function_generator import level_commands
from ee_instruments.units import SI_EPILOG, check_range, si_number

logger = logging.getLogger(__name__)

# A parameter's value.
T = TypeVar("T")

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "keysight_mso"
# Wait between attempts to open.
OPEN_RETRY_S = 2
# The analog channels' numbers.
CHANNELS = range(1, 5)
# The digital pods' numbers: D0-D7 and D8-D15.
PODS = (1, 2)
# A mask file's test-sequence line, e.g. ":MTES:TSEQ:CAN:FD 2000000"; the
# header's long form and either case too.
SEQUENCE_LINE = re.compile(r"^:MTEST?:TSEQ\S*\s.*\n?", re.MULTILINE | re.IGNORECASE)
# What a mask file has for the channel it is loaded on.
MASK_CHANNEL = "%d"
# Between status polls while waiting for an acquisition.
POLL_S = 0.25
# After :STOP, before the status is polled: the scope has then begun to work
# on what it acquired.
STOP_SETTLE_S = 0.5
# Longest end_acquisition() waits for the scope to stop and its remote
# interface to be enabled.
END_ACQUISITION_S = 60.0
# Longest the command's acquire waits for its record, by default.
ACQUIRE_TIMEOUT_S = 10.0
# The points a waveform transfer may ask for, least and most
# (:WAVeform:POINts).
WAVEFORM_POINTS = (100, 10_000_000)
# :OPERegister:CONDition? bit 3, set while the scope is acquiring.
RUN_BIT = 1 << 3
# Bit 4, set while the remote interface is enabled (programmer's guide,
# "Operation Status Condition Register").  It is clear while the scope works
# on what it acquired: after 20 segments, for 0.7 s, in which it refuses a
# command (-221) and leaves a query unanswered.
REMOTE_BIT = 1 << 4
# :WAVeform:PREamble? fields.
PREAMBLE_FIELDS = 10
# Averages per acquisition :ACQuire:COUNt accepts.
AVERAGES_RANGE = range(2, 65537)
# Segments :ACQuire:SEGMented:COUNt accepts, with 4M points of memory.
SEGMENTS_RANGE = range(2, 1001)
# Divisions across the screen.
DIVISIONS = 10
# And down it.
VERTICAL_DIVISIONS = 8
# Probe attenuation ratios the scope accepts.
PROBE_RANGE = (0.001, 10000.0)
# A ratio is answered to three significant digits (+1.00E+00): half a unit
# in the third, at worst.
RATIO_REL_TOL = 0.005
# Pulse widths :TRIGger:GLITch:RANGe takes, s (programmer's guide p. 1387):
# the shortest and the longest of a range, each (lowest, highest).
GLITCH_MIN_RANGE_S = (10e-9, 9.99)
GLITCH_MAX_RANGE_S = (15e-9, 10.0)
# CAN bit rates the decoder takes, bit/s: the arbitration phase's, 10 kb/s
# to 4 Mb/s, or 5 Mb/s (p. 936), and the data phase's (p. 938).
CAN_BIT_RATE_RANGE = (10_000, 4_000_000)
CAN_BIT_RATE_ALSO = 5_000_000
CAN_FD_BIT_RATE_RANGE = (10_000, 10_000_000)
# Sample points the decoder takes, percent of a bit (pp. 933 and 935).  The
# guide gives the data phase's as even percentages; a 4054A queued no error
# for 75.
CAN_SAMPLE_POINT_RANGE_PCT = (30.0, 90.0)
# Points of an arbitrary waveform the generator uses (p. 858).
WGEN_MAX_POINTS = 8192
# The serial bus the CAN decoder runs on, of two.
CAN_BUS = "SBUS1"
# A CAN channel's volts per division, as the eye-test masks set it, and the
# magnitude of its offset, which puts the dominant level on screen: the
# dominant-high mask's offset, and not the dominant-low mask's -1.6 V.  *RST
# leaves 5 V/div times the probe ratio: at 10:1 an ADC step is ~1.6 V and
# the decoder sees nothing.
CAN_SCALE_V = 0.6
# Rise times from 10% to 90% of the swing: the scope's standard thresholds.
THRESHOLDS = ":MEAS:DEF THR,STAN"


class Measurement(StrEnum):
    """A :MEASure query on one source, by its full name."""

    DUTYCYCLE = auto()
    FALLTIME = auto()
    FREQUENCY = auto()
    NDUTY = auto()
    NWIDTH = auto()
    OVERSHOOT = auto()
    PERIOD = auto()
    PRESHOOT = auto()
    PWIDTH = auto()
    RISETIME = auto()
    VAMPLITUDE = auto()
    VAVERAGE = auto()
    VBASE = auto()
    VMAX = auto()
    VMIN = auto()
    VPP = auto()
    VRMS = auto()
    VTOP = auto()


@dataclass(frozen=True)
class Edge:
    """A rising edge as the scope measures it: volts, and seconds 10-90%."""

    top: float
    base: float
    rise_s: float

    def level(self, fraction: float) -> float:
        """The voltage `fraction` of the way from base to top."""
        return self.base + fraction * (self.top - self.base)


# (probe ID, attenuation, input impedance) as the scope reports them.
ProbeInfo = tuple[str, float, str]
# Samples as :WAVeform:DATA? sends them in WORD format, unsigned.
WordArray = npt.NDArray[np.uint16]
# The samples that are no voltage (guide, ":WAVeform:DATA"): not acquired,
# and clipped at the bottom and the top of the display.
HOLE = 0x0000
CLIPPED_LOW = 0x0100
CLIPPED_HIGH = 0xFF00


def _check_channel(channel: int) -> None:
    """Raises ValueError unless channel is an analog channel's number."""
    if channel not in CHANNELS:
        raise ValueError(
            f"no analog channel {channel}: {CHANNELS[0]} to {CHANNELS[-1]}"
        )


class Coupling(StrEnum):
    AC = "AC"
    DC = "DC"


class Impedance(StrEnum):
    """Input impedance, in the command's spelling; the query answers ONEM or
    FIFT."""

    ONE_MEG = "ONEMeg"
    FIFTY = "FIFTy"


def _channel(channel: int, node: str, codec: Codec[T]) -> Parameter[T]:
    """A setting of one analog channel: `:CHANnel<n>:<node>`.  Raises
    ValueError for a channel the scope lacks."""
    _check_channel(channel)
    return Parameter(header=f":CHANnel{channel}:{node}", codec=codec)


def _impedance(channel: int) -> Parameter[Impedance]:
    return _channel(channel, "IMPedance", keyword(Impedance))


def _probe(channel: int) -> Parameter[float]:
    """The probe attenuation ratio."""
    return _channel(channel, "PROBe", FLOAT)


def _coupling(channel: int) -> Parameter[Coupling]:
    return _channel(channel, "COUPling", keyword(Coupling))


class Input(Enum):
    """A channel's coupling and input impedance, to set together: the scope
    has no AC coupling at 50 ohm."""

    DC_ONE_MEG = (Coupling.DC, Impedance.ONE_MEG)
    AC_ONE_MEG = (Coupling.AC, Impedance.ONE_MEG)
    DC_FIFTY = (Coupling.DC, Impedance.FIFTY)

    @property
    def coupling(self) -> Coupling:
        return self.value[0]

    @property
    def impedance(self) -> Impedance:
        return self.value[1]

    def commands(self, channel: int) -> list[str]:
        """The scope refuses 50 ohm while AC coupled (-221), so DC coupling
        goes before 50 ohm, and 1 Mohm before either coupling."""
        impedance = _impedance(channel).command(self.impedance)
        coupling = _coupling(channel).command(self.coupling)
        if self.impedance == Impedance.FIFTY:
            return [coupling, impedance]
        return [impedance, coupling]


def _bandwidth_limit(channel: int) -> Parameter[bool]:
    return _channel(channel, "BWLimit", BOOL)


def _scale(channel: int) -> Parameter[float]:
    """Volts per division."""
    return _channel(channel, "SCALe", FLOAT)


def _offset(channel: int) -> Parameter[float]:
    """Volts at center screen."""
    return _channel(channel, "OFFSet", FLOAT)


def _channel_display(channel: int) -> Parameter[bool]:
    return _channel(channel, "DISPlay", BOOL)


def _pod_display(pod: int) -> Parameter[bool]:
    return Parameter(header=f":POD{pod}:DISPlay", codec=BOOL)


@dataclass(frozen=True, kw_only=True)
class ChannelSetup:
    """An analog channel's vertical settings, to set.  Raises ValueError
    unless the scale is positive and the probe ratio in range."""

    # Volts per division and volts at center screen, at the probe tip.
    scale_v: float
    offset_v: float = 0.0
    input: Input = Input.DC_ONE_MEG
    # The low-pass filter, about 25 MHz.
    bandwidth_limit: bool = False
    # Probe attenuation ratio; None leaves it as it is, e.g. as an AutoProbe
    # sensed it, which the scope refuses to change.
    probe: float | None = None
    display: bool = True

    def __post_init__(self) -> None:
        if self.scale_v <= 0:
            raise ValueError(f"scale must be positive, not {self.scale_v}")
        if self.probe is not None:
            check_range("probe ratio", self.probe, PROBE_RANGE)

    def commands(self, channel: int) -> list[str]:
        """The input and probe before the scale, which either can change.  Raises
        ValueError for a channel the scope lacks."""
        probe = [] if self.probe is None else [_probe(channel).command(self.probe)]
        return [
            *self.input.commands(channel),
            *probe,
            _bandwidth_limit(channel).command(self.bandwidth_limit),
            _scale(channel).command(self.scale_v),
            _offset(channel).command(self.offset_v),
            _channel_display(channel).command(self.display),
        ]


@dataclass(frozen=True, kw_only=True)
class ChannelState:
    """An analog channel's vertical settings as the scope has them."""

    # Volts per division and volts at center screen, at the probe tip.
    scale_v: float
    offset_v: float
    coupling: Coupling
    impedance: Impedance
    bandwidth_limit: bool
    # Probe attenuation ratio.
    probe: float
    display: bool

    def screen_v(self) -> tuple[float, float]:
        """The volts at the bottom and the top of the screen."""
        half_v = self.scale_v * VERTICAL_DIVISIONS / 2
        return self.offset_v - half_v, self.offset_v + half_v


class TimeReference(StrEnum):
    """Where the trigger is on screen, less the position: a division in from
    the left or right edge, the center, or at :TIMebase:REFerence:LOCation."""

    LEFT = "LEFT"
    CENTER = "CENTer"
    RIGHT = "RIGHt"
    CUSTOM = "CUSTom"


class TimebaseMode(StrEnum):
    """The main time base, the zoomed one (the query answers WIND), XY or
    roll."""

    MAIN = "MAIN"
    WINDOW = "WINDow"
    XY = "XY"
    ROLL = "ROLL"


TIMEBASE_MODE = Parameter(header=":TIMebase:MODE", codec=keyword(TimebaseMode))
TIME_REFERENCE = Parameter(header=":TIMebase:REFerence", codec=keyword(TimeReference))
# Seconds per division.
TIME_SCALE_S = Parameter(header=":TIMebase:SCALe", codec=FLOAT)
# Seconds from the trigger to the reference.
TIME_POSITION_S = Parameter(header=":TIMebase:POSition", codec=FLOAT)


@dataclass(frozen=True, kw_only=True)
class Timebase:
    """The main window's horizontal settings, to set.  Raises ValueError
    unless the scale is positive."""

    # Seconds per division.
    scale_s: float
    # Seconds from the trigger to the reference.
    position_s: float = 0.0
    reference: TimeReference = TimeReference.CENTER

    @classmethod
    def spanning(cls, *, start_s: float, end_s: float) -> Self:
        """The screen from start_s to end_s, seconds from the trigger."""
        return cls(
            scale_s=(end_s - start_s) / DIVISIONS, position_s=(start_s + end_s) / 2
        )

    def __post_init__(self) -> None:
        if self.scale_s <= 0:
            raise ValueError(f"time scale must be positive, not {self.scale_s}")

    def commands(self) -> list[str]:
        """The reference and scale first: the position's range depends on
        the scale."""
        return [
            TIME_REFERENCE.command(self.reference),
            TIME_SCALE_S.command(self.scale_s),
            TIME_POSITION_S.command(self.position_s),
        ]


@dataclass(frozen=True, kw_only=True)
class TimebaseState:
    """The horizontal settings as the scope has them; the scale, position
    and reference are the main window's."""

    mode: TimebaseMode
    # Seconds per division.
    scale_s: float
    # Seconds from the trigger to the reference.
    position_s: float
    reference: TimeReference


class AcquireType(StrEnum):
    NORMAL = "NORMal"
    AVERAGE = "AVERage"
    HIGH_RES = "HRESolution"
    PEAK = "PEAK"


class AcquireMode(StrEnum):
    """One record a trigger, or SEGMENTED: a record a trigger, each in its
    own segment of memory, with nothing processed between them.  The scope
    picks equivalent time itself, at fast time bases."""

    REAL_TIME = "RTIMe"
    EQUIVALENT_TIME = "ETIMe"
    SEGMENTED = "SEGMented"


ACQUIRE_TYPE = Parameter(header=":ACQuire:TYPE", codec=keyword(AcquireType))
ACQUIRE_MODE = Parameter(header=":ACQuire:MODE", codec=keyword(AcquireMode))
# Acquisitions averaged, for AcquireType.AVERAGE.
AVERAGES = Parameter(header=":ACQuire:COUNt", codec=INT)
# Memory segments to acquire.
SEGMENTS = Parameter(header=":ACQuire:SEGMented:COUNt", codec=INT)
# The segment, from 1, that waveform queries answer for.
SEGMENT_INDEX = Parameter(header=":ACQuire:SEGMented:INDex", codec=INT)


class RunState(StrEnum):
    """As :RSTate? answers: running, stopped, or a single acquisition waiting
    for its trigger."""

    RUN = "RUN"
    STOP = "STOP"
    SINGLE = "SING"


# Preamble.format of WORD data.
WORD_FORMAT = 1


@dataclass(frozen=True)
class Preamble:
    """:WAVeform:PREamble?: the record's format and scaling.  Sample i is at
    (i - x_reference) * x_increment + x_origin seconds; a value v is
    (v - y_reference) * y_increment + y_origin volts."""

    # 0 BYTE, 1 WORD, 4 ASCii.
    format: int
    # 0 NORMal, 1 PEAK, 2 AVERage, 3 HRESolution.
    type: int
    points: int
    # Averages, or 1.
    count: int
    x_increment: float
    x_origin: float
    x_reference: int
    y_increment: float
    y_origin: float
    y_reference: int

    @classmethod
    def parse(cls, text: str) -> Self:
        fields = text.split(",")
        if len(fields) != PREAMBLE_FIELDS:
            raise ValueError(f"not a waveform preamble: {text!r}")
        ints = [int(float(f)) for f in fields]
        floats = [float(f) for f in fields]
        return cls(
            format=ints[0],
            type=ints[1],
            points=ints[2],
            count=ints[3],
            x_increment=floats[4],
            x_origin=floats[5],
            x_reference=ints[6],
            y_increment=floats[7],
            y_origin=floats[8],
            y_reference=ints[9],
        )

    def times(self) -> FloatArray:
        """Each sample's time, s, from the trigger."""
        return (np.arange(self.points) - self.x_reference) * self.x_increment + (
            self.x_origin
        )

    def volts(self, data: WordArray) -> FloatArray:
        """The record's samples in volts, of unsigned WORD data: nan for a
        HOLE, -inf for CLIPPED_LOW, inf for CLIPPED_HIGH.  Raises ValueError
        for another format, RuntimeError if the record is not as long as the
        preamble says."""
        if self.format != WORD_FORMAT:
            raise ValueError(f"waveform format {self.format}: not WORD")
        if len(data) != self.points:
            raise RuntimeError(f"{len(data)} points, preamble {self.points}")
        # As floats before the reference is taken off: a difference of
        # 16-bit values wraps.
        values = data.astype(np.float64)
        volts = (values - self.y_reference) * self.y_increment + self.y_origin
        for code, marked in (
            (HOLE, np.nan),
            (CLIPPED_LOW, -np.inf),
            (CLIPPED_HIGH, np.inf),
        ):
            volts[data == code] = marked
        return volts


class TriggerMode(StrEnum):
    """What the scope triggers on.  NONE is what the query answers in XY or
    roll."""

    EDGE = "EDGE"
    GLITCH = "GLITch"
    PATTERN = "PATTern"
    TV = "TV"
    DELAY = "DELay"
    EDGE_BURST = "EBURst"
    OR = "OR"
    RUNT = "RUNT"
    SETUP_HOLD = "SHOLd"
    TRANSITION = "TRANsition"
    SBUS1 = "SBUS1"
    SBUS2 = "SBUS2"
    NFC = "NFC"
    NONE = "NONE"


class Slope(StrEnum):
    POSITIVE = "POSitive"
    NEGATIVE = "NEGative"
    EITHER = "EITHer"
    ALTERNATE = "ALTernate"


class Sweep(StrEnum):
    """AUTO acquires untriggered when no trigger comes; NORMAL waits."""

    AUTO = "AUTO"
    NORMAL = "NORMal"


def _format_source(channel: int | None) -> str:
    if channel is None:
        raise ValueError("no source but an analog channel can be set")
    _check_channel(channel)
    return f"CHANnel{channel}"


def _parse_source(answer: str) -> int | None:
    for channel in CHANNELS:
        if same_keyword(f"CHANnel{channel}", answer):
            return channel
    return None


# A trigger's or decoder's source: an analog channel's number.  An answer
# naming anything else (EXT, LINE, DIG<d>, WGEN, NONE) is None.
SOURCE = Codec(_format_source, _parse_source)

TRIGGER_MODE = Parameter(header=":TRIGger:MODE", codec=keyword(TriggerMode))
TRIGGER_SWEEP = Parameter(header=":TRIGger:SWEep", codec=keyword(Sweep))
# The trigger's noise reject filter: more hysteresis.
NOISE_REJECT = Parameter(header=":TRIGger:NREJect", codec=BOOL)
EDGE_SOURCE = Parameter(header=":TRIGger:EDGE:SOURce", codec=SOURCE)
EDGE_SLOPE = Parameter(header=":TRIGger:EDGE:SLOPe", codec=keyword(Slope))
# The edge source's trigger level.
EDGE_LEVEL_V = Parameter(header=":TRIGger:EDGE:LEVel", codec=FLOAT)


@dataclass(frozen=True, kw_only=True)
class EdgeTrigger:
    """An edge trigger on an analog channel, to set.  Raises ValueError for
    a channel the scope lacks."""

    channel: int
    level_v: float
    slope: Slope = Slope.POSITIVE
    sweep: Sweep = Sweep.AUTO

    def __post_init__(self) -> None:
        _check_channel(self.channel)

    def commands(self) -> list[str]:
        """The source first: the level is the active source's."""
        return [
            TRIGGER_MODE.command(TriggerMode.EDGE),
            EDGE_SOURCE.command(self.channel),
            EDGE_SLOPE.command(self.slope),
            EDGE_LEVEL_V.command(self.level_v),
            TRIGGER_SWEEP.command(self.sweep),
        ]


@dataclass(frozen=True, kw_only=True)
class EdgeTriggerState:
    """The edge trigger's settings as the scope has them, whatever it
    triggers on (trigger_mode())."""

    # None for a source that is not an analog channel.
    channel: int | None
    level_v: float
    slope: Slope
    sweep: Sweep


class Polarity(StrEnum):
    POSITIVE = "POSitive"
    NEGATIVE = "NEGative"


class GlitchQualifier(StrEnum):
    """Which pulse widths trigger: over one time, under one, or between
    two."""

    GREATER = "GREaterthan"
    LESS = "LESSthan"
    RANGE = "RANGe"


def _parse_range(answer: str) -> tuple[float, float]:
    longest, shortest = FLOATS.parse(answer)
    return longest, shortest


_GLITCH = ":TRIGger:GLITch"
GLITCH_QUALIFIER = Parameter(
    header=f"{_GLITCH}:QUALifier", codec=keyword(GlitchQualifier)
)
# (longest, shortest) pulse, s, of GlitchQualifier.RANGE, in the query's
# order.
GLITCH_RANGE_S = Parameter(
    header=f"{_GLITCH}:RANGe", codec=Codec(FLOATS.format, _parse_range)
)
GLITCH_SOURCE = Parameter(header=f"{_GLITCH}:SOURce", codec=SOURCE)
GLITCH_POLARITY = Parameter(header=f"{_GLITCH}:POLarity", codec=keyword(Polarity))
# The glitch source's trigger level, to read: the command also names the
# source.
GLITCH_LEVEL_V = Parameter(header=f"{_GLITCH}:LEVel", codec=FLOAT)


@dataclass(frozen=True, kw_only=True)
class GlitchTrigger:
    """A pulse-width trigger on an analog channel, to set: at the end of a
    pulse of the polarity, min_s to max_s wide at the level.  Raises
    ValueError for a channel the scope lacks, unless min_s < max_s, or for
    a width outside GLITCH_MIN_RANGE_S or GLITCH_MAX_RANGE_S."""

    channel: int
    level_v: float
    polarity: Polarity
    min_s: float
    max_s: float
    # The trigger's noise reject filter: more hysteresis.
    noise_reject: bool = True
    sweep: Sweep = Sweep.NORMAL

    def __post_init__(self) -> None:
        _check_channel(self.channel)
        if not 0 < self.min_s < self.max_s:
            raise ValueError(f"no pulse from {self.min_s} to {self.max_s} s wide")
        check_range("shortest pulse", self.min_s, GLITCH_MIN_RANGE_S, unit="s")
        check_range("longest pulse", self.max_s, GLITCH_MAX_RANGE_S, unit="s")

    def commands(self) -> list[str]:
        """The source before the level, which is that source's."""
        level = GLITCH_LEVEL_V.command(self.level_v)
        return [
            TRIGGER_MODE.command(TriggerMode.GLITCH),
            GLITCH_QUALIFIER.command(GlitchQualifier.RANGE),
            GLITCH_RANGE_S.command((self.max_s, self.min_s)),
            GLITCH_SOURCE.command(self.channel),
            GLITCH_POLARITY.command(self.polarity),
            f"{level},{SOURCE.format(self.channel)}",
            NOISE_REJECT.command(self.noise_reject),
            TRIGGER_SWEEP.command(self.sweep),
        ]


@dataclass(frozen=True, kw_only=True)
class GlitchTriggerState:
    """The pulse-width trigger's settings as the scope has them, whatever
    it triggers on (trigger_mode())."""

    # None for a source that is not an analog channel.
    channel: int | None
    level_v: float
    polarity: Polarity
    qualifier: GlitchQualifier
    # The range's times, which only GlitchQualifier.RANGE uses.
    min_s: float
    max_s: float
    noise_reject: bool
    sweep: Sweep


def _can_vertical_commands(channel: int, dominant_high: bool) -> list[str]:
    """A CAN channel's scale and offset: the dominant level on screen."""
    offset_v = CAN_SCALE_V if dominant_high else -CAN_SCALE_V
    return [
        _scale(channel).command(CAN_SCALE_V),
        _offset(channel).command(offset_v),
    ]


class CanTrigger(StrEnum):
    """What the CAN decoder triggers on, as `:SBUS<n>:CAN:TRIGger` spells it."""

    SOF = "SOF"
    EOF = "EOF"
    ID_DATA = "IDData"
    DATA = "DATA"
    FD_DATA = "FDData"
    ID_REMOTE = "IDRemote"
    ID_EITHER = "IDEither"
    ERROR_FRAME = "ERRor"
    ACK_ERROR = "ACKerror"
    FORM_ERROR = "FORMerror"
    STUFF_ERROR = "STUFferror"
    CRC_ERROR = "CRCerror"
    # An ACK, form, stuff or CRC error.
    SPEC_ERROR = "SPECerror"
    # A spec error or an error frame.
    ALL_ERRORS = "ALLerrors"
    BRS_BIT = "BRSBit"
    CRC_DELIMITER = "CRCDbit"
    ESI_ACTIVE = "EBActive"
    ESI_PASSIVE = "EBPassive"
    OVERLOAD = "OVERload"
    # A message, or a signal's value, of a loaded symbolic (.dbc) file.
    MESSAGE = "MESSage"
    MESSAGE_SIGNAL = "MSIGnal"
    FD_MESSAGE_SIGNAL = "FDMSignal"


class CanSignal(StrEnum):
    """What a CAN source probes: a single-ended line, a transceiver's pin,
    or the differential pair with its dominant level low or high."""

    CAN_H = "CANH"
    CAN_L = "CANL"
    RX = "RX"
    TX = "TX"
    DIFF_LOW = "DIFL"
    DIFF_HIGH = "DIFH"


class FdStandard(StrEnum):
    """The CAN FD frame format decoded: ISO 11898-1:2015, or the earlier
    one."""

    ISO = "ISO"
    NON_ISO = "NISO"


class Lister(StrEnum):
    """The bus the decode lister shows."""

    OFF = "OFF"
    SBUS1 = "SBUS1"
    SBUS2 = "SBUS2"
    ALL = "ALL"


_CAN = f":{CAN_BUS}:CAN"
CAN_SOURCE = Parameter(header=f"{_CAN}:SOURce", codec=SOURCE)
CAN_SIGNAL = Parameter(header=f"{_CAN}:SIGNal:DEFinition", codec=keyword(CanSignal))
# Bit rates, bit/s: the arbitration phase's and the data phase's.
CAN_BIT_RATE = Parameter(header=f"{_CAN}:SIGNal:BAUDrate", codec=INT)
CAN_FD_BIT_RATE = Parameter(header=f"{_CAN}:SIGNal:FDBaudrate", codec=INT)
# Sample points, percent of a bit: the arbitration phase's and the data
# phase's.
CAN_SAMPLE_POINT_PCT = Parameter(header=f"{_CAN}:SAMPlepoint", codec=FLOAT)
CAN_FD_SAMPLE_POINT_PCT = Parameter(header=f"{_CAN}:FDSPoint", codec=FLOAT)
CAN_FD_STANDARD = Parameter(header=f"{_CAN}:FDSTandard", codec=keyword(FdStandard))
CAN_TRIGGER = Parameter(header=f"{_CAN}:TRIGger", codec=keyword(CanTrigger))
# The CAN bus's decode on screen.
BUS_DISPLAY = Parameter(header=f":{CAN_BUS}:DISPlay", codec=BOOL)
LISTER = Parameter(header=":LISTer:DISPlay", codec=keyword(Lister))


@dataclass(frozen=True, kw_only=True)
class CanFdBus:
    """A CAN FD bus, as the decoder needs it, to set.  Raises ValueError
    for a bit rate or a sample point the decoder does not take."""

    nominal_bps: float
    data_bps: float
    # Sample points, percent of a bit: arbitration phase, data phase.
    sample_point_pct: float
    data_sample_point_pct: float
    # Decode threshold, V: its sign picks dominant-high (DIFH) or dominant-low
    # (DIFL) probing.
    level_v: float

    def __post_init__(self) -> None:
        if self.nominal_bps != CAN_BIT_RATE_ALSO:
            check_range(
                "nominal bit rate", self.nominal_bps, CAN_BIT_RATE_RANGE, unit="bit/s"
            )
        check_range("data bit rate", self.data_bps, CAN_FD_BIT_RATE_RANGE, unit="bit/s")
        for name, point in (
            ("sample point", self.sample_point_pct),
            ("data sample point", self.data_sample_point_pct),
        ):
            check_range(name, point, CAN_SAMPLE_POINT_RANGE_PCT, unit="%")

    @property
    def dominant_high(self) -> bool:
        return self.level_v > 0

    def commands(self, channel: int) -> list[str]:
        """ISO CAN FD decode of a differential probe on the channel.  Raises
        ValueError for a channel the scope lacks."""
        signal = CanSignal.DIFF_HIGH if self.dominant_high else CanSignal.DIFF_LOW
        return [
            f":{CAN_BUS}:MODE CAN",
            CAN_SOURCE.command(channel),
            CAN_SIGNAL.command(signal),
            CAN_BIT_RATE.command(int(self.nominal_bps)),
            CAN_FD_BIT_RATE.command(int(self.data_bps)),
            CAN_SAMPLE_POINT_PCT.command(self.sample_point_pct),
            CAN_FD_SAMPLE_POINT_PCT.command(self.data_sample_point_pct),
            CAN_FD_STANDARD.command(FdStandard.ISO),
        ]


@dataclass(frozen=True, kw_only=True)
class CanDecodeState:
    """Serial bus 1's CAN decoder as the scope has it."""

    # None for a source that is not an analog channel.
    channel: int | None
    signal: CanSignal
    # Bit rates, bit/s: arbitration phase, data phase.
    nominal_bps: int
    data_bps: int
    # Sample points, percent of a bit: arbitration phase, data phase.
    sample_point_pct: float
    data_sample_point_pct: float
    standard: FdStandard


@dataclass(frozen=True, kw_only=True)
class DecodeDisplayState:
    """Where serial bus 1's decode shows, as the scope has it."""

    # On screen.
    bus: bool
    lister: Lister


def _decode_display_commands(*, bus: bool, lister: bool) -> list[str]:
    """The CAN bus's decode on screen, and in the lister, which shows only a
    displayed bus: so the bus first to turn on, the lister first to turn
    off."""
    if lister and not bus:
        raise ValueError("the lister shows only a displayed bus")
    commands = [
        BUS_DISPLAY.command(bus),
        LISTER.command(Lister(CAN_BUS) if lister else Lister.OFF),
    ]
    return commands if lister else commands[::-1]


MASK_TEST = Parameter(header=":MTESt:ENABle", codec=BOOL)
# The waveform generator.
WGEN_OUTPUT = Parameter(header=":WGEN:OUTPut", codec=BOOL)
WGEN_FREQUENCY_HZ = Parameter(header=":WGEN:FREQuency", codec=FLOAT)
WGEN_HIGH_V = Parameter(header=":WGEN:VOLTage:HIGH", codec=FLOAT)
WGEN_LOW_V = Parameter(header=":WGEN:VOLTage:LOW", codec=FLOAT)
# A ramp between an arbitrary waveform's points, not a staircase.
WGEN_INTERPOLATE = Parameter(header=":WGEN:ARBitrary:INTerpolate", codec=BOOL)
# The arbitrary waveform's number of points, a query only.
WGEN_POINTS = Parameter(header=":WGEN:ARBitrary:DATA:ATTRibute:POINts", codec=INT)


class KeysightMSO(PresetInstrument):
    # pyvisa's 2 s default is tight for slow replies (a screenshot while a
    # mask test runs), and over USB a timed-out query leaves the scope's USB
    # interface dead until it is rebooted.
    TIMEOUT_S = 30.0
    # No device clear on open: over USB the scope wedges easily (see
    # stop_mask_test), and a clear has not been tried there.
    CLEAR_ON_OPEN = False

    def connect(self, *, attempts: int = 3) -> Self:
        # The 4054A's VXI-11 server now and then refuses connections, for
        # seconds at a time; raw SCPI on port 5025 has been reliable.
        for attempt in range(attempts):
            try:
                return super().connect()
            except pyvisa.errors.VisaIOError:
                if attempt == attempts - 1:
                    raise
                time.sleep(OPEN_RETRY_S)
        raise ValueError(f"attempts must be positive, not {attempts}")

    def message_based(self) -> MessageBasedResource:
        """The resource, for pyvisa's binary-block calls."""
        resource = self._resource()
        if not isinstance(resource, MessageBasedResource):
            raise TypeError(f"{self.resource_name}: no binary-block transfers")
        return resource

    def get_png(self) -> bytes:
        """The screen, a PNG in color; seconds in coming while a mask test
        runs."""
        self.write(":HARDcopy:INKSaver OFF")
        return self._query_block(":DISP:DATA? PNG,COL")

    def setup(self) -> bytes:
        """Every setting of the scope, and whether it is running, as
        load_setup() takes it back."""
        return self._query_block(":SYSTem:SETup?")

    def load_setup(self, setup: bytes) -> None:
        """Restore what setup() gave.  The mask test is turned off first, as
        before a reset (stop_mask_test()).  Waits with *OPC?, running or
        not as the setup leaves the scope.  Raises on any queued error."""
        self.stop_mask_test()
        self.clear_errors()
        self._write_block(":SYSTem:SETup ", setup)
        self.wait()
        self.check_errors("setup load failed")

    def _write_block(self, header: str, data: bytes) -> None:
        """A command and its binary block.  Raises TimeoutError for one
        the scope does not take in time."""
        with self._answered():
            self.message_based().write_binary_values(header, data, "B")

    def _query_block(self, message: str) -> bytes:
        """A query answered with a binary block, its data as bytes.  Raises
        as _query_values() does."""
        # The container is what comes back; pyvisa's hint says only Sequence.
        return cast(bytes, self._query_values(message, datatype="B", container=bytes))

    def _query_values(
        self, message: str, *, datatype: Literal["B", "H"], container: Any
    ) -> Any:
        """A query answered with a binary block, its values of pyvisa's
        `datatype` in `container`.  Raises TimeoutError for one left
        unanswered, the connection then settled (settle()) so that a late
        answer is not taken for the next query's."""
        resource = self.message_based()
        try:
            with self._answered():
                data = resource.query_binary_values(
                    message, datatype=datatype, container=container
                )
        except TimeoutError as error:
            try:
                self.settle()
            except (pyvisa.errors.VisaIOError, TimeoutError) as failed:
                logger.warning(
                    "%s: not settled after %s went unanswered (%r)",
                    self.resource_name,
                    message,
                    failed,
                )
            raise TimeoutError(f"{self.resource_name}: {message}") from error
        return data

    def probe_info(self, channel: int) -> ProbeInfo:
        """(probe ID, attenuation, input impedance) as the scope reports them."""
        _check_channel(channel)
        return (
            self.query(f":CHANnel{channel}:PROBe:ID?"),
            float(self.query(f":CHANnel{channel}:PROBe?")),
            self.query(f":CHANnel{channel}:IMPedance?"),
        )

    def stop_mask_test(self) -> None:
        """Turn mask testing off, which also exits a CAN FD eye test sequence.

        Do this before *RST or before stopping the traffic: *RST sent while a
        sequence was running has wedged the scope until power-cycled.

        Over USB, exiting a running eye test with real traffic never answers
        and wedges the scope too, so there it raises instead: turn the test
        off on the front panel. Over the network it has worked; there it
        raises RuntimeError if the test is still on afterward, so that no
        *RST follows.
        """
        if not self.mask_test_on():
            return
        if self.resource_name.upper().startswith("USB"):
            raise RuntimeError(
                "mask test is on: over USB, turning it off can wedge the scope "
                "until power-cycled. Turn it off on the front panel (Analyze > "
                "Features: Mask) and run again."
            )
        self.set(MASK_TEST.command(False))
        if self.mask_test_on():
            raise RuntimeError(f"{self.resource_name}: mask test still on")

    def reset(self) -> None:
        """*RST, Factory Default, the mask test turned off first
        (stop_mask_test()): *RST during a running eye test has wedged the
        scope.  Raises RuntimeError, and sends no *RST, if the test cannot
        be turned off."""
        self.stop_mask_test()
        super().reset()

    def preset(self) -> None:
        """SYST:PRES, Default Setup, which keeps some user settings
        (preferences) that *RST does not.  The mask test is turned off
        first, as for reset()."""
        self.stop_mask_test()
        super().preset()

    def mask_test_on(self) -> bool:
        """Whether mask testing is on, as it is throughout a CAN FD eye test;
        answers even while one runs."""
        return self.get(MASK_TEST)

    def set_channel(self, setup: ChannelSetup, *, channel: int) -> None:
        """Set an analog channel's vertical settings.  The scope clamps an
        offset out of range without an error: channel() shows what it
        took."""
        self.set(*setup.commands(channel))

    def channel(self, *, channel: int) -> ChannelState:
        """An analog channel's vertical settings."""
        return ChannelState(
            scale_v=self.get(_scale(channel)),
            offset_v=self.get(_offset(channel)),
            coupling=self.get(_coupling(channel)),
            impedance=self.get(_impedance(channel)),
            bandwidth_limit=self.get(_bandwidth_limit(channel)),
            probe=self.get(_probe(channel)),
            display=self.get(_channel_display(channel)),
        )

    def set_timebase(self, timebase: Timebase) -> None:
        """Set the main window's horizontal settings.  A zoomed
        (:TIMebase:MODE WINDow) display stays zoomed."""
        self.set(*timebase.commands())

    def set_main_timebase(self) -> None:
        """Leave a zoomed, XY or roll display for the main time base."""
        self.set(TIMEBASE_MODE.command(TimebaseMode.MAIN))

    def timebase(self) -> TimebaseState:
        """The horizontal settings."""
        return TimebaseState(
            mode=self.get(TIMEBASE_MODE),
            scale_s=self.get(TIME_SCALE_S),
            position_s=self.get(TIME_POSITION_S),
            reference=self.get(TIME_REFERENCE),
        )

    def trigger_mode(self) -> TriggerMode:
        """What the scope triggers on."""
        return self.get(TRIGGER_MODE)

    def set_edge_trigger(self, trigger: EdgeTrigger) -> None:
        """Trigger on an edge.  The scope clamps a level beyond the
        trigger's range (0.75 of full scale from center) without an error:
        edge_trigger() shows what it took."""
        self.set(*trigger.commands())

    def edge_trigger(self) -> EdgeTriggerState:
        """The edge trigger's settings.  Raises ValueError with every
        channel off: the scope then answers NONE for the level."""
        return EdgeTriggerState(
            channel=self.get(EDGE_SOURCE),
            level_v=self.get(EDGE_LEVEL_V),
            slope=self.get(EDGE_SLOPE),
            sweep=self.get(TRIGGER_SWEEP),
        )

    def set_glitch_trigger(self, trigger: GlitchTrigger) -> None:
        """Trigger on a pulse's width."""
        self.set(*trigger.commands())

    def glitch_trigger(self) -> GlitchTriggerState:
        """The pulse-width trigger's settings.  Raises ValueError with every
        channel off: the scope then answers NONE for the level."""
        max_s, min_s = self.get(GLITCH_RANGE_S)
        return GlitchTriggerState(
            channel=self.get(GLITCH_SOURCE),
            level_v=self.get(GLITCH_LEVEL_V),
            polarity=self.get(GLITCH_POLARITY),
            qualifier=self.get(GLITCH_QUALIFIER),
            min_s=min_s,
            max_s=max_s,
            noise_reject=self.get(NOISE_REJECT),
            sweep=self.get(TRIGGER_SWEEP),
        )

    def set_canfd_channel(self, *, channel: int, dominant_high: bool) -> None:
        """A differential probe on a CAN bus: 600 mV/div and no bandwidth
        limit, as the eye-test masks set the channel, and an offset of 600 mV
        toward the dominant level, which is then on screen (the dominant-low
        mask's own offset is -1.6 V)."""
        self.set(
            *_can_vertical_commands(channel, dominant_high),
            _bandwidth_limit(channel).command(False),
        )

    def set_decode_display(self, *, bus: bool, lister: bool) -> None:
        """Show or hide serial bus 1's decode on screen and in the lister;
        raises ValueError for the lister without the bus."""
        self.set(*_decode_display_commands(bus=bus, lister=lister))

    def decode_display(self) -> DecodeDisplayState:
        """Where serial bus 1's decode shows."""
        return DecodeDisplayState(bus=self.get(BUS_DISPLAY), lister=self.get(LISTER))

    def solo_channel(self, channel: int) -> None:
        """Display only this analog channel, the others and the digital pods
        off."""
        _check_channel(channel)
        self.set(
            *(_channel_display(n).command(n == channel) for n in CHANNELS),
            *(_pod_display(pod).command(False) for pod in PODS),
        )

    def prepare_channel(
        self,
        channel: int,
        *,
        reset: bool = True,
        input: Input | None = None,
        attenuation: float | None = None,
    ) -> ProbeInfo:
        """Get to a known state with only this channel on, as Keysight's CAN FD
        app note starts: mask test off (exiting any eye test, so *RST can't
        wedge the scope), Default Setup unless reset is False, channel solo,
        then the input (coupling and impedance) and probe attenuation if
        given, for a probe the scope can't identify: *RST leaves 1 MOhm,
        1:1.  The input and attenuation are read back: SettingsMismatch if
        the scope has them otherwise.  Raises ValueError,
        before anything is sent, for a ratio out of range.

        Returns probe_info() from before the reset, with the settings asked
        for as the scope has them afterward; pass it to check_probe() once
        set up, so an AutoProbe's own settings can't be silently undone.
        """
        _check_channel(channel)
        if attenuation is not None:
            check_range("probe ratio", attenuation, PROBE_RANGE)
        self.stop_mask_test()
        before = self.probe_info(channel)
        if reset:
            self.reset()
        self.solo_channel(channel)
        commands = []
        if input is not None:
            commands.extend(input.commands(channel))
        # Not sent when it is the ratio already: the scope refuses to change
        # the one an AutoProbe sensed.
        if attenuation is not None and not math.isclose(
            self.get(_probe(channel)), attenuation, rel_tol=RATIO_REL_TOL
        ):
            commands.append(_probe(channel).command(attenuation))
        if commands:
            self.set(*commands)
        self._check_input(channel, input, attenuation)
        after = self.probe_info(channel)
        return (
            before[0],
            before[1] if attenuation is None else after[1],
            before[2] if input is None else after[2],
        )

    def _check_input(
        self, channel: int, input: Input | None, attenuation: float | None
    ) -> None:
        """Read back what prepare_channel() set: set once, and everything
        measured after depends on it.  Raises SettingsMismatch."""
        mismatches = []
        if input is not None:
            coupling = self.get(_coupling(channel))
            if coupling != input.coupling:
                mismatches.append(Mismatch("coupling", input.coupling, coupling))
            impedance = self.get(_impedance(channel))
            if impedance != input.impedance:
                mismatches.append(Mismatch("impedance", input.impedance, impedance))
        if attenuation is not None:
            ratio = self.get(_probe(channel))
            if not math.isclose(ratio, attenuation, rel_tol=RATIO_REL_TOL):
                mismatches.append(Mismatch("probe ratio", str(attenuation), str(ratio)))
        if mismatches:
            raise SettingsMismatch(
                f"{self.resource_name}: CHAN{channel}", [str(m) for m in mismatches]
            )

    def check_probe(self, channel: int, *, before: ProbeInfo) -> None:
        if (after := self.probe_info(channel)) != before:
            raise RuntimeError(
                f"CHAN{channel} probe settings changed: {before} -> {after}"
            )

    def setup_canfd_decode(
        self, bus: CanFdBus, *, channel: int, trigger: CanTrigger
    ) -> None:
        """CAN FD (ISO) decode on serial bus 1, differential probe on channel,
        shown on screen and in the lister, triggering on `trigger`, running.
        """
        self.clear_errors()  # stale entries, e.g. from an earlier session
        # The decoder thresholds at the channel's trigger level, so that is
        # set, as an edge trigger's, before the trigger goes to the bus.
        edge = EdgeTrigger(channel=channel, level_v=bus.level_v, sweep=Sweep.NORMAL)
        self.set(
            *_can_vertical_commands(channel, bus.dominant_high),
            *edge.commands(),
            *bus.commands(channel),
            *_decode_display_commands(bus=True, lister=True),
            TRIGGER_MODE.command(TriggerMode(CAN_BUS)),
            CAN_TRIGGER.command(trigger),
        )
        # Written, not set(): it starts acquisitions.
        self.run()
        self.check_errors("CAN FD decode setup failed")

    def can_decode(self) -> CanDecodeState:
        """Serial bus 1's CAN decoder."""
        return CanDecodeState(
            channel=self.get(CAN_SOURCE),
            signal=self.get(CAN_SIGNAL),
            nominal_bps=self.get(CAN_BIT_RATE),
            data_bps=self.get(CAN_FD_BIT_RATE),
            sample_point_pct=self.get(CAN_SAMPLE_POINT_PCT),
            data_sample_point_pct=self.get(CAN_FD_SAMPLE_POINT_PCT),
            standard=self.get(CAN_FD_STANDARD),
        )

    def can_trigger(self) -> CanTrigger:
        """What serial bus 1's CAN decoder triggers on."""
        return self.get(CAN_TRIGGER)

    def can_counts(self) -> dict[str, float]:
        """Serial bus 1 CAN totals since the last reset_can_counts().

        Counted in hardware, so they cover all traffic, not just what was
        captured: frames, error frames, spec errors (malformed frames: CRC,
        stuff, form...), overload frames, utilization in %. A frame with a
        bad CRC counted as both a frame and a spec error; one with a flipped
        data bit (bad CRC and stuff count) only as a spec error.
        """
        header = f":{CAN_BUS}:CAN:COUNt"
        return {
            "frames": int(self.query(f"{header}:TOTal?")),
            "error_frames": int(self.query(f"{header}:ERRor?")),
            "spec_errors": int(self.query(f"{header}:SPEC?")),
            "overload": int(self.query(f"{header}:OVERload?")),
            "utilization": float(self.query(f"{header}:UTILization?")),
        }

    def reset_can_counts(self) -> None:
        # No query: the totals count on at once.
        self.write(f":{CAN_BUS}:CAN:COUNt:RESet")
        self.check_errors("CAN count reset failed")

    def get_lister(self) -> str:
        """The decode lister for the current acquisition, as CSV text.

        Only ask after something has triggered (triggered()): with no
        acquisition the query never answers.
        """
        lister = self._query_block(":LISTer:DATA?")
        return lister.decode("ascii", errors="replace")

    def load_mask(self, mask_text: str, *, channel: int = 1) -> None:
        """Load .msk file contents over SCPI, as recalling it from USB would.

        Front-panel recall substitutes the source channel for %d in the setup
        section; over SCPI that is ours to do.  A test-sequence line
        (SEQUENCE_LINE) is left out: sent inside the mask it wedged the scope
        until a power cycle; `start_canfd_eye()` sends it on its own. Waits
        with *OPC?, though the setup section may turn the mask test on and
        run. Raises on any queued error.
        """
        _check_channel(channel)
        body = SEQUENCE_LINE.sub("", mask_text.replace("\r\n", "\n"))
        body = body.replace(MASK_CHANNEL, str(channel))
        self.clear_errors()
        self._write_block(":MTESt:DATA ", body.encode("ascii"))
        self.wait()
        self.check_errors("mask load failed")

    def get_mask(self) -> str:
        """Currently loaded mask, as .msk file text, as the scope rewrites it:
        comments dropped, the setup section as its own settings.

        Raises RuntimeError when the mask title is empty, as it is with no
        mask loaded: then the data query never answers, and over USB a
        timed-out query wedges the scope.
        """
        if same_text("", self.query(":MTESt:TITLe?")):
            raise RuntimeError(f"{self.resource_name}: no mask loaded")
        return self._query_block(":MTESt:DATA?").decode("ascii")

    def mask_counts(self) -> tuple[int, int, float]:
        """(waveforms tested, waveforms failed, seconds tested) so far.

        Three queries, as the scope has none for all: a running test counts
        on between them.  The failed are read first, so that they are never
        more than the tested; the tested and the time are later by up to
        two queries.
        """
        failed = int(self.query(":MTESt:COUNt:FWAVeforms?"))
        tested = int(self.query(":MTESt:COUNt:WAVeforms?"))
        return tested, failed, float(self.query(":MTESt:COUNt:TIME?"))

    def reset_mask_counts(self) -> None:
        # No query: the totals count on at once.
        self.write(":MTESt:COUNt:RESet")
        self.check_errors("mask count reset failed")

    def start_canfd_eye(self, data_bitrate: float) -> None:
        """Start the CAN FD eye-diagram test sequence on the loaded mask.

        Send it on its own, never inside the :MTESt:DATA block: as part of the
        mask's setup section it wedged the scope until power-cycled. Sent alone
        with no traffic it just tests nothing.

        Raises ScpiError if the scope refuses mask testing or the rate, as
        it does a nonsense one (-222).
        """
        # Neither command waits (*OPC?): each starts testing.  The sequence
        # does nothing with mask testing off, e.g. after stop_mask_test().
        self.write(MASK_TEST.command(True))
        self.check_errors("mask test not turned on")
        # Spelled as in Keysight's .msk files.  The guide has neither the
        # command nor a query for it.
        self.write(f":MTES:TSEQ:CAN:FD {int(data_bitrate)}")
        self.check_errors("CAN FD eye test not started")

    def wgen_arb(
        self, values: Sequence[float], *, frequency: float, low: float, high: float
    ) -> None:
        """Play values (each -1..1, mapped onto low..high volts) on the built-in
        waveform generator, repeating at frequency, into a high-Z load.
        The output is off while the waveform and the levels are sent, and
        stays off if any is refused.  The levels go in the order
        scpi_function_generator.level_commands() gives for the low level
        read just before: the scope refuses a level across the other
        (-222) and leaves levels that are neither those it had nor those
        sent.
        wgen_points() is how many points the scope took.  Raises ValueError,
        before anything is sent, for values out of range, none, or more
        than WGEN_MAX_POINTS."""
        if not all(-1 <= v <= 1 for v in values):
            raise ValueError("arbitrary waveform values must be in -1..1")
        if not 0 < len(values) <= WGEN_MAX_POINTS:
            raise ValueError(
                f"an arbitrary waveform has 1 to {WGEN_MAX_POINTS} points, "
                f"not {len(values)}"
            )
        if not low < high:
            raise ValueError(f"low {low} V is not below high {high} V")
        self._switch_wgen(False)
        self.set(
            ":WGEN:FUNCtion ARBitrary",
            # Ramp between points, not a staircase: a held step near a
            # trigger threshold chatters.
            WGEN_INTERPOLATE.command(True),
            ":WGEN:ARBitrary:DATA " + ",".join(f"{v:g}" for v in values),
            WGEN_FREQUENCY_HZ.command(frequency),
            ":WGEN:OUTPut:LOAD ONEMeg",
        )
        # Read after the function and the load, which may change it.
        self.set(
            *level_commands(
                WGEN_LOW_V,
                WGEN_HIGH_V,
                low_v=low,
                high_v=high,
                low_before_v=self.get(WGEN_LOW_V),
            )
        )
        self._switch_wgen(True)

    def wgen_off(self) -> None:
        """Turn the waveform generator's output off."""
        self._switch_wgen(False)

    def _switch_wgen(self, on: bool) -> None:
        """The generator's output, written without waiting (*OPC?); raises
        ScpiError if the scope refuses."""
        self.write(WGEN_OUTPUT.command(on))
        self.check_errors("wavegen output refused")

    def wgen_output(self) -> bool:
        """Whether the waveform generator's output is on."""
        return self.get(WGEN_OUTPUT)

    def wgen_points(self) -> int:
        """Points in the generator's arbitrary waveform; the points
        themselves have no query."""
        return self.get(WGEN_POINTS)

    def set_acquire_type(
        self, acquire_type: AcquireType, *, averages: int | None = None
    ) -> None:
        """Set the acquisition type, and for AVERAGE, the number of
        acquisitions averaged, which only it takes."""
        commands = [ACQUIRE_TYPE.command(acquire_type)]
        if acquire_type == AcquireType.AVERAGE:
            if averages is None or averages not in AVERAGES_RANGE:
                raise ValueError(
                    f"averages must be {AVERAGES_RANGE[0]} to {AVERAGES_RANGE[-1]}, "
                    f"not {averages}"
                )
            commands.append(AVERAGES.command(averages))
        elif averages is not None:
            raise ValueError(f"only {AcquireType.AVERAGE} takes averages")
        self.set(*commands)

    def acquire_type(self) -> AcquireType:
        return self.get(ACQUIRE_TYPE)

    def averages(self) -> int:
        """Acquisitions averaged, which AcquireType.AVERAGE uses."""
        return self.get(AVERAGES)

    def set_segmented(self, segments: int) -> None:
        """Normal acquisition into this many memory segments, a trigger
        each, any acquisition ended first (end_acquisition()).  segments()
        is how many the scope took."""
        if segments not in SEGMENTS_RANGE:
            raise ValueError(
                f"segments must be {SEGMENTS_RANGE[0]} to {SEGMENTS_RANGE[-1]}, "
                f"not {segments}"
            )
        self.end_acquisition()
        self.set(
            ACQUIRE_TYPE.command(AcquireType.NORMAL),
            ACQUIRE_MODE.command(AcquireMode.SEGMENTED),
            SEGMENTS.command(segments),
        )

    def set_real_time(self) -> None:
        """Leave segmented memory for a record a trigger, any acquisition
        ended first (end_acquisition())."""
        self.end_acquisition()
        self.set(ACQUIRE_MODE.command(AcquireMode.REAL_TIME))

    def acquire_mode(self) -> AcquireMode:
        return self.get(ACQUIRE_MODE)

    def segments(self) -> int:
        """Memory segments to acquire, which AcquireMode.SEGMENTED uses."""
        return self.get(SEGMENTS)

    def segment_count(self) -> int:
        """Segments in the acquired data."""
        return int(float(self.query(":WAVeform:SEGMented:COUNt?")))

    def select_segment(self, index: int) -> None:
        """Make segment `index`, from 1, the one waveform queries answer
        for."""
        if index not in range(1, SEGMENTS_RANGE.stop):
            raise ValueError(f"no segment {index}: 1 to {SEGMENTS_RANGE[-1]}")
        self.set(SEGMENT_INDEX.command(index))

    def selected_segment(self) -> int:
        """The segment, from 1, that waveform queries answer for."""
        return self.get(SEGMENT_INDEX)

    def segment_time_tag(self) -> float:
        """The selected segment's time tag, s."""
        return float(self.query(":WAVeform:SEGMented:TTAG?"))

    def run_state(self) -> RunState:
        return RunState(self.query(":RSTate?"))

    def acquire_single(
        self, *, timeout_s: float, cancelled: Callable[[], bool] | None = None
    ) -> bool:
        """:SINGle, then wait up to timeout_s for it to trigger and finish.

        Polls :TER? and :OPERegister:CONDition?, which answer at once: over
        USB a query left waiting, as *OPC? would be, wedges the scope.
        It has finished when it is no longer running and the remote
        interface is enabled again.
        Returns False if it did not finish in time, or `cancelled`, asked
        between polls, answered True; the acquisition is then ended
        (end_acquisition()), whatever it had acquired.
        """
        self.triggered()  # clear the trigger event latch
        self.single()
        deadline = time.monotonic() + timeout_s
        triggered = False
        while time.monotonic() < deadline:
            if cancelled is not None and cancelled():
                break
            time.sleep(POLL_S)
            triggered |= self.triggered()
            if not triggered:
                continue
            condition = self._condition()
            if condition & REMOTE_BIT and not condition & RUN_BIT:
                return True
        self.end_acquisition()
        return False

    def triggered(self) -> bool:
        """Whether a trigger has come since this was last asked (:TER?,
        which clears its latch); answers at once, running or not."""
        return bool(int(self.query(":TER?")))

    def end_acquisition(self, *, timeout_s: float = END_ACQUISITION_S) -> None:
        """Stop acquiring, and wait until the scope takes commands again.

        :STOP, sent once the remote interface is enabled (while it is
        disabled the scope refuses a command, -221), then
        :OPERegister:CONDition? polled until the scope is not running and
        the interface is enabled: stopped with segments acquired, the scope
        works on them with the interface disabled.  Only that status query
        is sent: it answers whatever the scope is doing, and *OPC? may not.
        Raises TimeoutError if the scope is not so within timeout_s.
        """
        deadline = time.monotonic() + timeout_s
        self._await_condition(REMOTE_BIT, REMOTE_BIT, deadline)
        self.stop()
        time.sleep(STOP_SETTLE_S)
        self._await_condition(RUN_BIT | REMOTE_BIT, REMOTE_BIT, deadline)

    def _condition(self) -> int:
        """The operation status condition register."""
        return int(self.query(":OPERegister:CONDition?"))

    def _await_condition(self, mask: int, value: int, deadline: float) -> None:
        """Poll the condition register until its `mask` bits are `value`;
        raises TimeoutError once time.monotonic() passes `deadline`."""
        while (condition := self._condition()) & mask != value:
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"{self.resource_name}: acquisition not ended, "
                    f"operation status condition {condition}"
                )
            time.sleep(POLL_S)

    def setup_waveform(self, channel: int, *, points: int | None = None) -> None:
        """Waveform transfers from an analog channel: unsigned 16-bit words,
        least significant byte first, as many points as there are, or as
        near `points` as the scope can.  The full record needs the scope
        stopped and no peak detection; otherwise the transfer is the
        62,500-point measurement record at most.

        Raises ValueError, before sending, for points not within
        WAVEFORM_POINTS; RuntimeError unless the timebase is the main one:
        zoomed, the transfer is the zoom window's record.
        """
        _check_channel(channel)
        low, high = WAVEFORM_POINTS
        if points is not None and not low <= points <= high:
            raise ValueError(f"{points} points: not {low} to {high}")
        if (mode := self.get(TIMEBASE_MODE)) is not TimebaseMode.MAIN:
            raise RuntimeError(f"{self.resource_name}: timebase is {mode}, not MAIN")
        self.set(
            f":WAVeform:SOURce CHANnel{channel}",
            ":WAVeform:FORMat WORD",
            ":WAVeform:BYTeorder LSBFirst",
            ":WAVeform:UNSigned ON",
            ":WAVeform:POINts:MODE RAW",
            f":WAVeform:POINts {'MAXimum' if points is None else points}",
        )

    def waveform_preamble(self) -> Preamble:
        return Preamble.parse(self.query(":WAVeform:PREamble?"))

    def waveform_data(self) -> WordArray:
        """The record :WAVeform:DATA? sends, as setup_waveform() asks for
        it.  Raises as _query_values() does."""
        # An ndarray container gets numpy's frombuffer.
        return cast(
            WordArray,
            self._query_values(":WAVeform:DATA?", datatype="H", container=np.ndarray),
        )

    def waveform(self, channel: int, *, points: int | None = None) -> Waveform:
        """The channel's record from the last acquisition, scaled, of as
        many points as there are or as near `points` as the scope can.
        Samples not acquired or clipped are as Preamble.volts() marks them."""
        self.setup_waveform(channel, points=points)
        preamble = self.waveform_preamble()
        return Waveform(preamble.times(), preamble.volts(self.waveform_data()))

    def force_trigger(self) -> None:
        self.write(":TRIG:FORC")

    def single(self) -> None:
        self.write(":SING")

    def stop(self) -> None:
        self.write(":STOP")

    def run(self) -> None:
        self.write(":RUN")

    @contextmanager
    def held(self) -> Iterator[None]:
        """The last acquisition kept, for measurements that must all be of
        one: a running scope is stopped, and run again at the end.  One
        stopped, or waiting for a single trigger, is left as it is."""
        running = self.run_state() is RunState.RUN
        if running:
            self.stop()
        try:
            yield
        finally:
            if running:
                self.run()

    def measure_channel(
        self, channel: int, measure: Measurement, *options: str
    ) -> float:
        """The measurement on the channel's waveform, options before the
        source; infinite when the scope cannot measure it, as with too
        little of the waveform on screen (`scpi.INFINITY`, or its negative)."""
        _check_channel(channel)
        options_string = ",".join([*options, f"CHAN{channel}"])
        v = float(self.query(f":MEAS:{measure}? {options_string}"))
        return math.copysign(math.inf, v) if abs(v) >= INFINITY else v

    def edge(self, channel: int) -> Edge:
        """Top, base and 10-90% rise time of the channel's edge on screen,
        of one acquisition only in held().  Raises ValueError, with what the
        screen shows, if the scope cannot measure one of them."""
        self.set(THRESHOLDS)
        edge = Edge(
            top=self.measure_channel(channel, Measurement.VTOP),
            base=self.measure_channel(channel, Measurement.VBASE),
            rise_s=self.measure_channel(channel, Measurement.RISETIME),
        )
        measured = {
            "top": edge.top,
            "base": edge.base,
            "rise time": edge.rise_s,
        }
        missing = [name for name, v in measured.items() if not math.isfinite(v)]
        if missing:
            raise ValueError(self._no_edge(channel, missing))
        return edge

    def _no_edge(self, channel: int, missing: list[str]) -> str:
        """What of the channel's edge the scope could not measure, and the
        screen it must be on."""
        low_v, high_v = self.channel(channel=channel).screen_v()
        message = (
            f"CHAN{channel}: no edge measured: no {', '.join(missing)}; its"
            f" base, edge and top must be on the screen, {low_v:+.2f} to"
            f" {high_v:+.2f} V"
        )
        if self.timebase().mode is TimebaseMode.WINDOW:
            message += "; the display is zoomed, which can hide the edge"
        return message


def _fields(state: TimebaseState | ChannelState) -> str:
    """A state dataclass's fields, `name value`, comma separated."""
    return ", ".join(f"{name} {value}" for name, value in asdict(state).items())


def _status(scope: KeysightMSO, args: argparse.Namespace) -> None:
    print(f"run state: {scope.run_state()}")
    print(f"trigger mode: {scope.trigger_mode()}")
    print(f"acquire: type {scope.acquire_type()}, mode {scope.acquire_mode()}")
    print(f"timebase: {_fields(scope.timebase())}")
    for channel in CHANNELS:
        print(f"channel {channel}: {_fields(scope.channel(channel=channel))}")


def _grab(scope: KeysightMSO, args: argparse.Namespace) -> None:
    png = scope.get_png()
    if args.file is None:
        sys.stdout.buffer.write(png)
    else:
        args.file.write_bytes(png)


def _acquire(scope: KeysightMSO, args: argparse.Namespace) -> None:
    channels = oscilloscope_cli.selected_channels(args)
    # Refuses the points or a zoomed timebase before acquiring.
    scope.setup_waveform(channels[0], points=args.samples)
    with oscilloscope_cli.output(args) as out:
        if not scope.acquire_single(timeout_s=args.timeout):
            raise TimeoutError(f"no record in {args.timeout:g} s")
        records = {
            channel: scope.waveform(channel, points=args.samples)
            for channel in channels
        }
        oscilloscope_cli.write_csv(out, records)


def _save(scope: KeysightMSO, args: argparse.Namespace) -> None:
    setup = scope.setup()
    with args.file.open("xb") as file:
        file.write(setup)


def _restore(scope: KeysightMSO, args: argparse.Namespace) -> None:
    scope.load_setup(args.file.read_bytes())


def _save_mask(scope: KeysightMSO, args: argparse.Namespace) -> None:
    mask = scope.get_mask().encode("ascii")
    with args.file.open("xb") as file:
        file.write(mask)


def _restore_mask(scope: KeysightMSO, args: argparse.Namespace) -> None:
    text = args.file.read_text(encoding="ascii")
    if args.channel is not None and MASK_CHANNEL not in text:
        raise ValueError(f"{args.file} has no {MASK_CHANNEL} for --channel to fill in")
    scope.stop_mask_test()
    scope.load_mask(text, channel=args.channel or CHANNELS[0])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A Keysight InfiniiVision 4000 X-Series oscilloscope, by SCPI."
    )
    cli.add_config_argument(parser)
    add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    common_cli.add_verbs(
        verbs,
        reset_help="the factory's settings, preferences too (*RST)",
        preset_help="Default Setup, which keeps the preferences (SYST:PRES)",
    )
    verb = verbs.add_parser(
        "status",
        help="print the run state, trigger mode, acquisition, timebase and each"
        " channel's settings, read back",
    )
    verb.set_defaults(act=_status)
    verb = verbs.add_parser("grab", help="write a screenshot, a PNG")
    verb.add_argument("file", nargs="?", type=Path, help="default: standard output")
    verb.set_defaults(act=_grab)
    verb = oscilloscope_cli.add_acquire(
        verbs,
        channels=CHANNELS,
        samples_help=f"{WAVEFORM_POINTS[0]} to {WAVEFORM_POINTS[1]}, as near as"
        " the scope can (default: every point)",
        samples_required=False,
        epilog=SI_EPILOG,
    )
    verb.add_argument(
        "--timeout", type=si_number, default=ACQUIRE_TIMEOUT_S, metavar="S"
    )
    verb.set_defaults(act=_acquire)
    verb = verbs.add_parser("save", help="write every setting to a new file")
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_save)
    verb = verbs.add_parser(
        "restore", help="load a saved file's settings, the mask test off first"
    )
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_restore)
    verb = verbs.add_parser(
        "save-mask", help="write the mask loaded to a new file, as .msk text"
    )
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_save_mask)
    verb = verbs.add_parser(
        "restore-mask",
        help="load a save-mask or .msk file's mask and its settings, the mask test"
        " off first; a CAN FD eye test's sequence is not started",
    )
    verb.add_argument("file", type=Path)
    verb.add_argument(
        "--channel",
        type=int,
        choices=CHANNELS,
        help=f"the channel, for a file with %{MASK_CHANNEL} in its place, as"
        f" Keysight's (default: {CHANNELS[0]})",
    )
    verb.set_defaults(act=_restore_mask)
    args = parser.parse_args(argv)
    resource = cli.resource(args.resource, args, section=CONFIG_SECTION)
    with KeysightMSO.at(resource) as scope:
        args.act(scope, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
