"""The EMI measurement mode of a Siglent SSA3000X Plus, an option
(SSA3000XP-EMI), by SCPI: scans with the CISPR filters and detectors, their
limit lines, and the meters.

    siglent_ssa3000x ... mode emi
    siglent_ssa3000x ... emi-scan --band A|B|C|BC|D [--detector DETECTOR]...
                                  [--reference-level DBM] [--attenuation DB]
                                  [--preamp on|off] [--rbw HZ]
                                  [--points-per-rbw N] [--dwell S] [--timeout S]
    siglent_ssa3000x ... emi-scan --start HZ --stop HZ ...
    siglent_ssa3000x ... emi-trace [FILE] [--trace N]
    siglent_ssa3000x ... emi-status
    siglent_ssa3000x ... emi-limit-line 1|2|3 on [--level DBUV | --points HZ:DBUV,...]
                                                 [--margin DB] [--trace N]
    siglent_ssa3000x ... emi-limit-line 1|2|3 off
    siglent_ssa3000x ... emi-limit-test on|off|read
    siglent_ssa3000x ... emi-meters HZ [--rbw HZ]
    siglent_ssa3000x ... emi-meter 1|2|3 on|off [--detector DETECTOR] [--dwell S]
                                                [--limit DBUV | --limit-line N |
                                                 --no-limit]
    siglent_ssa3000x ... emi-read-meters [--peak-hold]

The verbs are of the siglent_ssa3000x command, and `SiglentEmi` is the mode's
driver.  It opens only with the option listed and in the mode, which only
`mode emi` or the front panel chooses (ee_instruments.siglent_ssa3000x_base,
"Modes"); the analyzer stays in it until `mode spectrum`.

Commands are from chapter 9 of the programming guide, PG0703P_E02B (pp. 166
to 191).  The user manual is UG0703P_E02E, chapter 7, and the data sheet
DS0703P_E04H, p. 15.

# Scans

`set_scan()` sets the frequencies, a CISPR band (`:FSCan:RANGe`, p. 168) or
a start and a stop; the attenuation and the resolution bandwidth, each
coupled or set; the reference level, in dBm; the points in each resolution
bandwidth (`:FSCan:SCAN:PRBW`, p. 173); and the dwell time at each point
(`:FSCan:SCAN:TIME`, p. 187).  A scan has the span over the bandwidth by the
points in each, and one (user manual, 7.3.4.2, p. 125).  Up to three
detectors are for traces 1 to 3 in turn; a trace with none is blanked.

The resolution bandwidths are the CISPR 16-1-1 filters', 6 dB wide: 200 Hz,
9 kHz, 120 kHz and 1 MHz (user manual, p. 122; data sheet).  The guide lists
others too for a scan (p. 174), and for the meters no 1 MHz (p. 175).  The
detectors are the peak, the quasi-peak and the EMI average (p. 176).

`take_scan()` turns continuous scans off (`:INITiate2:CONTinuous`, p. 172),
sends `:INITiate:IMMediate`, "Restart the current sweep" (p. 172), and waits
(ee_instruments.siglent_ssa3000x_base, "Errors and waiting").  By default the
wait is the dwell time by the points, the traces shown and `:SWEep:COUNt`, and
`TIMEOUT_S`.  The guide also says that a scan "will not start until you
manually initiate the scanning through the Start" key (p. 172); on an SSA3021X
Plus the command started one.  Before any scan every point of a trace is
-93.0103 dBuV, -200 dBm.

It runs the sequence selected (`set_sequence()`, p. 187), which `emi-scan`
sets to a scan alone.  The others search for peaks and measure them into the
signal list, which the guide has no query to read: it stays on the screen.

`trace()` reads a trace of the last scan, as many points as
`:FSCan:SCAN:POINts?` answers, taken to be evenly spaced and in the unit
`:UNIT:POWer?` answers, dBuV after a preset.  With one point in each
bandwidth, a tone halfway between two points is half a bandwidth from each,
the 6 dB edge of the filter, and reads up to 6 dB low: more points in each
(`--points-per-rbw`), whose step is the bandwidth over their number, bring
one nearer.  `emi-scan` prints the highest
point of each trace, and `emi-trace` writes one as CSV.

# Limits

Three lines, each tested against one trace (`:CALCulate:FSCan:LLINe1:TRACe`,
p. 184): one level, or up to 100 points, in dBuV, with a margin of -40 to
0 dB.  An SSA3021X Plus takes them otherwise than the guide says (p. 182 to
185): every command of a line is under `:CALCulate:FSCan:LLINe1`, `DISPlay`
turning it on, and refused under `:CALCulate:LLINe1`; the numbers are bare,
and refused with a unit; the levels are in dBm whatever the display's unit, so
they are converted, for 50 ohm (0 dBm is 106.99 dBuV).  The points are set and
yet always leave the command error bit, so they are read back.

The test is turned on after a line: with none on, the analyzer ignores the
command, with no error, so `turn_limit_test()` refuses it, and turning the
last line off turns the test off.  A trace within the margin but under the
line passes.

This chapter has no command for whether a line is the most or the least
allowed: it is left as it is, the most after a preset (user manual, p. 126).
It gives the choice of level or points for lines 1 and 2 only (p. 184); it is
sent for line 3 too.  The standards' lines stored in the analyzer are loaded at
the front panel.

# Meters

Three, on one frequency (`:FREQuency:CENTer`, p. 166), each with a detector,
a dwell time and a limit (pp. 187 to 189), set by `emi-meters` and
`emi-meter`.  They do not run during a scan (user manual, 7.1, p. 116).

`read_meters()` reads what those on show, in dBuV, or their peak hold
(`:CALCulate:METer:POWer?` and `:CALCulate:METer:PHOLd:POWer?`).  The commands
are not in the guide; they are in the V6.3R16 firmware's command table, and
the first was tried on an SSA3021X Plus.  They answer for a meter that is off
too, which is left out.  Nothing is waited for: right after a setting,
the reading may be the one before.

# Left out

The markers, which read what `trace()` does; the marks, the order and the
deletion of the signal list, which cannot be read; the traces held, averaged
or viewed; the scale and the reference offset.
"""

import argparse
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from ee_instruments import cli, spectrum_analyzer_cli
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INT,
    Codec,
    Mismatch,
    Parameter,
    SettingsMismatch,
    in_unit,
    keyword,
)
from ee_instruments.siglent_ssa3000x_base import (
    ATTENUATION_AUTO,
    ATTENUATION_DB,
    CENTER_HZ,
    CONTINUOUS,
    HERTZ,
    PREAMPLIFIER,
    START_HZ,
    STOP_HZ,
    SWEEP_COUNT,
    TRACE_FORMAT_ASCII,
    AnalyzerMode,
    LimitMode,
    LimitPoint,
    SiglentAnalyzer,
    TraceMode,
    check_limit_points,
    coupled,
    coupling,
    limit_points,
    member_name,
    on_or_off,
    parse_points,
)
from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    MarkerState,
    StartStop,
    Trace,
)
from ee_instruments.units import check_range, si_number

logger = logging.getLogger(__name__)


class CisprBand(StrEnum):
    """A band of the CISPR standard, as SCPI names it (guide, p. 168)."""

    A = "CISA"
    B = "CISB"
    C = "CISC"
    BC = "CISBC"
    D = "CISD"


# Each band's ends (user manual, 7.2.2.2, p. 119).
BAND_FREQUENCIES = {
    CisprBand.A: StartStop(start_hz=9e3, stop_hz=150e3),
    CisprBand.B: StartStop(start_hz=150e3, stop_hz=30e6),
    CisprBand.C: StartStop(start_hz=30e6, stop_hz=300e6),
    CisprBand.BC: StartStop(start_hz=150e3, stop_hz=300e6),
    CisprBand.D: StartStop(start_hz=300e6, stop_hz=1e9),
}


class EmiDetector(StrEnum):
    """A detector of a scan or a meter (guide, p. 176)."""

    PEAK = "POSitive"
    QUASI_PEAK = "QPEak"
    # The CISPR average.
    AVERAGE = "EAVerage"


class EmiSequence(StrEnum):
    """What a run does (guide, p. 187; user manual, 7.5.1, p. 130)."""

    SCAN = "SCAN"
    # Peaks of the traces into the signal list.
    SEARCH = "SEARch"
    SCAN_SEARCH_MEASURE = "SSAMeasure"
    SCAN_SEARCH = "SASearch"
    SEARCH_MEASURE = "SAMeasure"
    # The signals of the list again.
    MEASURE = "REMeasure"


TRACES = (1, 2, 3)
LIMIT_LINES = (1, 2, 3)
METERS = (1, 2, 3)
# The CISPR 16-1-1 filters, 6 dB wide, Hz (user manual, p. 122).
CISPR_BANDWIDTHS_HZ = (200.0, 9e3, 120e3, 1e6)
# Guide, p. 173.
POINTS_PER_BANDWIDTH = (0.1, 0.3, 0.5, 1.0, 2.0, 3.0)
# Guide, pp. 187 and 188; the data sheet has 10 us to 20 s.
DWELL_RANGE_S = (1e-3, 10.0)
# The least span, Hz (guide, p. 168).
MIN_SPAN_HZ = 100.0
# The points of a scan (user manual, 7.3.4.3, p. 126).
POINTS_RANGE = (2, 20001)
# Guide, p. 183.
MARGIN_RANGE_DB = (-40.0, 0.0)
# How near a limit point reads back to what was sent: its frequency, as a
# fraction, and its level.
LIMIT_FREQUENCY_TOLERANCE = 1e-6
LIMIT_LEVEL_TOLERANCE_DB = 0.01


def _parse_seconds(answer: str) -> float:
    """With its unit, as an SSA3021X Plus answers `:FSCan:SCAN:TIME?`,
    `1.000000000E-03s`, or without."""
    return FLOAT.parse(answer.strip().removesuffix("s"))


SECONDS = Codec(in_unit(" s").format, _parse_seconds)
# 0 dBm in dBuV, into 50 ohm.
DBUV_OF_0_DBM = 90 + 10 * math.log10(50)
# The decimals of a level converted.
LEVEL_DECIMALS = 4
# Those the analyzer keeps of a limit, in dBm: 60 dBuV reads back 59.9997.
LIMIT_DECIMALS = 2


def _dBuV(level_dBm: float) -> float:
    return round(level_dBm + DBUV_OF_0_DBM, LEVEL_DECIMALS)


def _dBm(level_dBuV: float) -> float:
    return round(level_dBuV - DBUV_OF_0_DBM, LEVEL_DECIMALS)


# A level in dBuV, sent and answered in dBm, with no unit.
DBUV_AS_DBM = Codec(
    lambda level: FLOAT.format(_dBm(level)), lambda answer: _dBuV(FLOAT.parse(answer))
)
# A meter's limit, sent in dBuV and answered in dBm, as an SSA3021X Plus did.
DBUV = Codec(in_unit(" DBUV").format, DBUV_AS_DBM.parse)
# 9.1 and 9.2, pp. 168 and 169.
RANGE = Parameter(header=":FSCan:RANGe", codec=keyword(CisprBand))
REFERENCE_LEVEL = Parameter(
    header=":DISPlay:FSCan:VIEW:WINDow:TRACe:Y:RLEVel", codec=in_unit(" DBM")
)
# 9.3, pp. 172 and 173.  CONTINUOUS is the meters' in this mode.
SCAN_CONTINUOUS = Parameter(header=":INITiate2:CONTinuous", codec=BOOL)
SCAN_DENSITY = Parameter(header=":FSCan:SCAN:PRBW", codec=FLOAT)
SCAN_DENSITY_AUTO = Parameter(header=":FSCan:SCAN:PRBW:AUTO", codec=BOOL)
SCAN_POINTS = Parameter(header=":FSCan:SCAN:POINts", codec=INT)
# 9.4, pp. 174 and 175.
SCAN_BANDWIDTH_HZ = Parameter(header=":FSCan:SCAN:BWIDth", codec=HERTZ)
SCAN_BANDWIDTH_AUTO = Parameter(header=":FSCan:SCAN:BWIDth:AUTO", codec=BOOL)
METER_BANDWIDTH_HZ = Parameter(header=":BWIDth", codec=HERTZ)
METER_BANDWIDTH_AUTO = Parameter(header=":BWIDth:AUTO", codec=BOOL)
# 9.7, pp. 182 and 183.
LIMIT_TEST = Parameter(header=":CALCulate:LLINe:TEST", codec=BOOL)
# 9.8, p. 187.
SEQUENCE = Parameter(header=":FSCan:SEQuence", codec=keyword(EmiSequence))
SCAN_DWELL_S = Parameter(header=":FSCan:SCAN:TIME", codec=SECONDS)


@dataclass(frozen=True, kw_only=True)
class TraceParameters:
    """The settings of one trace (guide, pp. 175 and 176)."""

    mode: Parameter[TraceMode]
    detector: Parameter[EmiDetector]
    data: str


def _trace(trace: int) -> TraceParameters:
    return TraceParameters(
        mode=Parameter(header=f":TRACe{trace}:FSCan:TYPE", codec=keyword(TraceMode)),
        detector=Parameter(
            header=f":DETector:TRACe{trace}", codec=keyword(EmiDetector)
        ),
        data=f":TRACe{trace}:FSCan:DATA?",
    )


@dataclass(frozen=True, kw_only=True)
class LimitLineParameters:
    """The settings of one limit line (guide, pp. 183 to 185, but for the
    headers)."""

    on: Parameter[bool]
    mode: Parameter[LimitMode]
    level_dBuV: Parameter[float]
    # Followed by the points, or by `?`.
    data: str
    margin_dB: Parameter[float]
    margin_on: Parameter[bool]
    # The trace it is tested against.
    trace: Parameter[int]


def _limit_line(line: int) -> LimitLineParameters:
    header = f":CALCulate:FSCan:LLINe{line}"
    return LimitLineParameters(
        on=Parameter(header=f"{header}:DISPlay", codec=BOOL),
        mode=Parameter(header=f"{header}:MODE", codec=keyword(LimitMode)),
        level_dBuV=Parameter(header=f"{header}:Y", codec=DBUV_AS_DBM),
        data=f"{header}:DATA",
        margin_dB=Parameter(header=f"{header}:MARGin", codec=FLOAT),
        margin_on=Parameter(header=f"{header}:MARGin:STATe", codec=BOOL),
        trace=Parameter(header=f"{header}:TRACe", codec=INT),
    )


@dataclass(frozen=True, kw_only=True)
class MeterParameters:
    """The settings of one meter (guide, pp. 187 to 189)."""

    on: Parameter[bool]
    detector: Parameter[EmiDetector]
    dwell_s: Parameter[float]
    limit_dBuV: Parameter[float]
    limit_on: Parameter[bool]
    # Followed by a limit line, by its whole name, `LIMit1`.
    limit_from_line: str


def _meter(meter: int) -> MeterParameters:
    header, limit = f":METer{meter}:DETector", f":CALCulate:METer{meter}:LIMit"
    return MeterParameters(
        on=Parameter(header=f":DISPlay:METer{meter}", codec=BOOL),
        detector=Parameter(header=header, codec=keyword(EmiDetector)),
        dwell_s=Parameter(header=f"{header}:DWELl", codec=SECONDS),
        limit_dBuV=Parameter(header=limit, codec=DBUV),
        limit_on=Parameter(header=f"{limit}:STATe", codec=BOOL),
        limit_from_line=f"{limit}:ULLine",
    )


# What the meters show, and their peak hold: a level for each of METERS, on
# or off, in dBuV.  Not in the guide.
METER_LEVELS = ":CALCulate:METer:POWer?"
METER_PEAK_HOLD = ":CALCulate:METer:PHOLd:POWer?"

# Each one's settings, by its number.
TRACE_PARAMETERS = {trace: _trace(trace) for trace in TRACES}
LIMIT_LINE_PARAMETERS = {line: _limit_line(line) for line in LIMIT_LINES}
METER_PARAMETERS = {meter: _meter(meter) for meter in METERS}


def _check_number(what: str, number: int, numbers: tuple[int, ...]) -> None:
    if number not in numbers:
        raise ValueError(f"no {what} {number}: not one of {numbers}")


def _same_points(sent: Sequence[float], answer: str) -> bool:
    """Whether a limit line's answer is the points sent, each a frequency
    and a level."""
    try:
        read = parse_points(answer, count=len(sent))
    except ValueError as error:
        logger.info("limit points: %s", error)
        return False
    return all(
        math.isclose(wanted, found, rel_tol=LIMIT_FREQUENCY_TOLERANCE)
        for wanted, found in zip(sent[::2], read[::2], strict=True)
    ) and all(
        math.isclose(wanted, found, rel_tol=0.0, abs_tol=LIMIT_LEVEL_TOLERANCE_DB)
        for wanted, found in zip(sent[1::2], read[1::2], strict=True)
    )


def _check_bandwidth(bandwidth_hz: float | None) -> None:
    if bandwidth_hz is not None and bandwidth_hz not in CISPR_BANDWIDTHS_HZ:
        raise ValueError(
            f"resolution bandwidth {bandwidth_hz:g} Hz not one of"
            f" {', '.join(f'{width:g}' for width in CISPR_BANDWIDTHS_HZ)}"
        )


@dataclass(frozen=True, kw_only=True)
class Scan:
    """A scan to set up.  None leaves a setting to the analyzer, but the
    dwell time's leaves it as it is."""

    frequency: CisprBand | StartStop
    # Those of traces 1, 2 and 3, in turn.
    detectors: tuple[EmiDetector, ...]
    # The top of the display.
    reference_level_dBm: float
    attenuation_dB: int | None = None
    # One of CISPR_BANDWIDTHS_HZ.
    resolution_bandwidth_hz: float | None = None
    # One of POINTS_PER_BANDWIDTH.
    points_per_bandwidth: float | None = None
    # At each point.
    dwell_s: float | None = None

    @property
    def ends(self) -> StartStop:
        if isinstance(self.frequency, CisprBand):
            return BAND_FREQUENCIES[self.frequency]
        return self.frequency


@dataclass(frozen=True, kw_only=True)
class EmiTraceState:
    """A trace's settings."""

    mode: TraceMode
    detector: EmiDetector


@dataclass(frozen=True, kw_only=True)
class ScanState:
    """The scan as the analyzer has it."""

    start_hz: float
    stop_hz: float
    # In `unit`.
    reference_level: float
    unit: AmplitudeUnit
    attenuation_dB: float
    attenuation_auto: bool
    preamplifier: bool
    resolution_bandwidth_hz: float
    resolution_bandwidth_auto: bool
    points_per_bandwidth: float
    points_per_bandwidth_auto: bool
    points: int
    dwell_s: float
    continuous: bool
    # The scans of a single run.
    count: int
    sequence: EmiSequence
    # Those of TRACES, in turn.
    traces: tuple[EmiTraceState, ...]


@dataclass(frozen=True, kw_only=True)
class MeterState:
    """A meter's settings."""

    on: bool
    detector: EmiDetector
    dwell_s: float
    limit_dBuV: float
    limit_on: bool


@dataclass(frozen=True, kw_only=True)
class MetersState:
    """What the meters share, and each of METERS, in turn."""

    frequency_hz: float
    resolution_bandwidth_hz: float
    resolution_bandwidth_auto: bool
    continuous: bool
    meters: tuple[MeterState, ...]


def scan_commands(scan: Scan) -> list[str]:
    """What sets a scan: the frequencies before what is coupled to them, the
    attenuation before the reference level, whose highest depends on it."""
    frequency = scan.frequency
    sent = (
        [RANGE.command(frequency)]
        if isinstance(frequency, CisprBand)
        else [
            START_HZ.command(frequency.start_hz),
            STOP_HZ.command(frequency.stop_hz),
        ]
    )
    sent += [
        *coupled(ATTENUATION_DB, ATTENUATION_AUTO, scan.attenuation_dB),
        REFERENCE_LEVEL.command(scan.reference_level_dBm),
        *coupled(SCAN_BANDWIDTH_HZ, SCAN_BANDWIDTH_AUTO, scan.resolution_bandwidth_hz),
        *coupled(SCAN_DENSITY, SCAN_DENSITY_AUTO, scan.points_per_bandwidth),
    ]
    if scan.dwell_s is not None:
        sent.append(SCAN_DWELL_S.command(scan.dwell_s))
    for trace, parameters in TRACE_PARAMETERS.items():
        if trace <= len(scan.detectors):
            sent.append(parameters.detector.command(scan.detectors[trace - 1]))
            sent.append(parameters.mode.command(TraceMode.WRITE))
        else:
            sent.append(parameters.mode.command(TraceMode.BLANK))
    return sent


class SiglentEmi(SiglentAnalyzer):
    """An SSA3000X Plus in its EMI measurement mode."""

    MODE = AnalyzerMode.EMI

    def check_scan(self, scan: Scan) -> None:
        """Raises ValueError for a scan outside the model's limits, for no
        detector or more than there are traces, and for more points than a
        scan has, where the scan gives what they depend on."""
        ends = scan.ends
        low, high = self.FREQUENCY_RANGE_HZ
        if not low <= ends.start_hz <= ends.stop_hz <= high:
            raise ValueError(
                f"scan from {ends.start_hz} to {ends.stop_hz} Hz not within"
                f" {low} to {high}"
            )
        if ends.span_hz < MIN_SPAN_HZ:
            raise ValueError(f"span {ends.span_hz:g} Hz below {MIN_SPAN_HZ:g}")
        if not 1 <= len(scan.detectors) <= len(TRACES):
            raise ValueError(
                f"{len(scan.detectors)} detectors not from 1 to {len(TRACES)}"
            )
        check_range(
            "reference level",
            scan.reference_level_dBm,
            self.REFERENCE_LEVEL_RANGE_DBM,
            unit="dBm",
        )
        if (
            scan.attenuation_dB is not None
            and scan.attenuation_dB not in self.ATTENUATIONS_DB
        ):
            raise ValueError(
                f"attenuation {scan.attenuation_dB} dB not from"
                f" {min(self.ATTENUATIONS_DB)} to {max(self.ATTENUATIONS_DB)}"
            )
        self._check_scan_reference(scan, preamplifier=False)
        _check_bandwidth(scan.resolution_bandwidth_hz)
        density = scan.points_per_bandwidth
        if density is not None and density not in POINTS_PER_BANDWIDTH:
            raise ValueError(
                f"{density:g} points in a resolution bandwidth not one of"
                f" {POINTS_PER_BANDWIDTH}"
            )
        if scan.dwell_s is not None:
            check_range("dwell time", scan.dwell_s, DWELL_RANGE_S, unit="s")
        if scan.resolution_bandwidth_hz is not None and density is not None:
            steps = ends.span_hz * density / scan.resolution_bandwidth_hz
            check_range("scan points", math.ceil(steps) + 1, POINTS_RANGE)

    def _check_scan_reference(self, scan: Scan, *, preamplifier: bool) -> None:
        self.check_reference_over_attenuation(
            reference_level_dBm=scan.reference_level_dBm,
            attenuation_dB=scan.attenuation_dB,
            preamplifier=preamplifier,
        )

    def set_scan(self, scan: Scan) -> None:
        """Raises ValueError as `check_scan()` does, and for a reference
        level above what the attenuation allows with the preamplifier as it
        is, before anything is set.  The analyzer stops a run in progress."""
        self.check_scan(scan)
        self._check_scan_reference(scan, preamplifier=self.get(PREAMPLIFIER))
        self.set(*scan_commands(scan))

    def set_sequence(self, *, sequence: EmiSequence) -> None:
        """What `take_scan()` runs."""
        self.set(SEQUENCE.command(sequence))

    def _shown(self, trace: int) -> bool:
        return self.get(TRACE_PARAMETERS[trace].mode) is not TraceMode.BLANK

    def shown_traces(self) -> tuple[int, ...]:
        """The numbers of the traces that are not blanked."""
        return tuple(trace for trace in TRACES if self._shown(trace))

    def take_scan(self, *, timeout_s: float | None = None) -> None:
        """Run the sequence once and wait for it; the analyzer is left in
        single scan.  By default the wait is the dwell time by the points,
        the traces shown and the count, and TIMEOUT_S: it is short for a
        sequence that also searches or measures.  After a TimeoutError the
        device is cleared.  Raises ScpiError if the event status register
        shows an error."""
        if timeout_s is None:
            points = self.get(SCAN_POINTS) * len(self.shown_traces())
            scan_s = self.get(SCAN_DWELL_S) * points * self.get(SWEEP_COUNT)
            timeout_s = scan_s + self.TIMEOUT_S
        self.write(SCAN_CONTINUOUS.command(False))
        self._initiate(timeout_s=timeout_s)

    def trace(self, *, trace: int) -> Trace:
        """A trace as the last scan left it.  Raises ValueError for one that
        is blanked, and for an answer of other than the scan's points."""
        _check_number("trace", trace, TRACES)
        if not self._shown(trace):
            raise ValueError(f"{self.resource_name}: trace {trace} is blanked")
        self.set(TRACE_FORMAT_ASCII)
        query = TRACE_PARAMETERS[trace].data
        answer = self.query(query)
        try:
            amplitudes = parse_points(answer, count=self.get(SCAN_POINTS))
        except ValueError as error:
            raise ValueError(f"{self.resource_name}: {query}: {error}") from error
        return Trace(
            start_hz=self.get(START_HZ),
            stop_hz=self.get(STOP_HZ),
            amplitudes=amplitudes,
            unit=self._unit(),
        )

    def scan(self) -> ScanState:
        """The scan's settings, read back."""
        return ScanState(
            start_hz=self.get(START_HZ),
            stop_hz=self.get(STOP_HZ),
            reference_level=self.get(REFERENCE_LEVEL),
            unit=self._unit(),
            attenuation_dB=self.get(ATTENUATION_DB),
            attenuation_auto=self.get(ATTENUATION_AUTO),
            preamplifier=self.get(PREAMPLIFIER),
            resolution_bandwidth_hz=self.get(SCAN_BANDWIDTH_HZ),
            resolution_bandwidth_auto=self.get(SCAN_BANDWIDTH_AUTO),
            points_per_bandwidth=self.get(SCAN_DENSITY),
            points_per_bandwidth_auto=self.get(SCAN_DENSITY_AUTO),
            points=self.get(SCAN_POINTS),
            dwell_s=self.get(SCAN_DWELL_S),
            continuous=self.get(SCAN_CONTINUOUS),
            count=self.get(SWEEP_COUNT),
            sequence=self.get(SEQUENCE),
            traces=tuple(
                EmiTraceState(
                    mode=self.get(parameters.mode),
                    detector=self.get(parameters.detector),
                )
                for parameters in TRACE_PARAMETERS.values()
            ),
        )

    def turn_limit_line(self, *, line: int, on: bool) -> None:
        """Raises ValueError for a line not in LIMIT_LINES, as the other
        methods of a limit line do."""
        _check_number("limit line", line, LIMIT_LINES)
        self.set(LIMIT_LINE_PARAMETERS[line].on.command(on))

    def set_limit_level(self, *, line: int, level_dBuV: float) -> None:
        """Make a limit line one level."""
        _check_number("limit line", line, LIMIT_LINES)
        parameters = LIMIT_LINE_PARAMETERS[line]
        self.set(
            parameters.mode.command(LimitMode.LEVEL),
            parameters.level_dBuV.command(level_dBuV),
        )

    def set_limit_points(self, *, line: int, points: Sequence[LimitPoint]) -> None:
        """Make a limit line these points, their levels in dBuV.  Raises
        ValueError as `check_limit_points()` does, and SettingsMismatch if
        the line has others after."""
        _check_number("limit line", line, LIMIT_LINES)
        check_limit_points(points, frequency_range_hz=self.FREQUENCY_RANGE_HZ)
        parameters = LIMIT_LINE_PARAMETERS[line]
        self.set(parameters.mode.command(LimitMode.POINTS))
        sent = [
            number
            for point in points
            for number in (point.frequency_hz, _dBm(point.level))
        ]
        values = ",".join(FLOAT.format(number) for number in sent)
        self.write(f"{parameters.data} {values}")
        # An SSA3021X Plus sets the points and always the command error bit
        # too, so the bit tells nothing: the points are read back instead,
        # and the bit is dropped.
        answer = self.query(f"{parameters.data}?")
        self.clear_errors()
        if not _same_points(sent, answer):
            mismatch = Mismatch(parameters.data, values, answer)
            raise SettingsMismatch(self.resource_name, [str(mismatch)])

    def set_limit_margin(self, *, line: int, margin_dB: float) -> None:
        """Set a limit line's margin and turn it on.  Raises ValueError
        outside MARGIN_RANGE_DB."""
        _check_number("limit line", line, LIMIT_LINES)
        check_range("margin", margin_dB, MARGIN_RANGE_DB, unit="dB")
        parameters = LIMIT_LINE_PARAMETERS[line]
        self.set(
            parameters.margin_dB.command(margin_dB), parameters.margin_on.command(True)
        )

    def set_limit_trace(self, *, line: int, trace: int) -> None:
        """The trace a limit line is tested against."""
        _check_number("limit line", line, LIMIT_LINES)
        _check_number("trace", trace, TRACES)
        self.set(LIMIT_LINE_PARAMETERS[line].trace.command(trace))

    def _a_limit_line_on(self) -> bool:
        return any(
            self.get(parameters.on) for parameters in LIMIT_LINE_PARAMETERS.values()
        )

    def turn_limit_test(self, *, on: bool) -> None:
        """Raises ValueError for on with no limit line on, which the
        analyzer ignores, with no error."""
        if on and not self._a_limit_line_on():
            raise ValueError(
                f"{self.resource_name}: no limit line is on: turn one on before the"
                " limit test"
            )
        self.set(LIMIT_TEST.command(on))

    def limit_test_passed(self) -> bool:
        """Whether each trace is within the limit lines that are on and of
        it.  Raises ValueError with the test off, or no line on."""
        return self._limit_test_passed(
            test_on=self.get(LIMIT_TEST),
            a_line_on=self._a_limit_line_on(),
        )

    def check_meters(
        self, *, frequency_hz: float, resolution_bandwidth_hz: float | None
    ) -> None:
        """Raises ValueError for a frequency outside the model's range and a
        bandwidth not in CISPR_BANDWIDTHS_HZ."""
        check_range("meters", frequency_hz, self.FREQUENCY_RANGE_HZ, unit="Hz")
        _check_bandwidth(resolution_bandwidth_hz)

    def set_meters(
        self, *, frequency_hz: float, resolution_bandwidth_hz: float | None = None
    ) -> None:
        """What the meters measure at, the bandwidth coupled for None, and
        have them measure continuously.  Raises ValueError as
        `check_meters()` does."""
        self.check_meters(
            frequency_hz=frequency_hz, resolution_bandwidth_hz=resolution_bandwidth_hz
        )
        self.set(
            CENTER_HZ.command(frequency_hz),
            *coupled(METER_BANDWIDTH_HZ, METER_BANDWIDTH_AUTO, resolution_bandwidth_hz),
            CONTINUOUS.command(True),
        )

    def set_meter_detector(self, *, meter: int, detector: EmiDetector) -> None:
        """Raises ValueError for a meter not in METERS, as the other methods
        of a meter do."""
        _check_number("meter", meter, METERS)
        self.set(METER_PARAMETERS[meter].detector.command(detector))

    def set_meter_dwell(self, *, meter: int, dwell_s: float) -> None:
        """Raises ValueError outside DWELL_RANGE_S."""
        _check_number("meter", meter, METERS)
        check_range("dwell time", dwell_s, DWELL_RANGE_S, unit="s")
        self.set(METER_PARAMETERS[meter].dwell_s.command(dwell_s))

    def set_meter_limit(self, *, meter: int, level_dBuV: float) -> None:
        _check_number("meter", meter, METERS)
        self.set(METER_PARAMETERS[meter].limit_dBuV.command(level_dBuV))

    def set_meter_limit_from_line(self, *, meter: int, line: int) -> None:
        """Take a meter's limit from a limit line at the meters' frequency."""
        _check_number("meter", meter, METERS)
        _check_number("limit line", line, LIMIT_LINES)
        self.set(f"{METER_PARAMETERS[meter].limit_from_line} LIMit{line}")

    def turn_meter_limit(self, *, meter: int, on: bool) -> None:
        _check_number("meter", meter, METERS)
        self.set(METER_PARAMETERS[meter].limit_on.command(on))

    def turn_meter(self, *, meter: int, on: bool) -> None:
        _check_number("meter", meter, METERS)
        self.set(METER_PARAMETERS[meter].on.command(on))

    def read_meters(self, *, peak_hold: bool = False) -> dict[int, float]:
        """The level each meter that is on shows, or holds as its peak, in
        dBuV, by the meter's number.  Raises ValueError for an answer of
        other than a number for each of METERS."""
        query = METER_PEAK_HOLD if peak_hold else METER_LEVELS
        answer = self.query(query)
        try:
            levels = parse_points(answer, count=len(METERS))
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error
        return {
            meter: level
            for meter, level in zip(METERS, levels, strict=True)
            if self.get(METER_PARAMETERS[meter].on)
        }

    def meters(self) -> MetersState:
        """The meters' settings, read back."""
        return MetersState(
            frequency_hz=self.get(CENTER_HZ),
            resolution_bandwidth_hz=self.get(METER_BANDWIDTH_HZ),
            resolution_bandwidth_auto=self.get(METER_BANDWIDTH_AUTO),
            continuous=self.get(CONTINUOUS),
            meters=tuple(
                MeterState(
                    on=self.get(parameters.on),
                    detector=self.get(parameters.detector),
                    dwell_s=self.get(parameters.dwell_s),
                    limit_dBuV=self.get(parameters.limit_dBuV),
                    limit_on=self.get(parameters.limit_on),
                )
                for parameters in METER_PARAMETERS.values()
            ),
        )


def highest(trace: Trace) -> MarkerState:
    """The highest point of a trace, the first of equals."""
    amplitude = max(trace.amplitudes)
    return MarkerState(
        frequency_hz=trace.frequencies_hz[trace.amplitudes.index(amplitude)],
        amplitude=amplitude,
        unit=trace.unit,
    )


# --detector's choices.
DETECTORS = {member_name(detector): detector for detector in EmiDetector}
# The detectors of a scan, unless told.
DEFAULT_DETECTORS = (member_name(EmiDetector.PEAK),)
# emi-limit-test's choice besides on and off.
LIMIT_TEST_READ = "read"


def _scan_of(args: argparse.Namespace) -> Scan:
    """The scan emi-scan's arguments ask for; raises ValueError for
    neither a band nor both ends, or a mix, and a detector given twice."""
    ends = (args.start, args.stop)
    frequency: CisprBand | StartStop
    if args.band is not None and ends == (None, None):
        frequency = CisprBand[args.band]
    elif args.band is None and None not in ends:
        frequency = StartStop(start_hz=args.start, stop_hz=args.stop)
    else:
        raise ValueError("give --band, or --start and --stop")
    detectors = args.detector or DEFAULT_DETECTORS
    if len(set(detectors)) < len(detectors):
        raise ValueError("a --detector given twice")
    return Scan(
        frequency=frequency,
        detectors=tuple(DETECTORS[name] for name in detectors),
        reference_level_dBm=args.reference_level,
        attenuation_dB=args.attenuation,
        resolution_bandwidth_hz=args.rbw,
        points_per_bandwidth=args.points_per_rbw,
        dwell_s=args.dwell,
    )


def _check_scan(analyzer: SiglentEmi, args: argparse.Namespace) -> None:
    scan = _scan_of(args)
    analyzer.check_scan(scan)
    if args.preamp is not None:
        analyzer.check_reference_over_attenuation(
            reference_level_dBm=scan.reference_level_dBm,
            attenuation_dB=scan.attenuation_dB,
            preamplifier=cli.ON_OFF[args.preamp],
        )


def _scan(analyzer: SiglentEmi, args: argparse.Namespace) -> None:
    """Set a scan, take it, and print each trace's highest point."""
    scan = _scan_of(args)
    # Again: the model's own limits are known once it is open.
    _check_scan(analyzer, args)
    if args.preamp is not None:
        analyzer.set_preamplifier(on=cli.ON_OFF[args.preamp])
    analyzer.set_scan(scan)
    analyzer.set_sequence(sequence=EmiSequence.SCAN)
    analyzer.take_scan(timeout_s=args.timeout)
    for trace, detector in zip(TRACES, scan.detectors, strict=False):
        found = highest(analyzer.trace(trace=trace))
        print(f"{member_name(detector)} ", end="")
        spectrum_analyzer_cli.print_marker(found)


def _write_trace(analyzer: SiglentEmi, args: argparse.Namespace) -> None:
    spectrum_analyzer_cli.write_trace(analyzer.trace(trace=args.trace), args.file)


def _status(analyzer: SiglentEmi, args: argparse.Namespace) -> None:
    scan, meters = analyzer.scan(), analyzer.meters()
    lines = {
        "start": f"{scan.start_hz:g} Hz",
        "stop": f"{scan.stop_hz:g} Hz",
        "reference level": f"{scan.reference_level:g} {scan.unit}",
        "attenuation": coupling(scan.attenuation_dB, "dB", scan.attenuation_auto),
        "preamplifier": on_or_off(scan.preamplifier),
        "resolution bandwidth": coupling(
            scan.resolution_bandwidth_hz, "Hz", scan.resolution_bandwidth_auto
        ),
        "points per resolution bandwidth": coupling(
            scan.points_per_bandwidth, "points", scan.points_per_bandwidth_auto
        ),
        "points": str(scan.points),
        "dwell time": f"{scan.dwell_s:g} s",
        "scan": "continuous" if scan.continuous else "single",
        "scan count": str(scan.count),
        "sequence": member_name(scan.sequence),
        "unit": str(scan.unit),
    }
    for trace, state in zip(TRACES, scan.traces, strict=True):
        lines[f"trace {trace}"] = (
            f"{member_name(state.mode)}, {member_name(state.detector)}"
        )
    lines["meters"] = (
        f"{meters.frequency_hz:g} Hz, {'continuous' if meters.continuous else 'single'}"
    )
    lines["meters' resolution bandwidth"] = coupling(
        meters.resolution_bandwidth_hz, "Hz", meters.resolution_bandwidth_auto
    )
    for number, meter in zip(METERS, meters.meters, strict=True):
        lines[f"meter {number}"] = (
            f"{on_or_off(meter.on)}, {member_name(meter.detector)},"
            f" {meter.dwell_s:g} s, limit"
            f" {round(meter.limit_dBuV, LIMIT_DECIMALS):g} dBuV"
            f" {on_or_off(meter.limit_on)}"
        )
    for name, value in lines.items():
        print(f"{name}: {value}")


def _check_limit_line(analyzer: SiglentEmi, args: argparse.Namespace) -> None:
    given = (args.level, args.points, args.margin, args.trace)
    if not cli.ON_OFF[args.state] and any(value is not None for value in given):
        raise ValueError("give --level, --points, --margin and --trace with on")
    if args.margin is not None:
        check_range("margin", args.margin, MARGIN_RANGE_DB, unit="dB")
    if args.points is not None:
        check_limit_points(args.points, frequency_range_hz=analyzer.FREQUENCY_RANGE_HZ)


def _limit_line_verb(analyzer: SiglentEmi, args: argparse.Namespace) -> None:
    """Set a line, then turn it on; or turn it off."""
    line = args.line
    if args.level is not None:
        analyzer.set_limit_level(line=line, level_dBuV=args.level)
    if args.points is not None:
        analyzer.set_limit_points(line=line, points=args.points)
    if args.margin is not None:
        analyzer.set_limit_margin(line=line, margin_dB=args.margin)
    if args.trace is not None:
        analyzer.set_limit_trace(line=line, trace=args.trace)
    analyzer.turn_limit_line(line=line, on=cli.ON_OFF[args.state])


def _limit_test(analyzer: SiglentEmi, args: argparse.Namespace) -> None:
    if args.state == LIMIT_TEST_READ:
        print("pass" if analyzer.limit_test_passed() else "fail")
    else:
        analyzer.turn_limit_test(on=cli.ON_OFF[args.state])


def _check_meters(analyzer: SiglentEmi, args: argparse.Namespace) -> None:
    analyzer.check_meters(frequency_hz=args.frequency, resolution_bandwidth_hz=args.rbw)


def _meters(analyzer: SiglentEmi, args: argparse.Namespace) -> None:
    analyzer.set_meters(frequency_hz=args.frequency, resolution_bandwidth_hz=args.rbw)


def _check_meter(analyzer: SiglentEmi, args: argparse.Namespace) -> None:
    if args.dwell is not None:
        check_range("dwell time", args.dwell, DWELL_RANGE_S, unit="s")


def _meter_verb(analyzer: SiglentEmi, args: argparse.Namespace) -> None:
    """Set a meter, then turn it on or off."""
    meter = args.meter
    if args.detector is not None:
        analyzer.set_meter_detector(meter=meter, detector=DETECTORS[args.detector])
    if args.dwell is not None:
        analyzer.set_meter_dwell(meter=meter, dwell_s=args.dwell)
    if args.limit is not None:
        analyzer.set_meter_limit(meter=meter, level_dBuV=args.limit)
    if args.limit_line is not None:
        analyzer.set_meter_limit_from_line(meter=meter, line=args.limit_line)
    if args.no_limit:
        analyzer.turn_meter_limit(meter=meter, on=False)
    elif args.limit is not None or args.limit_line is not None:
        analyzer.turn_meter_limit(meter=meter, on=True)
    analyzer.turn_meter(meter=meter, on=cli.ON_OFF[args.state])


def _read_meters(analyzer: SiglentEmi, args: argparse.Namespace) -> None:
    levels = analyzer.read_meters(peak_hold=args.peak_hold)
    if not levels:
        raise ValueError(f"{analyzer.resource_name}: no meter is on")
    for meter, level_dBuV in levels.items():
        print(f"meter {meter}: {level_dBuV:g} dBuV")


def _add_scan(verbs: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    verb = verbs.add_parser(
        "emi-scan",
        help="set a scan, take it, print each detector's highest point",
        description="Set a scan, take it, print each detector's highest point.  A"
        " tone between two points of the scan reads up to 6 dB low;"
        " --points-per-rbw 2 or 3 puts the points nearer one another.",
    )
    verb.add_argument(
        "--band",
        choices=[band.name for band in CisprBand],
        help="a CISPR band: A 9 to 150 kHz, B 150 kHz to 30 MHz, C 30 to 300 MHz,"
        " BC both, D 300 MHz to 1 GHz",
    )
    for name in ("start", "stop"):
        verb.add_argument(f"--{name}", type=si_number, metavar="HZ")
    verb.add_argument(
        "--detector",
        action="append",
        choices=DETECTORS,
        help="once for each of up to three, traces 1 to 3 in turn (default: peak)",
    )
    verb.add_argument(
        "--reference-level",
        type=float,
        default=spectrum_analyzer_cli.DEFAULT_REFERENCE_LEVEL_DBM,
        metavar="DBM",
        help="default: %(default)g dBm, 107 dBuV",
    )
    verb.add_argument("--attenuation", type=int, metavar="DB", help="default: auto")
    verb.add_argument(
        "--preamp", choices=cli.ON_OFF, help="set first (default: left as it is)"
    )
    verb.add_argument(
        "--rbw",
        type=si_number,
        metavar="HZ",
        help="200, 9k, 120k or 1M (default: auto)",
    )
    verb.add_argument(
        "--points-per-rbw",
        type=float,
        metavar="N",
        help=f"one of {', '.join(f'{n:g}' for n in POINTS_PER_BANDWIDTH)}"
        " (default: auto)",
    )
    verb.add_argument(
        "--dwell",
        type=si_number,
        metavar="S",
        help="at each point; 1 ms is too short for the quasi-peak, 100 ms read"
        " a steady tone 3 dB low (default: left as it is)",
    )
    verb.add_argument(
        "--timeout",
        type=si_number,
        metavar="S",
        help="default: the dwell time by the points and the detectors, and 10 s",
    )
    verb.set_defaults(act=_scan, check_analyzer=_check_scan, driver=SiglentEmi)
    verb = verbs.add_parser("emi-trace", help="write a trace of the scan as CSV")
    verb.add_argument("file", nargs="?", type=Path, help="default: standard output")
    verb.add_argument("--trace", type=int, choices=TRACES, default=TRACES[0])
    verb.set_defaults(act=_write_trace, driver=SiglentEmi)
    verb = verbs.add_parser(
        "emi-status", help="print the scan's and the meters' settings read back"
    )
    verb.set_defaults(act=_status, driver=SiglentEmi)


def _add_limits(verbs: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    verb = verbs.add_parser(
        "emi-limit-line", help="set a limit line and turn it on, or turn it off"
    )
    verb.add_argument("line", type=int, choices=LIMIT_LINES)
    verb.add_argument("state", choices=cli.ON_OFF)
    shape = verb.add_mutually_exclusive_group()
    shape.add_argument("--level", type=float, metavar="DBUV", help="one level")
    shape.add_argument(
        "--points",
        type=limit_points,
        metavar="HZ:DBUV,...",
        help="points by rising frequency, in place of those the line has",
    )
    verb.add_argument(
        "--margin", type=float, metavar="DB", help="-40 to 0, and turned on"
    )
    verb.add_argument(
        "--trace", type=int, choices=TRACES, help="the trace it is tested against"
    )
    verb.set_defaults(
        act=_limit_line_verb, check_analyzer=_check_limit_line, driver=SiglentEmi
    )
    verb = verbs.add_parser(
        "emi-limit-test",
        help="turn the test against the limit lines on, after a line, or off, or"
        " print whether the traces pass; the last line off turns it off",
    )
    verb.add_argument("state", choices=[*cli.ON_OFF, LIMIT_TEST_READ])
    verb.set_defaults(act=_limit_test, driver=SiglentEmi)


def _add_meters(verbs: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    verb = verbs.add_parser(
        "emi-meters",
        help="set the frequency of the meters and have them measure",
    )
    verb.add_argument("frequency", type=si_number, metavar="HZ")
    verb.add_argument(
        "--rbw",
        type=si_number,
        metavar="HZ",
        help="200, 9k, 120k or 1M (default: auto)",
    )
    verb.set_defaults(act=_meters, check_analyzer=_check_meters, driver=SiglentEmi)
    verb = verbs.add_parser("emi-meter", help="set a meter and turn it on or off")
    verb.add_argument("meter", type=int, choices=METERS)
    verb.add_argument("state", choices=cli.ON_OFF)
    verb.add_argument("--detector", choices=DETECTORS)
    verb.add_argument("--dwell", type=si_number, metavar="S")
    limit = verb.add_mutually_exclusive_group()
    limit.add_argument("--limit", type=float, metavar="DBUV", help="and turned on")
    limit.add_argument(
        "--limit-line",
        type=int,
        choices=LIMIT_LINES,
        help="a limit line's level at the meters' frequency, and turned on",
    )
    limit.add_argument("--no-limit", action="store_true", help="turned off")
    verb.set_defaults(act=_meter_verb, check_analyzer=_check_meter, driver=SiglentEmi)
    verb = verbs.add_parser(
        "emi-read-meters", help="print the level of each meter that is on"
    )
    verb.add_argument(
        "--peak-hold", action="store_true", help="the highest each has held"
    )
    verb.set_defaults(act=_read_meters, driver=SiglentEmi)


def add_verbs(verbs: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """The mode's verbs, each with its `act` and its `driver`, and what it
    refuses before the analyzer is opened, `check_analyzer`."""
    _add_scan(verbs)
    _add_limits(verbs)
    _add_meters(verbs)
