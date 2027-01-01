"""Analog modulation analysis by a Siglent SSA3000X Plus, an option
(SSA3000XP-AMA), by SCPI: the settings of its modulation analyzer mode for AM
and FM, the results, and the markers.

    siglent_ssa3000x ... mode modulation
    siglent_ssa3000x ... modulation-measure am|fm --center HZ [--attenuation DB]
                                            [--ifbw HZ] [--low-pass off|HZ]
                                            [--average N] [--timeout S]
    siglent_ssa3000x ... modulation-marker X [--trace N]
    siglent_ssa3000x ... modulation-status

The verbs are of the siglent_ssa3000x command, and `SiglentModulation` is the
mode's driver.  It opens only with the option listed, as `AM`, and in the
mode, which only `mode modulation` or the front panel chooses
(ee_instruments.siglent_ssa3000x_base, "Modes"); the analyzer stays in it
until `mode spectrum`.

Commands are from chapter 7 of the programming guide, PG0703P_E02B (pp. 128
to 144).  The user manual is UG0703P_E02E, 5.3.2, and the data sheet
DS0703P_E04H, p. 13.  **The results' and the filters' commands are not in the
guide**, whose one query for a result, `:READ:DDEMod?`, is of digital
modulation (p. 143): they are in the V6.3R16 firmware's command table, and
were tried on an SSA3021X Plus.

# Measuring

`set_demodulation()` selects AM or FM (`:ADEMod:STYLe`, p. 139), the carrier's
frequency (`:FREQuency:CENTer`, p. 128), from 2 MHz (data sheet), the
attenuation, coupled or set (p. 129), and the averaging, off unless a count
is given (p. 142); with one it starts the average anew
(`:CALCulate:RESTart`).  The carrier is to be -30 to 20 dBm (data sheet).
It sets the trigger to free run too (`:TRIGger:SOURce IMMediate`), which a
measurement here needs: the mode has a trigger of its own, and after a
power-up an SSA3021X Plus had it at video.

The analyzer measures continuously, each capture giving a new answer, and
`take_measurement()` waits until the answer has changed `SETTLED_CHANGES`
times and returns the last: after a change of the signal or of a filter the
first new one can still be of before, the second was right.  With averaging
`modulation-measure` waits for the count and 2 more, and reads the averages.
By default the wait is by the low-pass filter's bandwidth
(`settling_time_s()`), and `TIMEOUT_S`.

**A single measurement is never asked for**: `:INITiate:CONTinuous OFF` stops
the measuring for good.  No start, restart, change of modulation nor
continuous on again brought it back on an SSA3021X Plus, and the results
repeat the last.  Then `take_measurement()` raises TimeoutError, as it does
with the trigger not in free run, which it names and does not set.  What does
bring it back is the change to the spectrum analyzer and into the mode again
(`mode spectrum`, `mode modulation`), or a preset.

`read_result()` reads the numbers the screen shows (`:READ:ADEMod?`), or their
averages (`:READ:ADEMod:AVG?`): the carrier's power, the modulation's rate,
the FM deviation or the AM depth, its "SINAD", and the carrier's offset from the
center.  It starts no measurement.

**The analyzer's "SINAD" is not SINAD**: it is twice, in dB, the tone over its
harmonics, and all but ignores noise and any other tone.
`ModulationResult.displayed_sinad_dB` is that number as the analyzer gives it,
and no verb prints it; `modulation-sinad` computes the SINAD from the waveform
(ee_instruments.siglent_ssa3000x_sinad).  An SSA3021X Plus, 3.2.2.6.3R16, gave
70 dB for a clean tone, and 69.4 with a tone at 1.5 kHz added to one of 1 kHz at
10 %, which makes the SINAD 20 dB.

**The offset's sign is not to be relied on**: on an SSA3021X Plus it was
reversed at times, and changed with the settings, the signal the same.  The
size was right, so `modulation-measure` prints that alone.  Which way the
carrier is off shows by the center moved by a known amount: the size shrinks
if it was moved toward the carrier.

# Filters

The intermediate frequency bandwidth (IFBW) is one of `IF_BANDWIDTHS_HZ`.  It
should be over twice the rate for AM, and over twice the deviation and the
rate together for FM (user manual, 5.3.2.1, p. 92).  The low-pass filter after
the demodulator (EqLPF) is off, or the IFBW over one of `LOW_PASS_DIVIDERS`;
it follows the IFBW, so one changed alone changes the filter's hertz.  Each is
left as it is unless given.

The low-pass sets the time captured: 0.306 ms at the defaults, 1.2 MHz and
200 kHz, too little for a rate of 1 kHz.  There 3 kHz of deviation at 1 kHz
read 2.5 to 3.6 kHz, the rate 3255 Hz; at an IFBW of 60 kHz and a low-pass of
3 kHz, 2993 to 2998 Hz and 999.8 Hz.  A low-pass under about three times the
rate takes away the harmonics.

The equivalent bandwidth (`:BWIDth?`, p. 131), which did not follow the
filters, and the span (p. 129) are only read.

# Markers

`read_marker()` puts marker 1 of a trace at an X and reads it (pp. 136 and
137).  After a preset trace 1 is against time and trace 2 the spectrum (user
manual, table 8-6, p. 150); the units are the trace's, which the guide does
not say and the screen shows, so the numbers are printed without.

# The waveform

`read_waveform()` reads the demodulated waveform of one capture, as no command
tried answers a trace whole.  The trigger set to external holds the last
capture, and set to free run resumes, with no change of mode.  Trace 1, as
after a preset against time, is read by its marker 1: put past the end it goes
to the end, whose X is the length, 19.58 ms at a low-pass of 3 kHz; then it is
put at `WAVEFORM_POINTS` places, 1.8 s in all.  The trigger is always left in
free run.

# Left out

Digital modulation; PM, which the user manual has and the guide has no
keyword for; a trigger other than free run; the traces' format.
"""

import argparse
import math
import time
from dataclasses import dataclass
from enum import StrEnum

from ee_instruments.scpi import BOOL, FLOAT, INT, Codec, Parameter, keyword, on_off
from ee_instruments.siglent_ssa3000x_base import (
    ATTENUATION_AUTO,
    ATTENUATION_DB,
    CENTER_HZ,
    CONTINUOUS,
    FREE_RUN_ON,
    POLL_S,
    TRIGGER_SOURCE,
    AnalyzerMode,
    SiglentAnalyzer,
    coupled,
    coupling,
    member_name,
    on_or_off,
    parse_points,
)
from ee_instruments.units import check_range, si_number


class Modulation(StrEnum):
    """An analog modulation, as SCPI names it (guide, p. 140)."""

    AM = "AM"
    FM = "FM"


# The traces there can be (guide, p. 133).
TRACES = (1, 2, 3, 4)
# Data sheet, p. 13.
MIN_CARRIER_HZ = 2e6
# Guide, p. 142.
AVERAGE_RANGE = (1, 1000)
# The IFBWs, in the order of their index (values: user manual, table 5-10).
IF_BANDWIDTHS_HZ = (60e3, 96e3, 120e3, 240e3, 300e3, 480e3, 600e3, 960e3, 1.2e6)
# What the low-pass filter's bandwidth is the IFBW over, in the order of its
# index (values: user manual, table 5-11); LOW_PASS_OFF is no filter.
LOW_PASS_OFF = 0
LOW_PASS_DIVIDERS = (LOW_PASS_OFF, 2000, 600, 200, 60, 20, 6)
# The low-pass filter's bandwidth with it off: all passes.
LOW_PASS_OFF_HZ = math.inf

# 7.7, pp. 139 to 142.
MODULATION = Parameter(header=":ADEMod:STYLe", codec=keyword(Modulation))
AVERAGE_ON = Parameter(header=":AVERage", codec=BOOL)
AVERAGE_COUNT = Parameter(header=":AVERage:COUNt", codec=INT)
RESTART = ":CALCulate:RESTart"


def _index_of(values: tuple[float, ...]) -> Codec[float]:
    """A value sent and answered as its index in `values`."""

    def format(value: float) -> str:
        if value not in values:
            raise ValueError(f"{value!r} is not one of {values}")
        return str(values.index(value))

    def parse(answer: str) -> float:
        index = INT.parse(answer)
        if index not in range(len(values)):
            raise ValueError(f"not an index from 0 to {len(values) - 1}: {answer!r}")
        return values[index]

    return Codec(format, parse)


# Not in the guide.
IF_BANDWIDTH_HZ = Parameter(
    header=":CALCulate:IFBW:INDEx", codec=_index_of(IF_BANDWIDTHS_HZ)
)
LOW_PASS_DIVIDER = Parameter(
    header=":CALCulate:EQLPf:INDEx", codec=_index_of(LOW_PASS_DIVIDERS)
)
RESULT = ":READ:ADEMod?"
AVERAGED_RESULT = ":READ:ADEMod:AVG?"
# The numbers either answers.
RESULT_COUNT = 5
# The new answers after a setting until one is of a capture begun after it.
SETTLED_CHANGES = 3
# How long a capture is, by the low-pass filter's bandwidth: 40 ms at 3 kHz.
CAPTURE_S_HZ = 120.0
# From one capture to the next, besides, a poll among it.
CAPTURE_OVERHEAD_S = 0.2
# The trigger that never comes, which holds the last capture.
HOLD = ":TRIGger:SOURce EXTernal"
# How long after HOLD, or free run again, until it has taken effect, at least.
HOLD_SETTLE_S = 0.3
# The trace against time after a preset.
WAVEFORM_TRACE = 1
WAVEFORM_POINTS = 400
# Past the end of a trace, where the marker then goes.
PAST_END_S = 1.0
# 7.1 and 7.3, pp. 129 and 131.
SPAN = ":FREQuency:SPAN?"
EQUIVALENT_BANDWIDTH = ":BWIDth?"


def low_pass_hz(*, if_bandwidth_hz: float, divider: float) -> float:
    """The low-pass filter's bandwidth, LOW_PASS_OFF_HZ with it off."""
    return LOW_PASS_OFF_HZ if divider == LOW_PASS_OFF else if_bandwidth_hz / divider


def low_pass_divider(*, if_bandwidth_hz: float, wanted_hz: float) -> float:
    """The divider that gives a low-pass bandwidth at an IFBW.  Raises
    ValueError for a bandwidth that none gives."""
    given = {
        low_pass_hz(if_bandwidth_hz=if_bandwidth_hz, divider=divider): divider
        for divider in LOW_PASS_DIVIDERS
    }
    if wanted_hz not in given:
        there_are = ", ".join(f"{hz:g}" for hz in given if hz != LOW_PASS_OFF_HZ)
        raise ValueError(
            f"low-pass {wanted_hz:g} Hz: at an IFBW of {if_bandwidth_hz:g} Hz it is"
            f" off or one of {there_are} Hz"
        )
    return given[wanted_hz]


@dataclass(frozen=True, kw_only=True)
class Demodulation:
    """What to measure."""

    modulation: Modulation
    # The carrier's.
    center_hz: float
    # None couples it.
    attenuation_dB: int | None = None
    # The measurements to average; None turns averaging off.
    average_count: int | None = None
    # One of IF_BANDWIDTHS_HZ; None leaves it as it is.
    if_bandwidth_hz: float | None = None
    # The IFBW over one of LOW_PASS_DIVIDERS, or LOW_PASS_OFF_HZ; None leaves
    # the divider as it is.
    low_pass_hz: float | None = None


@dataclass(frozen=True, kw_only=True)
class DemodulationState:
    """The settings as the analyzer has them."""

    modulation: Modulation
    center_hz: float
    span_hz: float
    equivalent_bandwidth_hz: float
    if_bandwidth_hz: float
    # One of LOW_PASS_DIVIDERS.
    low_pass_divider: float
    attenuation_dB: float
    attenuation_auto: bool
    averaging: bool
    average_count: int
    continuous: bool
    # As the analyzer answers it: IMM is free run.
    trigger_source: str

    @property
    def low_pass_hz(self) -> float:
        """LOW_PASS_OFF_HZ with the filter off."""
        return low_pass_hz(
            if_bandwidth_hz=self.if_bandwidth_hz, divider=self.low_pass_divider
        )


@dataclass(frozen=True, kw_only=True)
class ModulationResult:
    """What a measurement found.  The sign of `carrier_offset_hz` is
    unreliable: the analyzer reverses it at some settings."""

    modulation: Modulation
    carrier_power_dBm: float
    # The modulating signal's frequency.
    rate_hz: float
    # The FM deviation, Hz, or the AM depth, percent.
    amount: float
    # What the analyzer calls SINAD, which is not: twice, in dB, the tone over
    # its harmonics, noise and other tones all but ignored.
    displayed_sinad_dB: float
    # The carrier's from the center, as the analyzer gives it: the size is
    # right, the sign unreliable.
    carrier_offset_hz: float


@dataclass(frozen=True, kw_only=True)
class TraceMarker:
    """A marker's place on a trace, in the trace's own units."""

    x: float
    y: float


@dataclass(frozen=True, kw_only=True)
class WaveformSample:
    """A point of the demodulated waveform."""

    # From the capture's start.
    time_s: float
    # The FM deviation, Hz, or the AM depth, as the trace has it.
    value: float


class WaveformNotHeld(RuntimeError):
    """A new capture came while the waveform was being read."""


class SiglentModulation(SiglentAnalyzer):
    """An SSA3000X Plus in its modulation analyzer mode, for AM and FM."""

    MODE = AnalyzerMode.MODULATION

    def check_demodulation(self, wanted: Demodulation) -> None:
        """Raises ValueError for a carrier, an attenuation, a count or an
        IFBW the model has not, and a low-pass the IFBW does not give; with
        no IFBW given, one that none gives."""
        carriers = (MIN_CARRIER_HZ, self.FREQUENCY_RANGE_HZ[1])
        check_range("center", wanted.center_hz, carriers, unit="Hz")
        if wanted.attenuation_dB is not None:
            steps = self.ATTENUATIONS_DB
            check_range(
                "attenuation", wanted.attenuation_dB, (steps[0], steps[-1]), unit="dB"
            )
        if wanted.average_count is not None:
            check_range("average count", wanted.average_count, AVERAGE_RANGE)
        if wanted.if_bandwidth_hz not in (None, *IF_BANDWIDTHS_HZ):
            there_are = ", ".join(f"{hz:g}" for hz in IF_BANDWIDTHS_HZ)
            raise ValueError(
                f"IFBW {wanted.if_bandwidth_hz:g} Hz is not one of {there_are}"
            )
        if wanted.low_pass_hz is None:
            return
        if wanted.if_bandwidth_hz is not None:
            low_pass_divider(
                if_bandwidth_hz=wanted.if_bandwidth_hz, wanted_hz=wanted.low_pass_hz
            )
        elif not any(
            wanted.low_pass_hz == low_pass_hz(if_bandwidth_hz=hz, divider=divider)
            for hz in IF_BANDWIDTHS_HZ
            for divider in LOW_PASS_DIVIDERS
        ):
            raise ValueError(f"low-pass {wanted.low_pass_hz:g} Hz: no IFBW gives it")

    def _filters(self, wanted: Demodulation) -> list[str]:
        """The commands of the filters given.  With a low-pass alone, reads
        the IFBW, and raises ValueError if that does not give it."""
        commands = []
        if wanted.if_bandwidth_hz is not None:
            commands.append(IF_BANDWIDTH_HZ.command(wanted.if_bandwidth_hz))
        if wanted.low_pass_hz is not None:
            divider = low_pass_divider(
                if_bandwidth_hz=wanted.if_bandwidth_hz or self.get(IF_BANDWIDTH_HZ),
                wanted_hz=wanted.low_pass_hz,
            )
            commands.append(LOW_PASS_DIVIDER.command(divider))
        return commands

    def set_demodulation(self, wanted: Demodulation) -> None:
        """Set a measurement, and the trigger to free run, without which
        `take_measurement()` finds no new result.
        Raises ValueError as `check_demodulation()` does, and for a
        low-pass the analyzer's IFBW does not give, before anything is
        set."""
        self.check_demodulation(wanted)
        filters = self._filters(wanted)
        self.set(
            MODULATION.command(wanted.modulation),
            FREE_RUN_ON,
            CENTER_HZ.command(wanted.center_hz),
            *coupled(ATTENUATION_DB, ATTENUATION_AUTO, wanted.attenuation_dB),
            *filters,
        )
        if wanted.average_count is None:
            self.set(AVERAGE_ON.command(False))
        else:
            self.set(
                AVERAGE_COUNT.command(wanted.average_count),
                AVERAGE_ON.command(True),
                RESTART,
            )

    def settling_time_s(self, *, changes: int) -> float:
        """How long that many new answers take at the filters set."""
        if_bandwidth_hz = self.get(IF_BANDWIDTH_HZ)
        divider = self.get(LOW_PASS_DIVIDER)
        bandwidth_hz = min(
            if_bandwidth_hz,
            low_pass_hz(if_bandwidth_hz=if_bandwidth_hz, divider=divider),
        )
        # And the capture there is as the wait begins.
        return (changes + 1) * (CAPTURE_S_HZ / bandwidth_hz + CAPTURE_OVERHEAD_S)

    def take_measurement(
        self, *, changes: int = SETTLED_CHANGES, timeout_s: float | None = None
    ) -> ModulationResult:
        """Wait until the result has changed `changes` times and return it.
        By default the wait is at most `settling_time_s()` and TIMEOUT_S.
        Raises TimeoutError if the analyzer has stopped measuring."""
        if not self.get(CONTINUOUS):
            raise TimeoutError(self._stopped("continuous is off"))
        if timeout_s is None:
            timeout_s = self.settling_time_s(changes=changes) + self.TIMEOUT_S
        modulation = self.get(MODULATION)
        deadline = time.monotonic() + timeout_s
        answer = self.query(RESULT)
        seen = 0
        while seen < changes:
            if time.monotonic() + POLL_S >= deadline:
                raise TimeoutError(
                    self._stopped(
                        f"{seen} new results of {changes} in {timeout_s:g} s"
                        f"{self._waited_for()}"
                    )
                )
            time.sleep(POLL_S)
            if (latest := self.query(RESULT)) != answer:
                answer = latest
                seen += 1
        return self._parsed(modulation, RESULT, answer)

    def _stopped(self, found: str) -> str:
        return (
            f"{self.resource_name}: {found}: if the measurement is stopped, `mode"
            " spectrum` then `mode modulation` starts it again"
        )

    def read_result(self, *, averaged: bool = False) -> ModulationResult:
        """What the screen shows, or with `averaged` the averages, whether
        or not of the last setting.  Raises ValueError for an answer of other
        than RESULT_COUNT numbers."""
        query = AVERAGED_RESULT if averaged else RESULT
        return self._parsed(self.get(MODULATION), query, self.query(query))

    def _parsed(
        self, modulation: Modulation, query: str, answer: str
    ) -> ModulationResult:
        try:
            power, rate, amount, displayed_sinad, offset = parse_points(
                answer, count=RESULT_COUNT
            )
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}, not"
                f" {RESULT_COUNT} numbers"
            ) from error
        return ModulationResult(
            modulation=modulation,
            carrier_power_dBm=power,
            rate_hz=rate,
            amount=amount,
            displayed_sinad_dB=displayed_sinad,
            carrier_offset_hz=offset,
        )

    def demodulation(self) -> DemodulationState:
        """The settings, read back."""
        return DemodulationState(
            modulation=self.get(MODULATION),
            center_hz=self.get(CENTER_HZ),
            span_hz=self._result(SPAN),
            equivalent_bandwidth_hz=self._result(EQUIVALENT_BANDWIDTH),
            if_bandwidth_hz=self.get(IF_BANDWIDTH_HZ),
            low_pass_divider=self.get(LOW_PASS_DIVIDER),
            attenuation_dB=self.get(ATTENUATION_DB),
            attenuation_auto=self.get(ATTENUATION_AUTO),
            averaging=self.get(AVERAGE_ON),
            average_count=self.get(AVERAGE_COUNT),
            continuous=self.get(CONTINUOUS),
            trigger_source=self.query(TRIGGER_SOURCE),
        )

    def read_marker(self, *, trace: int, x: float) -> TraceMarker:
        """Marker 1 of a trace, as a normal marker, at an X of the trace.
        The X read is the one the analyzer has put it at.  As a marker of
        the spectrum analyzer's is refused the place it has, that is not
        sent.  Raises ValueError for a trace not in TRACES."""
        if trace not in TRACES:
            raise ValueError(f"no trace {trace}: not one of {TRACES}")
        marker = _marker_of(trace)
        place = _place_of(marker)
        self.set(*_marker_on(marker))
        if self.get(place) != x:
            self.set(place.command(x))
        return TraceMarker(x=self.get(place), y=self._result(f"{marker}:Y?"))

    def read_waveform(self) -> list[WaveformSample]:
        """The demodulated waveform of the last capture, which is held while
        WAVEFORM_POINTS of it are read; the trigger is then set to free run,
        after an error too.  Trace 1 is to be against time, as after a preset.
        Raises WaveformNotHeld, ScpiError if a place of the marker was
        refused, and ValueError for a trace of no length."""
        # A capture under way is let finish.
        settle_s = max(HOLD_SETTLE_S, self.settling_time_s(changes=0))
        try:
            self.set(HOLD)
            time.sleep(settle_s)
            held = self.query(RESULT)
            samples = self._read_trace()
            if self.query(RESULT) != held:
                raise WaveformNotHeld(
                    f"{self.resource_name}: a new capture came while the waveform"
                    " was read"
                )
        finally:
            self.write(FREE_RUN_ON)
            time.sleep(HOLD_SETTLE_S)
        self.check_errors("free run refused")
        return samples

    def _read_trace(self) -> list[WaveformSample]:
        """WAVEFORM_POINTS of the trace, evenly from its start.  The
        points' errors are checked once, for speed."""
        marker = _marker_of(WAVEFORM_TRACE)
        place = _place_of(marker)
        self.set(*_marker_on(marker))
        if self.get(place) != PAST_END_S:
            self.set(place.command(PAST_END_S))
        length_s = self.get(place)
        if not length_s > 0:
            raise ValueError(
                f"{self.resource_name}: trace {WAVEFORM_TRACE} ends at {length_s!r} s"
            )
        samples = []
        for index in range(WAVEFORM_POINTS):
            self.write(place.command(length_s * index / WAVEFORM_POINTS))
            # Where the analyzer has put it.
            samples.append(
                WaveformSample(
                    time_s=self.get(place), value=self._result(f"{marker}:Y?")
                )
            )
        self.check_errors("marker refused")
        return samples


def _marker_of(trace: int) -> str:
    return f":TRACe{trace}:MARKer1"


def _place_of(marker: str) -> Parameter[float]:
    return Parameter(header=f"{marker}:X", codec=FLOAT)


def _marker_on(marker: str) -> tuple[str, str]:
    """The commands for a normal marker."""
    return f"{marker}:ENABle {on_off(True)}", f"{marker}:TYPE POSition"


# modulation-measure's choices.
MODULATIONS = {member_name(modulation): modulation for modulation in Modulation}
# --low-pass's word for no filter.
OFF = "off"
# What each modulation's amount is called, and its unit.
AMOUNTS = {Modulation.AM: ("depth", "%"), Modulation.FM: ("deviation", "Hz")}


def _low_pass(text: str) -> float:
    return LOW_PASS_OFF_HZ if text == OFF else si_number(text)


def wanted(
    args: argparse.Namespace, *, average_count: int | None = None
) -> Demodulation:
    """What add_demodulation()'s arguments ask for."""
    return Demodulation(
        modulation=MODULATIONS[args.modulation],
        center_hz=args.center,
        attenuation_dB=args.attenuation,
        average_count=average_count,
        if_bandwidth_hz=args.ifbw,
        low_pass_hz=args.low_pass,
    )


def _check_measure(analyzer: SiglentModulation, args: argparse.Namespace) -> None:
    analyzer.check_demodulation(wanted(args, average_count=args.average))


def _measure(analyzer: SiglentModulation, args: argparse.Namespace) -> None:
    """Set a measurement, wait for its result, or for as many as it averages,
    and print it."""
    analyzer.set_demodulation(wanted(args, average_count=args.average))
    if args.average is None:
        result = analyzer.take_measurement(timeout_s=args.timeout)
    else:
        # The first can be of before the settings.
        changes = args.average + SETTLED_CHANGES - 1
        analyzer.take_measurement(changes=changes, timeout_s=args.timeout)
        result = analyzer.read_result(averaged=True)
    amount, unit = AMOUNTS[result.modulation]
    print(f"carrier power: {result.carrier_power_dBm:g} dBm")
    print(f"rate: {result.rate_hz:g} Hz")
    print(f"{amount}: {result.amount:g} {unit}")
    # The analyzer's sign is unreliable.
    print(f"carrier offset: +/-{abs(result.carrier_offset_hz):g} Hz")


def _marker(analyzer: SiglentModulation, args: argparse.Namespace) -> None:
    found = analyzer.read_marker(trace=args.trace, x=args.x)
    print(f"x {found.x}")
    print(f"y {found.y}")


def _status(analyzer: SiglentModulation, args: argparse.Namespace) -> None:
    state = analyzer.demodulation()
    low_pass = (
        OFF
        if state.low_pass_divider == LOW_PASS_OFF
        else f"{state.low_pass_hz:g} Hz (IFBW/{state.low_pass_divider:g})"
    )
    lines = {
        "modulation": member_name(state.modulation),
        "center": f"{state.center_hz:g} Hz",
        "span": f"{state.span_hz:g} Hz",
        "equivalent bandwidth": f"{state.equivalent_bandwidth_hz:g} Hz",
        "IFBW": f"{state.if_bandwidth_hz:g} Hz",
        "low-pass": low_pass,
        "attenuation": coupling(state.attenuation_dB, "dB", state.attenuation_auto),
        "averaging": on_or_off(state.averaging),
        "average count": str(state.average_count),
        "measuring": "continuous" if state.continuous else "stopped",
        "trigger source": state.trigger_source,
    }
    for name, value in lines.items():
        print(f"{name}: {value}")


def add_demodulation(verb: argparse.ArgumentParser) -> None:
    """The arguments of a verb that sets a measurement, which wanted() reads."""
    verb.add_argument("modulation", choices=MODULATIONS)
    verb.add_argument(
        "--center", type=si_number, required=True, metavar="HZ", help="the carrier's"
    )
    verb.add_argument("--attenuation", type=int, metavar="DB", help="default: auto")
    verb.add_argument(
        "--ifbw",
        type=si_number,
        metavar="HZ",
        help="the intermediate frequency bandwidth, one of "
        + ", ".join(f"{hz / 1e3:g}k" for hz in IF_BANDWIDTHS_HZ)
        + "; over twice the rate for AM, over twice the deviation and the rate"
        " together for FM (default: as it is)",
    )
    verb.add_argument(
        "--low-pass",
        type=_low_pass,
        metavar="off|HZ",
        help="the low-pass filter after the demodulator (EqLPF), the IFBW over one"
        f" of {', '.join(str(n) for n in LOW_PASS_DIVIDERS if n)}; under about three"
        " times the rate it takes the harmonics away (default: the divider as it is)",
    )


def add_verbs(verbs: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """The mode's verbs, each with its `act` and its `driver`, and what it
    refuses before the analyzer is opened, `check_analyzer`."""
    verb = verbs.add_parser(
        "modulation-measure",
        help="measure AM or FM: print the carrier's power, the rate, the depth or"
        " the deviation, and the carrier's offset",
        description="Measure AM or FM and print the carrier's power, the rate, the"
        " depth or the deviation, and the carrier's offset from the center.  It"
        " sets the trigger to free run.  At the defaults, 1.2 MHz"
        " and 200 kHz, too little time is captured for a rate of 1 kHz:"
        " --ifbw 60k --low-pass 3k.  The offset is printed without its sign,"
        " which the analyzer reverses at some settings: to tell the direction, move"
        " --center by a known amount and see whether the offset grows or shrinks.",
    )
    add_demodulation(verb)
    verb.add_argument(
        "--average",
        type=int,
        metavar="N",
        help="average N measurements (default: averaging off)",
    )
    verb.add_argument(
        "--timeout",
        type=si_number,
        metavar="S",
        help="for the result (default: by the low-pass filter and the average, and"
        " 10 s)",
    )
    verb.set_defaults(
        act=_measure, check_analyzer=_check_measure, driver=SiglentModulation
    )
    verb = verbs.add_parser(
        "modulation-marker",
        help="print a trace at an X, both in the units the screen shows",
    )
    verb.add_argument("x", type=si_number, metavar="X")
    verb.add_argument("--trace", type=int, choices=TRACES, default=TRACES[0])
    verb.set_defaults(act=_marker, driver=SiglentModulation)
    verb = verbs.add_parser(
        "modulation-status", help="print the modulation analyzer's settings read back"
    )
    verb.set_defaults(act=_status, driver=SiglentModulation)
