"""Siglent SSA3000X Plus spectrum analyzers, 9 kHz to 1.5, 2.1, 3.2 or
7.5 GHz, by SCPI: the spectrum analyzer mode.

    siglent_ssa3000x [--config FILE] [--resource RESOURCE] identify
    siglent_ssa3000x ... errors
    siglent_ssa3000x ... status
    siglent_ssa3000x ... preset
    siglent_ssa3000x ... preamp on|off
    siglent_ssa3000x ... sweep|peak|marker|trace ...
    siglent_ssa3000x ... tracking-generator|power-offset ...
    siglent_ssa3000x ... store-thru|normalize ...
    siglent_ssa3000x ... measure-phase-noise|plot-phase-noise ...
    siglent_ssa3000x ... measure-floor|measure-danl|plot-danl ...

The command's analyzer is `--resource`, by default the settings'
(ee_instruments.config, table `siglent_ssa3000x`): its LAN port by VXI-11
(`TCPIP::<host>::INSTR`) or its socket (`TCPIP::<host>::5025::SOCKET`;
user manual UG0703P_E02E, 9.2.2, p. 160).  `identify` prints the `*IDN?`
answer, `errors` the errors of the event status register, `status` the
settings read back and `preset` resets; the rest are the spectrum
analyzers' core verbs, and those of their tracking generators and of
normalization (spectrum_analyzer_cli), and the noise verbs (noise_cli).

Commands are from the programming guide, PG0703P_E02B: chapter 3, the
commands common to all modes, and chapter 4, "Spectrum Analyzer".  Nothing
is sent that it does not give, each mnemonic in its long form.  The limits
are the data sheet's, DS0703P_E04H (`MODELS`): the class has the widest
model's, and an analyzer opened those of the model its `*IDN?` answer
names (its second field, as "SSA3021X Plus"), or the widest's still, with
a warning logged, for a model not in the table.  The guide's own ranges
are one model's (3.2 GHz).

# Errors and waiting

The guide has no query for the error queue (no `SYSTem:ERRor?`), so none
is sent.  `errors()` reads the standard event status register (`*ESR?`,
p. 14, which clears it) and names its error bits: query, device
dependent, execution and command error.  Which command was refused it
does not say.  A setter sends its commands, waits and raises `ScpiError`
if a bit is set; nothing is read back.

`wait()` asks `*OPC?` (p. 14) until it answers 1, `TIMEOUT_S` at most, a
`POLL_S` between: the guide says both that the query holds its answer
until the processing is done and that it "returns a 1 if the last
processing is complete", so an answer of 0 is taken for not yet.

# Sweeps

`set_sweep()` sends the frequencies (4.1), the attenuation (4.2: its
coupling off, `:POWer:ATTenuation:AUTO OFF`, then the value; or its
coupling on), the reference level with its unit (`... 0.0 DBM`), each
bandwidth (4.5) and the sweep time (4.3) likewise, and trace 1's detector
(4.6).  The preamplifier, the sweep mode (swept or FFT), the trace's mode
and the averaging are left as they are; `status()` reads them.

`set_preamplifier()` turns the internal preamplifier on or off
(`:POWer:GAIN`, p. 31; off after a preset): 20 dB, nominal, in the input's
path (data sheet, p. 9; user manual, 2.1.3.3, p. 23).  The highest
reference level is tied to it and to the attenuation: Ref <= ATT - PA -
20 dBm, PA the preamplifier's 20 dB (user manual, 2.1.3.1, p. 22).  An
SSA3021X Plus held to exactly that, and set a higher level asked for to
the highest, with no error: at 0 dB of attenuation, -20 dBm, and -40 with
the preamplifier on.  So `set_sweep()` reads the preamplifier and refuses
a reference level above the highest at the attenuation asked for, or, the
attenuation left coupled, at the model's most (`check_reference_level()`);
`check_sweep()`, with nothing to read, refuses what is too high with the
preamplifier off.

Turning the preamplifier on is not refused, and changes what no longer
fits, with no error: with the attenuation set, the analyzer lowered the
reference level (at 0 dB, -20 dBm became -40); with it coupled, it raised
the attenuation (20 to 40 dB at a reference level of 0 dBm) and kept the
level, and turning it off put the attenuation back.  The data sheet gives
the measurement range, the maximum average power (30 dBm) and the damage
level (33 dBm) with the preamplifier off (p. 9), and none with it on.

`take_sweep()` turns continuous sweep off (`:INITiate:CONTinuous OFF`,
p. 38), starts a sweep (`:INITiate:IMMediate`, p. 37) and waits for it by
`*OPC?`, which the guide gives for "a sweep execution" (p. 14); the
analyzer stays in single sweep.  A single sweep is as many sweeps as
`:SWEep:COUNt` says (p. 37), so the wait is by default the sweep time by
that count, and `TIMEOUT_S`.  An SSA3021X Plus answered a sweep time of 0 s
in a narrow span, taken for an FFT sweep's; the wait is then by what a swept
one would take (`swept_time_s()`), the automatic sweep mode choosing the
shorter (user manual, 2.2.4.4, p. 34).  A sweep not done in time raises
`TimeoutError`, after a device clear.

`trace()` asks for ASCII (`:FORMat ASCii`, p. 44) and reads trace 1
(`:TRACe:DATA? 1`): numbers between commas, of which the guide says only
"String"; one comma after the last is passed over.  It raises ValueError
unless there are `TRACE_POINTS` of them, the data sheet's 751 display
points (p. 9): the guide has no query for the points of a sweep in this
mode.

# Markers

All by marker 1, on trace 1 (4.7).  `find_peak()` turns it on as a normal
marker with a frequency readout, selects the search for the maximum
(`:CALCulate:MARKer:PEAK:SEARch:MODE MAXimum`) and searches
(`:CALCulate:MARKer1:MAXimum`, p. 56); the analyzer's peak threshold and
excursion are left as they are.  `read_marker()` places it
(`:CALCulate:MARKer1:X`, p. 51).  An SSA3021X Plus set the execution error
bit of `*ESR?` whenever that command gave the frequency the marker
already had, and took the value all the same; so the marker's frequency
is read first, and the command is not sent for one within half a trace
point of it, which is the same trace point.

`read_noise_marker()` turns the noise function on
(`:CALCulate:MARKer1:FUNCtion NOISe`, p. 58), takes a sweep, reads the
marker, and turns the function off: the noise at the marker in 1 Hz,
corrected by the analyzer for the average type (user manual, 2.3.3.2,
p. 45).  On an SSA3021X Plus the function switched trace 1's detector to
average and turning it off did not switch it back, and in single sweep the
reading right after turning it on was of the trace taken before; so the
detector is read first and set again after, and the reading is of a sweep
taken with the function on.  Unlike the 8560E's, then, it is not of the
trace the last sweep left, and the analyzer is left in single sweep.
One reading is of one sweep, and scatters as one trace point of noise
does: ten in a row at 100 MHz, the bandwidths coupled, lay from -140.7 to
-158.3 dBm/Hz with the preamplifier off and from -161.2 to -170.9 with it
on.  A narrow video bandwidth steadies it: eight in a row, the
preamplifier off and the resolution bandwidth 100 kHz, lay within 1.1 dB
at a video bandwidth of 1 kHz, `sweep --vbw 1000`.

`noise_marker.average()` averages several in dB, which is right for the
average type log power, the preset's, for which the analyzer adds 2.5 dB;
for power it adds 0 and for voltage 1.05 dB (user manual, 2.3.3.2, p. 45),
and a mean in dB is then low.

Amplitudes are taken to be in the unit `:UNIT:POWer?` answers, though the
guide gives dBm for each answer; with normalization on
(`:CALCulate:NTData?`) a trace and a marker are in dB (user manual,
2.2.7, p. 37).

# The tracking generator

From 4.10, "TG Subsystem" (pp. 85 to 88).  `set_tracking_generator()` is
`:OUTPut ON` or `OFF`, `set_tracking_generator_level()` `:SOURce:POWer`,
-20 to 0 dBm, and from -40 on the SSA3075X Plus (data sheet, p. 12), and
`tracking_generator()` reads both.  `set_tracking_generator_offset()` is
`:SOURce:CORRection:OFFSet`, -200 to 200 dB.  `store_thru()` saves trace A
as the reference trace (`:TRACe:COPY:REF`), taking no sweep, where the
`store-thru` verb takes one after; `set_normalization()` is
`:CALCulate:NTData`, and `set_normalized_reference()` its level
(`...:Y:NRLevel`, -200 to 200 dB) and its position, a whole percent of the
display from the bottom (`...:Y:NRPosition`, 0 to 100).  Whether the
reference trace is shown (`:DISPlay:WINDow:NTTRace`) is left as it is.

On an SSA3021X Plus in single sweep, turning normalization on or off left
the trace held as it was: a marker read the trace not normalized, with
normalization on, until the next sweep, and the normalized one after it
was turned off, while the unit followed at once.  `set_normalization()`
takes no sweep; the `normalize` verb takes one where it changes the state or
the reference, leaving the analyzer in single sweep, and the trace and its
unit then agree.  A marker read a trace 10 dB above the reference level
right, so `normalized_trace_at_limit()` is always False.  The level
`:SOURce:POWer?` answers has the offset added.  A preset turns the output
and normalization off and sets the level to -20 dBm and the offset to 0.

The data sheet has the tracking generator standard on every model (p. 2),
while the guide lists `TG` among the options a license enables
(`:SYSTem:LKEY`, p. 20) and `:SYSTem:OPTions?` lists (p. 21).  An SSA3021X
Plus whose `:SYSTem:OPTions?` listed no `TG` answered `:OUTPut?` and
`:SOURce:POWer?` all the same, so the options are not asked:
`has_tracking_generator()` is whether the model is one of `MODELS`.

# The analyzer's noise

The noise verbs (noise_cli) take `own_noise()`, a model's noise as specified,
the preamplifier off, as a reset leaves it (data sheet):

- the noise sidebands at 10 kHz, 100 kHz and 1 MHz from a carrier of 1 GHz
  (p. 9), none nearer or farther, and nothing of how they change with the
  carrier's frequency: they are taken for any;
- the displayed average noise from 100 kHz, 0 dB, in 1 Hz (p. 10), not the
  typical figures.  How it is averaged is not said: taken for an average on
  the log display, 2.5 dB low;
- the resolution filters, Gaussian-like, 60 dB to 3 dB under 4.8 to 1 (p. 8):
  taken for Gaussian, 4.5 to 1, whose noise bandwidth is 1.064 times the
  3 dB one.  The noise marker takes off the resolution bandwidth itself
  (user manual, 2.3.3.2, p. 45), so it reads 0.27 dB above `phase_noise`'s
  figure for the same noise.

By that formula the marker reads one trace point
(`AnalyzerNoise.noise_marker_points`), so a `measure-danl` reading scatters
as one does.  Whether the video bandwidth, a tenth of the resolution
bandwidth, smooths a trace is not known, so each decade is swept 8 times.
The display is ten divisions (user manual, 8.2.6, p. 141); whether a trace
point below the bottom is held there is not said, and one at or below it is
taken for a bound.  The step between a trace's levels is not said either.

With 20 dB between the attenuation and the highest reference level, a
carrier is held to -20 dBm at the mixer (`phase_noise.max_mixer_dBm()`),
where the 8560E's is to -10.

`reset()` is `*RST` (p. 14), the factory's settings.  What `preset()`,
`:SYSTem:PRESet` (p. 19), sets depends on the preset type set at the front
panel.

# What the documents leave open

- The reference level: -100 to 30 dBm (guide, p. 30), -200 to 30, and 20
  on the SSA3015X Plus (data sheet, p. 9).
- The attenuation: 0 to 51 dB (guide, p. 30), 0 to 50, and 30 on the
  SSA3015X Plus (data sheet, p. 9), 0 to 31 (user manual, p. 23).
- The video bandwidth: to 1 MHz (guide, p. 41), to 3 MHz, and 10 MHz on
  the SSA3075X Plus (data sheet, p. 8).
- The sweep time: from 450 us (guide, p. 36), 900 us (user manual,
  p. 32), 1 ms (data sheet, p. 8).  The data sheet gives one range, taken
  for zero span too.
- The lowest frequency: the guide takes a start of 0 Hz (p. 26); the data
  sheet specifies from 9 kHz.
- The normal detector is `NORMAL` in the guide (p. 46), the others in
  mixed case; `NORMal` is sent, and either form of answer taken.
- No command reads the screen: `:MMEMory:STORe` (p. 22) saves a picture
  in the analyzer's own memory, and nothing fetches it.  So no screenshot.

Left out: the vector network analyzer, distance
to fault, modulation analysis, the real-time and EMI modes, limit lines
and the measurements of 4.9.  The SSA3000X-R and the SVA1000X share the
guide; their limits are not in `MODELS`.

# Testing

.. include:: ../../docs/testing/siglent_ssa3000x.md
   :start-line: 2
"""

import argparse
import logging
import math
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Self, TypeVar

from ee_instruments import cli, common_cli, noise_cli, spectrum_analyzer_cli
from ee_instruments.idn import parse_idn
from ee_instruments.phase_noise import AnalyzerNoise, Filter, Sideband
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INT,
    SYSTEM_PRESET,
    Codec,
    Parameter,
    PresetInstrument,
    in_unit,
    keyword,
    on_off,
)
from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    CenterSpan,
    Detector,
    MarkerState,
    Normalization,
    SpectrumAnalyzer,
    Sweep,
    SweepState,
    Trace,
    TrackingGeneratorState,
)
from ee_instruments.units import SI_EPILOG, arguments

logger = logging.getLogger(__name__)

# A setting's value.
T = TypeVar("T")

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "siglent_ssa3000x"

# The points of a trace (data sheet, p. 9, "Number of display points").
TRACE_POINTS = 751
# What separates the points in the trace's answer.
SEPARATOR = ","
# How long wait() sleeps between two *OPC? that answered not yet.
POLL_S = 0.1
# What *OPC? answers once the processing is complete.
COMPLETE = 1
# The marker and the trace everything here is by.
MARKER = ":CALCulate:MARKer1"
TRACE_NUMBER = 1

# The error bits of the standard event status register (IEEE 488.2; the
# guide names them at *ESE, p. 14), each with what errors() calls it.
EVENT_ERRORS = {
    2: "query error",
    3: "device dependent error",
    4: "execution error",
    5: "command error",
}


@dataclass(frozen=True, kw_only=True)
class Limits:
    """What a model can be set to (data sheet DS0703P_E04H, pp. 8 and 9)."""

    # Lowest and highest frequency, Hz: specified from 9 kHz, and the
    # guide takes a start of 0 Hz.
    frequency_range_hz: tuple[float, float]
    # Lowest and highest reference level, dBm.
    reference_level_range_dBm: tuple[float, float]
    # The input attenuator's steps, dB.
    attenuations_dB: tuple[int, ...]
    # The bandwidths there are, Hz, in a 1-3-10 sequence.
    resolution_bandwidths_hz: tuple[float, ...]
    video_bandwidths_hz: tuple[float, ...]
    # Shortest and longest sweep time, seconds.
    sweep_time_range_s: tuple[float, float]
    # Lowest and highest level of the tracking generator, dBm (p. 12).
    tracking_generator_level_range_dBm: tuple[float, float] = (-20.0, 0.0)

    def within(self, other: "Limits") -> bool:
        """Whether everything these allow, `other` allows too."""
        return all(
            theirs[0] <= ours[0] and ours[1] <= theirs[1]
            for ours, theirs in (
                (self.frequency_range_hz, other.frequency_range_hz),
                (self.reference_level_range_dBm, other.reference_level_range_dBm),
                (self.sweep_time_range_s, other.sweep_time_range_s),
                (
                    self.tracking_generator_level_range_dBm,
                    other.tracking_generator_level_range_dBm,
                ),
            )
        ) and all(
            set(ours) <= set(theirs)
            for ours, theirs in (
                (self.attenuations_dB, other.attenuations_dB),
                (self.resolution_bandwidths_hz, other.resolution_bandwidths_hz),
                (self.video_bandwidths_hz, other.video_bandwidths_hz),
            )
        )


def _sequence(decades: int, *, last: float | None = None) -> tuple[float, ...]:
    """A 1-3-10 sequence from 1 Hz over `decades` decades, its last value
    10 to their power, or `last` after that."""
    values = [m * 10.0**e for e in range(decades) for m in (1, 3)]
    return (*values, 10.0**decades, *(() if last is None else (last,)))


# 1 Hz to 1 MHz, and to 3 MHz.
_TO_1_MHZ = _sequence(6)
_TO_3_MHZ = _sequence(6, last=3e6)
_TO_10_MHZ = (*_TO_3_MHZ, 10e6)

# Each model's limits, by the model field of its *IDN? answer.
MODELS = {
    "SSA3015X Plus": Limits(
        frequency_range_hz=(0.0, 1.5e9),
        reference_level_range_dBm=(-200.0, 20.0),
        attenuations_dB=tuple(range(31)),
        resolution_bandwidths_hz=_TO_1_MHZ,
        video_bandwidths_hz=_TO_3_MHZ,
        sweep_time_range_s=(1e-3, 1500.0),
    ),
    "SSA3021X Plus": Limits(
        frequency_range_hz=(0.0, 2.1e9),
        reference_level_range_dBm=(-200.0, 30.0),
        attenuations_dB=tuple(range(51)),
        resolution_bandwidths_hz=_TO_1_MHZ,
        video_bandwidths_hz=_TO_3_MHZ,
        sweep_time_range_s=(1e-3, 2100.0),
    ),
    "SSA3032X Plus": Limits(
        frequency_range_hz=(0.0, 3.2e9),
        reference_level_range_dBm=(-200.0, 30.0),
        attenuations_dB=tuple(range(51)),
        resolution_bandwidths_hz=_TO_1_MHZ,
        video_bandwidths_hz=_TO_3_MHZ,
        sweep_time_range_s=(1e-3, 3200.0),
    ),
    "SSA3075X Plus": Limits(
        frequency_range_hz=(0.0, 7.5e9),
        reference_level_range_dBm=(-200.0, 30.0),
        attenuations_dB=tuple(range(51)),
        resolution_bandwidths_hz=_TO_3_MHZ,
        video_bandwidths_hz=_TO_10_MHZ,
        sweep_time_range_s=(1e-3, 7500.0),
        tracking_generator_level_range_dBm=(-40.0, 0.0),
    ),
}
# The model whose limits take in every other's: the class's, and those of
# an analyzer not yet opened.
WIDEST_MODEL = "SSA3075X Plus"


@dataclass(frozen=True, kw_only=True)
class NoiseSpecification:
    """A model's own noise as specified, the preamplifier off."""

    # At carriers of SIDEBAND_REFERENCE_HZ, by rising offset (p. 9).
    sidebands: tuple[Sideband, ...]
    # With no attenuation, in 1 Hz, as (least frequency in Hz, dBm), the
    # highest frequency first (p. 10).
    displayed_dBm: tuple[tuple[float, float], ...]


def _sidebands(
    at_10_khz: float, at_100_khz: float, at_1_mhz: float
) -> tuple[Sideband, ...]:
    return tuple(
        Sideband(offset_hz=offset_hz, noise_dBc_Hz=noise)
        for offset_hz, noise in (
            (10e3, at_10_khz),
            (100e3, at_100_khz),
            (1e6, at_1_mhz),
        )
    )


_NOISE_TO_3_2_GHZ = NoiseSpecification(
    sidebands=_sidebands(-95.0, -96.0, -115.0),
    displayed_dBm=(
        (1.5e9, -126.0),
        (200e6, -135.0),
        (10e6, -137.0),
        (1e6, -132.0),
        (100e3, -107.0),
    ),
)
# Each of MODELS' noise.
MODEL_NOISE = {
    "SSA3015X Plus": NoiseSpecification(
        sidebands=_sidebands(-95.0, -96.0, -115.0),
        displayed_dBm=(
            (200e6, -121.0),
            (10e6, -128.0),
            (1e6, -124.0),
            (100e3, -100.0),
        ),
    ),
    "SSA3021X Plus": _NOISE_TO_3_2_GHZ,
    "SSA3032X Plus": _NOISE_TO_3_2_GHZ,
    "SSA3075X Plus": NoiseSpecification(
        sidebands=_sidebands(-96.0, -95.0, -112.0),
        displayed_dBm=(
            (6.5e9, -131.0),
            (5e9, -136.0),
            (3.2e9, -137.0),
            (1.5e9, -140.0),
            (10e6, -142.0),
            (1e6, -122.0),
            (100e3, -105.0),
        ),
    ),
}
SIDEBAND_REFERENCE_HZ = 1e9
DISPLAYED_NOISE_BANDWIDTH_HZ = 1.0
# A Gaussian filter's noise bandwidth over its 3 dB bandwidth.
NOISE_BANDWIDTH_FACTOR = math.sqrt(math.pi / (4 * math.log(2)))
# The log display after a reset: ten divisions (user manual, 8.2.6, p. 141)
# of 10 dB (guide, p. 32).
DIVISION_DB_PRESET = 10.0
DISPLAY_RANGE_DB = 10 * DIVISION_DB_PRESET
# The step between a trace's levels, dB, which no document gives.
TRACE_STEP_DB = 0.0
# The trace points the noise marker reads (user manual, 2.3.3.2, p. 45).
NOISE_MARKER_POINTS = 1
# A swept sweep's time, by the span over the resolution bandwidth and the
# lesser bandwidth: the usual figure for a Gaussian filter.
SWEEP_TIME_FACTOR = 2.5


class TraceDetector(StrEnum):
    """A trace's detector, as SCPI names it (guide, p. 46)."""

    NEGATIVE = "NEGative"
    POSITIVE = "POSitive"
    SAMPLE = "SAMPle"
    AVERAGE = "AVERage"
    # NORMAL in the guide; in this form an answer of NORM is taken too.
    NORMAL = "NORMal"
    QUASI_PEAK = "QUASi"


class TraceMode(StrEnum):
    """What a trace does with each sweep, as SCPI names it (guide, p. 43)."""

    WRITE = "WRITe"
    MAX_HOLD = "MAXHold"
    MIN_HOLD = "MINHold"
    VIEW = "VIEW"
    BLANK = "BLANk"
    AVERAGE = "AVERage"


class AverageType(StrEnum):
    """What is averaged, as SCPI names it (guide, p. 47)."""

    LOG_POWER = "LOGPower"
    POWER = "POWer"
    VOLTAGE = "VOLTage"


class PowerUnit(StrEnum):
    """The amplitude unit, as SCPI names it (guide, p. 32)."""

    DBM = "DBM"
    DBMV = "DBMV"
    DBUV = "DBUV"
    DBUA = "DBUA"
    VOLT = "V"
    WATT = "W"


# Each detector of a Sweep, as the analyzer names it.
DETECTORS = {
    Detector.NORMAL: TraceDetector.NORMAL,
    Detector.POSITIVE_PEAK: TraceDetector.POSITIVE,
    Detector.NEGATIVE_PEAK: TraceDetector.NEGATIVE,
    Detector.SAMPLE: TraceDetector.SAMPLE,
    Detector.AVERAGE: TraceDetector.AVERAGE,
    Detector.QUASI_PEAK: TraceDetector.QUASI_PEAK,
}
# Each amplitude unit the analyzer names.
AMPLITUDE_UNITS = {
    PowerUnit.DBM: AmplitudeUnit.DBM,
    PowerUnit.DBMV: AmplitudeUnit.DBMV,
    PowerUnit.DBUV: AmplitudeUnit.DBUV,
    PowerUnit.DBUA: AmplitudeUnit.DBUA,
    PowerUnit.VOLT: AmplitudeUnit.VOLT,
    PowerUnit.WATT: AmplitudeUnit.WATT,
}


def _format_whole(value: float) -> str:
    """A whole number without a decimal point."""
    if not float(value).is_integer():
        raise ValueError(f"not a whole number: {value!r}")
    return INT.format(int(value))


HERTZ = in_unit(" Hz")
# 4.1, pp. 26 to 28.
CENTER_HZ = Parameter(header=":FREQuency:CENTer", codec=HERTZ)
SPAN_HZ = Parameter(header=":FREQuency:SPAN", codec=HERTZ)
START_HZ = Parameter(header=":FREQuency:STARt", codec=HERTZ)
STOP_HZ = Parameter(header=":FREQuency:STOP", codec=HERTZ)
# 4.2, pp. 30 to 32.  The level is sent in dBm, whatever the unit.
REFERENCE_LEVEL = Parameter(
    header=":DISPlay:WINDow:TRACe:Y:RLEVel", codec=in_unit(" DBM")
)
ATTENUATION_DB = Parameter(header=":POWer:ATTenuation", codec=INT)
ATTENUATION_AUTO = Parameter(header=":POWer:ATTenuation:AUTO", codec=BOOL)
PREAMPLIFIER = Parameter(header=":POWer:GAIN", codec=BOOL)
POWER_UNIT = Parameter(header=":UNIT:POWer", codec=keyword(PowerUnit))
# The log display's dB a division.
DIVISION_DB = Parameter(
    header=":DISPlay:WINDow:TRACe:Y:PDIVision", codec=in_unit(" dB")
)
# 4.3, pp. 36 to 38.
SWEEP_TIME_S = Parameter(header=":SWEep:TIME", codec=in_unit(" s"))
SWEEP_TIME_AUTO = Parameter(header=":SWEep:TIME:AUTO", codec=BOOL)
# The sweeps of a single sweep.
SWEEP_COUNT = Parameter(header=":SWEep:COUNt", codec=INT)
CONTINUOUS = Parameter(header=":INITiate:CONTinuous", codec=BOOL)
INITIATE = ":INITiate:IMMediate"
# 4.5, p. 41.
RESOLUTION_BANDWIDTH_HZ = Parameter(header=":BWIDth", codec=HERTZ)
RESOLUTION_BANDWIDTH_AUTO = Parameter(header=":BWIDth:AUTO", codec=BOOL)
VIDEO_BANDWIDTH_HZ = Parameter(header=":BWIDth:VIDeo", codec=HERTZ)
VIDEO_BANDWIDTH_AUTO = Parameter(header=":BWIDth:VIDeo:AUTO", codec=BOOL)
# 4.6, pp. 43 to 47.
TRACE_MODE = Parameter(header=f":TRACe{TRACE_NUMBER}:MODE", codec=keyword(TraceMode))
TRACE_FORMAT_ASCII = ":FORMat ASCii"
TRACE_DATA = f":TRACe:DATA? {TRACE_NUMBER}"
DETECTOR = Parameter(
    header=f":DETector:TRACe{TRACE_NUMBER}", codec=keyword(TraceDetector)
)
AVERAGE_TYPE = Parameter(header=":AVERage:TYPE", codec=keyword(AverageType))
AVERAGE_COUNT = Parameter(header=f":AVERage:TRACe{TRACE_NUMBER}:COUNt", codec=INT)
# 4.7, pp. 49 to 59.
MARKER_ON = f"{MARKER}:STATe {on_off(True)}"
MARKER_NORMAL = f"{MARKER}:MODE POSition"
MARKER_TRACE = f"{MARKER}:TRACe {TRACE_NUMBER}"
MARKER_READS_FREQUENCY = f"{MARKER}:X:READout FREQuency"
MARKER_NOISE_ON = f"{MARKER}:FUNCtion NOISe"
MARKER_FUNCTION_OFF = f"{MARKER}:FUNCtion OFF"
SEARCH_MAXIMUM = ":CALCulate:MARKer:PEAK:SEARch:MODE MAXimum"
PEAK_SEARCH = f"{MARKER}:MAXimum"
MARKER_HZ = Parameter(header=f"{MARKER}:X", codec=HERTZ)
MARKER_AMPLITUDE = f"{MARKER}:Y?"
# 4.10, pp. 85 to 88: the tracking generator and the normalization.
SOURCE_ON = Parameter(header=":OUTPut", codec=BOOL)
SOURCE_POWER_DBM = Parameter(header=":SOURce:POWer", codec=FLOAT)
SOURCE_OFFSET_DB = Parameter(header=":SOURce:CORRection:OFFSet", codec=FLOAT)
NORMALIZE = Parameter(header=":CALCulate:NTData", codec=BOOL)
STORE_THRU = ":TRACe:COPY:REF"
NORMALIZED_REFERENCE_LEVEL_DB = Parameter(
    header=":DISPlay:WINDow:TRACe:Y:NRLevel", codec=FLOAT
)
# A whole percent of the display, from the bottom.
NORMALIZED_REFERENCE_POSITION = Parameter(
    header=":DISPlay:WINDow:TRACe:Y:NRPosition", codec=Codec(_format_whole, float)
)
# 3.1, p. 14.
EVENT_STATUS = "*ESR?"
OPERATION_COMPLETE = "*OPC?"

# What puts marker 1 on trace 1 as a normal marker reading frequency.
_MARKER_SETUP = (
    MARKER_ON,
    MARKER_NORMAL,
    MARKER_TRACE,
    MARKER_FUNCTION_OFF,
    MARKER_READS_FREQUENCY,
)


@dataclass(frozen=True, kw_only=True)
class Settings:
    """What the analyzer has, the sweep and what a Sweep does not set."""

    sweep: SweepState
    # Whether each is coupled to the other settings.
    attenuation_auto: bool
    resolution_bandwidth_auto: bool
    video_bandwidth_auto: bool
    sweep_time_auto: bool
    preamplifier: bool
    # The log display's dB a division.
    division_dB: float
    continuous: bool
    # The sweeps of a single sweep.
    sweep_count: int
    trace_mode: TraceMode
    average_type: AverageType
    # The sweeps an averaged trace combines.
    average_count: int


def _coupled(value: Parameter[T], auto: Parameter[bool], given: T | None) -> list[str]:
    """A setting coupled to the others for no value; for one, uncoupled
    and then set: the guide does not say that a value uncouples it."""
    if given is None:
        return [auto.command(True)]
    return [auto.command(False), value.command(given)]


def commands(sweep: Sweep) -> list[str]:
    """What sets a sweep: the center before the span, the attenuation
    before the reference level, whose highest depends on it, and each
    coupled setting after those it is coupled to."""
    frequency = sweep.frequency
    if isinstance(frequency, CenterSpan):
        sent = [
            CENTER_HZ.command(frequency.center_hz),
            SPAN_HZ.command(frequency.span_hz),
        ]
    else:
        sent = [
            START_HZ.command(frequency.start_hz),
            STOP_HZ.command(frequency.stop_hz),
        ]
    return [
        *sent,
        *_coupled(ATTENUATION_DB, ATTENUATION_AUTO, sweep.attenuation_dB),
        REFERENCE_LEVEL.command(sweep.reference_level_dBm),
        *_coupled(
            RESOLUTION_BANDWIDTH_HZ,
            RESOLUTION_BANDWIDTH_AUTO,
            sweep.resolution_bandwidth_hz,
        ),
        *_coupled(VIDEO_BANDWIDTH_HZ, VIDEO_BANDWIDTH_AUTO, sweep.video_bandwidth_hz),
        *_coupled(SWEEP_TIME_S, SWEEP_TIME_AUTO, sweep.sweep_time_s),
        DETECTOR.command(DETECTORS[sweep.detector]),
        *(
            []
            if sweep.division_dB is None
            else [DIVISION_DB.command(sweep.division_dB)]
        ),
    ]


def parse_trace(answer: str) -> tuple[float, ...]:
    """The points of a trace's answer, a comma after the last passed over.
    Raises ValueError for what is no number, and unless there are
    TRACE_POINTS of them."""
    points = tuple(
        float(point)
        for point in answer.strip().removesuffix(SEPARATOR).split(SEPARATOR)
    )
    if len(points) != TRACE_POINTS:
        raise ValueError(f"{len(points)} points, not {TRACE_POINTS}")
    return points


def swept_time_s(
    *, span_hz: float, resolution_bandwidth_hz: float, video_bandwidth_hz: float
) -> float:
    """About what a swept sweep takes, its time coupled."""
    slower_hz = min(resolution_bandwidth_hz, video_bandwidth_hz)
    return SWEEP_TIME_FACTOR * span_hz / (resolution_bandwidth_hz * slower_hz)


def own_noise(model: str) -> AnalyzerNoise:
    """A model's noise as specified, the preamplifier off.  Raises
    ValueError for one not in MODEL_NOISE."""
    specified = MODEL_NOISE.get(model)
    if specified is None:
        raise ValueError(f"no noise known of {model!r}: not {', '.join(MODEL_NOISE)}")
    return AnalyzerNoise(
        noise_bandwidth_factors=((0.0, NOISE_BANDWIDTH_FACTOR),),
        filters=((0.0, Filter(poles=None, smoothed=False)),),
        sidebands=specified.sidebands,
        sideband_reference_hz=SIDEBAND_REFERENCE_HZ,
        displayed_noise_dBm=specified.displayed_dBm,
        displayed_noise_bandwidth_hz=DISPLAYED_NOISE_BANDWIDTH_HZ,
        display_range_dB=DISPLAY_RANGE_DB,
        division_dB=DIVISION_DB_PRESET,
        trace_step_dB=TRACE_STEP_DB,
        noise_marker_points=NOISE_MARKER_POINTS,
    )


class SiglentSSA3000X(PresetInstrument, SpectrumAnalyzer):
    # The widest model's, until open() finds which model it is.
    FREQUENCY_RANGE_HZ = MODELS[WIDEST_MODEL].frequency_range_hz
    # Data sheet, p. 8; the guide's SPAN takes 0 Hz and from 100 Hz.
    MIN_SPAN_HZ = 100.0
    REFERENCE_LEVEL_RANGE_DBM = MODELS[WIDEST_MODEL].reference_level_range_dBm
    DETECTORS = tuple(DETECTORS)
    ATTENUATIONS_DB = MODELS[WIDEST_MODEL].attenuations_dB
    RESOLUTION_BANDWIDTHS_HZ = MODELS[WIDEST_MODEL].resolution_bandwidths_hz
    VIDEO_BANDWIDTHS_HZ = MODELS[WIDEST_MODEL].video_bandwidths_hz
    # PDIVision takes 1 to 10 dB (guide, p. 32).
    DIVISIONS_DB = tuple(range(1, 11))
    SWEEP_TIME_RANGE_S = MODELS[WIDEST_MODEL].sweep_time_range_s
    ZERO_SPAN_SWEEP_TIME_RANGE_S = MODELS[WIDEST_MODEL].sweep_time_range_s
    TRACKING_GENERATOR_LEVEL_RANGE_DBM = MODELS[
        WIDEST_MODEL
    ].tracking_generator_level_range_dBm
    # What :SOURce:CORRection:OFFSet and NRLevel take (guide, pp. 86 and 87).
    TRACKING_GENERATOR_OFFSET_RANGE_DB = (-200.0, 200.0)
    NORMALIZED_REFERENCE_LEVEL_RANGE_DB = (-200.0, 200.0)
    NORMALIZED_REFERENCE_POSITION_RANGE = (0.0, 100.0)
    NORMALIZED_REFERENCE_POSITION_UNIT = "percent"
    # The marker reads the old trace until a sweep with the function on.
    NOISE_MARKER_SWEEPS = True

    # The highest reference level over the attenuation, dB, with the
    # preamplifier off, and the preamplifier's gain, which lowers it
    # (user manual, 2.1.3.1, p. 22: Ref <= ATT - PA - 20 dBm).  An
    # SSA3021X Plus set a higher level asked for to this one, with no
    # error.
    MAX_REFERENCE_OVER_ATTENUATION_DB = -20.0
    PREAMPLIFIER_DB = 20.0

    # The model field of the *IDN? answer; None until opened.
    model: str | None = None

    def open(self) -> Self:
        """As ScpiInstrument's, then the limits of the model `*IDN?` names;
        a model not in MODELS is logged and keeps the widest's."""
        super().open()
        with self._closed_on_failure():
            self.model = parse_idn(self.identity()).model
            limits = MODELS.get(self.model)
            if limits is None:
                logger.warning(
                    "%s: model %r is not one of %s; its limits taken for the %s's",
                    self.resource_name,
                    self.model,
                    ", ".join(MODELS),
                    WIDEST_MODEL,
                )
            else:
                self._limit(limits)
        return self

    def _limit(self, limits: Limits) -> None:
        self.FREQUENCY_RANGE_HZ = limits.frequency_range_hz
        self.REFERENCE_LEVEL_RANGE_DBM = limits.reference_level_range_dBm
        self.ATTENUATIONS_DB = limits.attenuations_dB
        self.RESOLUTION_BANDWIDTHS_HZ = limits.resolution_bandwidths_hz
        self.VIDEO_BANDWIDTHS_HZ = limits.video_bandwidths_hz
        self.SWEEP_TIME_RANGE_S = limits.sweep_time_range_s
        self.ZERO_SPAN_SWEEP_TIME_RANGE_S = limits.sweep_time_range_s
        self.TRACKING_GENERATOR_LEVEL_RANGE_DBM = (
            limits.tracking_generator_level_range_dBm
        )

    def max_reference_level_dBm(
        self, attenuation_dB: int | None, *, preamplifier: bool
    ) -> float:
        """The highest reference level at an attenuation, or for None at
        the model's most, which a coupled attenuation can reach."""
        if attenuation_dB is None:
            attenuation_dB = max(self.ATTENUATIONS_DB)
        gain_dB = self.PREAMPLIFIER_DB if preamplifier else 0.0
        return attenuation_dB + self.MAX_REFERENCE_OVER_ATTENUATION_DB - gain_dB

    def check_reference_level(self, sweep: Sweep, *, preamplifier: bool) -> None:
        """Raises ValueError for a reference level above what the sweep's
        attenuation, or with none the model's most, and the preamplifier
        allow, which the analyzer would take and lower."""
        highest = self.max_reference_level_dBm(
            sweep.attenuation_dB, preamplifier=preamplifier
        )
        if sweep.reference_level_dBm > highest:
            attenuation = (
                "the most attenuation"
                if sweep.attenuation_dB is None
                else f"{sweep.attenuation_dB} dB of attenuation"
            )
            raise ValueError(
                f"reference level {sweep.reference_level_dBm:g} dBm above"
                f" {highest:g}, the highest at {attenuation} with the"
                f" preamplifier {on_off(preamplifier).lower()}"
            )

    def check_sweep(self, sweep: Sweep) -> None:
        """As `SpectrumAnalyzer.check_sweep()`, and raises ValueError for a
        reference level above what the attenuation allows with the
        preamplifier off, the most it ever allows."""
        super().check_sweep(sweep)
        self.check_reference_level(sweep, preamplifier=False)

    def set_sweep(self, sweep: Sweep) -> None:
        """As `SpectrumAnalyzer.set_sweep()`; the preamplifier is read
        first, and a reference level above what the attenuation allows
        with it as it is raises ValueError, before anything is set."""
        self.check_sweep(sweep)
        self.check_reference_level(sweep, preamplifier=self.get(PREAMPLIFIER))
        self._set_sweep(sweep)

    def errors(self) -> list[str]:
        """The error bits set in the standard event status register, which
        reading clears: the guide has no query for the error queue.
        Raises ValueError for an answer that is no register."""
        answer = self.query(EVENT_STATUS)
        try:
            register = INT.parse(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {EVENT_STATUS} answered {answer!r}"
            ) from error
        return [
            f"{name} ({EVENT_STATUS} bit {bit})"
            for bit, name in EVENT_ERRORS.items()
            if register & 1 << bit
        ]

    def wait(self) -> None:
        """Until the commands sent so far have finished, TIMEOUT_S at
        most.  Raises TimeoutError."""
        self._wait_within(self.TIMEOUT_S)

    def _wait_within(self, timeout_s: float) -> None:
        """Ask *OPC? until it answers COMPLETE, POLL_S between, each
        answer waited for until `timeout_s` from now.  Raises TimeoutError
        for no answer by then or none that is COMPLETE, and ValueError for
        an answer that is no number."""
        deadline = time.monotonic() + timeout_s
        while True:
            # A timeout of 0 would be VISA's for no timeout at all.
            remaining = max(deadline - time.monotonic(), POLL_S)
            with self._timeout(remaining):
                answer = self.query(OPERATION_COMPLETE)
            try:
                complete = INT.parse(answer) == COMPLETE
            except ValueError as error:
                raise ValueError(
                    f"{self.resource_name}: {OPERATION_COMPLETE} answered {answer!r}"
                ) from error
            if complete:
                return
            if time.monotonic() + POLL_S >= deadline:
                raise TimeoutError(
                    f"{self.resource_name}: {OPERATION_COMPLETE} answered"
                    f" {answer} for {timeout_s:g} s"
                )
            time.sleep(POLL_S)

    def preset(self) -> None:
        """`:SYSTem:PRESet`, the settings of the preset type set at the front
        panel (guide, p. 19), and wait for it."""
        self.write(SYSTEM_PRESET)
        self.wait()
        self.check_errors("preset refused")

    def _set_sweep(self, sweep: Sweep) -> None:
        self.set(*commands(sweep))

    def _unit(self) -> AmplitudeUnit:
        return AMPLITUDE_UNITS[self.get(POWER_UNIT)]

    def _trace_unit(self) -> AmplitudeUnit:
        """What a trace point and a marker are in: the amplitude unit, or
        with normalization on, dB (user manual, 2.2.7, p. 37)."""
        unit = self._unit()
        if self.has_tracking_generator() and self.get(NORMALIZE):
            return AmplitudeUnit.DB
        return unit

    def sweep(self) -> SweepState:
        detectors = {theirs: ours for ours, theirs in DETECTORS.items()}
        return SweepState(
            start_hz=self.get(START_HZ),
            stop_hz=self.get(STOP_HZ),
            reference_level=self.get(REFERENCE_LEVEL),
            unit=self._unit(),
            detector=detectors[self.get(DETECTOR)],
            attenuation_dB=self.get(ATTENUATION_DB),
            resolution_bandwidth_hz=self.get(RESOLUTION_BANDWIDTH_HZ),
            video_bandwidth_hz=self.get(VIDEO_BANDWIDTH_HZ),
            sweep_time_s=self.get(SWEEP_TIME_S),
        )

    def settings(self) -> Settings:
        """The sweep and the rest of what the analyzer has, read back."""
        return Settings(
            sweep=self.sweep(),
            attenuation_auto=self.get(ATTENUATION_AUTO),
            resolution_bandwidth_auto=self.get(RESOLUTION_BANDWIDTH_AUTO),
            video_bandwidth_auto=self.get(VIDEO_BANDWIDTH_AUTO),
            sweep_time_auto=self.get(SWEEP_TIME_AUTO),
            preamplifier=self.get(PREAMPLIFIER),
            division_dB=self.get(DIVISION_DB),
            continuous=self.get(CONTINUOUS),
            sweep_count=self.get(SWEEP_COUNT),
            trace_mode=self.get(TRACE_MODE),
            average_type=self.get(AVERAGE_TYPE),
            average_count=self.get(AVERAGE_COUNT),
        )

    def set_preamplifier(self, *, on: bool) -> None:
        """The internal preamplifier on or off.  Turned on, the analyzer
        lowers a reference level the attenuation set no longer allows, or
        raises a coupled attenuation, with no error."""
        self.set(PREAMPLIFIER.command(on))

    def take_sweep(self, *, timeout_s: float | None = None) -> None:
        """As SpectrumAnalyzer's; the analyzer is left in single sweep.
        By default the wait is the sweep time, or where the analyzer
        answers 0 s `swept_time_s()`, by the sweeps of a single sweep
        (`:SWEep:COUNt`), and TIMEOUT_S.  After a TimeoutError the
        device is cleared.  Raises ScpiError if the event status register
        shows an error."""
        if timeout_s is None:
            sweep_time_s = self.get(SWEEP_TIME_S) or swept_time_s(
                span_hz=self.get(STOP_HZ) - self.get(START_HZ),
                resolution_bandwidth_hz=self.get(RESOLUTION_BANDWIDTH_HZ),
                video_bandwidth_hz=self.get(VIDEO_BANDWIDTH_HZ),
            )
            timeout_s = sweep_time_s * self.get(SWEEP_COUNT) + self.TIMEOUT_S
        self.write(CONTINUOUS.command(False))
        self.write(INITIATE)
        try:
            self._wait_within(timeout_s)
        except TimeoutError:
            self.settle()
            self.clear_errors()
            raise
        self.check_errors("sweep failed")

    def _marker(self) -> MarkerState:
        return MarkerState(
            frequency_hz=self.get(MARKER_HZ),
            amplitude=FLOAT.parse(self.query(MARKER_AMPLITUDE)),
            unit=self._trace_unit(),
        )

    def find_peak(self) -> MarkerState:
        """As SpectrumAnalyzer's, by marker 1 on trace 1.  The search is by
        the analyzer's peak threshold and excursion, left as they are."""
        self.set(*_MARKER_SETUP, SEARCH_MAXIMUM, PEAK_SEARCH)
        return self._marker()

    def _place_marker(self, frequency_hz: float) -> None:
        """Marker 1 on trace 1, as a normal marker, at the trace point
        nearest a frequency.  The analyzer sets the execution error bit for
        `:CALCulate:MARKer1:X` with the frequency the marker has, so the
        marker's is read first, and nothing is sent for one within half a
        trace point of it."""
        self.set(*_MARKER_SETUP)
        span_hz = self.get(STOP_HZ) - self.get(START_HZ)
        half_point_hz = span_hz / (TRACE_POINTS - 1) / 2
        if abs(self.get(MARKER_HZ) - frequency_hz) > half_point_hz:
            self.set(MARKER_HZ.command(frequency_hz))

    def read_marker(self, *, frequency_hz: float) -> MarkerState:
        """As SpectrumAnalyzer's, by marker 1 on trace 1.  Raises
        ValueError, before anything is sent, for a frequency the model has
        not got."""
        self.check_marker(frequency_hz)
        self._place_marker(frequency_hz)
        return self._marker()

    def read_noise_marker(self, *, frequency_hz: float) -> MarkerState:
        """As SpectrumAnalyzer's, but of a sweep it takes itself: the
        marker's noise function is turned on, which selects the average
        detector, a sweep is taken (`take_sweep()`, by its own bound), the
        marker is read, and the function is turned off and the detector
        set back to what it was, whatever fails.  The amplitude is in the
        amplitude unit, in 1 Hz.  Raises as `read_marker()` and
        `take_sweep()` do."""
        self.check_marker(frequency_hz)
        detector = self.get(DETECTOR)
        try:
            self._place_marker(frequency_hz)
            self.set(MARKER_NOISE_ON)
            self.take_sweep()
            return self._marker()
        finally:
            self.set(MARKER_FUNCTION_OFF, DETECTOR.command(detector))

    def trace(self) -> Trace:
        """Trace 1, its 751 points.  Raises ValueError for an answer of
        any other number of points."""
        self.set(TRACE_FORMAT_ASCII)
        answer = self.query(TRACE_DATA)
        try:
            amplitudes = parse_trace(answer)
        except ValueError as error:
            raise ValueError(f"{self.resource_name}: {TRACE_DATA}: {error}") from error
        return Trace(
            start_hz=self.get(START_HZ),
            stop_hz=self.get(STOP_HZ),
            amplitudes=amplitudes,
            unit=self._trace_unit(),
        )

    def has_tracking_generator(self) -> bool:
        """Whether the model is one of MODELS, each of which has one as
        standard (data sheet, p. 2); the options are not asked."""
        return self.model in MODELS

    def _set_tracking_generator(self, on: bool) -> None:
        self.set(SOURCE_ON.command(on))

    def _set_tracking_generator_level(self, level_dBm: float) -> None:
        self.set(SOURCE_POWER_DBM.command(level_dBm))

    def _tracking_generator(self) -> TrackingGeneratorState:
        return TrackingGeneratorState(
            on=self.get(SOURCE_ON), level_dBm=self.get(SOURCE_POWER_DBM)
        )

    def _set_tracking_generator_offset(self, offset_dB: float) -> None:
        self.set(SOURCE_OFFSET_DB.command(offset_dB))

    def _tracking_generator_offset(self) -> float:
        return self.get(SOURCE_OFFSET_DB)

    def check_normalized_reference(
        self, *, level_dB: float | None = None, position: float | None = None
    ) -> None:
        """As SpectrumAnalyzer's, and raises ValueError for a position that
        is not a whole percent."""
        super().check_normalized_reference(level_dB=level_dB, position=position)
        if position is not None:
            _format_whole(position)

    def _store_thru(self) -> None:
        """Trace A saved as the reference trace."""
        self.set(STORE_THRU)

    def _set_normalization(self, on: bool) -> None:
        self.set(NORMALIZE.command(on))

    def _set_normalized_reference(
        self, *, level_dB: float | None, position: float | None
    ) -> None:
        commands = []
        if position is not None:
            commands.append(NORMALIZED_REFERENCE_POSITION.command(position))
        if level_dB is not None:
            commands.append(NORMALIZED_REFERENCE_LEVEL_DB.command(level_dB))
        self.set(*commands)

    def _normalization(self) -> Normalization:
        return Normalization(
            on=self.get(NORMALIZE),
            reference_level_dB=self.get(NORMALIZED_REFERENCE_LEVEL_DB),
            reference_position=self.get(NORMALIZED_REFERENCE_POSITION),
        )


def _on_off(on: bool) -> str:
    return on_off(on).lower()


def _coupling(value: float, unit: str, auto: bool) -> str:
    """A value with whether it is coupled to the other settings."""
    return f"{value:g} {unit} ({'auto' if auto else 'manual'})"


def _name(member: StrEnum) -> str:
    return member.name.lower().replace("_", "-")


def _status(analyzer: SiglentSSA3000X, args: argparse.Namespace) -> None:
    settings = analyzer.settings()
    sweep = settings.sweep
    lines = {
        "start": f"{sweep.start_hz:g} Hz",
        "stop": f"{sweep.stop_hz:g} Hz",
        "center": f"{sweep.center_hz:g} Hz",
        "span": f"{sweep.span_hz:g} Hz",
        "reference level": f"{sweep.reference_level:g} {sweep.unit}",
        "attenuation": _coupling(sweep.attenuation_dB, "dB", settings.attenuation_auto),
        "preamplifier": _on_off(settings.preamplifier),
        "resolution bandwidth": _coupling(
            sweep.resolution_bandwidth_hz, "Hz", settings.resolution_bandwidth_auto
        ),
        "video bandwidth": _coupling(
            sweep.video_bandwidth_hz, "Hz", settings.video_bandwidth_auto
        ),
        "sweep time": _coupling(sweep.sweep_time_s, "s", settings.sweep_time_auto),
        "sweep": "continuous" if settings.continuous else "single",
        "sweep count": str(settings.sweep_count),
        "points": f"{TRACE_POINTS} (the data sheet's; no query reads them)",
        "detector": str(sweep.detector),
        "trace mode": _name(settings.trace_mode),
        "average type": _name(settings.average_type),
        "average count": str(settings.average_count),
        "scale": f"{settings.division_dB:g} dB/div",
        "unit": str(sweep.unit),
    }
    for name, value in lines.items():
        print(f"{name}: {value}")
    spectrum_analyzer_cli.print_tracking_generator(analyzer)
    spectrum_analyzer_cli.print_normalization(analyzer)


def _preamp(analyzer: SiglentSSA3000X, args: argparse.Namespace) -> None:
    analyzer.set_preamplifier(on=cli.ON_OFF[args.state])


def _describe(analyzer: SiglentSSA3000X) -> noise_cli.Described:
    """Raises ValueError for a model whose noise is not known."""
    idn = parse_idn(analyzer.identity())
    own_noise(idn.model)
    return noise_cli.Described(
        identity=idn.model, serial_number=idn.serial, firmware=idn.firmware
    )


NOISE = noise_cli.NoiseInstrument(
    model=SiglentSSA3000X,
    describe=_describe,
    own_noise=lambda identity, serial_number: own_noise(identity),
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A Siglent SSA3000X Plus spectrum analyzer, by SCPI.",
        epilog=SI_EPILOG,
    )
    cli.add_config_argument(parser)
    cli.add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    common_cli.add_verbs(
        verbs,
        errors_help="print the errors the event status register shows, which reading"
        " clears",
        reset_help="the factory's settings (*RST)",
        preset_help="the settings of the preset type set at the front panel"
        " (SYST:PRES)",
    )
    verb = verbs.add_parser(
        "status",
        help="print the settings read back, the tracking generator's and the"
        " normalization's after the sweep's",
    )
    verb.set_defaults(act=_status)
    verb = verbs.add_parser(
        "preamp",
        help="turn the internal preamplifier on or off; on, the analyzer lowers"
        " a reference level above the attenuation less 40 dB, or raises a"
        " coupled attenuation, with no error",
    )
    verb.add_argument("state", choices=cli.ON_OFF)
    verb.set_defaults(act=_preamp)
    spectrum_analyzer_cli.add_verbs(verbs, SiglentSSA3000X)
    spectrum_analyzer_cli.add_tracking_generator(verbs)
    spectrum_analyzer_cli.add_power_offset(verbs)
    spectrum_analyzer_cli.add_normalization(verbs, SiglentSSA3000X)
    noise_cli.add_verbs(verbs, NOISE)
    args = parser.parse_args(arguments(argv))
    # A verb that needs no analyzer opens none.
    offline: Callable[[argparse.Namespace], None] | None = vars(args).get("offline")
    if offline is not None:
        offline(args)
        return 0
    # What a verb refuses before the analyzer is opened.
    check: Callable[[argparse.Namespace], None] | None = vars(args).get("check")
    if check is not None:
        check(args)
    analyzer = SiglentSSA3000X.at(
        cli.resource(args.resource, args, section=CONFIG_SECTION)
    )
    # What a core verb refuses of the analyzer before it is opened.
    check_analyzer: spectrum_analyzer_cli.Check | None = vars(args).get(
        "check_analyzer"
    )
    if check_analyzer is not None:
        check_analyzer(analyzer, args)
    with analyzer:
        args.act(analyzer, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
