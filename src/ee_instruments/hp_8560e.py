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
answers the error codes and clears them; chapter 9 says what each is):
a programming error, 100 to 199, or any other code that was not listed when
the connection opened, as an unlocked oscillator (300 to 399) or a user
error (900 to 999).  take_sweep() raises likewise.  Nothing is read back.
sweep() reads what the analyzer has.

take_sweep() selects single sweep (`SNGLS`), takes one (`TS`) and waits for
it with a bound; the analyzer stays in single sweep.  find_peak() and trace() read
the trace that sweep left: a setting changed since is not in it.  trace()
asks for format P (`TDF P`), numbers in the amplitude unit, which the
analyzer scales itself.

A device clear presets the analyzer (chapter 5, "Program Timing" and
"Clearing the Buffers").  So open() sends none, and the setup made at the
front panel stays: it asks `ID?`, then reads the errors left from before.
The settle() after a sweep that timed out does clear, and so presets.

An answer left unread stops the analyzer taking commands, and the next
query would be answered with it.  So open() checks that `ID?` answers a
model number; if not it reads what waits (drain(), half a second for each
answer, no device clear) and checks again, and raises InstrumentError if
that does not help.  Tried with one `ZRDWR?` answer left waiting: the
next open read it and the `ID?` answer after it, about 10 s through the
gateway, and the open after that was in step.

The limits are the 8560E's.  The other models of the family (8561E to 8565E,
and the EC series) take the same commands over other frequency ranges, and
the 8564E and 8565E have 60 dB of attenuation.  Option 103 has no resolution
bandwidth below 10 Hz.  An 8560E whose serial number prefix is below 3424A
sweeps a span in 100 s at most.

Tried on an 8560E (options 002 and 007, firmware 971024) through an E5810A:

- every command and getter here, and each verb of the command; plot(),
  8 kB of HP-GL in one message after 4.5 s; a sweep, its peak and its
  601-point trace,
  which takes 1.1 s to read; zero span, where `FA?` and `FB?` both answer
  the center frequency;
- a value out of range is taken without an error and clamped or rounded
  (`CF 5GHZ` gives 2.9 GHz, `RL 50DBM` 30 dBm, `RB 12345HZ` 10 kHz,
  `AT 15DB` 20 dB), so the checks made before sending are the only ones;
  `ST 5000S` is taken as it is;
- an unknown command lists error 112;
- `ERR?` lists a hardware error that persists at every reading (this
  analyzer's is 718, its battery), so errors() passes over the hardware
  errors listed when the connection opened, which open() logs;
- `DET NRM` after a video bandwidth of 100 Hz leaves the normal detector;
- a sweep that timed out is ended by the device clear, which presets the
  analyzer.

- its 300 MHz calibrator, cabled to the input, read 300.000 MHz at -10.7
  to -10.8 dBm at every resolution bandwidth, attenuation and reference
  level tried.

- dump_state() and `dump-state`: none of its queries changes a setting or
  lists an error; `MBIAS?`, once among them, left the analyzer tuned from
  18 to 26.5 GHz;
- read_memory() over both ranges, and `dump-cal`: the configuration
  memory, 8192 bytes in 86 s, read three times, the same each time from
  the serial number on.  An answer left unread made the analyzer take no
  further command until it was read;
- plot() and `grab`;
- restore_state() and `restore-state` with the values the analyzer already
  had, `CNVLOSS` among them, which the user's guide says an analyzer with
  Option 002 has not.

Not tried: an amplitude unit other than dBm; a sweep waiting for an
external trigger; restore_state() with a value other than the analyzer's
own, or on an analyzer without Option 002; an error that is not a
programming error appearing after open().  `dump-rom` ran to its end in
4 h 24 min (third_party/hp/8560E_firmware_971024.bin); hardware errors 204
and 203 were each listed once on the way and the bytes read then were the
same when read again.

The manual has no query for whether the attenuation, a bandwidth or the sweep
time is coupled (AUTO) or manual, so sweep() does not say.  It gives no
least span but zero; 100 Hz is from its description of `FB`.
"""

import argparse
import dataclasses
import json
import logging
import re
import sys
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Self, TypeVar

import pyvisa

from ee_instruments.hpgl import svg
from ee_instruments.scpi import (
    FLOAT,
    INT,
    MS_PER_S,
    NO_ANSWER,
    Codec,
    InstrumentError,
    MessageInstrument,
    Parameter,
    resource_manager,
)
from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    CenterSpan,
    Detector,
    MarkerState,
    SpectrumAnalyzer,
    StartStop,
    Sweep,
    SweepState,
    Trace,
)

logger = logging.getLogger(__name__)

# The bench's analyzer; one ships at address 18 (user's guide, "GPIB Address
# Selection").
DEFAULT_RESOURCE = "TCPIP::e5810a::gpib0,11::INSTR"
# Ends a command; any of five characters does, and the manual recommends
# this one.
TERMINATOR = ";"
# What ERR? answers when there is no error.
NO_ERROR = 0
# Error codes 100 to 199 are programming errors (user's guide, chapter 9);
# the others are of the analyzer's hardware.
PROGRAMMING_ERRORS = range(100, 200)
# What errors() says of a code that is not one.
NOT_PROGRAMMING = "a hardware or user error"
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


def _in_unit(
    unit: str, format: Callable[[float], str] = _format_number
) -> Codec[float]:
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

HERTZ = _in_unit("HZ")
CENTER_HZ = Setting(header="CF", codec=HERTZ)
SPAN_HZ = Setting(header="SP", codec=HERTZ)
START_HZ = Setting(header="FA", codec=HERTZ)
STOP_HZ = Setting(header="FB", codec=HERTZ)
# Set in dBm; answered in the amplitude unit.
REFERENCE_LEVEL = Setting(header="RL", codec=_in_unit("DBM"))
AMPLITUDE_UNIT = Setting(header="AUNITS", codec=mnemonics(AMPLITUDE_UNITS))
ATTENUATION_DB = Setting(header="AT", codec=_in_unit("DB", _format_whole))
RESOLUTION_BANDWIDTH_HZ = Setting(header="RB", codec=_in_unit("HZ", _format_whole))
VIDEO_BANDWIDTH_HZ = Setting(header="VB", codec=_in_unit("HZ", _format_whole))
SWEEP_TIME_S = Setting(header="ST", codec=_in_unit("S"))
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
# Plot the display between the plotter's scaling points, as an HP 7475A has
# them for A-size paper; the analyzer then talks HP-GL when addressed.
PLOT = "PLOT 250,279,10250,7479;"
# How long the plot may take to start coming; it took 4.5 s.
PLOT_TIMEOUT_S = 30.0

# What dump_state() asks.  The calibration first: the reference level
# calibration, the elapsed time in hours, the reference, the preselector
# DAC number, amplitude correction, the external mixer's conversion loss
# and the tracking generator's tracking adjusts and level (Option 002).
CALIBRATION_QUERIES = (
    "ID?",
    "SER?",
    "REV?",
    "ERR?",
    "RLCAL?",
    "ET?",
    "FREF?",
    "PSDAC?",
    "AMPCOR?",
    "AMPCORSIZE?",
    "AMPCORDATA?",
    "CNVLOSS?",
    "SRCCRSTK?",
    "SRCFINTK?",
    "SRCPWR?",
    "SRCPOFS?",
    "SRCPSTP?",
    "SRCPSWP?",
    "ADJIF?",
)


@dataclass(frozen=True, kw_only=True)
class Restored:
    """A calibration value a dump holds that a command sets, and the range
    the command takes (user's guide, chapter 7, the command's
    "Parameters")."""

    setting: Setting[float]
    least: float
    most: float
    # The option an analyzer must have to take it, as ID? lists it; None
    # for any analyzer.
    option: str | None = None

    @property
    def query(self) -> str:
        """Its key in a dump: its query without the terminator."""
        return f"{self.setting.header}?"

    def command(self, dumped: Mapping[str, object]) -> str:
        """The command that sets it as a dump has it.  Raises ValueError
        for a dump lacking it, or whose value is no number in range: the
        number is written anew, so nothing else of the dump is sent."""
        header = self.setting.header
        value = dumped.get(self.query)
        if value is None:
            raise ValueError(f"the dump has no {header}")
        if isinstance(value, bool) or not isinstance(value, str | int | float):
            raise ValueError(f"the dump's {header} is not a number: {value!r}")
        try:
            number = float(value)
        except ValueError as error:
            raise ValueError(
                f"the dump's {header} is not a number: {value!r}"
            ) from error
        if not self.least <= number <= self.most:
            raise ValueError(
                f"the dump's {header}, {value!r}, is not from {self.least:g} to"
                f" {self.most:g}"
            )
        return self.setting.command(number)


# A whole number with no unit.
WHOLE = _in_unit("", _format_whole)
# Option 002, the tracking generator, as ID? lists it.
TRACKING_GENERATOR = "002"
# What restore_state() sets: the reference level calibration (-33 to 33
# with firmware of 920528 or before), the tracking generator's coarse and
# fine tracking adjusts, the external mixer's conversion loss.  RLCAL is set
# but not stored: only the front panel's STORE REF LVL stores it (user's
# guide, RLCAL).  The user's guide says CNVLOSS is not available with
# Option 002; the 8560E tried on has it, answers `CNVLOSS?` with 30 and
# took `CNVLOSS` with that value, so it goes to every analyzer.
RESTORED = (
    Restored(setting=Setting(header="RLCAL", codec=WHOLE), least=-528, most=528),
    Restored(
        setting=Setting(header="SRCCRSTK", codec=WHOLE),
        least=0,
        most=255,
        option=TRACKING_GENERATOR,
    ),
    Restored(
        setting=Setting(header="SRCFINTK", codec=WHOLE),
        least=0,
        most=255,
        option=TRACKING_GENERATOR,
    ),
    Restored(
        setting=Setting(header="CNVLOSS", codec=_in_unit("DB")), least=15, most=60
    ),
)
SERIAL_QUERY = "SER?"

# The configuration memory, as the processor addresses it: the serial
# number, the model and options, and the calibration constants (the
# frequency response correction).  The first half holds the addresses, a
# saved state and three copies of the elapsed time, whose low byte changes
# from one reading to the next; the serial number is halfway.
CONFIGURATION_MEMORY = range(0xFF0000, 0xFF2000)
# The program ROM, as the processor addresses it: the firmware.  It starts
# with the 68000's vectors, the stack pointer and the entry point; the
# 85620B mass memory module's code (from 0x0D0000) and the 85629B test and
# adjustment module's (from 0x100000) are in it, with no module on the
# rear connector of the analyzer tried.
PROGRAM_ROM = range(0x180000)
# The memory read_memory() reads: elsewhere are device registers, where a
# read may do something.
READABLE_MEMORY = (PROGRAM_ROM, CONFIGURATION_MEMORY)
# Bytes dump-rom reads and writes at a time, so that a dump cut short
# resumes near where it stopped.
ROM_CHUNK = 4096
# Undocumented commands: ZSETADDR sets an address, in decimal, and ZRDWR?
# answers the byte there, in decimal, and advances the address (EEVblog,
# "HP856xE hackers' corner"; tried on this 8560E).  ZRDWR with a value
# writes, and is never sent.
SET_ADDRESS = "ZSETADDR"
READ_BYTE = "ZRDWR?"
# Queries in a message, which the 64-character input buffer holds.  Each is
# answered in a message of its own, and every answer must be read: the
# analyzer takes no command while one waits.
READS_PER_MESSAGE = 8
# How ID? answers begin: `HP8560E,002,007`.
MODEL_NUMBER = re.compile(r"(HP)?856\d[A-Z]")
# How many times open() drains and checks again.
RESYNC_ATTEMPTS = 2
# How long drain() waits for each answer left waiting, and the most it
# reads.
DRAIN_TIMEOUT_S = 0.5
MAX_DRAINED = 100

# The frequency diagnostics an 8560E answers.
DIAGNOSTIC_QUERIES = tuple(
    f"FDIAG {what},?" for what in ("LO", "SMP", "HARM", "MROLL", "RAWOSC", "POSTSC")
)
# The state: the settings whose query takes no argument, measures nothing
# and changes nothing.  MBIAS? is left out: it selects the external mixer's
# band, 18 to 26.5 GHz.  PWRBW? is left out: it lists error 111.
STATE_MNEMONICS = (
    "CF",
    "SP",
    "FA",
    "FB",
    "SS",
    "FOFFSET",
    "RL",
    "ROFFSET",
    "AT",
    "AUNITS",
    "LG",
    "RB",
    "RBR",
    "VB",
    "VBR",
    "ST",
    "DET",
    "COUPLE",
    "SWPCPL",
    "SWPOUT",
    "TM",
    "TRIGPOL",
    "VAVG",
    "VTL",
    "TH",
    "DL",
    "SQUELCH",
    "DEMOD",
    "DEMODAGC",
    "DEMODT",
    "DLYSWP",
    "GATE",
    "GATECTL",
    "GD",
    "GL",
    "GP",
    "GRAT",
    "ANNOT",
    "TDF",
    "RQS",
    "MXRMODE",
    "HNLOCK",
    "NRL",
    "NRPOS",
    "NORMLIZE",
    "PLOTORG",
    "PLOTSRC",
    "PSTATE",
)
STATE_QUERIES = tuple(f"{mnemonic}?" for mnemonic in STATE_MNEMONICS)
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
        """Open without a device clear, and read the errors left from
        before, which a setter would take for its own.  The hardware
        errors among them are the baseline: errors() tolerates those, and
        each is logged here, once."""
        super().open()
        try:
            self._synchronize()
        except BaseException:
            self.close()
            raise
        # Every error code listed when the connection opened, and the
        # hardware ones among them.
        self.errors_at_open: list[int] = self.error_codes()
        self._baseline: frozenset[int] = frozenset()
        for code in self.errors_at_open:
            if code in PROGRAMMING_ERRORS:
                logger.info("%s: cleared queued error %d", self.resource_name, code)
            else:
                self._baseline |= {code}
                logger.warning(
                    "%s: hardware error %d, there when opened",
                    self.resource_name,
                    code,
                )
        return self

    def _in_step(self) -> bool:
        """Whether ID? is answered with a model number, and so with its
        own answer.  A write or a read that times out is not; another
        answer is one left waiting, and is kept in `drained`."""
        try:
            answer = self.identity()
        except TimeoutError:
            return False
        except pyvisa.errors.VisaIOError as error:
            if error.error_code not in NO_ANSWER:
                raise
            return False
        if MODEL_NUMBER.match(answer) is not None:
            return True
        self.drained.append(answer)
        return False

    def _synchronize(self) -> None:
        """Check that a query gets its own answer.  If not, answers were
        left waiting from before, as by a read_memory() that was killed:
        read them (drain()) and check again, RESYNC_ATTEMPTS times.
        Raises InstrumentError if the answers are still out of step."""
        # The answers read and dropped when the connection opened.
        self.drained: list[str] = []
        if self._in_step():
            return
        for _ in range(RESYNC_ATTEMPTS):
            self.drained += self.drain()
            if self._in_step():
                logger.warning(
                    "%s: read %d answers left waiting from before: %r",
                    self.resource_name,
                    len(self.drained),
                    self.drained,
                )
                return
        raise InstrumentError(
            f"{self.resource_name}: answers out of step",
            [f"{IDENTITY} is not answered with a model number"],
        )

    def _cleared(self) -> None:
        """Nothing: ERR? clears the errors it lists."""

    def error_codes(self) -> list[int]:
        """Every error code listed, those there at open too, but for no
        error.  Reading them clears the list; one that persists is listed
        again."""
        codes = (int(code) for code in self.query(ERRORS).split(SEPARATOR))
        return [code for code in codes if code != NO_ERROR]

    def errors(self) -> list[str]:
        """The errors listed that were not there when the connection
        opened: a programming error, which is a command refused, by its
        code, and any other (a hardware fault, or a user error, 900 to
        999) marked as such.  A hardware error that persists is listed at
        every ERR?, so one there at open is passed over;
        hardware_errors() reads them all."""
        return [
            str(code) if code in PROGRAMMING_ERRORS else f"{code} ({NOT_PROGRAMMING})"
            for code in self.error_codes()
            if code not in self._baseline
        ]

    def hardware_errors(self) -> list[int]:
        """The error codes that are not programming errors (user's guide,
        chapter 9, says what each is), those there at open too.  Reading
        them clears the list, the programming errors with it; one that
        persists is listed again."""
        return [c for c in self.error_codes() if c not in PROGRAMMING_ERRORS]

    def wait(self) -> None:
        """Until the commands sent so far have finished."""
        self.query(DONE)

    def identity(self) -> str:
        """The model number and the options installed."""
        return self.query(IDENTITY)

    def options(self) -> frozenset[str]:
        """The options installed, as ID? lists them after the model
        number: `HP8560E,002,007`."""
        return frozenset(self.identity().split(SEPARATOR)[1:])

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

    def find_peak(self) -> MarkerState:
        """As SpectrumAnalyzer's.  With no trace point above the peak
        threshold, the marker goes to the center of the trace."""
        self.set(PEAK_SEARCH)
        return MarkerState(
            frequency_hz=self.get(MARKER_HZ),
            amplitude=self.get(MARKER_AMPLITUDE),
            unit=self.get(AMPLITUDE_UNIT),
        )

    def plot(self) -> str:
        """The display as HP-GL, for a plotter: the analyzer has no bitmap
        dump.  ee_instruments.hpgl draws it.  Raises TimeoutError, after a
        device clear, which presets, if none comes."""
        self.write(PLOT)
        resource = self._resource()
        saved, resource.timeout = resource.timeout, PLOT_TIMEOUT_S * MS_PER_S
        try:
            return self.read()
        except TimeoutError:
            self.settle()
            raise
        finally:
            resource.timeout = saved

    def read_memory(self, addresses: range) -> bytes:
        """The bytes at `addresses`, which must be within one of
        READABLE_MEMORY.  Raises TimeoutError, after a device clear, which
        presets, if an answer does not come.  Interrupted, or failing
        otherwise, it reads the answers still waiting first (drain());
        killed, it cannot, and the analyzer then takes no command until
        they are read."""
        if (
            addresses.step != 1
            or not addresses
            or not any(
                addresses.start in allowed and addresses[-1] in allowed
                for allowed in READABLE_MEMORY
            )
        ):
            raise ValueError(
                "addresses must be within "
                + " or ".join(f"{m.start:#x} to {m.stop:#x}" for m in READABLE_MEMORY)
            )
        self.set(f"{SET_ADDRESS} {addresses.start}{TERMINATOR}")
        data = bytearray()
        try:
            while (left := len(addresses) - len(data)) > 0:
                asked = min(left, READS_PER_MESSAGE)
                self.write(f"{READ_BYTE}{TERMINATOR}" * asked)
                for _ in range(asked):
                    data.append(int(self.read()))
        except TimeoutError:
            self.settle()
            raise
        except BaseException:
            # An answer left waiting would stop the analyzer taking
            # commands.  How many wait is not known: a read interrupted
            # may have taken its answer.
            self.drain()
            raise
        self.check_errors("memory read failed")
        return bytes(data)

    def drain(self) -> list[str]:
        """Read the answers left waiting, DRAIN_TIMEOUT_S for each, until
        none comes, and return them.  No device clear follows, which would
        preset: the read that timed out is aborted, where the resource
        can, and a serial poll takes the gateway's refusal of the next
        operation."""
        resource = self._resource()
        saved, resource.timeout = resource.timeout, DRAIN_TIMEOUT_S * MS_PER_S
        answers = []
        try:
            for _ in range(MAX_DRAINED):
                try:
                    answers.append(self.read())
                except TimeoutError:
                    break
            else:
                logger.warning(
                    "%s: still answering after %d answers read",
                    self.resource_name,
                    MAX_DRAINED,
                )
        finally:
            resource.timeout = saved
        self._abort()
        # Through an E5810A the operation after a read that timed out is
        # refused.  A serial poll sends the analyzer's parser nothing, so
        # it is the one to be refused.
        try:
            self.serial_poll()
        except (pyvisa.errors.VisaIOError, TimeoutError, TypeError) as error:
            logger.info(
                "%s: serial poll after draining failed (%s)",
                self.resource_name,
                error,
            )
        return answers

    def dump_state(self) -> dict[str, str | None]:
        """Each of CALIBRATION_QUERIES, DIAGNOSTIC_QUERIES and STATE_QUERIES
        and its answer as received.  It stops at a query not answered,
        whose answer is None and the last: the device clear that follows
        presets, so the answers after would be the preset state's.  It is
        not the calibration constants the analyzer keeps inside: the
        user's guide has no query for them."""
        answers: dict[str, str | None] = {}
        for query in (*CALIBRATION_QUERIES, *DIAGNOSTIC_QUERIES, *STATE_QUERIES):
            try:
                answers[query] = self.query(query + TERMINATOR)
            except TimeoutError:
                logger.warning(
                    "%s: %s not answered; the analyzer is preset and the dump"
                    " stops there",
                    self.resource_name,
                    query,
                )
                self.settle()
                answers[query] = None
                break
        self.clear_errors()
        return answers

    def restore_state(self, dumped: Mapping[str, object]) -> None:
        """Set RESTORED's values as a dump_state() has them, but for those
        of an option the analyzer has not (ID?), which are passed over.
        Raises ValueError for a dump holding a value that is no number in
        its command's range, before anything is sent, and for a dump of
        another analyzer, by its serial number, or one lacking a value,
        before any value is sent."""
        _check_values(dumped)
        commands = _calibration_commands(dumped, self.options())
        if (serial := self.serial_number()) != dumped.get(SERIAL_QUERY):
            raise ValueError(
                f"the dump is of serial number {dumped.get(SERIAL_QUERY)},"
                f" not this analyzer's, {serial}"
            )
        self.set(*commands)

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


def restored(options: Collection[str]) -> list[Restored]:
    """Those of RESTORED an analyzer with these options takes."""
    return [r for r in RESTORED if r.option is None or r.option in options]


def _check_values(dumped: Mapping[str, object]) -> None:
    """Raises ValueError for a dump holding, for any of RESTORED, a value
    that is no number in its command's range."""
    for value in RESTORED:
        if dumped.get(value.query) is not None:
            value.command(dumped)


def _calibration_commands(
    dumped: Mapping[str, object], options: Collection[str]
) -> list[str]:
    """The commands that set, as a dump has them, those of RESTORED's
    values an analyzer with these options takes.  Raises ValueError as
    Restored.command() does."""
    return [r.command(dumped) for r in restored(options)]


def _identify(analyzer: HP8560E, args: argparse.Namespace) -> None:
    print(analyzer.identity())
    print(f"serial number {analyzer.serial_number()}")
    print(f"firmware {analyzer.firmware_revision()}")


def _errors(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """Every error code listed when the connection opened, which opening
    read and so cleared, and any listed since: the hardware's and the
    programming ones."""
    for code in dict.fromkeys([*analyzer.errors_at_open, *analyzer.error_codes()]):
        print(code)


def _drain(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """The answers left waiting from before, which opening read."""
    for answer in analyzer.drained:
        print(answer)


def _preset(analyzer: HP8560E, args: argparse.Namespace) -> None:
    analyzer.preset()


def _state(analyzer: HP8560E, args: argparse.Namespace) -> None:
    for name, value in dataclasses.asdict(analyzer.sweep()).items():
        print(f"{name}: {value}")


def _frequency(args: argparse.Namespace) -> CenterSpan | StartStop:
    """The sweep's frequencies from --center and --span or --start and
    --stop; raises ValueError for neither pair or a mix."""
    ends, middle = (args.start, args.stop), (args.center, args.span)
    if all(v is not None for v in middle) and all(v is None for v in ends):
        return CenterSpan(center_hz=args.center, span_hz=args.span)
    if all(v is not None for v in ends) and all(v is None for v in middle):
        return StartStop(start_hz=args.start, stop_hz=args.stop)
    raise ValueError("give --center and --span, or --start and --stop")


def _sweep(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """Set a sweep, take it, and print its peak."""
    analyzer.set_sweep(
        Sweep(
            frequency=_frequency(args),
            reference_level_dBm=args.reference_level,
            detector=args.detector,
            attenuation_dB=args.attenuation,
            resolution_bandwidth_hz=args.rbw,
            video_bandwidth_hz=args.vbw,
            sweep_time_s=args.sweep_time,
        )
    )
    analyzer.take_sweep(timeout_s=args.timeout)
    _peak(analyzer, args)


def _peak(analyzer: HP8560E, args: argparse.Namespace) -> None:
    marker = analyzer.find_peak()
    print(f"{marker.frequency_hz:.1f} Hz {marker.amplitude} {marker.unit}")


def _trace(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """Trace A as CSV: a frequency and an amplitude a line."""
    trace = analyzer.trace()
    lines = [f"frequency_hz,amplitude_{trace.unit}"]
    lines += [
        f"{frequency:.1f},{amplitude}"
        for frequency, amplitude in zip(
            trace.frequencies_hz, trace.amplitudes, strict=True
        )
    ]
    text = "\n".join(lines) + "\n"
    if args.file is None:
        sys.stdout.write(text)
    else:
        args.file.write_text(text, encoding="ascii")


def _dumpstate(analyzer: HP8560E, args: argparse.Namespace) -> None:
    text = json.dumps(analyzer.dump_state(), indent=1) + "\n"
    if args.file is None:
        sys.stdout.write(text)
    else:
        args.file.write_text(text, encoding="ascii")


def _restorestate(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """Print each value the analyzer has and the dump's, then set them."""
    dumped = json.loads(args.file.read_text(encoding="ascii"))
    if not isinstance(dumped, dict):
        raise ValueError(f"{args.file} is not a dump-state file")
    _check_values(dumped)
    options = analyzer.options()
    _calibration_commands(dumped, options)
    for value in RESTORED:
        header = value.setting.header
        if value not in restored(options):
            print(f"{header}: passed over, the analyzer has no Option {value.option}")
            continue
        has = analyzer.query(value.setting.query())
        print(f"{header}: has {has}, dump {dumped[value.query]}")
    analyzer.restore_state(dumped)
    print("set; store RLCAL at the front panel: CAL, REF LVL ADJ, STORE REF LVL")


def _dumpcal(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """The configuration memory, which holds the calibration constants."""
    args.file.write_bytes(analyzer.read_memory(CONFIGURATION_MEMORY))


def _dumprom(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """The program ROM, appended to the file a chunk at a time: a file
    already there is taken for the start of the dump, and the rest is
    read."""
    done = args.file.stat().st_size if args.file.exists() else 0
    if done > len(PROGRAM_ROM):
        raise ValueError(f"{args.file} is longer than the ROM")
    with args.file.open("ab") as file:
        for start in range(PROGRAM_ROM.start + done, PROGRAM_ROM.stop, ROM_CHUNK):
            stop = min(start + ROM_CHUNK, PROGRAM_ROM.stop)
            file.write(analyzer.read_memory(range(start, stop)))
            file.flush()
            print(f"{stop:#08x} of {PROGRAM_ROM.stop:#08x}", file=sys.stderr)


def _grab(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """The raw HP-GL is written first: it is kept even if it cannot be
    drawn."""
    hpgl = analyzer.plot()
    if args.hpgl is not None:
        args.hpgl.write_text(hpgl, encoding="ascii")
    picture = svg(hpgl)
    if args.file is None:
        sys.stdout.write(picture)
    else:
        args.file.write_text(picture, encoding="ascii")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An HP 8560E spectrum analyzer, by HP-IB.  Opening it"
        " sends no device clear, so the front panel's setup stays."
    )
    parser.add_argument(
        "--analyzer",
        metavar="RESOURCE",
        default=DEFAULT_RESOURCE,
        help=f"VISA resource (default {DEFAULT_RESOURCE})",
    )
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("identify", help="print the model, serial and firmware")
    verb.set_defaults(act=_identify)
    verb = verbs.add_parser(
        "errors", help="print the error codes listed, which reading clears"
    )
    verb.set_defaults(act=_errors)
    verb = verbs.add_parser(
        "drain",
        help="print the answers left unread from before, which opening reads"
        " when they put the answers out of step",
    )
    verb.set_defaults(act=_drain)
    verb = verbs.add_parser("preset", help="the preset state")
    verb.set_defaults(act=_preset)
    verb = verbs.add_parser("state", help="print the sweep's settings read back")
    verb.set_defaults(act=_state)

    verb = verbs.add_parser("sweep", help="set a sweep, take it, print its peak")
    for name in ("center", "span", "start", "stop"):
        verb.add_argument(f"--{name}", type=float, metavar="HZ")
    verb.add_argument("--reference-level", type=float, default=0.0, metavar="DBM")
    verb.add_argument(
        "--detector", type=Detector, choices=list(Detector), default=Detector.NORMAL
    )
    verb.add_argument("--attenuation", type=int, metavar="DB", help="default: auto")
    verb.add_argument("--rbw", type=float, metavar="HZ", help="default: auto")
    verb.add_argument("--vbw", type=float, metavar="HZ", help="default: auto")
    verb.add_argument("--sweep-time", type=float, metavar="S", help="default: auto")
    verb.add_argument(
        "--timeout", type=float, metavar="S", help="default: the sweep time and 10 s"
    )
    verb.set_defaults(act=_sweep)
    verb = verbs.add_parser("peak", help="print the highest point of the trace")
    verb.set_defaults(act=_peak)
    verb = verbs.add_parser("trace", help="write trace A as CSV")
    verb.add_argument("file", nargs="?", type=Path, help="default: standard output")
    verb.set_defaults(act=_trace)
    verb = verbs.add_parser(
        "dump-state", help="write the state and the values a query reads, as JSON"
    )
    verb.add_argument("file", nargs="?", type=Path, help="default: standard output")
    verb.set_defaults(act=_dumpstate)
    verb = verbs.add_parser(
        "restore-state",
        help="print a dump-state file's adjustable values beside the analyzer's,"
        " then set them",
    )
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_restorestate)
    verb = verbs.add_parser(
        "dump-cal",
        help="write the configuration memory, 8 KiB: the serial number and the"
        " calibration constants (takes 80 s)",
    )
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_dumpcal)
    verb = verbs.add_parser(
        "dump-rom",
        help="write the program ROM, 1.5 MiB (takes hours); a file already"
        " there is resumed",
    )
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_dumprom)
    verb = verbs.add_parser("grab", help="write the screen, an SVG drawn from HP-GL")
    verb.add_argument("file", nargs="?", type=Path, help="default: standard output")
    verb.add_argument("--hpgl", type=Path, metavar="FILE", help="the raw HP-GL too")
    verb.set_defaults(act=_grab)
    args = parser.parse_args(argv)
    with HP8560E(resource_manager(args.analyzer), args.analyzer) as analyzer:
        args.act(analyzer, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
