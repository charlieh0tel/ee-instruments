"""HP/Agilent 8560E spectrum analyzer, 30 Hz to 2.9 GHz, by its own commands.

Commands are from the 8560 E-Series and EC-Series user's guide, 08560-90158
(third_party/keysight/): chapter 5, "Programming", and chapter 7, "Language
Reference".  The analyzer does not speak SCPI.  A command is a mnemonic, a
value with its unit and a semicolon (`CF 300000000.0HZ;`); a query is the
mnemonic and `?` (`CF?;`), answered with a number or a keyword.  One command
goes in each message: the input buffer holds 64 characters.

A SpectrumAnalyzer.  set_sweep() checks the sweep against the limits below,
then sends each setting, waits (`DONE?`, answered once the commands before it
are done) and raises InstrumentError if the analyzer lists an error (`ERR?`, which
answers the error codes and clears them; chapter 9 says what each is).
Nothing is read back.  sweep() reads what the analyzer has.

take_sweep() selects single sweep (`SNGLS`), takes one (`TS`) and waits for
it with a bound; the analyzer stays in single sweep.  peak() and trace() read
the trace that sweep left: a setting changed since is not in it.  trace()
asks for format P (`TDF P`), numbers in the amplitude unit, which the
analyzer scales itself.

A device clear presets the analyzer (chapter 5, "Program Timing" and
"Clearing the Buffers").  So open() sends none, and the setup made at the
front panel stays: it only reads the errors left from before.  The settle()
after a sweep that timed out does clear, and so presets.

The limits are the 8560E's.  The other models of the family (8561E to 8565E,
and the EC series) take the same commands over other frequency ranges, and
the 8564E and 8565E have 60 dB of attenuation.  Option 103 has no resolution
bandwidth below 10 Hz.  An 8560E whose serial number prefix is below 3424A
sweeps a span in 100 s at most.

Not tried on an instrument.  To check on one:

- that it answers at all through an E5810A, and the form of its numbers;
- that a device clear presets it, and how long it is deaf after one;
- that `ERR?` after a refused command lists a code, and what it lists after
  a device clear or a preset (persistent errors are listed again);
- that `DONE?` after `TS` is answered only once the sweep is done, and
  that a device clear ends a sweep that waits for a trigger;
- that `RL` with `DBM` sets dBm whatever the amplitude unit;
- that a number with a decimal point and an exponent (`ST 5E-05S`) is taken;
- that `DET` after a video bandwidth below 300 Hz, which selects the sample
  detector, sets the detector asked for;
- that `FA?` and `FB?` leave the frequencies as they were (`SP?` selects
  center and span; the manual does not say what these do);
- that `TRA?` answers 601 numbers, comma separated, in one message, and
  what it answers for a sweep time below 30 ms, which without Option 007
  is not digitized (the manual says the answer is then an older trace);
- `MKF?` in zero span.

The manual has no query for whether the attenuation, a bandwidth or the sweep
time is coupled (AUTO) or manual, so sweep() does not say.  It gives no
least span but zero; 100 Hz is from its description of `FB`.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Self, TypeVar

from ee_instruments.scpi import (
    FLOAT,
    INT,
    MS_PER_S,
    Codec,
    MessageInstrument,
    Parameter,
)
from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    CenterSpan,
    Detector,
    Marker,
    SpectrumAnalyzer,
    Sweep,
    SweepState,
    Trace,
)

# The address it ships with (user's guide, "GPIB Address Selection").
DEFAULT_RESOURCE = "TCPIP::e5810a::gpib0,18::INSTR"
# Ends a command; any of five characters does, and the manual recommends
# this one.
TERMINATOR = ";"
# What ERR? answers when there is no error.
NO_ERROR = 0
# What separates the codes in ERR?'s answer and the points in TRA?'s.
SEPARATOR = ","
# The points of a trace, always (chapter 5, "Data Transfer to Computer").
TRACE_POINTS = 601
# What a function takes in place of a value to be coupled to the others.
AUTO = "AUTO"
# A setting's value.
V = TypeVar("V")


@dataclass(frozen=True, kw_only=True)
class Setting(Parameter[V]):
    """An analyzer function: `HEADER VALUE;` sets it, `HEADER AUTO;` couples
    it where it can be, `HEADER?;` reads it."""

    def command(self, value: V) -> str:
        return f"{super().command(value)}{TERMINATOR}"

    def auto(self) -> str:
        return f"{self.header} {AUTO}{TERMINATOR}"

    def query(self) -> str:
        return f"{super().query()}{TERMINATOR}"

    def set_or_auto(self, value: V | None) -> str:
        """The command for a value, or for coupling when there is none."""
        return self.auto() if value is None else self.command(value)


def _format_number(value: float) -> str:
    """As FLOAT's, an exponent's E in upper case, as the manual recommends
    of everything sent."""
    return FLOAT.format(value).upper()


def _format_whole(value: float) -> str:
    """A whole number without a decimal point: the manual gives bandwidths
    as integers."""
    if not float(value).is_integer():
        raise ValueError(f"not a whole number: {value!r}")
    return INT.format(int(value))


def in_unit(unit: str, format: Callable[[float], str] = _format_number) -> Codec[float]:
    """A number sent with its unit after it, and answered without."""
    return Codec(lambda value: f"{format(value)}{unit}", float)


def mnemonics(names: Mapping[V, str]) -> Codec[V]:
    """Values the analyzer names with keywords, in a command and an
    answer."""

    def parse(answer: str) -> V:
        for value, name in names.items():
            if answer.strip().upper() == name:
                return value
        raise ValueError(f"not one of {sorted(names.values())}: {answer!r}")

    return Codec(lambda value: names[value], parse)


def _parse_trace(answer: str) -> tuple[float, ...]:
    points = tuple(float(point) for point in answer.split(SEPARATOR))
    if len(points) != TRACE_POINTS:
        raise ValueError(f"{len(points)} points, not {TRACE_POINTS}")
    return points


def _no_command(value: object) -> str:
    raise ValueError("read only")


# Each detector as DET names it.
DETECTORS = {
    Detector.NORMAL: "NRM",
    Detector.POSITIVE_PEAK: "POS",
    Detector.NEGATIVE_PEAK: "NEG",
    Detector.SAMPLE: "SMP",
}
# Each amplitude unit as AUNITS? answers it.
AMPLITUDE_UNITS = {
    AmplitudeUnit.DBM: "DBM",
    AmplitudeUnit.DBMV: "DBMV",
    AmplitudeUnit.DBUV: "DBUV",
    AmplitudeUnit.VOLT: "V",
    AmplitudeUnit.WATT: "W",
}

HERTZ = in_unit("HZ")
CENTER_HZ = Setting(header="CF", codec=HERTZ)
SPAN_HZ = Setting(header="SP", codec=HERTZ)
START_HZ = Setting(header="FA", codec=HERTZ)
STOP_HZ = Setting(header="FB", codec=HERTZ)
# Set in dBm; answered in the amplitude unit.
REFERENCE_LEVEL = Setting(header="RL", codec=in_unit("DBM"))
AMPLITUDE_UNIT = Setting(header="AUNITS", codec=mnemonics(AMPLITUDE_UNITS))
ATTENUATION_DB = Setting(header="AT", codec=in_unit("DB", _format_whole))
RESOLUTION_BANDWIDTH_HZ = Setting(header="RB", codec=in_unit("HZ", _format_whole))
VIDEO_BANDWIDTH_HZ = Setting(header="VB", codec=in_unit("HZ", _format_whole))
SWEEP_TIME_S = Setting(header="ST", codec=in_unit("S"))
DETECTOR = Setting(header="DET", codec=mnemonics(DETECTORS))
# The active marker's frequency, and its amplitude in the amplitude unit,
# which only reads.
MARKER_HZ = Setting(header="MKF", codec=HERTZ)
MARKER_AMPLITUDE = Setting(header="MKA", codec=Codec(_no_command, float))
# Trace A's amplitudes in the trace data format; read here in format P.
TRACE_A = Setting(header="TRA", codec=Codec(_no_command, _parse_trace))

PRESET = "IP;"
SINGLE_SWEEP = "SNGLS;"
TAKE_SWEEP = "TS;"
# The marker to the highest point of the trace.
PEAK_SEARCH = "MKPK HI;"
# Trace data as numbers in the amplitude unit.
PARAMETER_FORMAT = "TDF P;"
# Answered 1 once every command before it is done.
DONE = "DONE?;"
# Answered with the error codes, which it clears.
ERRORS = "ERR?;"
# The model number and options; the serial number; the firmware's date code.
IDENTITY = "ID?;"
SERIAL_NUMBER = "SER?;"
FIRMWARE_REVISION = "REV?;"


def commands(sweep: Sweep) -> list[str]:
    """The center before the span: the analyzer narrows a span the center
    leaves no room for, and the span sent after sets it right.  Each
    coupled setting after those it is coupled to, and the detector after
    the video bandwidth, which can select one."""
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
        REFERENCE_LEVEL.command(sweep.reference_level_dBm),
        ATTENUATION_DB.set_or_auto(sweep.attenuation_dB),
        RESOLUTION_BANDWIDTH_HZ.set_or_auto(sweep.resolution_bandwidth_hz),
        VIDEO_BANDWIDTH_HZ.set_or_auto(sweep.video_bandwidth_hz),
        SWEEP_TIME_S.set_or_auto(sweep.sweep_time_s),
        DETECTOR.command(sweep.detector),
    ]


class HP8560E(MessageInstrument, SpectrumAnalyzer):
    # A device clear would preset it.
    CLEAR_ON_OPEN = False
    # What CF, FA and FB take; 30 Hz is the lowest frequency specified.
    FREQUENCY_RANGE_HZ = (0.0, 2.9e9)
    # FB below the start frequency puts the start 100 Hz below it.
    MIN_SPAN_HZ = 100.0
    # The least is with no attenuation; with more it is higher.
    REFERENCE_LEVEL_RANGE_DBM = (-120.0, 30.0)
    ATTENUATIONS_DB = (0, 10, 20, 30, 40, 50, 60, 70)
    RESOLUTION_BANDWIDTHS_HZ = (
        1.0,
        3.0,
        10.0,
        30.0,
        100.0,
        300.0,
        1e3,
        3e3,
        10e3,
        30e3,
        100e3,
        300e3,
        1e6,
        2e6,
    )
    VIDEO_BANDWIDTHS_HZ = (
        1.0,
        3.0,
        10.0,
        30.0,
        100.0,
        300.0,
        1e3,
        3e3,
        10e3,
        30e3,
        100e3,
        300e3,
        1e6,
        3e6,
    )
    SWEEP_TIME_RANGE_S = (50e-3, 2000.0)
    ZERO_SPAN_SWEEP_TIME_RANGE_S = (50e-6, 6000.0)

    def open(self) -> Self:
        """Open without a device clear, and drop the errors left from
        before, which a setter would take for its own."""
        super().open()
        self.clear_errors()
        return self

    def _cleared(self) -> None:
        """Nothing: ERR? clears the errors it lists."""

    def errors(self) -> list[str]:
        """Read and clear the error codes; returns those other than no
        error."""
        codes = (code.strip() for code in self.query(ERRORS).split(SEPARATOR))
        return [code for code in codes if int(code) != NO_ERROR]

    def wait(self) -> None:
        """Until the commands sent so far have finished."""
        self.query(DONE)

    def identity(self) -> str:
        """The model number and the options installed."""
        return self.query(IDENTITY)

    def serial_number(self) -> str:
        return self.query(SERIAL_NUMBER)

    def firmware_revision(self) -> str:
        """The firmware's date code."""
        return self.query(FIRMWARE_REVISION)

    def preset(self) -> None:
        """IP, the preset state (chapter 7, table 7-7), and wait for it.
        It sweeps continuously, the attenuation, bandwidths, sweep time and
        detector coupled, amplitudes in dBm."""
        self.write(PRESET)
        self.wait()

    def _set_sweep(self, sweep: Sweep) -> None:
        self.set(*commands(sweep))

    def sweep(self) -> SweepState:
        return SweepState(
            start_hz=self.get(START_HZ),
            stop_hz=self.get(STOP_HZ),
            reference_level=self.get(REFERENCE_LEVEL),
            unit=self.get(AMPLITUDE_UNIT),
            detector=self.get(DETECTOR),
            attenuation_dB=self.get(ATTENUATION_DB),
            resolution_bandwidth_hz=self.get(RESOLUTION_BANDWIDTH_HZ),
            video_bandwidth_hz=self.get(VIDEO_BANDWIDTH_HZ),
            sweep_time_s=self.get(SWEEP_TIME_S),
        )

    def take_sweep(self, *, timeout_s: float | None = None) -> None:
        """As SpectrumAnalyzer's; the margin is TIMEOUT_S, and the analyzer
        is left in single sweep.  With video averaging on, one TS is as
        many sweeps as are averaged, and needs a `timeout_s` to match.
        After a TimeoutError the analyzer is preset: only a device clear
        ends the sweep.  Raises InstrumentError if the analyzer lists an error."""
        if timeout_s is None:
            timeout_s = self.get(SWEEP_TIME_S) + self.TIMEOUT_S
        self.write(SINGLE_SWEEP)
        self.write(TAKE_SWEEP)
        try:
            self._wait_within(timeout_s)
        except TimeoutError:
            self.settle()
            self.clear_errors()
            raise
        self.check_errors("sweep failed")

    def _wait_within(self, timeout_s: float) -> None:
        """wait(), with the resource's timeout `timeout_s` meanwhile."""
        resource = self._resource()
        saved, resource.timeout = resource.timeout, timeout_s * MS_PER_S
        try:
            self.wait()
        finally:
            resource.timeout = saved

    def peak(self) -> Marker:
        """As SpectrumAnalyzer's.  With no trace point above the peak
        threshold, the marker goes to the center of the trace."""
        self.set(PEAK_SEARCH)
        return Marker(
            frequency_hz=self.get(MARKER_HZ),
            amplitude=self.get(MARKER_AMPLITUDE),
            unit=self.get(AMPLITUDE_UNIT),
        )

    def trace(self) -> Trace:
        """Trace A, its 601 points.  Raises ValueError for an answer of
        any other number of points."""
        self.set(PARAMETER_FORMAT)
        return Trace(
            start_hz=self.get(START_HZ),
            stop_hz=self.get(STOP_HZ),
            amplitudes=self.get(TRACE_A),
            unit=self.get(AMPLITUDE_UNIT),
        )
