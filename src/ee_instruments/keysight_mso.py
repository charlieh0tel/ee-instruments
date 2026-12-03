"""Keysight InfiniiVision 4000 X-Series oscilloscope (an MSO-X 4054A), by
SCPI over a raw socket.

Commands are from the Keysight InfiniiVision 4000 X-Series Oscilloscopes
Programmer's Guide (2025), third_party/keysight/.

Tried on an MSO-X 4054A (firmware 07.60): every method but the CAN FD eye
test against real traffic.  The scope reads a scale back to three digits.
Not tried there, their answers taken from the guide: the read-backs of the
CAN decoder, its display and the lister, the glitch trigger, the time base
mode, segmented memory, the waveform generator and the mask test's state.
"""

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum, auto
from typing import Any, Self, cast

import numpy as np
import numpy.typing as npt
import pyvisa
from pyvisa.resources import MessageBasedResource

from ee_instruments.scpi import (
    EXACT,
    Comparison,
    Numeric,
    ScpiInstrument,
    Setting,
    same_boolean,
    same_fields,
    same_keyword,
    same_text,
)

# Wait between attempts to open.
OPEN_RETRY_S = 2
# The analog channels' numbers.
CHANNELS = range(1, 5)
# The digital pods' numbers: D0-D7 and D8-D15.
PODS = (1, 2)
# Between status polls while waiting for an acquisition.
POLL_S = 0.25
# After stopping an acquisition that never triggered, before anything else.
STOP_SETTLE_S = 0.5
# :OPERegister:CONDition? bit 3, set while the scope is acquiring.
RUN_BIT = 1 << 3
# What a :MEASure query answers when it cannot measure, e.g. with too little
# of the waveform on screen.
NO_RESULT = 9.9e37
# :WAVeform:PREamble? fields.
PREAMBLE_FIELDS = 10
# Averages per acquisition :ACQuire:COUNt accepts.
AVERAGES_RANGE = range(2, 65537)
# Segments :ACQuire:SEGMented:COUNt accepts, with 4M points of memory.
SEGMENTS_RANGE = range(2, 1001)
# Divisions across the screen.
DIVISIONS = 10
# Probe attenuation ratios the scope accepts.
PROBE_RANGE = (0.001, 10000.0)
# Scales and ratios read back to three significant digits (+1.00E+00): half
# a unit in the third, at worst.
READBACK_REL_TOL = 0.005
# An offset, a position or a trigger level reads back within this much of a
# division, unless the scope clamped it to its range.
TOLERANCE_DIV = 0.01
# The serial bus the CAN decoder runs on, of two.
CAN_BUS = "SBUS1"
# A CAN channel's volts per division, and the magnitude of its offset, as the
# eye-test masks set them: the dominant level on screen.  *RST leaves 5 V/div
# times the probe ratio: at 10:1 an ADC step is ~1.6 V and the decoder sees
# nothing.
CAN_SCALE_V = 0.6
# How far, in percent of a bit, a CAN sample point may read back from the one
# set.  The data phase's is wider: the guide gives it as even percentages.
SAMPLE_POINT_TOL_PCT = 0.05
FD_SAMPLE_POINT_TOL_PCT = 1.0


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


# Rise times from 10% to 90% of the swing: the scope's standard thresholds,
# which the query spells out as upper, middle and lower percentages.
THRESHOLDS = Setting(
    "measurement thresholds",
    ":MEAS:DEF THR,STAN",
    ":MEAS:DEF? THR",
    "THR,PERC,90,50,10",
    same_fields,
)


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
# Sample times or voltages.
FloatArray = npt.NDArray[np.floating[Any]]
# Samples as :WAVeform:DATA? sends them in WORD format, signed.
WordArray = npt.NDArray[np.int16]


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


def _impedance_setting(channel: int, impedance: Impedance) -> Setting:
    return Setting.scpi(
        f"CHAN{channel} impedance",
        f":CHANnel{channel}:IMPedance",
        impedance,
        same_keyword,
    )


def _check_probe_ratio(ratio: float) -> None:
    """Raises ValueError unless the scope accepts the attenuation ratio."""
    low, high = PROBE_RANGE
    if not low <= ratio <= high:
        raise ValueError(f"probe ratio {ratio} not in {low}..{high}")


def _probe_setting(channel: int, ratio: float) -> Setting:
    """The probe attenuation ratio; raises ValueError if out of range."""
    _check_probe_ratio(ratio)
    return Setting.scpi(
        f"CHAN{channel} probe",
        f":CHANnel{channel}:PROBe",
        ratio,
        Numeric(rel_tol=READBACK_REL_TOL),
    )


def _bandwidth_limit_setting(channel: int, on: bool) -> Setting:
    return Setting.scpi(
        f"CHAN{channel} bandwidth limit",
        f":CHANnel{channel}:BWLimit",
        int(on),
        same_boolean,
    )


def _vertical_settings(channel: int, scale_v: float, offset_v: float) -> list[Setting]:
    """Volts per division, then volts at center screen, whose tolerance the
    scale sets."""
    return [
        Setting.scpi(
            f"CHAN{channel} scale",
            f":CHANnel{channel}:SCALe",
            scale_v,
            Numeric(rel_tol=READBACK_REL_TOL),
        ),
        Setting.scpi(
            f"CHAN{channel} offset",
            f":CHANnel{channel}:OFFSet",
            offset_v,
            Numeric(abs_tol=scale_v * TOLERANCE_DIV),
        ),
    ]


def _display_setting(name: str, header: str, on: bool) -> Setting:
    """Whether a channel, pod or bus (header) is displayed."""
    return Setting.scpi(f"{name} display", f"{header}:DISPlay", int(on), same_boolean)


@dataclass(frozen=True, kw_only=True)
class ChannelSetup:
    """An analog channel's vertical settings.  Raises ValueError unless the
    scale is positive and the probe ratio in range, and for AC coupling at
    50 ohm."""

    # Volts per division and volts at center screen, at the probe tip.
    scale_v: float
    offset_v: float = 0.0
    coupling: Coupling = Coupling.DC
    impedance: Impedance = Impedance.ONE_MEG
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
            _check_probe_ratio(self.probe)
        # Given both, the scope takes the coupling and goes back to 1 Mohm.
        if self.coupling == Coupling.AC and self.impedance == Impedance.FIFTY:
            raise ValueError("no AC coupling at 50 ohm")

    def settings(self, channel: int) -> list[Setting]:
        """Impedance and probe first: either can change the scale."""
        _check_channel(channel)
        probe = [] if self.probe is None else [_probe_setting(channel, self.probe)]
        return [
            _impedance_setting(channel, self.impedance),
            *probe,
            Setting.scpi(
                f"CHAN{channel} coupling",
                f":CHANnel{channel}:COUPling",
                self.coupling,
                same_text,
            ),
            _bandwidth_limit_setting(channel, self.bandwidth_limit),
            *_vertical_settings(channel, self.scale_v, self.offset_v),
            _display_setting(f"CHAN{channel}", f":CHANnel{channel}", self.display),
        ]


class TimeReference(StrEnum):
    """Where the trigger is on screen, less the position: a division in from
    the left or right edge, or the center."""

    LEFT = "LEFT"
    CENTER = "CENTer"
    RIGHT = "RIGHt"


@dataclass(frozen=True, kw_only=True)
class Timebase:
    """The main window's horizontal settings.  Raises ValueError unless the
    scale is positive."""

    # Seconds per division.
    scale_s: float
    # Seconds from the trigger to the reference.
    position_s: float = 0.0
    reference: TimeReference = TimeReference.CENTER

    @classmethod
    def spanning(cls, start_s: float, end_s: float) -> Self:
        """The screen from start_s to end_s, seconds from the trigger."""
        return cls(
            scale_s=(end_s - start_s) / DIVISIONS, position_s=(start_s + end_s) / 2
        )

    def __post_init__(self) -> None:
        if self.scale_s <= 0:
            raise ValueError(f"time scale must be positive, not {self.scale_s}")

    def settings(self) -> list[Setting]:
        """The reference and scale first: the position's range depends on
        the scale."""
        position = Numeric(abs_tol=self.scale_s * TOLERANCE_DIV)
        return [
            Setting.scpi(
                "time reference", ":TIMebase:REFerence", self.reference, same_keyword
            ),
            Setting.scpi(
                "time scale",
                ":TIMebase:SCALe",
                self.scale_s,
                Numeric(rel_tol=READBACK_REL_TOL),
            ),
            Setting.scpi(
                "time position", ":TIMebase:POSition", self.position_s, position
            ),
        ]


# The main time base, not the zoomed one, XY or roll.
_MAIN_TIMEBASE = Setting.scpi("time base", ":TIMebase:MODE", "MAIN", same_text)


class AcquireType(StrEnum):
    NORMAL = "NORMal"
    AVERAGE = "AVERage"
    HIGH_RES = "HRESolution"
    PEAK = "PEAK"


class AcquireMode(StrEnum):
    """One record a trigger, or SEGMENTED: a record a trigger, each in its
    own segment of memory, with nothing processed between them."""

    REAL_TIME = "RTIMe"
    SEGMENTED = "SEGMented"


def _acquire_mode_setting(mode: AcquireMode) -> Setting:
    return Setting.scpi("acquisition mode", ":ACQuire:MODE", mode, same_keyword)


def _acquire_type_setting(acquire_type: AcquireType) -> Setting:
    return Setting.scpi("acquisition type", ":ACQuire:TYPE", acquire_type, same_keyword)


class RunState(StrEnum):
    """As :RSTate? answers: running, stopped, or a single acquisition waiting
    for its trigger."""

    RUN = "RUN"
    STOP = "STOP"
    SINGLE = "SING"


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
        """The record's samples in volts; raises RuntimeError if it is not as
        long as the preamble says."""
        if len(data) != self.points:
            raise RuntimeError(f"{len(data)} points, preamble {self.points}")
        return (data - self.y_reference) * self.y_increment + self.y_origin


@dataclass(frozen=True, eq=False)
class Waveform:
    """An analog channel's record: each sample's time, s, and voltage."""

    times: FloatArray
    volts: FloatArray


class Slope(StrEnum):
    POSITIVE = "POSitive"
    NEGATIVE = "NEGative"
    EITHER = "EITHer"
    ALTERNATE = "ALTernate"


class Sweep(StrEnum):
    """AUTO acquires untriggered when no trigger comes; NORMAL waits."""

    AUTO = "AUTO"
    NORMAL = "NORMal"


@dataclass(frozen=True, kw_only=True)
class EdgeTrigger:
    """An edge trigger on an analog channel.  Raises ValueError for a
    channel the scope lacks."""

    channel: int
    level_v: float
    slope: Slope = Slope.POSITIVE
    sweep: Sweep = Sweep.AUTO

    def __post_init__(self) -> None:
        _check_channel(self.channel)

    def settings(self, scale_v: float) -> list[Setting]:
        """The source first: the level is the active source's.  scale_v is
        the channel's, which sets the level's tolerance."""
        level = Numeric(abs_tol=scale_v * TOLERANCE_DIV)
        return [
            Setting.scpi("trigger mode", ":TRIGger:MODE", "EDGE", same_keyword),
            Setting.scpi(
                "trigger source",
                ":TRIGger:EDGE:SOURce",
                f"CHANnel{self.channel}",
                same_keyword,
            ),
            Setting.scpi(
                "trigger slope", ":TRIGger:EDGE:SLOPe", self.slope, same_keyword
            ),
            Setting.scpi("trigger level", ":TRIGger:EDGE:LEVel", self.level_v, level),
            Setting.scpi("trigger sweep", ":TRIGger:SWEep", self.sweep, same_keyword),
        ]


class Polarity(StrEnum):
    POSITIVE = "POSitive"
    NEGATIVE = "NEGative"


@dataclass(frozen=True)
class _EachField:
    """Comma-separated fields, each compared alike."""

    compare: Comparison

    def __call__(self, expected: str, actual: str) -> bool:
        want, got = expected.split(","), actual.split(",")
        return len(want) == len(got) and all(
            self.compare(w, g) for w, g in zip(want, got, strict=True)
        )


@dataclass(frozen=True, kw_only=True)
class GlitchTrigger:
    """A pulse-width trigger on an analog channel: at the end of a pulse of
    the polarity, min_s to max_s wide at the level.  Raises ValueError for a
    channel the scope lacks, or unless 0 < min_s < max_s."""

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

    def settings(self, scale_v: float) -> list[Setting]:
        """The source before the level, which is that source's.  scale_v is
        the channel's, which sets the level's tolerance."""
        source = f"CHANnel{self.channel}"
        header = ":TRIGger:GLITch"
        return [
            Setting.scpi("trigger mode", ":TRIGger:MODE", "GLITch", same_keyword),
            Setting.scpi(
                "glitch qualifier", f"{header}:QUALifier", "RANGe", same_keyword
            ),
            # The longer time first, as the query answers.
            Setting.scpi(
                "glitch range",
                f"{header}:RANGe",
                f"{self.max_s:g},{self.min_s:g}",
                _EachField(Numeric(rel_tol=READBACK_REL_TOL)),
            ),
            Setting.scpi("glitch source", f"{header}:SOURce", source, same_keyword),
            Setting.scpi(
                "glitch polarity", f"{header}:POLarity", self.polarity, same_keyword
            ),
            Setting(
                "glitch level",
                f"{header}:LEVel {self.level_v:g},{source}",
                f"{header}:LEVel?",
                f"{self.level_v:g}",
                Numeric(abs_tol=scale_v * TOLERANCE_DIV),
            ),
            Setting.scpi(
                "trigger noise reject",
                ":TRIGger:NREJect",
                int(self.noise_reject),
                same_boolean,
            ),
            Setting.scpi("trigger sweep", ":TRIGger:SWEep", self.sweep, same_keyword),
        ]


def _can_vertical_settings(channel: int, dominant_high: bool) -> list[Setting]:
    """A CAN channel's scale and offset: the dominant level on screen."""
    offset_v = CAN_SCALE_V if dominant_high else -CAN_SCALE_V
    return _vertical_settings(channel, CAN_SCALE_V, offset_v)


class CanTrigger(StrEnum):
    """What the CAN decoder triggers on, as :SBUS<n>:CAN:TRIGger spells it."""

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


@dataclass(frozen=True, kw_only=True)
class CanFdBus:
    """A CAN FD bus, as the decoder needs it."""

    nominal_bps: float
    data_bps: float
    # Sample points, percent of a bit: arbitration phase, data phase.
    sample_point_pct: float
    data_sample_point_pct: float
    # Decode threshold, V: its sign picks dominant-high (DIFH) or dominant-low
    # (DIFL) probing.
    level_v: float

    @property
    def dominant_high(self) -> bool:
        return self.level_v > 0

    def settings(self, channel: int) -> list[Setting]:
        """ISO CAN FD decode of a differential probe on the channel."""
        _check_channel(channel)
        header = f":{CAN_BUS}:CAN"
        return [
            Setting.scpi("bus mode", f":{CAN_BUS}:MODE", "CAN", same_text),
            Setting.scpi(
                "CAN source", f"{header}:SOURce", f"CHANnel{channel}", same_keyword
            ),
            Setting.scpi(
                "CAN signal",
                f"{header}:SIGNal:DEFinition",
                "DIFH" if self.dominant_high else "DIFL",
                same_text,
            ),
            Setting.scpi(
                "CAN bit rate",
                f"{header}:SIGNal:BAUDrate",
                int(self.nominal_bps),
                EXACT,
            ),
            Setting.scpi(
                "CAN FD bit rate",
                f"{header}:SIGNal:FDBaudrate",
                int(self.data_bps),
                EXACT,
            ),
            Setting.scpi(
                "CAN sample point",
                f"{header}:SAMPlepoint",
                self.sample_point_pct,
                Numeric(abs_tol=SAMPLE_POINT_TOL_PCT),
            ),
            Setting.scpi(
                "CAN FD sample point",
                f"{header}:FDSPoint",
                self.data_sample_point_pct,
                Numeric(abs_tol=FD_SAMPLE_POINT_TOL_PCT),
            ),
            Setting.scpi("CAN FD standard", f"{header}:FDSTandard", "ISO", same_text),
        ]


def _decode_display_settings(*, bus: bool, lister: bool) -> list[Setting]:
    """The CAN bus's decode on screen, and in the lister, which shows only a
    displayed bus: so the bus first to turn on, the lister first to turn
    off."""
    if lister and not bus:
        raise ValueError("the lister shows only a displayed bus")
    settings = [
        _display_setting(CAN_BUS, f":{CAN_BUS}", bus),
        Setting.scpi(
            "lister", ":LISTer:DISPlay", CAN_BUS if lister else "OFF", same_text
        ),
    ]
    return settings if lister else settings[::-1]


# Mask testing, on and off.
_MASK_TEST_ON, _MASK_TEST_OFF = (
    Setting.scpi("mask test", ":MTESt:ENABle", int(on), same_boolean)
    for on in (True, False)
)
# The waveform generator's output, on and off.
_WGEN_ON, _WGEN_OFF = (
    Setting.scpi("wavegen output", ":WGEN:OUTPut", int(on), same_boolean)
    for on in (True, False)
)


class KeysightMSO(ScpiInstrument):
    # pyvisa's 2 s default is tight for slow replies, and over USB a timed-out
    # query leaves the scope's USB interface dead until it is rebooted.
    TIMEOUT_S = 30.0
    # No device clear on open: over USB the scope wedges easily (see
    # stop_mask_test), and a clear has not been tried there.
    CLEAR_ON_OPEN = False

    def open(self, attempts: int = 3) -> Self:
        # The 4054A's VXI-11 server now and then refuses connections, for
        # seconds at a time; raw SCPI on port 5025 has been reliable.
        for attempt in range(attempts):
            try:
                return super().open()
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

    def get_png(self, timeout_ms: int = 20000) -> bytes:
        self.write(":HARDcopy:INKSaver OFF")
        # Slower than pyvisa's 2 s default while a mask test is running.
        return self._query_block(":DISP:DATA? PNG,COL", timeout_ms)

    def _query_block(self, message: str, timeout_ms: float | None = None) -> bytes:
        """A query answered with a binary block, its data as bytes."""
        resource = self.message_based()
        saved = resource.timeout
        if timeout_ms is not None:
            resource.timeout = timeout_ms
        try:
            data = resource.query_binary_values(message, datatype="B", container=bytes)
        finally:
            resource.timeout = saved
        # The container is what comes back; pyvisa's hint says only Sequence.
        return cast(bytes, data)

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
        off on the front panel. Over the network it has worked, and there
        that it is off is read back.
        """
        if not self.mask_test_on():
            return
        if self.resource_name.upper().startswith("USB"):
            raise RuntimeError(
                "mask test is on: over USB, turning it off can wedge the scope "
                "until power-cycled. Turn it off on the front panel (Analyze > "
                "Features: Mask) and run again."
            )
        self.set_and_verify([_MASK_TEST_OFF])

    def mask_test_on(self) -> bool:
        """Whether mask testing is on, as it is throughout a CAN FD eye test;
        answers even while one runs."""
        return bool(int(self.query(":MTESt:ENABle?")))

    def set_channel(self, setup: ChannelSetup, *, channel: int) -> None:
        """Set an analog channel's vertical settings and read each back;
        raises ScpiError if any is refused or reads back otherwise, as an
        offset out of range does (the scope clamps it)."""
        self.set_and_verify(setup.settings(channel))

    def set_timebase(self, timebase: Timebase) -> None:
        """Set the main window's horizontal settings and read each back;
        raises ScpiError if any is refused or reads back otherwise.  A zoomed
        (:TIMebase:MODE WINDow) display stays zoomed."""
        self.set_and_verify(timebase.settings())

    def set_edge_trigger(self, trigger: EdgeTrigger) -> None:
        """Trigger on an edge and read each setting back; raises ScpiError if
        any is refused or reads back otherwise, as a level beyond the
        trigger's range (0.75 of full scale from center) does."""
        self.set_and_verify(trigger.settings(self._scale_v(trigger.channel)))

    def _scale_v(self, channel: int) -> float:
        """The channel's volts per division."""
        _check_channel(channel)
        return float(self.query(f":CHANnel{channel}:SCALe?"))

    def set_glitch_trigger(self, trigger: GlitchTrigger) -> None:
        """Trigger on a pulse's width and read each setting back; raises
        ScpiError if any is refused or reads back otherwise."""
        self.set_and_verify(trigger.settings(self._scale_v(trigger.channel)))

    def set_main_timebase(self) -> None:
        """Leave a zoomed, XY or roll display for the main time base, and
        read that back."""
        self.set_and_verify([_MAIN_TIMEBASE])

    def set_canfd_channel(self, *, channel: int, dominant_high: bool) -> None:
        """A differential probe on a CAN bus, as the eye-test masks set the
        channel: 600 mV/div, the dominant level on screen, no bandwidth
        limit; each read back."""
        _check_channel(channel)
        self.set_and_verify(
            [
                *_can_vertical_settings(channel, dominant_high),
                _bandwidth_limit_setting(channel, False),
            ]
        )

    def set_decode_display(self, *, bus: bool, lister: bool) -> None:
        """Show or hide serial bus 1's decode on screen and in the lister,
        and read both back; raises ValueError for the lister without the
        bus."""
        self.set_and_verify(_decode_display_settings(bus=bus, lister=lister))

    def solo_channel(self, channel: int) -> None:
        """Display only this analog channel, the others and the digital pods
        off, and read each back."""
        _check_channel(channel)
        self.set_and_verify(
            [
                *(
                    _display_setting(f"CHAN{n}", f":CHANnel{n}", n == channel)
                    for n in CHANNELS
                ),
                *(_display_setting(f"POD{pod}", f":POD{pod}", False) for pod in PODS),
            ]
        )

    def prepare_channel(
        self,
        channel: int,
        *,
        reset: bool = True,
        impedance: Impedance | None = None,
        attenuation: float | None = None,
    ) -> ProbeInfo:
        """Get to a known state with only this channel on, as Keysight's CAN FD
        app note starts: mask test off (exiting any eye test, so *RST can't
        wedge the scope), Default Setup unless reset is False, channel solo,
        then input impedance and probe attenuation if given, for a probe the
        scope can't identify: *RST leaves 1 MOhm, 1:1.  Each is read back;
        raises ScpiError if any is refused or reads back otherwise.

        Returns probe_info() from before the reset, with the settings asked
        for as the scope reads them back; pass it to check_probe() once set
        up, so an AutoProbe's own settings can't be silently undone.
        """
        self.stop_mask_test()
        before = self.probe_info(channel)
        if reset:
            self.reset()
        self.solo_channel(channel)
        settings = []
        if impedance is not None:
            settings.append(_impedance_setting(channel, impedance))
        if attenuation is not None:
            ratio = _probe_setting(channel, attenuation)
            # Not sent when it is the ratio already: the scope refuses to
            # change the one an AutoProbe sensed.
            if not ratio.compare(ratio.expected, self.query(ratio.query)):
                settings.append(ratio)
        if settings:
            self.set_and_verify(settings)
        after = self.probe_info(channel)
        return (
            before[0],
            before[1] if attenuation is None else after[1],
            before[2] if impedance is None else after[2],
        )

    def check_probe(self, channel: int, before: ProbeInfo) -> None:
        if (after := self.probe_info(channel)) != before:
            raise RuntimeError(
                f"CHAN{channel} probe settings changed: {before} -> {after}"
            )

    def setup_canfd_decode(
        self, bus: CanFdBus, *, channel: int, trigger: CanTrigger
    ) -> None:
        """CAN FD (ISO) decode on serial bus 1, differential probe on channel,
        shown on screen and in the lister, triggering on `trigger`, running.
        Each setting is read back; raises ScpiError if any is refused or
        reads back otherwise.
        """
        self.clear_errors()  # stale entries, e.g. from an earlier session
        # The decoder thresholds at the channel's trigger level, so that is
        # set, as an edge trigger's, before the trigger goes to the bus.
        edge = EdgeTrigger(channel=channel, level_v=bus.level_v, sweep=Sweep.NORMAL)
        self.set_and_verify(
            [
                *_can_vertical_settings(channel, bus.dominant_high),
                *edge.settings(CAN_SCALE_V),
            ]
        )
        self.set_and_verify(
            [
                *bus.settings(channel),
                *_decode_display_settings(bus=True, lister=True),
                Setting.scpi("trigger mode", ":TRIGger:MODE", CAN_BUS, same_text),
                Setting.scpi(
                    "CAN trigger", f":{CAN_BUS}:CAN:TRIGger", trigger, same_keyword
                ),
            ]
        )
        # :RUN has no query.
        self.run()
        self.check_errors("CAN FD decode setup failed")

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

    def get_lister(self, timeout_ms: int = 20000) -> str:
        """The decode lister for the current acquisition, as CSV text.

        Only ask after something has triggered: with no acquisition the query
        never answers.
        """
        lister = self._query_block(":LISTer:DATA?", timeout_ms)
        return lister.decode("ascii", errors="replace")

    def load_mask(self, mask_text: str, channel: int = 1) -> None:
        """Load .msk file contents over SCPI, as recalling it from USB would.

        Front-panel recall substitutes the source channel for %d in the setup
        section; over SCPI that is ours to do. Raises on any queued error.
        """
        _check_channel(channel)
        body = mask_text.replace("\r\n", "\n").replace("%d", str(channel))
        self.clear_errors()
        self.message_based().write_binary_values(
            ":MTESt:DATA ", body.encode("ascii"), "B"
        )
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
        """(waveforms tested, waveforms failed, seconds tested) so far."""
        return (
            int(self.query(":MTESt:COUNt:WAVeforms?")),
            int(self.query(":MTESt:COUNt:FWAVeforms?")),
            float(self.query(":MTESt:COUNt:TIME?")),
        )

    def reset_mask_counts(self) -> None:
        # No query: the totals count on at once.
        self.write(":MTESt:COUNt:RESet")
        self.check_errors("mask count reset failed")

    def start_canfd_eye(self, data_bitrate: float) -> None:
        """Start the CAN FD eye-diagram test sequence on the loaded mask.

        Send it on its own, never inside the :MTESt:DATA block: as part of the
        mask's setup section it wedged the scope until power-cycled. Sent alone
        with no traffic it just tests nothing.

        Raises ScpiError if mask testing does not read back on, or the scope
        refuses the rate, as it does a nonsense one (-222).
        """
        # It does nothing with mask testing off, e.g. after stop_mask_test().
        self.set_and_verify([_MASK_TEST_ON])
        # Spelled as in Keysight's .msk files.  The guide has neither the
        # command nor a query for it, so only the error queue says it took.
        self.write(f":MTES:TSEQ:CAN:FD {int(data_bitrate)}")
        self.check_errors("CAN FD eye test not started")

    def wgen_arb(
        self, values: Sequence[float], *, frequency: float, low: float, high: float
    ) -> None:
        """Play values (each -1..1, mapped onto low..high volts) on the built-in
        waveform generator, repeating at frequency, into a high-Z load.  Each
        setting is read back, the waveform as its number of points; raises
        ScpiError if any is refused or reads back otherwise."""
        if not all(-1 <= v <= 1 for v in values):
            raise ValueError("arbitrary waveform values must be in -1..1")
        if not low < high:
            raise ValueError(f"low {low} V is not below high {high} V")
        self.set_and_verify(
            [
                Setting.scpi(
                    "wavegen function", ":WGEN:FUNCtion", "ARBitrary", same_keyword
                ),
                # Ramp between points, not a staircase: a held step near a
                # trigger threshold chatters.
                Setting.scpi(
                    "wavegen interpolation",
                    ":WGEN:ARBitrary:INTerpolate",
                    1,
                    same_boolean,
                ),
                # The points themselves have no query, only their number.
                Setting(
                    "wavegen points",
                    ":WGEN:ARBitrary:DATA " + ",".join(f"{v:g}" for v in values),
                    ":WGEN:ARBitrary:DATA:ATTRibute:POINts?",
                    str(len(values)),
                    EXACT,
                ),
            ]
        )
        level = Numeric(abs_tol=(high - low) * READBACK_REL_TOL)
        self.set_and_verify(
            [
                Setting.scpi(
                    "wavegen frequency",
                    ":WGEN:FREQuency",
                    f"{frequency:.6f}",
                    Numeric(rel_tol=READBACK_REL_TOL),
                ),
                Setting.scpi(
                    "wavegen load", ":WGEN:OUTPut:LOAD", "ONEMeg", same_keyword
                ),
                Setting.scpi("wavegen high", ":WGEN:VOLTage:HIGH", high, level),
                Setting.scpi("wavegen low", ":WGEN:VOLTage:LOW", low, level),
                _WGEN_ON,
            ]
        )

    def wgen_off(self) -> None:
        """Turn the waveform generator's output off, and read that back."""
        self.set_and_verify([_WGEN_OFF])

    def set_acquire_type(
        self, acquire_type: AcquireType, *, averages: int | None = None
    ) -> None:
        """Set and read back the acquisition type, and for AVERAGE, the
        number of acquisitions averaged, which only it takes."""
        settings = [_acquire_type_setting(acquire_type)]
        if acquire_type == AcquireType.AVERAGE:
            if averages not in AVERAGES_RANGE:
                raise ValueError(
                    f"averages must be {AVERAGES_RANGE[0]} to {AVERAGES_RANGE[-1]}, "
                    f"not {averages}"
                )
            settings.append(
                Setting.scpi("averages", ":ACQuire:COUNt", averages, Numeric())
            )
        elif averages is not None:
            raise ValueError(f"only {AcquireType.AVERAGE} takes averages")
        self.set_and_verify(settings)

    def set_segmented(self, segments: int) -> None:
        """Normal acquisition into this many memory segments, a trigger
        each; each setting read back."""
        if segments not in SEGMENTS_RANGE:
            raise ValueError(
                f"segments must be {SEGMENTS_RANGE[0]} to {SEGMENTS_RANGE[-1]}, "
                f"not {segments}"
            )
        self.set_and_verify(
            [
                _acquire_type_setting(AcquireType.NORMAL),
                _acquire_mode_setting(AcquireMode.SEGMENTED),
                Setting.scpi("segments", ":ACQuire:SEGMented:COUNt", segments, EXACT),
            ]
        )

    def set_real_time(self) -> None:
        """Leave segmented memory for a record a trigger, and read that
        back."""
        self.set_and_verify([_acquire_mode_setting(AcquireMode.REAL_TIME)])

    def segment_count(self) -> int:
        """Segments in the acquired data."""
        return int(float(self.query(":WAVeform:SEGMented:COUNt?")))

    def select_segment(self, index: int) -> None:
        """Make segment `index`, from 1, the one waveform queries answer
        for, and read that back."""
        if index not in range(1, SEGMENTS_RANGE.stop):
            raise ValueError(f"no segment {index}: 1 to {SEGMENTS_RANGE[-1]}")
        self.set_and_verify(
            [Setting.scpi("segment", ":ACQuire:SEGMented:INDex", index, EXACT)]
        )

    def segment_time_tag(self) -> float:
        """The selected segment's time tag, s."""
        return float(self.query(":WAVeform:SEGMented:TTAG?"))

    def run_state(self) -> RunState:
        return RunState(self.query(":RSTate?"))

    def acquire_single(self, wait_s: float) -> bool:
        """:SINGle, then wait up to wait_s for it to trigger and finish.

        Polls :TER? and :OPERegister:CONDition?, which answer at once: over
        USB a query left waiting, as *OPC? would be, wedges the scope.
        Returns False if nothing triggered in time, the scope then stopped.
        """
        self.query(":TER?")  # clear the trigger event latch
        self.single()
        deadline = time.monotonic() + wait_s
        triggered = False
        while time.monotonic() < deadline:
            time.sleep(POLL_S)
            triggered |= bool(int(self.query(":TER?")))
            if triggered and not int(self.query(":OPERegister:CONDition?")) & RUN_BIT:
                return True
        self.stop()
        time.sleep(STOP_SETTLE_S)
        return False

    def setup_waveform(self, channel: int) -> None:
        """Waveform transfers from an analog channel: signed 16-bit words,
        least significant byte first, as many points as there are.  The full
        record needs the scope stopped and no peak detection; otherwise the
        transfer is the 62,500-point measurement record at most.

        Raises RuntimeError unless the timebase is the main one: zoomed, the
        transfer is the zoom window's record.
        """
        _check_channel(channel)
        mode = self.query(":TIMebase:MODE?")
        if not same_text("MAIN", mode):
            raise RuntimeError(f"{self.resource_name}: timebase is {mode}, not MAIN")
        self.set_and_verify(
            [
                Setting.scpi(
                    "waveform source",
                    ":WAVeform:SOURce",
                    f"CHANnel{channel}",
                    same_keyword,
                ),
                Setting.scpi("waveform format", ":WAVeform:FORMat", "WORD", same_text),
                Setting.scpi(
                    "waveform byte order",
                    ":WAVeform:BYTeorder",
                    "LSBFirst",
                    same_keyword,
                ),
                Setting.scpi(
                    "waveform unsigned", ":WAVeform:UNSigned", 0, same_boolean
                ),
                Setting.scpi(
                    "waveform points mode", ":WAVeform:POINts:MODE", "RAW", same_text
                ),
            ]
        )
        self.write(":WAVeform:POINts MAXimum")
        self.check_errors("waveform points refused")

    def waveform_preamble(self) -> Preamble:
        return Preamble.parse(self.query(":WAVeform:PREamble?"))

    def waveform_data(self) -> WordArray:
        """The record :WAVeform:DATA? sends, as setup_waveform() asks for it."""
        # An ndarray container gets numpy's frombuffer; pyvisa's hint says
        # only Sequence.
        return cast(
            WordArray,
            self.message_based().query_binary_values(
                ":WAVeform:DATA?", datatype="h", container=np.ndarray
            ),
        )

    def waveform(self, channel: int) -> Waveform:
        """The channel's record from the last acquisition, scaled."""
        self.setup_waveform(channel)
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

    def measure_channel(
        self, channel: int, measure: Measurement, *options: str
    ) -> float:
        """The measurement on the channel's waveform, options before the
        source; infinite when the scope cannot measure it (NO_RESULT, or its
        negative)."""
        _check_channel(channel)
        options_string = ",".join([*options, f"CHAN{channel}"])
        v = float(self.query(f":MEAS:{measure}? {options_string}"))
        return math.copysign(math.inf, v) if abs(v) >= NO_RESULT else v

    def edge(self, channel: int) -> Edge:
        """Top, base and 10-90% rise time of the channel's edge on screen."""
        self.set_and_verify([THRESHOLDS])
        edge = Edge(
            top=self.measure_channel(channel, Measurement.VTOP),
            base=self.measure_channel(channel, Measurement.VBASE),
            rise_s=self.measure_channel(channel, Measurement.RISETIME),
        )
        if not all(map(math.isfinite, (edge.top, edge.base, edge.rise_s))):
            raise ValueError(f"CHAN{channel}: no edge measured: {edge}")
        return edge
