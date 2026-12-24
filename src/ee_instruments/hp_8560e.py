"""HP/Agilent 8560E spectrum analyzer, 30 Hz to 2.9 GHz, by its own commands.

Commands are from the 8560 E-Series and EC-Series user's guide, 08560-90158
(third_party/hp/): chapter 5, "Programming", and chapter 7, "Language
Reference".  The analyzer does not speak SCPI.  A command is a mnemonic, a
value with its unit and a semicolon (`CF 300000000.0HZ;`); a query is the
mnemonic and `?` (`CF?;`), answered with a number or a keyword.  One command
goes in each message: the input buffer holds 64 characters.

A `SpectrumAnalyzer`.  `set_sweep()` checks the sweep against the limits below,
then sends each setting, waits (`DONE?`, answered once the commands before it
are done) and raises `InstrumentError` if the analyzer lists an error (`ERR?`,
which answers the error codes and clears them; chapter 9 says what each is): a
programming error, 100 to 199, or any other code that was not listed when the
connection opened, as an unlocked oscillator (300 to 399) or a user error (900
to 999).  `take_sweep()` raises likewise.  Nothing is read back.  `sweep()`
reads what the analyzer has.

`take_sweep()` selects single sweep (`SNGLS`), takes one (`TS`) and waits for
it with a bound; the analyzer stays in single sweep.  `find_peak()`,
`read_marker()`, `read_noise_marker()` and `trace()` read the trace that sweep
left: a setting changed since is not in it.  `read_noise_marker()` turns the
noise marker on (`MKNOISE`, p. 525), reads it and turns it off: the average of
the 33 trace points about the marker, corrected by the analyzer for its log
amplifier, detector and bandwidth to a 1 Hz bandwidth.  On, it selects the
sample detector for the sweeps that follow; off, the detector is as it was.
`trace()` asks for format P (`TDF P`), numbers in the amplitude unit, which the
analyzer scales itself.

A device clear presets the analyzer (chapter 5, "Program Timing" and
"Clearing the Buffers").  So `open()` sends none, and the setup made at the
front panel stays: it asks `ID?`, then reads the errors left from before.
The `settle()` after a sweep that timed out does clear, and so presets.

An answer left unread stops the analyzer taking commands, and the next
query would be answered with it.  So `open()` checks that `ID?` answers a
model number; if not it reads what waits (`drain()`, half a second for each
answer, no device clear) and checks again, and raises `InstrumentError` if
that does not help.  Tried with one `ZRDWR?` answer left waiting: the
next open read it and the `ID?` answer after it, about 10 s through the
gateway, and the open after that was in step.

The limits are the 8560E's, and `measure-phase-noise`, `measure-danl` and
`sweep` below 10 dB of attenuation take only an 8560E (`MODEL`): the band
checked below 10 dB is its band, and the noise figures are its.  The
other models of the family (8561E to 8565E,
and the EC series) take the same commands over other frequency ranges, and
the 8564E and 8565E have 60 dB of attenuation.  Option 103 has no resolution
bandwidth below 10 Hz.  An 8560E whose serial number prefix is below 3424A
sweeps a span in 100 s at most.

A value out of range is taken without an error and clamped or rounded, so the
checks made before sending are the only ones.  Among them `check_sweep()` refuses a
reference level above the attenuation less 10 dB, which the analyzer
lowers.  `ERR?` lists a hardware error
that persists at every reading, so `errors()` passes over the hardware errors
listed when the connection opened, which `open()` logs.

The manual has no query for whether the attenuation, a bandwidth or the sweep
time is coupled (AUTO) or manual, so `sweep()` does not say.  It gives no
least span but zero; 100 Hz is from its description of `FB`.

`measure-phase-noise` is `phase_noise.measure()` with this model's noise:
`own_noise()` gives the noise bandwidth of each resolution bandwidth
(chapter 2, "Adjacent Channel Power Measurement", p. 117), the shape of its
filter (08560-90171, p. 69), by which a decade of offsets from 10 kHz up is
swept with a thirtieth of its first offset, and the specified
noise sidebands and displayed average noise of the calibration guide,
08560-90171, chapter 2 (pp. 67 and 74), which depend on the serial number's
prefix.  The figures are those of an analyzer without Option 103.  With
`--cross-check` it reads the noise marker in each decade too.  The
analyzer is preset after, as after `measure-danl`.  It warns on
stderr of a run at an attenuation other than 0 dB, which raises the
analyzer's own noise against the carrier by the attenuation.  The decades
swept with the digital filters, to 10 kHz of offset, are swept 8 times each
and the sweeps' mean in power taken: the video bandwidth does not smooth
their traces enough.  It writes the
run as a JSON file (`phase_noise_file`), each decade's trace in it as the
analyzer gave it, which says of the analyzer its
identity, serial number and firmware, and nothing of where it is; `--csv`
writes the points as CSV too (the spurs are in the JSON file and printed,
a line each: an offset and a level in dBc), and `--label` saves a line of
text saying what was measured.  `plot-phase-noise` draws saved runs, one
over another, and opens no analyzer; its `--label`, given once for each
run, names them anew, and its `--integrate` integrates each between two
offsets.

`measure-danl` is `danl.measure()`: the displayed average noise, the input
terminated, by the noise marker at each frequency of a grid, through
each resolution bandwidth (unless told, `danl.decade_bandwidths_hz()`) and
at each reference level, less the attenuation, printed beside
`own_noise()`'s and written as a JSON file (`danl_file`), never over a
file there.  The analyzer is preset after, also after a failure or Ctrl-C
(`_preset_after()`), not to be left at 0 dB; settings `danl.check()`
refuses leave it as it was.  `measure-phase-noise` and
`plot-phase-noise` take such a file (`--danl`), of the same serial number,
for the analyzer's displayed noise (`danl.analyzer_noise()`), and a run's
file says which it was of (`phase_noise.Run.measured_noise`).

`measure-floor` is `noise_floor.measure()`: a run's sweeps taken again,
the input terminated, the floor at each of the run's points printed beside
its reading and written as a JSON file (`noise_floor_file`) naming the
run and its file's SHA-256, never over a file there; the analyzer is
preset after, as for `measure-danl`.  `plot-phase-noise --floor` flags
that run's points against it (`noise_floor.flag()`).

`measure-flatness` reads the configuration memory, as `dump-cal` does, and
writes it, then measures the flatness (`hp_8560e_flatness.measure()`): a
generator of `generators` (`--siggen`) into a power splitter, one arm to a
power sensor on a 436A, the other to the analyzer's input.  It writes the
readings, the table, a new image with the 8560E's flatness entries
corrected, and the image's diff, in cal_backups/ unless told
(`--out-dir`), named as a backup there:
`8560E_SN<serial>_<yyyymmdd>_flatness_before_eerom.bin` (the memory
read), `_flatness_readings.csv`, `_flatness_table.csv`,
`_flatness_eerom.bin` and `_flatness_diff.csv`.  It refuses to write over
a file there.  It takes only an
analyzer whose `ID?` answer starts with `HP8560E`.  Nothing is written to
the analyzer's memory: of the undocumented commands only `ZSETADDR` and
`ZRDWR?` are sent.  The readings and the table carry the serial number
`SER?` answers, and the memory read must hold the same.
`reduce-flatness` computes the table, the image and the diff again from
saved readings and a dump, named by the readings' serial number and
today's date, with `_flatness_reduced` before the kind
(`_flatness_reduced_table.csv`, `_flatness_reduced_eerom.bin`,
`_flatness_reduced_diff.csv`) so that a measurement's files of the same
day do not stop it, and opens no analyzer; it refuses a dump whose serial
number is not the readings'.
`report-flatness TABLE` writes a table's report
(`hp_8560e_flatness_report`), a PDF beside it named `_report.pdf` in place
of `_table.csv` unless told (`--out`), never over a file there: the
relative error by frequency with which way it is marked, the splitter
ratio and the table.  The day in it is the table's name's.  It needs the
plot extra and opens no analyzer.
`measure-splitter-arm FILE` is one pass for the splitter's table
(`hp_8560e_flatness.measure_arm()`): the generator stepped over the
flatness frequencies and the level a sensor on one arm reads, written to
`FILE`, never over a file there; it opens the generator and the 436A,
and no analyzer.  `reduce-splitter METER_ARM ANALYZER_ARM TABLE` writes
the table `--splitter-table` reads, the analyzer's arm less the meter's,
from a pass on each, never over a file there; it refuses passes not at
the same frequencies, and one file given for both.

# The tracking generator

Option 002 is a tracking generator, 300 kHz to 2.9 GHz (user's guide,
chapter 7, pp. 599 to 612); `has_tracking_generator()` is whether `ID?`
lists it, asked each time, and every method here for it raises
`NoTrackingGenerator` without it, before anything is set.
`set_tracking_generator()` is `SRCPWR ON` or `SRCPWR OFF`, and
`set_tracking_generator_level()` `SRCPWR` with a level, -10 to +2.8 dBm,
of 0.05 dB resolution, which leaves the output on or off as it was.
`tracking_generator()` reads the level (`SRCPWR?`), which the 8560E
tried on answers with the offset (`SRCPOFS`) added; the manual has no
query for whether the output is on, so its `on` is None.  The analyzer
lists error 900 for an output unleveled, and 901 for one unleveled by a
start frequency below 300 kHz (chapter 9).

`set_tracking_generator_offset()` offsets the displayed level, for a loss
or a gain after the output (`SRCPOFS`, -100 to +100 dB).
`set_power_sweep()` and `set_power_sweep_range()` are `SRCPSWP`: on, the
level is swept over the range, 0 to 12.75 dB, from the level set, at the
analyzer's sweep rate.  `set_leveling()` is `SRCALC INT` or `EXT`, never
read: the 8560E tried on does not answer `SRCALC?`, and a query not
answered ends in a device clear, which presets.  `peak_tracking()` is
`SRCTKPK`, which sets the coarse and fine tracking adjusts (`SRCCRSTK`,
`SRCFINTK`) for the highest response and is not needed at 300 kHz of
resolution bandwidth or more; the manual wants a thru connected first.  It
is waited for `TRACKING_PEAK_TIMEOUT_S`, a time the manual does not give;
the 8560E tried on was done within it.
`SRCPSTP`, the step of the front panel's keys, has no method.

Normalization is any analyzer's: `store_thru()` (`STORETHRU`, p. 624)
stores the trace in trace B and in nonvolatile memory, with the state in
state register 9; `set_normalization()` (`NORMLIZE`, p. 545) subtracts
trace B from trace A at the normalized reference, which
`set_normalized_reference()` places (`NRPOS`, 0 to 10 divisions from the
bottom, then `NRL`, -100 to +100 dB); `normalization()` reads the three.
The manual's examples take a sweep before `STORETHRU` and after it, and
again after `NORMLIZE ON`; on the 8560E tried on, a sweep, `STORETHRU`
and `NORMLIZE ON` were enough for a marker to read 0.0.  A normalized
trace is in dB (pp. 91 and 217), though `trace()` and the markers give
the amplitude unit (`AUNITS?`) with it.  The analyzer lists error 902 if
the state is not the one the thru was stored in, 903 for a measured trace
off screen and 904 for a stored one.  The open and short calibration
(`STOREOPEN`, `STORESHORT`) and the recalls (`RCLTHRU`, `RCLOSCAL`) have
no method.

A preset (`IP`) turns normalization off and sets the level to -10 dBm, the
offset to 0 dB and the power sweep range to 10 dB (each command's "Preset
State"); its table (7-7) does not list whether the output is on, and the
8560E tried on turns it off.

# The mass memory module

An HP 85620A mass memory module on the rear connector adds commands
(its manual, 85620-90041, third_party/hp/, chapter 4), among them
those that store what the user defines in its battery-backed RAM, 128 KiB
(p. 4-6).  Every method here for the module first sends `MSDEV MEM;`
(p. 4-127), which selects the module's memory, not its card, and raises
`NoModule` if the analyzer lists a programming error for it: a command and
not a query, since a query the analyzer does not know is not answered, and
the device clear after the read's timeout presets.  `catalog()` is
`CATALOG?` (p. 4-47), what is stored and the bytes free; `free_memory()` is
`MEM?` (p. 4-115).

`load_functions()` defines functions (downloadable programs, DLPs) from
their text, each with `FUNCDEF NAME,@text@;` (p. 4-78).  A file `NAME.dlp`
is one function: its name, and the text between the delimiters, byte for
byte, with no line end added.  The text goes as it is, in one message
however long: the analyzer takes it as its 64-character input buffer
empties (user's guide, chapter 5, "Input and Output Buffers"), and a
carriage return or line feed within it is stored with it (85620-90041,
p. 4-3).  The delimiter is the first of the manual's (p. 4-18) that the
text has not got.  `check_function()` refuses, before anything is sent, a
name that is not 1 to 16 of A to Z, 0 to 9 and underscore; an empty text;
a character that is not printable ASCII, a carriage return or a line
feed; a text with every delimiter in it; and a statement that starts with
`)`, which the module's firmware is reported to run past a table for (not
in the manual).  A statement is taken to start after each `;`, in a
string too, so a text may be refused that would do no harm.

The free memory is checked first against the bytes of the texts; what
else each function takes is not known, so a load that passes can still
fill the memory (error 806).  The load stops at the first function the
analyzer lists an error for, and those before it stay defined.  The
firmware is reported to replace a function of the same name (not in the
manual).  The functions of HP's 85671A and 85672A utilities define their
variables, arrays and keys when run (`PH_SETUP`, `SP_SETUP`; 85671-90010,
chapter 1), so the order of a load does not matter.  Their functions,
278 of 96 850 bytes, are in
third_party/hp/Phase_Noise_and_Spur_Measurement_Utilities_Firmware_EPROM_A/dlp/.

The manual has no query for a function's text, so a module's functions
cannot be saved through HP-IB: only to a memory card (`card_store()`).

`dispose()` deletes one thing by its name (`DISPOSE`, p. 4-63), and
`dispose_all()` everything the module's memory stores, the traces, limit
lines and variables with the functions (`DISPOSE ALL`, p. 4-64).  Neither
asks, and nothing brings back what is deleted.  The utilities delete what
is theirs with a function of their own (`PH_REMOVE`; 85671-90010, p. 1-8).

The module has a clock.  `set_clock()` sets its date and its time
(`SETDATE MMDDYY;`, p. 4-164, and `SETTIME HHMMSS;`, 24-hour, p. 4-166);
`read_date()` reads the date (`TIMEDATE?`, p. 4-182, answered as MMDDYY).
The manual has no query for the time.  The year is two digits: one from
2000 to 2099 is sent as its last two, any other is refused, and the two
read are taken for a year from 2000.  What the module's clock makes of
them, as for a leap year, is not known.

The module takes a memory card, a RAM card in the Logical Interchange
Format (LIF), which holds functions, limit lines and traces (pp. 2-29 and
4-45).  `catalog(card=True)` selects the card (`MSDEV CARD;`, p. 4-127)
and lists it with `CATALOG?`: a name of up to 9 characters, and for a
trace a title and a time stamp after the kind (p. 4-47).  It leaves the
card selected, as every other method here leaves the module's memory:
`MODSAVT` and `MODRCLT`, at the front panel or in a function, save and
recall traces there until `MSDEV MEM;` (p. 4-127).  The analyzer lists
an error of the card's for a card missing (851), a ROM or write-protected
card (852), a name it cannot take (853), a card full (854) and a file
not found (855) (p. 1-19); `errors()` says which.  After `CATALOG?` on
the card the errors are read too: what the module answers without a card
is not in the manual (at the front panel it shows no entries, p. 2-29).

`card_store()` copies functions and limit lines from the module's memory
to the card (`CARDSTORE %NAME.DLP%;`, p. 4-45), those named or every one
the module's catalog lists, and stops at the first the analyzer lists an
error for; those before it stay copied.  A card file's name is 1 to 9 of
A to Z, 0 to 9 and underscore, then `.DLP` or `.LMT` (a limit line, LIM
in the catalogs, goes as LMT, which firmware before 950829 needs and later
firmware takes).  The module cuts a longer name to 9 characters, so two
names alike in their first 9 are one file, the second written over the
first (p. 4-45); `card_files()` refuses, before anything is sent, a name
longer than 9 and names that would be one file.  So a function of 10 to
16 characters cannot be copied under its own name.  A card written by a
module of firmware 910116 or later cannot be read by a module of earlier
firmware (pp. 4-43 and 4-45).  `card_load()` copies files from the card
to the module's memory (`CARDLOAD %NAME.DLP%;`, p. 4-43) and stops
likewise.  There is no remote command that formats a card: the 8560E's
module commands have no `FORMAT`, which is the front panel's FORMAT CARD
(p. 2-30) only, and the module formats a card it reads as unformatted
when a function is first copied to it (the analyzer's firmware 971024,
not the manual).

The module's errors are 800 to 899 (p. 1-18).  One listed when the
connection opened is passed over from then on, as a hardware error is, so
a method that changes what the module holds raises `InstrumentError`
before sending anything if there was one: the same error after would not
be seen.  The manual has a preset clear them.

# Testing

.. include:: ../../docs/testing/hp_8560e.md
   :start-line: 2
"""

import argparse
import contextlib
import dataclasses
import hashlib
import json
import logging
import os
import re
import sys
from collections import Counter
from collections.abc import (
    Callable,
    Collection,
    Iterable,
    Iterator,
    Mapping,
)
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Self, TypeVar

import pyvisa

from ee_instruments import (
    cli,
    danl,
    danl_file,
    generators,
    hp_436a,
    hp_8560e_flatness,
    hp_8560e_flatness_report,
    memory_dump,
    noise_floor,
    noise_floor_file,
    phase_noise,
    phase_noise_file,
    provenance,
    spectrum_analyzer_cli,
)
from ee_instruments.cli import add_resource_argument, print_errors
from ee_instruments.config import Config
from ee_instruments.hp_8560e_flatness import CONFIGURATION_MEMORY
from ee_instruments.hpgl import add_grab_arguments, grab
from ee_instruments.phase_noise import AnalyzerNoise, Filter, MeasuredNoise, Sideband
from ee_instruments.rf_sensor import load_sensor
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INT,
    Codec,
    InstrumentError,
    MessageInstrument,
    Parameter,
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
    TrackingGeneratorState,
)
from ee_instruments.units import (
    HZ_PER_MHZ,
    SI_EPILOG,
    arguments,
    check_range,
    si_number,
)

logger = logging.getLogger(__name__)

# An analyzer ships at address 18 (user's guide, "GPIB Address Selection").
# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_8560e"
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
# Before a printed level that is a bound, the noise at or below it.
BOUND_MARK = "<="
# A setting's value, or what a file is read as.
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
# The log display, dB a division (LG).
DIVISION_DB_SETTING = Setting(header="LG", codec=_in_unit("DB", _format_whole))
DETECTOR = Setting(header="DET", codec=mnemonics(DETECTORS))
# The active marker's frequency, and its amplitude in the amplitude unit,
# which only reads.
MARKER_HZ = Setting(header="MKF", codec=HERTZ)
# The marker to a frequency of the trace (MKN, p. 523).
MARKER_NORMAL_HZ = Setting(header="MKN", codec=HERTZ)
# The noise marker (MKNOISE, p. 525), and how many trace points it averages.
MARKER_NOISE_ON = "MKNOISE ON;"
MARKER_NOISE_OFF = "MKNOISE OFF;"
NOISE_MARKER_POINTS = 33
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


class Leveling(StrEnum):
    """What levels the tracking generator's output."""

    INTERNAL = "internal"
    # A detector at the rear panel's ALC input.
    EXTERNAL = "external"


# The tracking generator (user's guide, chapter 7, pp. 599 to 612).
# SRCPWR with a level sets it and SRCPWR? answers it; ON and OFF switch the
# output, and no query answers which it is.
SOURCE_POWER = Setting(header="SRCPWR", codec=_in_unit("DBM"))
SOURCE_ON = "SRCPWR ON;"
SOURCE_OFF = "SRCPWR OFF;"
# What the displayed level is offset by.
SOURCE_OFFSET_DB = Setting(header="SRCPOFS", codec=_in_unit("DB"))
# The power sweep: its range with a number, which SRCPSWP? answers.
POWER_SWEEP_DB = Setting(header="SRCPSWP", codec=_in_unit("DB"))
POWER_SWEEP_ON = "SRCPSWP ON;"
POWER_SWEEP_OFF = "SRCPSWP OFF;"
# Sent, never asked: the 8560E tried on did not answer SRCALC?.
SOURCE_LEVELING = Setting(
    header="SRCALC",
    codec=mnemonics({Leveling.INTERNAL: "INT", Leveling.EXTERNAL: "EXT"}),
)
TRACKING_PEAK = "SRCTKPK;"
# How long the tracking peak routine is waited for.  The manual gives no
# time for it; the 8560E tried on was done within this.
TRACKING_PEAK_TIMEOUT_S = 60.0
# Normalization (pp. 545 to 551 and 624): the thru stored in trace B, the
# routine on or off (NORMLIZE? answers 1 or 0), and where the normalized
# trace's reference is, in dB and in divisions from the bottom.
STORE_THRU = "STORETHRU;"
NORMALIZE = Setting(header="NORMLIZE", codec=BOOL)
NORMALIZED_REFERENCE_LEVEL_DB = Setting(header="NRL", codec=_in_unit("DB"))
NORMALIZED_REFERENCE_POSITION = Setting(header="NRPOS", codec=_in_unit(""))


@dataclass(frozen=True, kw_only=True)
class Normalization:
    """The normalization as the analyzer has it."""

    on: bool
    reference_level_dB: float
    # Divisions from the bottom graticule line.
    reference_position: float


# The program ROM, as the processor addresses it: the firmware.  It starts
# with the 68000's vectors, the stack pointer and the entry point; the
# 85620B mass memory module's code (from 0x0D0000) and the 85629B test and
# adjustment module's (from 0x100000) are in it, with no module on the
# rear connector of the analyzer tried.
PROGRAM_ROM = range(0x180000)
# The memory read_memory() reads: elsewhere are device registers, where a
# read may do something.
READABLE_MEMORY = (PROGRAM_ROM, CONFIGURATION_MEMORY)
# Bytes dump-cal and dump-rom read at a time; dump-rom writes each, so that
# a dump cut short resumes near where it stopped.
ROM_CHUNK = 4096
# Where measure-flatness and reduce-flatness write unless told: the
# repository's cal_backups/.
CAL_BACKUPS = Path(__file__).resolve().parents[2] / "cal_backups"
# What their files are named, as cal_backups/ names a backup: the model, the
# serial number and the date, then the kind of file.  "flatness" keeps the
# names off dump-cal's.
FLATNESS_PREFIX = "8560E_SN{serial_number}_{day:%Y%m%d}"
# The kinds: the configuration memory read and the readings; then the
# table, the new image and its diff, after MEASURED from measure-flatness
# and after REDUCED from reduce-flatness, so that the one's files do not
# stop the other's.
DUMP_SUFFIX = "_flatness_before_eerom.bin"
READINGS_SUFFIX = "_flatness_readings.csv"
MEASURED = "_flatness"
REDUCED = "_flatness_reduced"
TABLE_SUFFIX = "_table.csv"
IMAGE_SUFFIX = "_eerom.bin"
DIFF_SUFFIX = "_diff.csv"
REDUCTION_SUFFIXES = (TABLE_SUFFIX, IMAGE_SUFFIX, DIFF_SUFFIX)
MEASUREMENT_SUFFIXES = (
    DUMP_SUFFIX,
    READINGS_SUFFIX,
    *(MEASURED + suffix for suffix in REDUCTION_SUFFIXES),
)
REDUCED_SUFFIXES = tuple(REDUCED + suffix for suffix in REDUCTION_SUFFIXES)
# report-flatness's file unless told: the table's name, this in place of
# TABLE_SUFFIX.
REPORT_SUFFIX = "_report" + hp_8560e_flatness_report.SUFFIX
# The day in a flatness file's name, as FLATNESS_PREFIX writes it.
FLATNESS_DAY = re.compile(r"_(\d{8})_")
FLATNESS_DAY_FORMAT = "%Y%m%d"
# The model, as ID? starts, whose limits HP8560E has, whose flatness table
# hp_8560e_flatness knows and whose noise `own_noise()` gives: the band the
# check below 10 dB sweeps is its band (`phase_noise.band_sweep()`).
MODEL = "HP8560E"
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
# A resolution bandwidth's noise bandwidth over its 3 dB bandwidth, as (least
# resolution bandwidth in Hz, factor): the synchronously tuned filters of
# 300 Hz and more, and the digital ones below (user's guide, p. 117).
NOISE_BANDWIDTH_FACTORS = ((300.0, 1.128), (0.0, 1.055))
# The shape of each resolution bandwidth's filter, as (least resolution
# bandwidth in Hz, shape): four synchronously tuned poles from 300 Hz to
# 300 kHz, and below that digital, approximately Gaussian (08560-90171,
# p. 69).  1 and 2 MHz, approximately Gaussian, are taken with the poles:
# the wider skirt.  Seen at 1 kHz: the carrier 10.6, 11.9 and 13.4
# bandwidths away read -78.1, -82.4 and -86.1 dBc, where the poles give
# -77.4, -81.5 and -85.4 (docs/testing/hp_8560e.md).
# The video bandwidth smooths the trace through the poles, 1.9 dB rms, and
# less through the digital filters: there a trace point scattered 3.5 dB
# rms from sweep to sweep with 10 Hz and 2.3 dB with 100 Hz, and peaks of
# the noise were taken for spurs.
FILTERS = (
    (300.0, Filter(poles=4, smoothed=True)),
    (0.0, Filter(poles=None, smoothed=False)),
)
# The carrier frequency the noise sidebands are specified up to; above it
# each has an allowance (08560-90171, p. 67 and its footnotes).
SIDEBAND_REFERENCE_HZ = 1e9
# The specified noise sidebands of an analyzer whose serial number prefix
# is IMPROVED_SIDEBANDS_PREFIX or later, and of an earlier one.
IMPROVED_SIDEBANDS_PREFIX = 3424
SIDEBANDS = (
    Sideband(offset_hz=100.0, noise_dBc_Hz=-88.0, slope_dB=5.2),
    Sideband(offset_hz=1e3, noise_dBc_Hz=-97.0, slope_dB=5.2),
    Sideband(offset_hz=10e3, noise_dBc_Hz=-113.0, slope_dB=2.5),
    Sideband(offset_hz=30e3, noise_dBc_Hz=-113.0, slope_dB=3.0),
    Sideband(offset_hz=100e3, noise_dBc_Hz=-117.0, step_dB=2.0),
)
EARLY_SIDEBANDS = (
    Sideband(offset_hz=100.0, noise_dBc_Hz=-80.0, slope_dB=5.2),
    *SIDEBANDS[1:4],
    Sideband(offset_hz=100e3, noise_dBc_Hz=-113.0, slope_dB=2.5),
)
# The displayed average noise in a 1 Hz resolution bandwidth with no
# attenuation, as (least tuned frequency in Hz, dBm), below 10 MHz; from
# 10 MHz, for a serial number prefix of LOWER_NOISE_PREFIX or later and for
# an earlier one (08560-90171, p. 74).
DISPLAYED_NOISE_DBM = ((1e6, -140.0), (10e3, -120.0), (1e3, -105.0), (0.0, -90.0))
DISPLAYED_NOISE_FROM_HZ = 10e6
LOWER_NOISE_PREFIX = 3632
LOWER_DISPLAYED_NOISE_DBM = -151.0
EARLY_DISPLAYED_NOISE_DBM = -145.0
DISPLAYED_NOISE_BANDWIDTH_HZ = 1.0
# The log display at 10 dB a division, the preset's (user's guide, table
# 7-7): ten divisions.
DIVISION_DB = 10.0
DISPLAY_RANGE_DB = 100.0
# A trace is held as integers, 60 to a division from 0 at the bottom
# graticule line, where a level below the screen is held (user's guide,
# chapter 5, "Parameter Units versus Measurement Units"): the step between
# the levels a trace point can have.
TRACE_STEPS_PER_DIVISION = 60
TRACE_STEP_DB = DIVISION_DB / TRACE_STEPS_PER_DIVISION
# A serial number's prefix: the four digits before its letter.
# The greatest offset measure-phase-noise measures unless told.
DEFAULT_MAX_OFFSET_HZ = 1e6
SERIAL_PREFIX = re.compile(r"(\d{4})[A-Z]")

DONE = "DONE?;"
# Answered with the error codes, which it clears.
ERRORS = "ERR?;"
# The model number and options; the serial number; the firmware's date code.
IDENTITY = "ID?;"
SERIAL_NUMBER = "SER?;"
FIRMWARE_REVISION = "REV?;"

# The mass memory module's error codes (85620-90041, p. 1-18).
MODULE_ERRORS = range(800, 900)
# The module's memory, not its card, as what CATALOG? lists (MSDEV,
# p. 4-127).
SELECT_MODULE_MEMORY = "MSDEV MEM;"
# The module's memory card, as what CATALOG? lists (p. 4-127).
SELECT_CARD = "MSDEV CARD;"
# What the card's errors are (p. 1-19).
CARD_ERRORS = {
    851: "memory card not inserted",
    852: "ROM or write-protected card",
    853: "memory card operation error",
    854: "memory card full",
    855: "memory card file not found",
}
# Answered with what is stored and the bytes free (p. 4-47).
CATALOG = "CATALOG?;"
# What separates the entries of CATALOG?'s listing, and the listing from
# the line that gives the bytes free.
ENTRY_SEPARATOR = ","
# An entry of the listing: a name, of up to 16 characters and for a trace
# in the module's memory its time stamp of 12 after a period; the kind;
# for a trace on the card its title and time stamp, each followed by a
# colon; and the length in bytes.
CATALOG_ENTRY = re.compile(
    r"(?P<name>.+)\.(?P<kind>[A-Z]{3})"
    r"(?: :(?P<title>[^:]*):(?P<stamp>[^:]*):)? +(?P<size>\d+)"
)
# The line after the listing.
BYTES_FREE = re.compile(r"BYTES FREE +(?P<free>\d+)")
# The module's unused memory in bytes (p. 4-115).
FREE_MEMORY = Setting(
    header="MEM", codec=Codec(_no_command, lambda answer: int(float(answer)))
)

# Defines a function (p. 4-78).
DEFINE_FUNCTION = "FUNCDEF"
# What can delimit a function's text (pp. 4-18 and 4-22), in the order
# tried: the manual's examples use the first two.
DELIMITERS = "@$%!\"&'/\\:"
# What a function's text is made of: printable ASCII, and the line ends
# stored with it (p. 4-3).
TEXT_CHARACTERS = frozenset(map(chr, range(0x20, 0x7F))) | {"\r", "\n"}
# What a statement must not start with: the module's firmware is reported
# to run past a table for it.
UNSAFE_START = ")"
# Undocumented commands that change calibration memory, or the serial
# number or ID, and that a function must not hold anywhere, in a string
# too: ZRDWR with a value, ZET, ZENTID and ZENTSER.  ZRDWR? reads.
UNSAFE_COMMAND = re.compile(r"\b(?:ZRDWR(?!\s*\?)|ZET|ZENTID|ZENTSER)\b", re.IGNORECASE)
# What can separate statements (p. 4-17), and so come before one.
STATEMENT_SEPARATORS = " ,\r\n"
# A function's name (p. 4-20).
FUNCTION_NAME = re.compile(r"[A-Z0-9_]{1,16}")
# The suffix of a function's file.
FUNCTION_SUFFIX = ".dlp"
# How long a function may take to be sent and defined: 5 kB go through a
# 64-character buffer.
DEFINE_TIMEOUT_S = 120.0

# Deletes what is stored under a name, or with ALL everything (pp. 4-63
# and 4-64).
DISPOSE = "DISPOSE"
DISPOSE_ALL = f"{DISPOSE} ALL;"
# What DISPOSE takes in place of a name.
DISPOSE_KEYWORDS = frozenset({"ALL", "ONEOS"})
# What dispose() takes: a name, a trace's time stamp after it, and the
# kind, which keeps DISPOSE to that kind (table 4-3).
DISPOSED = re.compile(r"[A-Z0-9_]{1,16}(\.\d{12})?(\.(TRC|VAR|DLP|LIM))?")

# Set the module's clock: the date as MMDDYY (p. 4-164) and the time as
# HHMMSS, 24-hour (p. 4-166).
SET_DATE = "SETDATE"
SET_TIME = "SETTIME"
# Answered with the date as MMDDYY (p. 4-182).
DATE = "TIMEDATE?;"
# The digits of a date, and the years its two of the year are taken for.
DATE_DIGITS = 6
CLOCK_YEARS = range(2000, 2100)

# Copies a file from the module's memory to its card (p. 4-45), and from
# the card to the memory (p. 4-43).
CARD_STORE = "CARDSTORE"
CARD_LOAD = "CARDLOAD"
# What delimits a card file's name: the manual's examples' (p. 4-43).
CARD_DELIMITER = "%"
# The characters of a name a card file keeps (LIF, p. 4-45).
CARD_NAME_LENGTH = 9
# Each kind a card file is given as -> its suffix sent: a limit line,
# LIM in the catalogs, goes as LMT, which firmware before 950829 needs
# and later firmware takes (p. 4-45).
CARD_SUFFIXES = {"DLP": "DLP", "LIM": "LMT", "LMT": "LMT"}
# The kinds of the module's catalog CARDSTORE copies (p. 4-45).
CARD_KINDS = frozenset({"DLP", "LIM"})
# A card file as given: a name, as the module's (p. 4-20), and a kind.
CARD_FILE = re.compile(r"(?P<name>[A-Z0-9_]{1,16})\.(?P<kind>DLP|LIM|LMT)")
# How long a copy to or from the card may take: a guess.
CARD_TIMEOUT_S = 60.0


class NoModule(InstrumentError):
    """No mass memory module is fitted: the analyzer listed a programming
    error for a command of the module's."""


@dataclass(frozen=True, kw_only=True)
class Entry:
    """Something the module stores, as CATALOG? lists it (85620-90041,
    p. 4-47)."""

    # As listed; a trace's has its time stamp after a period.
    name: str
    # DLP, a function (FUNCDEF); VAR, a variable, a trace or an array
    # (VARDEF, TRDEF, ARRAYDEF); TRC, a saved trace; LIM, a limit line.
    kind: str
    # The length listed, in bytes.
    size: int
    # A trace on the card's title and time stamp, which it is copied to
    # the module's memory under; None for anything else.
    title: str | None = None
    stamp: str | None = None


@dataclass(frozen=True, kw_only=True)
class Catalog:
    """The module's memory: what it stores, in the order listed, and the
    bytes free."""

    entries: tuple[Entry, ...]
    free: int


class InsufficientMemory(RuntimeError):
    """The module's free memory is less than what is to be loaded."""


@dataclass(frozen=True, kw_only=True)
class Function:
    """A user-defined function, a downloadable program (FUNCDEF,
    85620-90041, p. 4-78)."""

    name: str
    # What goes between the delimiters, as the module stores it.
    text: str


def read_function(file: Path) -> Function:
    """The function of a file: the file's name without its suffix is the
    function's, and its bytes the text, none added or dropped.  Raises
    ValueError for a file that is not ASCII."""
    try:
        text = file.read_bytes().decode("ascii")
    except UnicodeDecodeError as error:
        raise ValueError(f"{file}: not ASCII: {error}") from error
    return Function(name=file.stem, text=text)


def read_functions(paths: Collection[Path]) -> list[Function]:
    """The function of each file, and of each `.dlp` file of a directory
    in the order of their names.  Raises ValueError for a directory with
    none, a name given twice or a function check_function() refuses."""
    functions = []
    for path in paths:
        files = sorted(path.glob(f"*{FUNCTION_SUFFIX}")) if path.is_dir() else [path]
        if not files:
            raise ValueError(f"{path}: no {FUNCTION_SUFFIX} file")
        functions += [read_function(file) for file in files]
    twice = [n for n, count in Counter(f.name for f in functions).items() if count > 1]
    if twice:
        raise ValueError(f"given more than once: {', '.join(twice)}")
    for function in functions:
        check_function(function)
    return functions


def _delimiter(function: Function) -> str:
    """The first of DELIMITERS the text has not got; raises ValueError
    if it has them all."""
    for delimiter in DELIMITERS:
        if delimiter not in function.text:
            return delimiter
    raise ValueError(f"{function.name}: its text has every delimiter in it")


def check_function(function: Function) -> None:
    """Raises ValueError for a function that is not sent: a name that is
    none (p. 4-20), an empty text, a character outside TEXT_CHARACTERS, a
    text that cannot be delimited, a statement that starts with
    UNSAFE_START, or an UNSAFE_COMMAND anywhere.  A statement is taken to
    start after each terminator, one in a string too."""
    name, text = function.name, function.text
    if FUNCTION_NAME.fullmatch(name) is None:
        raise ValueError(
            f"{name!r}: not a function's name, 1 to 16 of A to Z, 0 to 9 and underscore"
        )
    if not text:
        raise ValueError(f"{name}: no text")
    if strange := sorted(set(text) - TEXT_CHARACTERS):
        raise ValueError(f"{name}: its text has {strange!r}, not sent")
    _delimiter(function)
    if (unsafe := UNSAFE_COMMAND.search(text)) is not None:
        raise ValueError(
            f"{name}: its text has {unsafe.group()}, which changes the"
            " analyzer's memory, not sent"
        )
    for number, statement in enumerate(text.split(TERMINATOR), start=1):
        if statement.lstrip(STATEMENT_SEPARATORS).startswith(UNSAFE_START):
            raise ValueError(
                f"{name}: statement {number} starts with {UNSAFE_START!r}, which"
                " is not safe to send"
            )


def definition(function: Function) -> str:
    """The command that defines a function (FUNCDEF, p. 4-78): its text
    as it is, between a delimiter it has not got.  Raises ValueError as
    check_function() does."""
    check_function(function)
    delimiter = _delimiter(function)
    return (
        f"{DEFINE_FUNCTION} {function.name},{delimiter}{function.text}{delimiter}"
        f"{TERMINATOR}"
    )


def parse_date(answer: str) -> date:
    """TIMEDATE?'s answer, MMDDYY, a leading zero there or not; the year
    is taken to be one of CLOCK_YEARS.  Raises ValueError for an answer
    that is no date."""
    text = answer.strip()
    if not text.isascii() or not text.isdigit() or len(text) > DATE_DIGITS:
        raise ValueError(f"not a date as MMDDYY: {answer!r}")
    digits = text.zfill(DATE_DIGITS)
    try:
        return date(
            CLOCK_YEARS.start + int(digits[4:]), int(digits[:2]), int(digits[2:4])
        )
    except ValueError as error:
        raise ValueError(f"not a date as MMDDYY: {answer!r}") from error


def parse_catalog(answer: str) -> Catalog:
    """CATALOG?'s answer: the listing, a line feed, `BYTES FREE` and a
    number.  Raises ValueError for any other."""
    listing, _, last = answer.strip("\r\n").rpartition("\n")
    free = BYTES_FREE.fullmatch(last.strip())
    if free is None:
        raise ValueError(f"no bytes free in the catalog: {answer!r}")
    entries = []
    # Blanks only: a name the module made itself can start with a control
    # character (p. 4-50).
    for text in filter(
        None, (e.strip(" \r\n") for e in listing.split(ENTRY_SEPARATOR))
    ):
        entry = CATALOG_ENTRY.fullmatch(text)
        if entry is None:
            raise ValueError(f"not a catalog entry: {text!r}")
        entries.append(
            Entry(
                name=entry["name"],
                kind=entry["kind"],
                size=int(entry["size"]),
                title=entry["title"],
                stamp=entry["stamp"],
            )
        )
    return Catalog(entries=tuple(entries), free=int(free["free"]))


def card_files(names: Collection[str]) -> list[str]:
    """The card file of each name, `NAME.DLP` or `NAME.LMT`, from
    `NAME.DLP`, or `NAME.LIM` or `NAME.LMT` for a limit line (85620-90041,
    pp. 4-43 and 4-45).  Raises ValueError for a name that is none; one
    given twice; names alike in their first CARD_NAME_LENGTH characters,
    which would be one file on the card; and a name longer than that,
    which the module would cut (p. 4-45)."""
    files = []
    for name in names:
        parts = CARD_FILE.fullmatch(name)
        if parts is None:
            raise ValueError(
                f"{name!r}: not NAME.DLP or NAME.LIM, the name 1 to 16 of A to Z,"
                " 0 to 9 and underscore"
            )
        files.append(f"{parts['name']}.{CARD_SUFFIXES[parts['kind']]}")
    if twice := [file for file, count in Counter(files).items() if count > 1]:
        raise ValueError(f"given more than once: {', '.join(twice)}")
    # Each file as the card would keep it -> the files given for it.
    kept: dict[str, list[str]] = {}
    for file in files:
        name, _, suffix = file.partition(".")
        kept.setdefault(f"{name[:CARD_NAME_LENGTH]}.{suffix}", []).append(file)
    if alike := [
        f"{', '.join(given)} as {file}"
        for file, given in kept.items()
        if len(given) > 1
    ]:
        raise ValueError(f"one file on the card: {'; '.join(alike)}")
    if cut := [
        file for file in files if len(file.partition(".")[0]) > CARD_NAME_LENGTH
    ]:
        raise ValueError(
            f"longer than {CARD_NAME_LENGTH} characters, which a card file's name"
            f" is cut to: {', '.join(cut)}"
        )
    return files


def commands(sweep: Sweep) -> list[str]:
    """The center before the span: the analyzer narrows a span the center
    leaves no room for, and the span sent after sets it right.  The
    attenuation, or its coupling, before the reference level: the analyzer
    keeps a reference level within what the attenuation it has allows,
    without an error, and the attenuation sent after does not set it
    right.  Each other coupled setting after those it is coupled to, and
    the detector after the video bandwidth, which can select one."""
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
        ATTENUATION_DB.set_or_auto(sweep.attenuation_dB),
        REFERENCE_LEVEL.command(sweep.reference_level_dBm),
        RESOLUTION_BANDWIDTH_HZ.set_or_auto(sweep.resolution_bandwidth_hz),
        VIDEO_BANDWIDTH_HZ.set_or_auto(sweep.video_bandwidth_hz),
        SWEEP_TIME_S.set_or_auto(sweep.sweep_time_s),
        DETECTOR.command(sweep.detector),
        *(
            []
            if sweep.division_dB is None
            else [DIVISION_DB_SETTING.command(sweep.division_dB)]
        ),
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
    # The highest reference level over the attenuation, dB: asked for 10 dB
    # more at 10 dB, the bench's 8560E set 0 dBm (`phase_noise.band_sweep()`).
    MAX_REFERENCE_OVER_ATTENUATION_DB = -10.0
    ATTENUATIONS_DB = (0, 10, 20, 30, 40, 50, 60, 70)
    DIVISIONS_DB = (1, 2, 5, 10)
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
    # What SRCPWR, SRCPOFS and SRCPSWP take (Option 002).
    TRACKING_GENERATOR_LEVEL_RANGE_DBM = (-10.0, 2.8)
    TRACKING_GENERATOR_OFFSET_RANGE_DB = (-100.0, 100.0)
    POWER_SWEEP_RANGE_DB = (0.0, 12.75)
    # What NRL takes, dB, and NRPOS, divisions from the bottom.
    NORMALIZED_REFERENCE_LEVEL_RANGE_DB = (-100.0, 100.0)
    NORMALIZED_REFERENCE_POSITION_RANGE = (0.0, 10.0)

    def check_sweep(self, sweep: Sweep) -> None:
        """As `SpectrumAnalyzer.check_sweep()`, and raises ValueError for a
        reference level above what the attenuation given allows, which the
        analyzer would take and lower."""
        super().check_sweep(sweep)
        attenuation_dB = sweep.attenuation_dB
        if attenuation_dB is None:
            return
        highest = attenuation_dB + self.MAX_REFERENCE_OVER_ATTENUATION_DB
        if sweep.reference_level_dBm > highest:
            raise ValueError(
                f"reference level {sweep.reference_level_dBm:g} dBm above"
                f" {highest:g}, the highest at {attenuation_dB} dB of attenuation"
            )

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
        codes = self.error_codes()
        self.errors_at_open = [_described(code) for code in codes]
        # The hardware errors listed when the connection opened.
        self._baseline: frozenset[int] = frozenset()
        for code in codes:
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
            _described(code)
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
        detector coupled, amplitudes in dBm.  Normalization is off, and
        the tracking generator's level -10 dBm, its offset 0 dB and its
        power sweep range 10 dB (each command's "Preset State"); its
        output is off, as the 8560E tried on left it, which the table does
        not list."""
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
        with self._timeout(timeout_s):
            self.wait()

    def find_peak(self) -> MarkerState:
        """As SpectrumAnalyzer's.  With no trace point above the peak
        threshold, the marker goes to the center of the trace."""
        self.set(PEAK_SEARCH)
        return self._marker()

    def _marker(self) -> MarkerState:
        return MarkerState(
            frequency_hz=self.get(MARKER_HZ),
            amplitude=self.get(MARKER_AMPLITUDE),
            unit=self.get(AMPLITUDE_UNIT),
        )

    def _check_marker(self, frequency_hz: float) -> None:
        check_range("marker", frequency_hz, self.FREQUENCY_RANGE_HZ, unit="Hz")

    def read_marker(self, *, frequency_hz: float) -> MarkerState:
        """As SpectrumAnalyzer's (`MKN`, p. 523).  Raises ValueError,
        before anything is sent, for a frequency the analyzer has not got;
        one outside the trace puts the marker at the trace's end."""
        self._check_marker(frequency_hz)
        self.set(MARKER_NORMAL_HZ.command(frequency_hz))
        return self._marker()

    def read_noise_marker(self, *, frequency_hz: float) -> MarkerState:
        """As SpectrumAnalyzer's (`MKNOISE`, p. 525): the marker noise is
        turned on, read and turned off.  The amplitude is in the amplitude
        unit, in 1 Hz.  Raises as `read_marker()` does."""
        self._check_marker(frequency_hz)
        self.set(MARKER_NORMAL_HZ.command(frequency_hz), MARKER_NOISE_ON)
        try:
            return self._marker()
        finally:
            self.set(MARKER_NOISE_OFF)

    def has_tracking_generator(self) -> bool:
        """Whether ID? lists Option 002."""
        return TRACKING_GENERATOR in self.options()

    def _set_tracking_generator(self, on: bool) -> None:
        self.set(SOURCE_ON if on else SOURCE_OFF)

    def _set_tracking_generator_level(self, level_dBm: float) -> None:
        self.set(SOURCE_POWER.command(level_dBm))

    def _tracking_generator(self) -> TrackingGeneratorState:
        """The level, the offset added; whether the output is on has no
        query."""
        return TrackingGeneratorState(on=None, level_dBm=self.get(SOURCE_POWER))

    def set_tracking_generator_offset(self, *, offset_dB: float) -> None:
        """What the tracking generator's displayed level is offset by, for
        a loss or a gain after it (`SRCPOFS`).  Raises ValueError outside
        TRACKING_GENERATOR_OFFSET_RANGE_DB and NoTrackingGenerator without
        Option 002, before anything is set."""
        check_range(
            "tracking generator offset",
            offset_dB,
            self.TRACKING_GENERATOR_OFFSET_RANGE_DB,
            unit="dB",
        )
        self.require_tracking_generator()
        self.set(SOURCE_OFFSET_DB.command(offset_dB))

    def tracking_generator_offset(self) -> float:
        """The offset, dB.  Raises NoTrackingGenerator without Option
        002."""
        self.require_tracking_generator()
        return self.get(SOURCE_OFFSET_DB)

    def set_power_sweep(self, *, on: bool) -> None:
        """The power sweep on or off (`SRCPSWP`): on, the tracking
        generator's level rises over each sweep from the level set, by the
        range.  Raises NoTrackingGenerator without Option 002."""
        self.require_tracking_generator()
        self.set(POWER_SWEEP_ON if on else POWER_SWEEP_OFF)

    @classmethod
    def check_power_sweep_range(cls, range_dB: float) -> None:
        """Raises ValueError outside POWER_SWEEP_RANGE_DB."""
        check_range("power sweep range", range_dB, cls.POWER_SWEEP_RANGE_DB, unit="dB")

    def set_power_sweep_range(self, *, range_dB: float) -> None:
        """How far the power sweep raises the level.  Raises ValueError
        outside POWER_SWEEP_RANGE_DB and NoTrackingGenerator without Option
        002, before anything is set."""
        self.check_power_sweep_range(range_dB)
        self.require_tracking_generator()
        self.set(POWER_SWEEP_DB.command(range_dB))

    def power_sweep_range(self) -> float:
        """The power sweep's range, dB; whether it is on has no query.
        Raises NoTrackingGenerator without Option 002."""
        self.require_tracking_generator()
        return self.get(POWER_SWEEP_DB)

    def set_leveling(self, *, leveling: Leveling) -> None:
        """Level the tracking generator's output internally or from the
        ALC input (`SRCALC`).  External with nothing at the input leaves
        the output unleveled, above the level set.  Raises
        NoTrackingGenerator without Option 002."""
        self.require_tracking_generator()
        self.set(SOURCE_LEVELING.command(leveling))

    def peak_tracking(self) -> None:
        """Run the tracking peak routine (`SRCTKPK`), which sets the
        coarse and fine tracking adjusts for the highest response, and
        wait for it, TRACKING_PEAK_TIMEOUT_S at most: with the output on
        and a thru connected.  Raises NoTrackingGenerator without Option
        002; TimeoutError as `_send_slowly()` does; InstrumentError if the
        analyzer lists an error."""
        self.require_tracking_generator()
        self._send_slowly(
            TRACKING_PEAK, timeout_s=TRACKING_PEAK_TIMEOUT_S, what="SRCTKPK"
        )
        self.check_errors("SRCTKPK refused")

    def store_thru(self) -> None:
        """Store the trace as the thru normalization subtracts
        (`STORETHRU`): into trace B and the analyzer's nonvolatile memory,
        with the state in state register 9, written over."""
        self.set(STORE_THRU)

    def set_normalization(self, *, on: bool) -> None:
        """Normalization on or off (`NORMLIZE`): on, trace A is the trace
        less trace B, the stored thru, at the normalized reference."""
        self.set(NORMALIZE.command(on))

    @classmethod
    def check_normalized_reference(
        cls, *, level_dB: float | None = None, position: float | None = None
    ) -> None:
        """Raises ValueError for a level outside
        NORMALIZED_REFERENCE_LEVEL_RANGE_DB or a position outside
        NORMALIZED_REFERENCE_POSITION_RANGE."""
        if level_dB is not None:
            check_range(
                "normalized reference level",
                level_dB,
                cls.NORMALIZED_REFERENCE_LEVEL_RANGE_DB,
                unit="dB",
            )
        if position is not None:
            check_range(
                "normalized reference position",
                position,
                cls.NORMALIZED_REFERENCE_POSITION_RANGE,
            )

    def set_normalized_reference(
        self, *, level_dB: float | None = None, position: float | None = None
    ) -> None:
        """The normalized trace's reference: its position, divisions from
        the bottom graticule line (`NRPOS`), then its level, dB (`NRL`);
        None leaves one as it is.  Raises ValueError as
        `check_normalized_reference()` does, before anything is set."""
        self.check_normalized_reference(level_dB=level_dB, position=position)
        commands = []
        if position is not None:
            commands.append(NORMALIZED_REFERENCE_POSITION.command(position))
        if level_dB is not None:
            commands.append(NORMALIZED_REFERENCE_LEVEL_DB.command(level_dB))
        if commands:
            self.set(*commands)

    def normalization(self) -> Normalization:
        """The normalization as the analyzer has it."""
        return Normalization(
            on=self.get(NORMALIZE),
            reference_level_dB=self.get(NORMALIZED_REFERENCE_LEVEL_DB),
            reference_position=self.get(NORMALIZED_REFERENCE_POSITION),
        )

    def plot(self) -> str:
        """The display as HP-GL, for a plotter: the analyzer has no bitmap
        dump.  ee_instruments.hpgl draws it.  Raises TimeoutError, after a
        device clear, which presets, if none comes."""
        self.write(PLOT)
        with self._timeout(PLOT_TIMEOUT_S, settle=True):
            return self.read()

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
        answers = []
        with self._timeout(DRAIN_TIMEOUT_S):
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

    def _check_module_errors(self) -> None:
        """Raises InstrumentError if one of the module's errors was listed
        when the connection opened: errors() passes over it from then on,
        so a command of the module's that failed with it would not be
        seen."""
        if left := sorted(self._baseline & set(MODULE_ERRORS)):
            raise InstrumentError(
                f"{self.resource_name}: a module error was listed when the"
                " connection opened, so one after would not be seen; open"
                " again, after a preset if it is still listed",
                [str(code) for code in left],
            )

    def _select_device(self, command: str) -> None:
        """Send an `MSDEV` command (85620-90041, p. 4-127) and wait.
        Raises `NoModule` if the analyzer lists a programming error for
        it, as one without a module would; `InstrumentError` for any
        other error."""
        self.write(command)
        self.wait()
        codes = self.error_codes()
        if unknown := [str(c) for c in codes if c in PROGRAMMING_ERRORS]:
            raise NoModule(f"{self.resource_name}: no mass memory module", unknown)
        if listed := [_described(c) for c in codes if c not in self._baseline]:
            raise InstrumentError(f"{self.resource_name}: {command} failed", listed)

    def _select_module(self) -> None:
        """Select the module's memory (`MSDEV MEM`, 85620-90041, p. 4-127).
        Raises as `_select_device()` does."""
        self._select_device(SELECT_MODULE_MEMORY)

    def module_fitted(self) -> bool:
        """Whether a mass memory module is fitted: whether the analyzer
        takes `MSDEV MEM` (85620-90041, p. 4-127), which is sent."""
        try:
            self._select_module()
        except NoModule:
            return False
        return True

    def _module_query(self, query: str) -> str:
        """A query of the module's, after `_select_module()`.  Raises
        TimeoutError, after a device clear, which presets, if no answer
        comes."""
        self._select_module()
        try:
            return self.query(query)
        except TimeoutError:
            self.settle()
            raise

    def catalog(self, *, card: bool = False) -> Catalog:
        """What the module's memory stores and the bytes free (`CATALOG?`,
        85620-90041, p. 4-47; firmware 910116 and later), or with `card`
        what its memory card holds, after `MSDEV CARD` (p. 4-127), which
        leaves the card selected.  Raises `NoModule` without a module;
        `InstrumentError` if the analyzer lists an error, as for no card
        (851, p. 1-19); ValueError for an answer that is no catalog."""
        if card:
            self._select_device(SELECT_CARD)
            try:
                answer = self.query(CATALOG)
            except TimeoutError:
                self.settle()
                raise
        else:
            answer = self._module_query(CATALOG)
        if BYTES_FREE.search(answer) is None:
            # The listing came as a message of its own.
            try:
                answer = f"{answer}\n{self.read()}"
            except TimeoutError:
                self.settle()
                raise
        if card:
            self.check_errors(f"{CATALOG} of the memory card failed")
        try:
            return parse_catalog(answer)
        except ValueError as error:
            raise ValueError(f"{self.resource_name}: {error}") from error

    def free_memory(self) -> int:
        """The module's unused memory in bytes (`MEM?`, 85620-90041,
        p. 4-115).  Raises `NoModule` without a module."""
        self._select_module()
        try:
            return self.get(FREE_MEMORY)
        except TimeoutError:
            self.settle()
            raise

    def _send_slowly(self, command: str, *, timeout_s: float, what: str) -> None:
        """Send a command and wait for it, `timeout_s` at most.  Raises
        TimeoutError, after a device clear, which presets and empties the
        input buffer, if it is not done in that time; `what` names the
        command there."""
        try:
            with self._timeout(timeout_s, settle=True):
                with self._answered():
                    self.write(command)
                self.wait()
        except TimeoutError as error:
            raise TimeoutError(
                f"{self.resource_name}: {what} not done in {timeout_s:g} s"
            ) from error

    def _define(self, function: Function) -> None:
        """Send a function's definition and wait for it, DEFINE_TIMEOUT_S
        at most.  Raises TimeoutError as `_send_slowly()` does;
        InstrumentError if the analyzer lists an error."""
        what = f"{DEFINE_FUNCTION} {function.name}"
        self._send_slowly(definition(function), timeout_s=DEFINE_TIMEOUT_S, what=what)
        self.check_errors(f"{what} refused")

    def load_functions(self, functions: Collection[Function]) -> None:
        """Define each function in the module (`FUNCDEF`, 85620-90041,
        p. 4-78), in the order given.  Raises ValueError, before anything
        is sent, for a function `check_function()` refuses; `NoModule`
        without a module; `InstrumentError`, before any is defined, if a
        module error was listed when the connection opened;
        `InsufficientMemory`, before any is defined, if
        the texts are more bytes than are free (`MEM?`, p. 4-115);
        `InstrumentError` at the first function the analyzer lists an
        error for, which names it and says how many were defined before:
        those stay."""
        for function in functions:
            check_function(function)
        self._check_module_errors()
        needed = sum(len(function.text) for function in functions)
        if needed > (free := self.free_memory()):
            raise InsufficientMemory(
                f"{self.resource_name}: {len(functions)} functions of {needed}"
                f" bytes, and {free} bytes free"
            )
        for done, function in enumerate(functions):
            try:
                self._define(function)
            except InstrumentError as error:
                raise InstrumentError(
                    f"{self.resource_name}: {DEFINE_FUNCTION} {function.name}"
                    f" refused, after {done} of {len(functions)} functions were"
                    " defined",
                    error.errors,
                ) from error
            logger.info("%s: defined %s", self.resource_name, function.name)

    def _change_module(self, *commands: str) -> None:
        """Send each command that changes what the module holds, wait
        and check.  Raises `NoModule` without a module; `InstrumentError`,
        before any command is sent, if a module error was listed when the
        connection opened, and after the first command the analyzer lists
        an error for, which it names."""
        self._select_module()
        self._check_module_errors()
        for command in commands:
            self.write(command)
            self.wait()
            self.check_errors(f"{command} refused")

    def dispose(self, *, name: str) -> None:
        """Delete what the module stores under a name (`DISPOSE`,
        85620-90041, p. 4-63).  The name is as `catalog()` gives it, a
        trace's with its time stamp, and may have the kind after a period
        (`PH_MEAS.DLP`).  Without the kind the first of that name goes,
        of a trace, a variable, a function and a limit line in that order.
        Raises ValueError, before anything is sent, for a name that is
        none, or `ALL` or `ONEOS`; `NoModule` without a module;
        `InstrumentError` if the analyzer lists an error, as for a name
        the module has not (810)."""
        if DISPOSED.fullmatch(name) is None or name in DISPOSE_KEYWORDS:
            raise ValueError(f"not a name to dispose of: {name!r}")
        self._change_module(f"{DISPOSE} {name}{TERMINATOR}")

    def dispose_all(self) -> None:
        """Delete everything the module's memory stores: functions,
        variables, traces and limit lines (`DISPOSE ALL`, 85620-90041,
        p. 4-64).  Raises as `dispose()` does."""
        self._change_module(DISPOSE_ALL)

    def set_clock(self, *, when: datetime) -> None:
        """Set the module's clock to a date and a time of day, as they
        stand in `when` (`SETDATE`, 85620-90041, p. 4-164, then `SETTIME`,
        p. 4-166).  Raises ValueError, before anything is sent, for a year
        not in CLOCK_YEARS: the module takes two digits of it; `NoModule`
        without a module; `InstrumentError` if the analyzer lists an
        error."""
        if when.year not in CLOCK_YEARS:
            raise ValueError(
                f"year {when.year} not from {CLOCK_YEARS.start} to"
                f" {CLOCK_YEARS[-1]}: the module's clock has two digits of it"
            )
        self._change_module(
            f"{SET_DATE} {when:%m%d%y}{TERMINATOR}",
            f"{SET_TIME} {when:%H%M%S}{TERMINATOR}",
        )

    def read_date(self) -> date:
        """The date of the module's clock (`TIMEDATE?`, 85620-90041,
        p. 4-182), its year taken to be one of CLOCK_YEARS.  The manual
        has no query for the time.  Raises `NoModule` without a module;
        ValueError for an answer that is no date."""
        answer = self._module_query(DATE)
        try:
            return parse_date(answer)
        except ValueError as error:
            raise ValueError(f"{self.resource_name}: {DATE} {error}") from error

    def _copy_card(self, header: str, files: list[str]) -> None:
        """Send `header` for each card file, in the order given, each
        waited for CARD_TIMEOUT_S at most and checked.  Raises `NoModule`
        without a module; `InstrumentError`, before any is sent, if a
        module error was listed when the connection opened, and at the
        first file the analyzer lists an error for, which names it and
        says how many were copied before; TimeoutError as
        `_send_slowly()` does."""
        self._select_module()
        self._check_module_errors()
        for done, file in enumerate(files):
            what = f"{header} {file}"
            self._send_slowly(
                f"{header} {CARD_DELIMITER}{file}{CARD_DELIMITER}{TERMINATOR}",
                timeout_s=CARD_TIMEOUT_S,
                what=what,
            )
            self.check_errors(
                f"{what} refused, after {done} of {len(files)} files were copied"
            )
            logger.info("%s: %s", self.resource_name, what)

    def card_store(self, *, names: Collection[str] | None = None) -> list[str]:
        """Copy functions and limit lines from the module's memory to its
        memory card (`CARDSTORE`, 85620-90041, p. 4-45), in the order
        given, and give the card files written.  This is the only way to
        keep a copy of what the module stores: the manual has no query for
        a function's text.  Each name is `NAME.DLP` or `NAME.LIM`, as
        `catalog()` gives it, and goes to `NAME.DLP` or `NAME.LMT` on the
        card (`card_files()`); a file there of the same name is written
        over (p. 4-45).

        With no names, every function and limit line of `catalog()` is
        copied, but for a name that is not A to Z, 0 to 9 and underscore
        (as one the module made itself, p. 4-50), which is passed over and
        logged.  Variables and traces are not copied: `CARDSTORE` takes a
        function or a limit line (p. 4-45), and a variable cannot go on a
        card (p. 4-49).

        A card written by a module of firmware 910116 or later cannot be
        read by a module of earlier firmware (p. 4-45).

        Raises ValueError for what `card_files()` refuses, before
        anything is sent, but for `catalog()` with no names; `NoModule`
        without a module; `InstrumentError` as `_copy_card()` does, as
        for no card (851) or a ROM or write-protected one (852,
        p. 1-19)."""
        if names is None:
            # What the catalog has that a card file can be made of.
            found: list[str] = []
            names = found
            for entry in self.catalog().entries:
                if entry.kind not in CARD_KINDS:
                    continue
                name = f"{entry.name}.{entry.kind}"
                if CARD_FILE.fullmatch(name) is None:
                    logger.warning(
                        "%s: %r not copied: no name a card file can have",
                        self.resource_name,
                        name,
                    )
                    continue
                found.append(name)
        files = card_files(names)
        self._copy_card(CARD_STORE, files)
        return files

    def card_load(self, *, files: Collection[str]) -> None:
        """Copy files from the module's memory card to its memory
        (`CARDLOAD`, 85620-90041, p. 4-43), in the order given.  Each is
        `NAME.DLP`, or `NAME.LIM` or `NAME.LMT` for a limit line, as
        `catalog(card=True)` gives it, the name 1 to 9 characters.  What
        the module does with one of the same name in its memory is not in
        the manual.  A card written by a module of firmware 910116 or
        later cannot be read by a module of earlier firmware (p. 4-43).
        Raises ValueError, before anything is sent, for what
        `card_files()` refuses; `NoModule` without a module;
        `InstrumentError` as `_copy_card()` does, as for no card (851) or
        a file not on it (855, p. 1-19)."""
        self._copy_card(CARD_LOAD, card_files(files))


def _described(code: int) -> str:
    """An error code as errors() gives it: a card's with what it is."""
    if code in PROGRAMMING_ERRORS:
        return str(code)
    return f"{code} ({CARD_ERRORS.get(code, NOT_PROGRAMMING)})"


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


def own_noise(serial_number: str) -> AnalyzerNoise:
    """The noise of the analyzer of a serial number, as specified.  One
    whose prefix cannot be read is taken for an early one, whose figures
    are the higher, and that is logged."""
    match = SERIAL_PREFIX.match(serial_number)
    if match is None:
        logger.warning(
            "serial number %r has no prefix; taking the noise of an early analyzer",
            serial_number,
        )
    prefix = 0 if match is None else int(match.group(1))
    improved = prefix >= IMPROVED_SIDEBANDS_PREFIX
    lower = prefix >= LOWER_NOISE_PREFIX
    return AnalyzerNoise(
        noise_bandwidth_factors=NOISE_BANDWIDTH_FACTORS,
        filters=FILTERS,
        sidebands=SIDEBANDS if improved else EARLY_SIDEBANDS,
        sideband_reference_hz=SIDEBAND_REFERENCE_HZ,
        displayed_noise_dBm=(
            (
                DISPLAYED_NOISE_FROM_HZ,
                LOWER_DISPLAYED_NOISE_DBM if lower else EARLY_DISPLAYED_NOISE_DBM,
            ),
            *DISPLAYED_NOISE_DBM,
        ),
        displayed_noise_bandwidth_hz=DISPLAYED_NOISE_BANDWIDTH_HZ,
        display_range_dB=DISPLAY_RANGE_DB,
        division_dB=DIVISION_DB,
        trace_step_dB=TRACE_STEP_DB,
        noise_marker_points=NOISE_MARKER_POINTS,
    )


def _identify(analyzer: HP8560E, args: argparse.Namespace) -> None:
    print(analyzer.identity())
    print(f"serial number {analyzer.serial_number()}")
    print(f"firmware {analyzer.firmware_revision()}")


def _drain(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """The answers left waiting from before, which opening read."""
    for answer in analyzer.drained:
        print(answer)


@contextlib.contextmanager
def _preset_after(analyzer: HP8560E) -> Iterator[None]:
    """Preset the analyzer after the block, whether it ends, fails or is
    interrupted, so that it is not left as a measurement set it (at 0 dB,
    the mixer unguarded).  After a block that failed, a preset that fails
    too is printed to stderr and the block's error raised."""
    try:
        yield
    except BaseException:
        try:
            analyzer.preset()
        except (InstrumentError, pyvisa.errors.Error, OSError) as error:
            print(f"preset after the failure failed too: {error}", file=sys.stderr)
        raise
    analyzer.preset()


def _preset(analyzer: HP8560E, args: argparse.Namespace) -> None:
    analyzer.preset()


def _status(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """The sweep, and with Option 002 the tracking generator and the
    normalization."""
    for name, value in dataclasses.asdict(analyzer.sweep()).items():
        print(f"{name}: {value}")
    spectrum_analyzer_cli.print_tracking_generator(analyzer)
    if not analyzer.has_tracking_generator():
        return
    prefix = spectrum_analyzer_cli.PREFIX
    print(f"{prefix}offset_dB: {analyzer.tracking_generator_offset()}")
    print(f"power_sweep_range_dB: {analyzer.power_sweep_range()}")
    for name, value in dataclasses.asdict(analyzer.normalization()).items():
        print(f"normalization_{name}: {value}")


def _checktrackinggenerator(args: argparse.Namespace) -> None:
    spectrum_analyzer_cli.check_tracking_generator(HP8560E, args)


def _trackingpeak(analyzer: HP8560E, args: argparse.Namespace) -> None:
    analyzer.peak_tracking()


def _checkpowersweep(args: argparse.Namespace) -> None:
    if args.range is not None:
        HP8560E.check_power_sweep_range(args.range)


def _powersweep(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """Off before a range, a range before on."""
    on = cli.ON_OFF[args.state]
    if not on:
        analyzer.set_power_sweep(on=False)
    if args.range is not None:
        analyzer.set_power_sweep_range(range_dB=args.range)
    if on:
        analyzer.set_power_sweep(on=True)


def _poweroffset(analyzer: HP8560E, args: argparse.Namespace) -> None:
    analyzer.set_tracking_generator_offset(offset_dB=args.offset)


def _leveling(analyzer: HP8560E, args: argparse.Namespace) -> None:
    analyzer.set_leveling(leveling=args.leveling)


def _storethru(analyzer: HP8560E, args: argparse.Namespace) -> None:
    analyzer.store_thru()


def _checknormalize(args: argparse.Namespace) -> None:
    HP8560E.check_normalized_reference(
        level_dB=args.reference_level, position=args.reference_position
    )


def _normalize(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """Off before the reference, the reference before on."""
    on = cli.ON_OFF[args.state]
    if not on:
        analyzer.set_normalization(on=False)
    analyzer.set_normalized_reference(
        level_dB=args.reference_level, position=args.reference_position
    )
    if on:
        analyzer.set_normalization(on=True)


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
    """Set a sweep, take it, and print its peak.  An attenuation below
    phase_noise.MIN_ATTENUATION_DB is refused, before it is set, if
    anything in the band would be above the mixer's limit through it
    (phase_noise.check_band())."""
    if (
        args.attenuation is not None
        and args.attenuation < phase_noise.MIN_ATTENUATION_DB
    ):
        _check_model(analyzer, "the band checked below 10 dB")
        phase_noise.check_band(analyzer, args.attenuation)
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


def _print_marker(marker: MarkerState, per: str = "") -> None:
    print(f"{marker.frequency_hz:.1f} Hz {marker.amplitude} {marker.unit}{per}")


def _peak(analyzer: HP8560E, args: argparse.Namespace) -> None:
    _print_marker(analyzer.find_peak())


def _marker(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """The trace at a frequency, or with --noise the noise there in 1 Hz."""
    if args.noise:
        _print_marker(analyzer.read_noise_marker(frequency_hz=args.frequency), "/Hz")
    else:
        _print_marker(analyzer.read_marker(frequency_hz=args.frequency))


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
    """Write the revision, then each query and its answer."""
    dumped = {provenance.NAME: provenance.revision(), **analyzer.dump_state()}
    text = json.dumps(dumped, indent=1) + "\n"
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


def _dump(
    analyzer: HP8560E, file: Path, memory: range, name: str, *, resume: bool
) -> None:
    """`memory` into `file` (memory_dump.dump())."""
    memory_dump.dump(
        file,
        lambda offsets: analyzer.read_memory(memory[offsets.start : offsets.stop]),
        name=name,
        units=len(memory),
        chunk=ROM_CHUNK,
        resume=resume,
    )


def _dumpcal(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """The configuration memory, which holds the calibration constants."""
    _dump(
        analyzer, args.file, CONFIGURATION_MEMORY, "configuration memory", resume=False
    )


def _dumprom(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """The program ROM, appended to the file a chunk at a time: a file
    already there is taken for the start of the dump, and the rest is
    read."""
    _dump(analyzer, args.file, PROGRAM_ROM, "program ROM", resume=True)


def _grab(analyzer: HP8560E, args: argparse.Namespace) -> None:
    grab(analyzer.plot(), file=args.file, raw=args.hpgl)


def _catalog(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """What the module or its card stores, a line each: the name, the
    kind and the bytes, and a trace on the card's title and time stamp;
    then the bytes free."""
    catalog = analyzer.catalog(card=args.card)
    for entry in catalog.entries:
        trace = "" if entry.title is None else f" {entry.title} {entry.stamp}"
        print(f"{entry.name} {entry.kind} {entry.size}{trace}")
    print(f"{catalog.free} bytes free")


def _checkloaddlp(args: argparse.Namespace) -> None:
    """Read the functions and refuse, before the analyzer is opened, one
    that is not sent."""
    args.functions = read_functions(args.paths)


def _loaddlp(analyzer: HP8560E, args: argparse.Namespace) -> None:
    analyzer.load_functions(args.functions)
    print(f"{len(args.functions)} functions defined")


def _dispose(analyzer: HP8560E, args: argparse.Namespace) -> None:
    analyzer.dispose(name=args.name)


def _disposeall(analyzer: HP8560E, args: argparse.Namespace) -> None:
    analyzer.dispose_all()


def _checkcardstore(args: argparse.Namespace) -> None:
    """Refuse, before the analyzer is opened, names that would not be
    copied as they are."""
    card_files(args.names)


def _cardstore(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """The names given, or with none everything the card takes; print
    each card file written."""
    for file in analyzer.card_store(names=args.names or None):
        print(file)


def _checkcardload(args: argparse.Namespace) -> None:
    """Refuse, before the analyzer is opened, files that are none."""
    card_files(args.files)


def _cardload(analyzer: HP8560E, args: argparse.Namespace) -> None:
    analyzer.card_load(files=args.files)


def _date(analyzer: HP8560E, args: argparse.Namespace) -> None:
    print(analyzer.read_date().isoformat())


def _setclock(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """To the time given, or the computer's local time."""
    analyzer.set_clock(when=args.when or datetime.now().astimezone())


def _check_apart(outputs: Iterable[Path | None], inputs: Iterable[Path | None]) -> None:
    """Raises ValueError for an output that is an input, or another output:
    the same path, or, where both are there, the same file (a link to it,
    hard or symbolic), which writing it would destroy."""
    seen = [path for path in inputs if path is not None]
    for output in filter(None, outputs):
        for other in seen:
            if output.resolve() == other.resolve() or (
                output.exists() and other.exists() and os.path.samefile(output, other)
            ):
                raise ValueError(f"{output}: the same file as {other}, not written")
        seen.append(output)


def _checkphasenoise(args: argparse.Namespace) -> None:
    """Refuse, before the analyzer is opened, a run's file there already,
    offsets and integration limits that are none, an output that is the
    DANL file or another output, and a plot that could not be written;
    without matplotlib that ends the command with its message."""
    _check_apart([args.file, args.csv, args.plot], [args.danl])
    if args.file.exists():
        raise FileExistsError(f"{args.file}: there already, not written over")
    phase_noise.decades(min_offset_hz=args.min_offset, max_offset_hz=args.max_offset)
    if args.label is not None:
        phase_noise.check_label(args.label)
    if args.integrate is not None:
        low_hz, high_hz = args.integrate
        if not args.min_offset <= low_hz < high_hz <= args.max_offset:
            raise ValueError(
                f"integration from {low_hz} to {high_hz} Hz not rising within the"
                " offsets measured"
            )
    if args.plot is not None:
        try:
            phase_noise.check_plot(args.plot)
        except ImportError as error:
            sys.exit(str(error))
    args.measured = None if args.danl is None else _read_danl(args.danl)


def _read(file: Path, parse: Callable[[str], V]) -> tuple[V, str]:
    """A file's text, ASCII, as `parse` reads it, its refusal named with
    the file, and the SHA-256 of its bytes, in hex: which file it is,
    edited or not."""
    data = file.read_bytes()
    try:
        return parse(data.decode("ascii")), hashlib.sha256(data).hexdigest()
    except (UnicodeDecodeError, ValueError) as error:
        raise ValueError(f"{file}: {error}") from error


def _read_danl(file: Path) -> tuple[danl.Danl, MeasuredNoise]:
    """A DANL file, and what says which it is."""
    measured, sha256 = _read(file, danl_file.parse)
    return measured, MeasuredNoise(file=file.name, when=measured.when, sha256=sha256)


def _check_serial(file: Path, of: str, serial_number: str) -> None:
    """Raises ValueError for a file of another analyzer than the serial
    number's."""
    if of != serial_number:
        raise ValueError(f"{file}: of serial number {of}, not {serial_number}")


def _analyzer_noise(
    serial_number: str,
    read: tuple[danl.Danl, MeasuredNoise] | None,
    run_when: datetime,
) -> tuple[AnalyzerNoise, MeasuredNoise | None]:
    """`own_noise()` of a serial number, and with a DANL file, as
    `_read_danl()` read it, its displayed noise as measured, and what says
    so; a file measured more than `phase_noise.MAX_AGE` from the run is
    warned of on stderr.  Raises ValueError for a file of another serial
    number."""
    specified = own_noise(serial_number)
    if read is None:
        return specified, None
    measured, which = read
    if measured.serial_number != serial_number:
        raise ValueError(
            f"{which.file}: of serial number {measured.serial_number}, not"
            f" {serial_number}"
        )
    if which.stale(run_when):
        print(
            f"warning: {which.file}: measured {which.when.isoformat(sep=' ')}, more"
            f" than {phase_noise.MAX_AGE.days} days from the run's"
            f" {run_when.isoformat(sep=' ')}: used still",
            file=sys.stderr,
        )
    return danl.analyzer_noise(specified, measured), which


def _warn_uncovered(
    measured: danl.Danl | None, measurement: phase_noise.PhaseNoise
) -> None:
    """Warn on stderr of each decade tuned, through a resolution bandwidth
    or at a reference level at the mixer, outside a DANL file's, where the
    specified displayed noise is taken."""
    if measured is None:
        return
    first, last = measured.points[0], measured.points[-1]
    highest = danl.mixer_levels_dBm(measured)[-1]
    for decade in measurement.decades:
        low_hz = decade.carrier.frequency_hz + decade.offset_hz
        high_hz = low_hz + decade.offset_hz * (phase_noise.DECADE - 1)
        level = decade.reference_level_dBm
        mixer = phase_noise.mixer_level_dBm(level, measurement.attenuation_dB)
        bandwidth_hz = decade.resolution_bandwidth_hz
        if not danl.covers(
            measured,
            low_hz=low_hz,
            high_hz=high_hz,
            resolution_bandwidth_hz=bandwidth_hz,
            mixer_level_dBm=mixer,
        ):
            bandwidths = ",".join(
                f"{measured_hz:g}"
                for measured_hz in measured.settings.resolution_bandwidths_hz
            )
            print(
                f"warning: the decade from {decade.offset_hz:g} Hz, tuned to"
                f" {low_hz:.1f} to {high_hz:.1f} Hz through {bandwidth_hz:g} Hz"
                f" at a reference level of {level:g} dBm, {mixer:g} dBm at the"
                f" mixer, is not all within the displayed noise measured from"
                f" {first.frequency_hz:g} to {last.frequency_hz:g} Hz through"
                f" {bandwidths} Hz at up to {highest:g} dBm at the mixer: the"
                " specified is taken outside it, and above its levels the"
                " greater of the specified and its highest's",
                file=sys.stderr,
            )


def _now() -> datetime:
    """The time now, in the local zone, to the second, as a file has it."""
    return datetime.now().astimezone().replace(microsecond=0)


def _measurephasenoise(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """Measure; print the carrier, how many points carry each flag, each
    spur, the cross-checks and the integrals asked for; write the run as JSON, and
    the CSV and the plot asked for.  Integrals the points measured do not
    allow raise ValueError after the run is written, without them.  With
    --danl, the analyzer's displayed noise is the file's, refused unless of
    this analyzer."""
    _check_model(analyzer, "the band checked below 10 dB and the noise")
    serial_number = analyzer.serial_number()
    when = _now()
    noise, measured_noise = _analyzer_noise(serial_number, args.measured, when)
    settings = phase_noise.Settings(
        carrier_hz=args.carrier,
        min_offset_hz=args.min_offset,
        max_offset_hz=args.max_offset,
        points_per_decade=args.points_per_decade,
        carrier_offscreen_dB=args.carrier_offscreen,
        attenuation_dB=args.attenuation,
        cross_check=args.cross_check,
    )
    identity, firmware = analyzer.identity(), analyzer.firmware_revision()
    # Before the block that presets: settings refused change nothing.
    phase_noise.check(
        analyzer,
        noise,
        carrier_hz=settings.carrier_hz,
        min_offset_hz=settings.min_offset_hz,
        max_offset_hz=settings.max_offset_hz,
        points_per_decade=settings.points_per_decade,
        carrier_offscreen_dB=settings.carrier_offscreen_dB,
        attenuation_dB=settings.attenuation_dB,
    )
    with _preset_after(analyzer):
        measurement = phase_noise.measure(
            analyzer,
            noise,
            carrier_hz=settings.carrier_hz,
            min_offset_hz=settings.min_offset_hz,
            max_offset_hz=settings.max_offset_hz,
            points_per_decade=settings.points_per_decade,
            carrier_offscreen_dB=settings.carrier_offscreen_dB,
            attenuation_dB=settings.attenuation_dB,
            cross_check_marker=settings.cross_check,
        )
    carrier = measurement.carrier
    print(
        f"carrier {carrier.frequency_hz:.1f} Hz {carrier.level_dBm} dBm,"
        f" attenuation {measurement.attenuation_dB} dB"
    )
    if measured_noise is not None:
        print(f"the analyzer's displayed noise: {_noise_text(measured_noise)}")
        _warn_uncovered(args.measured[0], measurement)
    if measurement.attenuation_dB != 0:
        print(
            f"warning: {measurement.attenuation_dB} dB of attenuation, not 0:"
            f" the analyzer's own noise is {measurement.attenuation_dB} dB higher"
            " against the carrier; "
            + (
                f"--attenuation 0 puts it at {carrier.level_dBm} dBm at the mixer"
                if carrier.level_dBm <= phase_noise.MAX_MIXER_DBM
                else "the carrier is too strong for 0 dB"
            ),
            file=sys.stderr,
        )
    low_dBm, high_dBm = phase_noise.OPTIMUM_CARRIER_DBM
    if not low_dBm <= carrier.level_dBm <= high_dBm:
        print(f"carrier not from {low_dBm:g} to {high_dBm:g} dBm, the optimum")
    flagged = Counter(flag for point in measurement.points for flag in point.flags)
    for flag in sorted(flagged):
        print(f"{flag}: {flagged[flag]} of {len(measurement.points)} points")
    for spur in measurement.spurs:
        print(
            f"spur at {spur.offset_hz:.1f} Hz: {spur.level_dBc:.1f} dBc,"
            f" in a {spur.resolution_bandwidth_hz:g} Hz bandwidth"
        )
    for check in measurement.cross_checks:
        print(
            f"cross-check at {check.offset_hz:.1f} Hz,"
            f" {check.resolution_bandwidth_hz:g} Hz bandwidth:"
            f" {check.noise_dBc_Hz:.2f} dBc/Hz, noise marker"
            f" {check.marker_dBc_Hz:.2f}, difference {check.difference_dB:+.2f} dB"
        )
    integrated = None
    # Why the integrals asked for were not made, once the run is written.
    not_integrated: ValueError | None = None
    if args.integrate is not None:
        low_hz, high_hz = args.integrate
        try:
            integrated = phase_noise.integrals(
                measurement.points,
                low_hz=low_hz,
                high_hz=high_hz,
                spurs=measurement.spurs,
            )
        except ValueError as error:
            # The points measured with a noise value span none of the
            # limits: the run is what there is, and is kept.
            not_integrated = error
        else:
            print(
                phase_noise.integrals_text(integrated, carrier_hz=carrier.frequency_hz)
            )
    run = phase_noise.Run(
        when=when,
        identity=identity,
        serial_number=serial_number,
        firmware=firmware,
        settings=settings,
        measurement=measurement,
        integrals=integrated,
        label=args.label,
        measured_noise=measured_noise,
    )
    text = phase_noise_file.as_json(run)
    with args.file.open("x", encoding="ascii") as file:
        file.write(text)
    if args.csv is not None:
        args.csv.write_text(phase_noise.as_csv(measurement), encoding="ascii")
    if args.plot is not None:
        phase_noise.plot([run], args.plot, noise=noise)
    if not_integrated is not None:
        raise ValueError(
            f"not integrated: {not_integrated}; the run is in {args.file},"
            " without integrals"
        )


def _noise_text(measured_noise: MeasuredNoise | None) -> str:
    """Which displayed noise the analyzer's own noise is of."""
    return "specified" if measured_noise is None else f"measured, {measured_noise}"


def _plotphasenoise(args: argparse.Namespace) -> None:
    """Draw saved runs, each with the label given for it and integrated
    between the offsets given, which prints its integrals; no analyzer is
    opened.  The analyzer's displayed noise is the --danl file's, refused
    unless of each run's analyzer, or else the specified; a run whose file
    has the other is flagged again with it (`phase_noise.reflag()`), which
    stderr says.  A --floor file, refused unless of one of the runs, by
    the SHA-256 of its file, and its analyzer, flags that run's points
    against its floor in place of the displayed noise (`noise_floor.flag()`);
    stderr says so, and of a floor measured more than `phase_noise.MAX_AGE`
    from its run or without each of its points.  Two floors of a run are
    refused."""
    *files, picture = args.files
    if not files:
        raise ValueError("give a run's file, or several, then the plot's")
    _check_apart([picture], [*files, args.danl, *(args.floor or ())])
    measured = None if args.danl is None else _read_danl(args.danl)
    floors = {path: _read(path, noise_floor_file.parse)[0] for path in args.floor or ()}
    try:
        phase_noise.check_plot(picture)
    except ImportError as error:
        sys.exit(str(error))
    labels = args.label or [None] * len(files)
    if len(labels) != len(files):
        raise ValueError(f"{len(labels)} labels for {len(files)} runs")
    for label in filter(None, labels):
        phase_noise.check_label(label)
    runs: list[phase_noise.Run] = []
    # The first run's floor, which the plot draws.
    plotted = None
    # The floors of a run plotted.
    used: set[Path] = set()
    for file, label in zip(files, labels, strict=True):
        run, sha256 = _read(file, phase_noise_file.parse)
        noise, measured_noise = _analyzer_noise(run.serial_number, measured, run.when)
        if run.measured_noise != measured_noise:
            print(
                f"{file}: flagged again with the displayed noise"
                f" {_noise_text(measured_noise)}, in place of"
                f" {_noise_text(run.measured_noise)}",
                file=sys.stderr,
            )
            try:
                run = phase_noise.reflag(run, noise)
            except ValueError as error:
                raise ValueError(f"{file}: {error}") from error
            run = dataclasses.replace(run, measured_noise=measured_noise)
        _warn_uncovered(None if measured is None else measured[0], run.measurement)
        found = [path for path, floor in floors.items() if floor.run_sha256 == sha256]
        if len(found) > 1:
            raise ValueError(f"{found[1]}: of the run {file}, as {found[0]} is")
        for path in found:
            floor = floors[path]
            _check_serial(path, floor.serial_number, run.serial_number)
            run = _floored(run, path, floor, noise, measured_noise)
            if not runs:
                plotted = floor.plotted(path.name)
            used.add(path)
        if label is not None:
            run = dataclasses.replace(run, label=label)
        if args.integrate is not None:
            low_hz, high_hz = args.integrate
            try:
                integrated = phase_noise.integrals(
                    run.measurement.points,
                    low_hz=low_hz,
                    high_hz=high_hz,
                    spurs=run.measurement.spurs,
                )
            except ValueError as error:
                raise ValueError(f"{file}: {error}") from error
            carrier_hz = run.measurement.carrier.frequency_hz
            text = phase_noise.integrals_text(integrated, carrier_hz=carrier_hz)
            print(f"{file}: {text}")
            run = dataclasses.replace(run, integrals=integrated)
        runs.append(run)
    for path, floor in floors.items():
        if path in used:
            continue
        raise ValueError(
            f"{path}: of the run {floor.run_file}, {floor.run_when.isoformat()},"
            " not one of those plotted"
        )
    noise, _ = _analyzer_noise(runs[0].serial_number, measured, runs[0].when)
    phase_noise.plot(runs, picture, noise=noise, floor=plotted)


def _floored(
    run: phase_noise.Run,
    path: Path,
    floor: noise_floor.Floor,
    noise: AnalyzerNoise,
    measured_noise: MeasuredNoise | None,
) -> phase_noise.Run:
    """A run flagged against a floor of it, which stderr says, with a
    warning of a stale floor and of the points it has not."""
    print(
        f"{floor.run_file}: the analyzer's noise is the floor {path} measured"
        f" {floor.when.isoformat(sep=' ')}",
        file=sys.stderr,
    )
    if floor.stale():
        print(
            f"warning: {path}: measured {floor.when.isoformat(sep=' ')}, more than"
            f" {phase_noise.MAX_AGE.days} days from its run's"
            f" {floor.run_when.isoformat(sep=' ')}: used still",
            file=sys.stderr,
        )
    flagged, uncovered = noise_floor.flag(run, floor, noise)
    if uncovered:
        print(
            f"warning: {path}: no floor at {len(uncovered)} of the run's points,"
            f" offsets {min(uncovered):g} to {max(uncovered):g} Hz: the displayed"
            f" noise {_noise_text(measured_noise)} is taken there",
            file=sys.stderr,
        )
    return flagged


def _levels(text: str) -> tuple[float, ...]:
    """Levels separated by commas, as `-60,-50`."""
    return tuple(float(level) for level in text.split(","))


def _bandwidths(text: str) -> tuple[float, ...]:
    """Frequencies separated by commas, as `10,1k`."""
    return tuple(si_number(bandwidth) for bandwidth in text.split(","))


def _plotdanl(args: argparse.Namespace) -> None:
    """Draw a saved measurement, with the specified displayed noise of its
    analyzer, by its serial number; no analyzer is opened."""
    _check_apart([args.picture], [args.file])
    try:
        phase_noise.check_plot(args.picture)
    except ImportError as error:
        sys.exit(str(error))
    measured, _ = _read_danl(args.file)
    danl.plot(
        measured,
        args.picture,
        noise=own_noise(measured.serial_number),
        reference_level_dBm=args.reference_level,
    )


def _checkdanl(args: argparse.Namespace) -> None:
    """Refuse, before the analyzer is opened, a file there already.  The
    grid is checked once the analyzer is open, before anything is set
    (`danl.check()`): without --rbws its bandwidths are of the analyzer's
    noise, by its serial number."""
    if args.file.exists():
        raise FileExistsError(f"{args.file}: there already, not written over")


def _checkfloor(args: argparse.Namespace) -> None:
    """Refuse, before the analyzer is opened, a file there already and a
    run's file not of the form."""
    if args.out.exists():
        raise FileExistsError(f"{args.out}: there already, not written over")
    args.measured_run, args.run_sha256 = _read(args.run, phase_noise_file.parse)


def _measurefloor(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """Measure the floor under a run, refused unless of its analyzer, print
    each point beside the run's reading as it is read, and write the
    measurement as JSON."""
    run = args.measured_run
    _check_model(analyzer, "the band checked below 10 dB and the noise")
    serial_number = analyzer.serial_number()
    _check_serial(args.run, run.serial_number, serial_number)
    identity, firmware = analyzer.identity(), analyzer.firmware_revision()
    when = _now().astimezone(UTC)
    readings = {
        (point.offset_hz, point.resolution_bandwidth_hz): point.noise_dBc_Hz
        for point in run.measurement.points
    }
    print("offset: floor, the run's reading, dBc/Hz")
    points = []
    # Before the block that presets: a run refused changes nothing.
    noise_floor.check(analyzer, run)
    with _preset_after(analyzer):
        for point in noise_floor.measure(analyzer, own_noise(serial_number), run):
            reading = readings.get((point.offset_hz, point.resolution_bandwidth_hz))
            text = "none" if reading is None else f"{reading:.2f}"
            mark = BOUND_MARK if point.bounded else ""
            print(f"{point.offset_hz:.1f} Hz: {mark}{point.floor_dBc_Hz:.2f}, {text}")
            points.append(point)
    floor = noise_floor.Floor(
        when=when,
        identity=identity,
        serial_number=serial_number,
        firmware=firmware,
        run_file=args.run.name,
        run_when=run.when,
        run_sha256=args.run_sha256,
        points=tuple(points),
    )
    text = noise_floor_file.as_json(floor)
    with args.out.open("x", encoding="ascii") as file:
        file.write(text)


def _measuredanl(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """Measure the displayed noise, print each point beside the
    specification's as it is read, and write the measurement as JSON."""
    _check_model(analyzer, "the band checked below 10 dB and the noise")
    serial_number = analyzer.serial_number()
    identity, firmware = analyzer.identity(), analyzer.firmware_revision()
    when = _now().astimezone(UTC)
    specified = own_noise(serial_number)
    bandwidths = tuple(
        sorted(set(args.rbws or danl.decade_bandwidths_hz(HP8560E, specified)))
    )
    widest = bandwidths[-1]
    settings = danl.Settings(
        start_hz=danl.least_start_hz(bandwidths) if args.start is None else args.start,
        stop_hz=(
            danl.highest_hz(HP8560E, resolution_bandwidth_hz=widest)
            if args.stop is None
            else args.stop
        ),
        points_per_decade=args.points_per_decade,
        resolution_bandwidths_hz=bandwidths,
        reference_levels_dBm=tuple(sorted(set(args.reference_levels))),
        attenuation_dB=args.attenuation,
    )
    levels = " ".join(f"{level:g}" for level in settings.reference_levels_dBm)
    # Before the block that presets: settings refused change nothing.
    danl.check(analyzer, settings)
    print(f"dBm/Hz at reference levels {levels} dBm")
    with _preset_after(analyzer):
        points = list(
            _printed(danl.measure(analyzer, specified, settings), settings, specified)
        )
    measured = danl.Danl(
        when=when,
        identity=identity,
        serial_number=serial_number,
        firmware=firmware,
        settings=settings,
        points=tuple(points),
    )
    text = danl_file.as_json(measured)
    with args.file.open("x", encoding="ascii") as file:
        file.write(text)


def _printed(
    points: Iterable[danl.Point], settings: danl.Settings, specified: AnalyzerNoise
) -> Iterator[danl.Point]:
    """Each point, printed as it is read, beside the specification's."""
    for point in points:
        for bandwidth_hz, row, bounds, residuals in zip(
            settings.resolution_bandwidths_hz,
            point.noise_dBm_Hz,
            point.bounded,
            point.residual,
            strict=True,
        ):
            readings = " ".join(
                f"{BOUND_MARK if bounded or residual else ''}{level:.2f}"
                for level, bounded, residual in zip(row, bounds, residuals, strict=True)
            )
            print(
                f"{point.frequency_hz:.1f} Hz, {bandwidth_hz:g} Hz RBW: {readings},"
                f" specified {specified.displayed_dBm_Hz(point.frequency_hz):.2f}"
            )
        yield point


def _today() -> date:
    """The local date, which names the flatness verbs' files."""
    return datetime.now().astimezone().date()


def _flatness_prefix(directory: Path, serial_number: str) -> Path:
    """The flatness files' names, but for their kinds."""
    return directory / FLATNESS_PREFIX.format(serial_number=serial_number, day=_today())


def _output(prefix: Path, suffix: str) -> Path:
    return prefix.with_name(prefix.name + suffix)


def _check_outputs(prefix: Path, suffixes: Collection[str]) -> None:
    """Raises FileExistsError for a file a flatness verb would write that is
    there already."""
    if there := [
        str(_output(prefix, s)) for s in suffixes if _output(prefix, s).exists()
    ]:
        raise FileExistsError(f"not written over: {', '.join(there)}")


def _flatness_corrections(args: argparse.Namespace) -> None:
    """Read the sensor's file and the splitter's ratios into `args`."""
    args.sensor_info = load_sensor(args.sensor)
    args.ratios = (
        [(0.0, args.splitter)]
        if args.splitter_table is None
        else hp_8560e_flatness.parse_splitter(
            args.splitter_table.read_text(encoding="ascii")
        )
    )


def _reduce_flatness(
    prefix: Path,
    readings: list[hp_8560e_flatness.Reading],
    image: bytes,
    args: argparse.Namespace,
    *,
    serial_number: str,
) -> None:
    """Reduce the readings of the analyzer of a serial number against the
    image; write the table, then the new image and its diff once verified,
    each named by `prefix` and its suffix; print each entry and a
    summary."""
    points = hp_8560e_flatness.reduce(
        readings,
        serial_number=serial_number,
        image=image,
        sensor=args.sensor_info,
        splitter=args.ratios,
    )
    _output(prefix, TABLE_SUFFIX).write_text(
        hp_8560e_flatness.table_csv(points, serial_number=serial_number),
        encoding="ascii",
    )
    new = hp_8560e_flatness.flatness_image(image, [p.new_dac for p in points])
    hp_8560e_flatness.verify(image, new)
    changes = hp_8560e_flatness.diff(image, new)
    _output(prefix, IMAGE_SUFFIX).write_bytes(new)
    _output(prefix, DIFF_SUFFIX).write_text(
        hp_8560e_flatness.diff_csv(changes), encoding="ascii"
    )
    for point in points:
        print(
            f"{point.reading.frequency_hz / HZ_PER_MHZ:g} MHz: "
            + hp_8560e_flatness.reads(
                error_dB=point.error_dB, relative_error_dB=point.relative_error_dB
            )
            + f", DAC {point.old_dac} -> {point.new_dac}"
            f" (cal factor {point.cal_factor.source})"
        )
    changed = sum(p.new_dac != p.old_dac for p in points)
    print(
        f"{changed} of {len(points)} DAC words changed, {len(changes)} bytes;"
        f" written to {_output(prefix, IMAGE_SUFFIX)}, nothing to the analyzer"
    )


def _checkflatness(args: argparse.Namespace) -> None:
    """Refuse, before the analyzer is opened, corrections that cannot be
    read, and a generator or meter the settings lack; make the generator."""
    _flatness_corrections(args)
    _find_source(args)


def _find_source(args: argparse.Namespace) -> None:
    """Make the generator `--siggen` names and find the 436A's resource,
    into `args`; a generator or meter the settings lack is refused."""
    args.generator = generators.generator(args.siggen, Config.load(args.config))
    args.meter = cli.resource(args.meter, args, section=hp_436a.CONFIG_SECTION)


def _print_reading(reading: hp_8560e_flatness.Reading) -> None:
    print(
        f"{reading.frequency_hz / HZ_PER_MHZ:g} MHz: meter {reading.meter_dBm:.2f}"
        f" dBm, analyzer {reading.analyzer_dBm:.2f} dBm"
    )


def _check_model(analyzer: HP8560E, what: str) -> None:
    """Raises ValueError for a model other than `MODEL`, whose figures
    `what` is of."""
    model = analyzer.identity().split(SEPARATOR)[0]
    if model != MODEL:
        raise ValueError(f"{what} of the {MODEL} only, not {model}")


def _measureflatness(analyzer: HP8560E, args: argparse.Namespace) -> None:
    """Read the configuration memory and write it; measure, writing the
    readings; then reduce them.  Nothing is written to the analyzer."""
    _check_model(analyzer, "the flatness table")
    hp_8560e_flatness.check(
        analyzer,
        args.generator,
        sensor=args.sensor_info,
        power_dBm=args.power,
        reference_level_dBm=args.reference_level,
    )
    serial_number = analyzer.serial_number()
    prefix = _flatness_prefix(args.out_dir, serial_number)
    _check_outputs(prefix, MEASUREMENT_SUFFIXES)
    image = analyzer.read_memory(CONFIGURATION_MEMORY)
    _output(prefix, DUMP_SUFFIX).write_bytes(image)
    hp_8560e_flatness.check_image(image)
    if (dumped := hp_8560e_flatness.dump_serial(image)) != serial_number:
        raise ValueError(
            f"the memory read holds serial number {dumped}, and {SERIAL_QUERY}"
            f" answers {serial_number}"
        )
    with (
        args.generator as generator,
        hp_436a.HP436A.at(args.meter) as meter,
    ):
        readings = hp_8560e_flatness.measure(
            analyzer,
            generator,
            meter,
            sensor=args.sensor_info,
            power_dBm=args.power,
            reference_level_dBm=args.reference_level,
            report=_print_reading,
        )
    _output(prefix, READINGS_SUFFIX).write_text(
        hp_8560e_flatness.readings_csv(readings, serial_number=serial_number),
        encoding="ascii",
    )
    _reduce_flatness(
        _output(prefix, MEASURED),
        readings,
        image,
        args,
        serial_number=serial_number,
    )


def _reduceflatness(args: argparse.Namespace) -> None:
    """The reduction again, from saved readings and a dump, its files named
    by the readings' serial number and today's date; no analyzer is
    opened."""
    _flatness_corrections(args)
    try:
        serial_number, readings = hp_8560e_flatness.parse_readings(
            args.readings.read_text(encoding="ascii")
        )
    except ValueError as error:
        raise ValueError(f"{args.readings}: {error}") from error
    prefix = _flatness_prefix(args.out_dir, serial_number)
    _check_outputs(prefix, REDUCED_SUFFIXES)
    _reduce_flatness(
        _output(prefix, REDUCED),
        readings,
        args.dump.read_bytes(),
        args,
        serial_number=serial_number,
    )


def _report_path(table: Path) -> Path:
    """Where report-flatness writes unless told: beside the table, its name
    ending REPORT_SUFFIX in place of TABLE_SUFFIX."""
    name = table.name.removesuffix(TABLE_SUFFIX).removesuffix(table.suffix)
    return table.with_name(name + REPORT_SUFFIX)


def _table_day(table: Path) -> date | None:
    """The day a table's name gives, as the flatness verbs name their
    files; None for a name without one."""
    found = FLATNESS_DAY.search(table.name)
    if found is None:
        return None
    try:
        return datetime.strptime(found[1], FLATNESS_DAY_FORMAT).date()  # noqa: DTZ007
    except ValueError:
        return None


def _reportflatness(args: argparse.Namespace) -> None:
    """A table's report, a PDF beside it unless told, written over no file;
    no analyzer is opened."""
    report = args.out or _report_path(args.table)
    _check_apart([report], [args.table])
    try:
        hp_8560e_flatness_report.check(report)
    except ImportError as error:
        sys.exit(str(error))
    if report.exists():
        raise FileExistsError(f"{report}: there already, not written over")
    try:
        serial_number, points = hp_8560e_flatness.parse_table(
            args.table.read_text(encoding="ascii")
        )
    except ValueError as error:
        raise ValueError(f"{args.table}: {error}") from error
    hp_8560e_flatness_report.write(
        points,
        report,
        serial_number=serial_number,
        source=args.table.name,
        day=_table_day(args.table),
    )
    for line in hp_8560e_flatness_report.headlines(points):
        print(line)
    print(f"written to {report}")


def _print_arm_reading(reading: hp_8560e_flatness.ArmReading) -> None:
    print(
        f"{reading.frequency_hz / HZ_PER_MHZ:g} MHz: meter {reading.meter_dBm:.2f}"
        f" dBm, level {reading.level_dBm:.2f} dBm (cal factor"
        f" {reading.cal_factor.source})"
    )


def _measuresplitterarm(args: argparse.Namespace) -> None:
    """One pass of the sensor on a splitter's arm, written to a file not
    there already; no analyzer is opened."""
    if args.file.exists():
        raise FileExistsError(f"{args.file}: there already, not written over")
    sensor = load_sensor(args.sensor)
    _find_source(args)
    hp_8560e_flatness.check_generator(
        args.generator, sensor=sensor, power_dBm=args.power
    )
    with (
        args.generator as generator,
        hp_436a.HP436A.at(args.meter) as meter,
    ):
        readings = hp_8560e_flatness.measure_arm(
            generator,
            meter,
            sensor=sensor,
            power_dBm=args.power,
            report=_print_arm_reading,
        )
    args.file.write_text(hp_8560e_flatness.arm_csv(readings), encoding="ascii")
    print(f"{len(readings)} readings written to {args.file}")


def _arm(path: Path) -> list[tuple[float, float]]:
    """The levels of a pass file.  Raises ValueError, naming the file, for
    one that is not a pass."""
    try:
        return hp_8560e_flatness.parse_arm(path.read_text(encoding="ascii"))
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from None


def _reducesplitter(args: argparse.Namespace) -> None:
    """The splitter table of two passes, the analyzer's arm less the
    meter's, written to a file not there already; nothing is opened."""
    if args.table.exists():
        raise FileExistsError(f"{args.table}: there already, not written over")
    if args.meter_arm.resolve() == args.analyzer_arm.resolve():
        raise ValueError(f"{args.meter_arm}: given for both arms")
    ratios = hp_8560e_flatness.arm_ratios(_arm(args.meter_arm), _arm(args.analyzer_arm))
    args.table.write_text(hp_8560e_flatness.splitter_csv(ratios), encoding="ascii")
    for frequency_hz, ratio_dB in ratios:
        print(f"{frequency_hz / HZ_PER_MHZ:g} MHz: {ratio_dB:+.2f} dB")
    low_dB, high_dB = min(r for _, r in ratios), max(r for _, r in ratios)
    print(
        f"{len(ratios)} ratios, {low_dB:+.2f} to {high_dB:+.2f} dB, written to"
        f" {args.table}"
    )


def _source_arguments(verb: argparse.ArgumentParser) -> None:
    """The generator, its level and the 436A, of a verb that steps the
    generator over the flatness frequencies."""
    verb.add_argument(
        "--siggen", choices=generators.GENERATORS, required=True, help="the source"
    )
    add_resource_argument(
        verb, "--meter", section=hp_436a.CONFIG_SECTION, whose="the 436A"
    )
    verb.add_argument(
        "--power",
        type=float,
        default=hp_8560e_flatness.POWER_DBM,
        metavar="DBM",
        help="the generator's level (default %(default)g)",
    )


def _sensor_argument(verb: argparse.ArgumentParser) -> None:
    verb.add_argument(
        "--sensor",
        type=Path,
        required=True,
        metavar="FILE",
        help="the power sensor's file, in rf_sensors/sensors/: its label's cal"
        " factors, linear between points, the nearest point's outside them",
    )


def _flatness_arguments(verb: argparse.ArgumentParser) -> None:
    """The sensor and the splitter, which measure-flatness and
    reduce-flatness both take."""
    _sensor_argument(verb)
    splitter = verb.add_mutually_exclusive_group()
    splitter.add_argument(
        "--splitter",
        type=float,
        default=0.0,
        metavar="DB",
        help="the splitter's analyzer arm less its meter arm, at every frequency"
        " (default %(default)g)",
    )
    splitter.add_argument(
        "--splitter-table",
        type=Path,
        metavar="FILE",
        help="the same, as CSV of frequency_hz and ratio_dB, linear between rows",
    )


def _danl_argument(verb: argparse.ArgumentParser) -> None:
    verb.add_argument(
        "--danl",
        type=Path,
        metavar="FILE",
        help="the analyzer's displayed noise as measure-danl measured it, of"
        " the same serial number, in place of the specified, which is taken"
        " outside its frequencies, bandwidths and reference levels",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An HP 8560E spectrum analyzer, by HP-IB.  Opening it"
        " sends no device clear, so the front panel's setup stays.",
        epilog=SI_EPILOG,
    )
    cli.add_config_argument(parser)
    add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("identify", help="print the model, serial and firmware")
    verb.set_defaults(act=_identify)
    verb = verbs.add_parser(
        "errors", help="print the error codes listed, which reading clears"
    )
    verb.set_defaults(act=print_errors)
    verb = verbs.add_parser(
        "drain",
        help="print the answers left unread from before, which opening reads"
        " when they put the answers out of step",
    )
    verb.set_defaults(act=_drain)
    verb = verbs.add_parser("preset", help="the preset state")
    verb.set_defaults(act=_preset)
    verb = verbs.add_parser(
        "status",
        help="print the sweep's settings read back, and with Option 002 the"
        " tracking generator's and the normalization's",
    )
    verb.set_defaults(act=_status)
    verb = spectrum_analyzer_cli.add_tracking_generator(verbs)
    verb.set_defaults(
        act=spectrum_analyzer_cli.set_tracking_generator,
        check=_checktrackinggenerator,
    )
    verb = verbs.add_parser(
        "tracking-peak",
        help="run the tracking generator's tracking peak routine and wait for"
        " it: with its output on and a thru connected",
    )
    verb.set_defaults(act=_trackingpeak)
    verb = verbs.add_parser(
        "power-sweep",
        help="turn the tracking generator's power sweep on or off; with"
        " --range, set its range first when turning it on",
    )
    verb.add_argument("state", choices=cli.ON_OFF)
    verb.add_argument("--range", type=float, metavar="DB")
    verb.set_defaults(act=_powersweep, check=_checkpowersweep)
    verb = verbs.add_parser(
        "power-offset",
        help="offset the tracking generator's displayed level, for a loss or"
        " a gain after it",
    )
    verb.add_argument("offset", type=float, metavar="DB")
    verb.set_defaults(act=_poweroffset)
    verb = verbs.add_parser(
        "leveling",
        help="level the tracking generator internally or from the ALC input;"
        " external with nothing there leaves it unleveled, above its level",
    )
    verb.add_argument("leveling", type=Leveling, choices=list(Leveling))
    verb.set_defaults(act=_leveling)
    verb = verbs.add_parser(
        "store-thru",
        help="store the trace as the thru normalization subtracts, over the"
        " one stored and state register 9",
    )
    verb.set_defaults(act=_storethru)
    verb = verbs.add_parser(
        "normalize",
        help="turn normalization on or off: the trace less the stored thru",
    )
    verb.add_argument("state", choices=cli.ON_OFF)
    verb.add_argument("--reference-level", type=float, metavar="DB")
    verb.add_argument(
        "--reference-position",
        type=float,
        metavar="DIVISIONS",
        help="from the bottom graticule line",
    )
    verb.set_defaults(act=_normalize, check=_checknormalize)

    verb = verbs.add_parser("sweep", help="set a sweep, take it, print its peak")
    for name in ("center", "span", "start", "stop"):
        verb.add_argument(f"--{name}", type=si_number, metavar="HZ")
    verb.add_argument("--reference-level", type=float, default=0.0, metavar="DBM")
    verb.add_argument(
        "--detector", type=Detector, choices=list(Detector), default=Detector.NORMAL
    )
    verb.add_argument("--attenuation", type=int, metavar="DB", help="default: auto")
    verb.add_argument("--rbw", type=si_number, metavar="HZ", help="default: auto")
    verb.add_argument("--vbw", type=si_number, metavar="HZ", help="default: auto")
    verb.add_argument("--sweep-time", type=si_number, metavar="S", help="default: auto")
    verb.add_argument(
        "--timeout",
        type=si_number,
        metavar="S",
        help="default: the sweep time and 10 s",
    )
    verb.set_defaults(act=_sweep)
    verb = verbs.add_parser("peak", help="print the highest point of the trace")
    verb.set_defaults(act=_peak)
    verb = verbs.add_parser("marker", help="print the trace at a frequency")
    verb.add_argument("frequency", type=si_number, metavar="HZ")
    verb.add_argument(
        "--noise",
        action="store_true",
        help="the noise there in 1 Hz, by the analyzer's noise marker: for a"
        " trace taken with the sample detector",
    )
    verb.set_defaults(act=_marker)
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
    add_grab_arguments(verb)
    verb.set_defaults(act=_grab)
    verb = verbs.add_parser(
        "catalog",
        help="print what the mass memory module stores, a name, a kind (DLP,"
        " VAR, TRC or LIM) and its bytes a line, then the bytes free",
    )
    verb.add_argument(
        "--card",
        action="store_true",
        help="list the module's memory card instead, a trace with its title and"
        " time stamp; the card stays selected (MSDEV CARD)",
    )
    verb.set_defaults(act=_catalog)
    verb = verbs.add_parser(
        "load-dlp",
        help="define functions (downloadable programs) in the mass memory"
        " module, each from a file NAME.dlp holding its text; it stops at the"
        " first one refused",
    )
    verb.add_argument(
        "paths",
        nargs="+",
        type=Path,
        metavar="PATH",
        help="a function's file, or a directory of them",
    )
    verb.set_defaults(act=_loaddlp, check=_checkloaddlp)
    verb = verbs.add_parser(
        "dispose",
        help="delete what the mass memory module stores under a name; it"
        " cannot be brought back",
    )
    verb.add_argument(
        "name",
        help="as catalog prints it; with the kind after a period (PH_MEAS.DLP)"
        " only that kind is deleted",
    )
    verb.set_defaults(act=_dispose)
    verb = verbs.add_parser(
        "dispose-all",
        help="delete everything the mass memory module's memory stores:"
        " functions, variables, traces and limit lines; it cannot be brought"
        " back",
    )
    verb.set_defaults(act=_disposeall)
    verb = verbs.add_parser(
        "card-store",
        help="copy functions and limit lines from the mass memory module to its"
        " memory card, the only way to keep a copy of them; it stops at the"
        " first one refused.  A card written by module firmware 910116 or later"
        " cannot be read by an earlier module",
    )
    verb.add_argument(
        "names",
        nargs="*",
        metavar="NAME",
        help="NAME.DLP or NAME.LIM, as catalog prints it (PH_MEAS DLP is"
        " PH_MEAS.DLP), the name 1 to 9 characters (default: every function"
        " and limit line)",
    )
    verb.set_defaults(act=_cardstore, check=_checkcardstore)
    verb = verbs.add_parser(
        "card-load",
        help="copy files from the mass memory module's memory card to its"
        " memory; it stops at the first one refused",
    )
    verb.add_argument(
        "files",
        nargs="+",
        metavar="FILE",
        help="NAME.DLP or NAME.LIM, as catalog --card prints it, the name 1 to 9"
        " characters",
    )
    verb.set_defaults(act=_cardload, check=_checkcardload)
    verb = verbs.add_parser(
        "date",
        help="print the date of the mass memory module's clock; it has no"
        " query for the time",
    )
    verb.set_defaults(act=_date)
    verb = verbs.add_parser(
        "set-clock", help="set the mass memory module's clock, date and time"
    )
    verb.add_argument(
        "when",
        nargs="?",
        type=datetime.fromisoformat,
        metavar="WHEN",
        help="as 2026-12-08T14:30:00, of a year from 2000 to 2099 (default:"
        " the computer's local time)",
    )
    verb.set_defaults(act=_setclock)
    verb = verbs.add_parser(
        "measure-phase-noise",
        help="preset, measure a carrier's single-sideband noise against offset"
        " and write the run as JSON",
    )
    verb.add_argument("file", type=Path, help="the run, JSON; not written over")
    verb.add_argument("--csv", type=Path, metavar="FILE", help="the points as CSV too")
    verb.add_argument(
        "--label",
        metavar="TEXT",
        help="what is measured, a line of text: saved with the run, and in"
        " its plot's title and legend",
    )
    verb.add_argument(
        "--carrier",
        type=si_number,
        required=True,
        metavar="HZ",
        help="within half the widest search span,"
        f" {phase_noise.SEARCH_SPANS_HZ[0] / 2:g} Hz",
    )
    verb.add_argument(
        "--min-offset",
        type=si_number,
        default=phase_noise.MIN_OFFSET_HZ,
        metavar="HZ",
        help="a power of ten (default %(default)g)",
    )
    verb.add_argument(
        "--max-offset",
        type=si_number,
        default=DEFAULT_MAX_OFFSET_HZ,
        metavar="HZ",
        help="a power of ten (default %(default)g)",
    )
    verb.add_argument(
        "--points-per-decade",
        type=int,
        default=phase_noise.POINTS_PER_DECADE,
        metavar="N",
        help="default %(default)s",
    )
    verb.add_argument(
        "--carrier-offscreen",
        type=float,
        default=phase_noise.CARRIER_OFFSCREEN_DB,
        metavar="DB",
        help="the reference level below the carrier (default %(default)g)",
    )
    verb.add_argument(
        "--attenuation",
        type=int,
        metavar="DB",
        help="default: the least that keeps the carrier at"
        f" {phase_noise.MAX_MIXER_DBM:g} dBm or less at the mixer; one that"
        " does not is refused, and below"
        f" {phase_noise.MIN_ATTENUATION_DB} dB one that puts anything in the"
        " band above that",
    )
    verb.add_argument(
        "--integrate",
        type=si_number,
        nargs=2,
        metavar=("LOW_HZ", "HIGH_HZ"),
        help="print the noise/carrier ratio, phase jitter and residual FM"
        " between two offsets",
    )
    verb.add_argument(
        "--cross-check",
        action="store_true",
        help="read the analyzer's noise marker in each decade too, and print it"
        " beside this command's figure for the same trace points",
    )
    verb.add_argument(
        "--plot",
        type=Path,
        metavar="FILE",
        help="draw the result too, a .png or .svg (needs the plot extra)",
    )
    _danl_argument(verb)
    verb.set_defaults(act=_measurephasenoise, check=_checkphasenoise)
    verb = verbs.add_parser(
        "plot-phase-noise",
        help="draw runs measure-phase-noise saved, one over another, as a .png"
        " or .svg (needs the plot extra); the analyzer is not opened",
    )
    verb.add_argument(
        "files",
        nargs="+",
        type=Path,
        metavar="FILE",
        help="each run's JSON file, then the plot's file",
    )
    verb.add_argument(
        "--label",
        action="append",
        metavar="TEXT",
        help="a label for a run in place of its file's: once for each run, in"
        " the files' order",
    )
    verb.add_argument(
        "--integrate",
        type=si_number,
        nargs=2,
        metavar=("LOW_HZ", "HIGH_HZ"),
        help="integrate each run between two offsets in place of what its file"
        " has: print the noise/carrier ratio, jitter and residual FM, and"
        " draw them",
    )
    _danl_argument(verb)
    verb.add_argument(
        "--floor",
        type=Path,
        action="append",
        metavar="FILE",
        help="the analyzer's floor under a run as measure-floor measured it,"
        " what that run's points are flagged against in place of the displayed"
        " noise; once for each run it is given for",
    )
    verb.set_defaults(offline=_plotphasenoise)
    verb = verbs.add_parser(
        "measure-floor",
        help="preset, take a run's sweeps again with the input terminated,"
        " print the floor at each of its points beside its reading and write"
        " it as JSON",
    )
    verb.add_argument("run", type=Path, help="the run's JSON file")
    verb.add_argument("out", type=Path, help="the floor, JSON; not written over")
    verb.set_defaults(act=_measurefloor, check=_checkfloor)
    verb = verbs.add_parser(
        "measure-danl",
        help="preset, measure the displayed average noise level, the input"
        " terminated, by the noise marker at each frequency of a grid, through"
        " each resolution bandwidth and at each reference level, print"
        " it beside the specification's and write it as JSON",
    )
    verb.add_argument("file", type=Path, help="the measurement, JSON; not written over")
    verb.add_argument(
        "--start",
        type=si_number,
        metavar="HZ",
        help=f"default {danl.DEFAULT_START_HZ:g}, or a span of the widest"
        " bandwidth if that is more",
    )
    verb.add_argument(
        "--stop",
        type=si_number,
        metavar="HZ",
        help="default: the highest a sweep about it fits within, 2.9 GHz less"
        " half the widest span",
    )
    verb.add_argument(
        "--points-per-decade",
        type=int,
        default=danl.DEFAULT_POINTS_PER_DECADE,
        metavar="N",
        help="default %(default)s",
    )
    verb.add_argument(
        "--rbws",
        type=_bandwidths,
        metavar="HZ,...",
        help="each frequency is measured through each, in a span"
        f" {danl.SPAN_PER_RESOLUTION_BANDWIDTH:g} times it (default: those"
        " measure-phase-noise sweeps its decades with)",
    )
    verb.add_argument(
        "--reference-levels",
        type=_levels,
        default=danl.DEFAULT_REFERENCE_LEVELS_DBM,
        metavar="DBM,...",
        help="each frequency is measured at each; a reading with a trace point"
        " pinned at the display's bottom edge, clipped, is kept as a bound"
        " (default "
        + ",".join(f"{level:g}" for level in danl.DEFAULT_REFERENCE_LEVELS_DBM)
        + ")",
    )
    verb.add_argument(
        "--attenuation",
        type=int,
        default=danl.DEFAULT_ATTENUATION_DB,
        metavar="DB",
        help="the reading less it is saved (default %(default)s, the"
        f" specification's); below {phase_noise.MIN_ATTENUATION_DB} dB it is"
        " refused if anything in the band would be above"
        f" {phase_noise.MAX_MIXER_DBM:g} dBm at the mixer",
    )
    verb.set_defaults(act=_measuredanl, check=_checkdanl)
    verb = verbs.add_parser(
        "plot-danl",
        help="draw a measurement measure-danl saved as a .png or .svg (needs the"
        " plot extra): the noise by frequency at one reference level, and by"
        " reference level; the analyzer is not opened",
    )
    verb.add_argument("file", type=Path, help="the measurement, JSON")
    verb.add_argument("picture", type=Path, help="the plot, .png or .svg")
    verb.add_argument(
        "--reference-level",
        type=float,
        metavar="DBM",
        help="the one drawn by frequency, of those measured (default: the lowest)",
    )
    verb.set_defaults(offline=_plotdanl)
    verb = verbs.add_parser(
        "measure-flatness",
        help="read the configuration memory, measure the flatness against a power"
        " meter through a splitter, and write a new image with the 8560E's"
        " flatness entries corrected, and its diff; nothing is written to the"
        " analyzer",
    )
    verb.add_argument(
        "--out-dir",
        type=Path,
        default=CAL_BACKUPS,
        metavar="DIR",
        help="where it writes 8560E_SN<serial>_<yyyymmdd> followed by"
        f" {', '.join(MEASUREMENT_SUFFIXES)}, none over a file there (default:"
        " cal_backups/)",
    )
    _source_arguments(verb)
    verb.add_argument(
        "--reference-level",
        type=float,
        default=hp_8560e_flatness.REFERENCE_LEVEL_DBM,
        metavar="DBM",
        help="above the level at the input, by less than"
        f" {hp_8560e_flatness.DIVISION_DB * hp_8560e_flatness.DIVISIONS} dB"
        " (default %(default)g)",
    )
    _flatness_arguments(verb)
    verb.set_defaults(act=_measureflatness, check=_checkflatness)
    verb = verbs.add_parser(
        "reduce-flatness",
        help="what measure-flatness computes, again, from its readings and a"
        " dump; the analyzer is not opened",
    )
    verb.add_argument(
        "readings", type=Path, help="measure-flatness's readings or table, CSV"
    )
    verb.add_argument("dump", type=Path, help="the configuration memory, as dump-cal")
    verb.add_argument(
        "--out-dir",
        type=Path,
        default=CAL_BACKUPS,
        metavar="DIR",
        help="where it writes 8560E_SN<serial>_<yyyymmdd> followed by"
        f" {', '.join(REDUCED_SUFFIXES)}, the readings' serial number and"
        " today's date, none over a file there (default: cal_backups/)",
    )
    _flatness_arguments(verb)
    verb.set_defaults(offline=_reduceflatness)
    verb = verbs.add_parser(
        "report-flatness",
        help="a report of a table measure-flatness or reduce-flatness wrote, as"
        " a PDF (needs the plot extra): the errors by frequency, which way each"
        " is, the splitter ratio and the table; the analyzer is not opened",
    )
    verb.add_argument("table", type=Path, help="the table, CSV")
    verb.add_argument(
        "--out",
        type=Path,
        metavar="FILE",
        help="the report, not written over (default: beside the table, its"
        f" name ending {REPORT_SUFFIX} in place of {TABLE_SUFFIX})",
    )
    verb.set_defaults(offline=_reportflatness)
    verb = verbs.add_parser(
        "measure-splitter-arm",
        help="one pass for measure-flatness's --splitter-table: step the generator"
        " over the flatness frequencies and write the level a power sensor on"
        " one arm of the splitter reads; the analyzer is not opened",
    )
    verb.add_argument("file", type=Path, help="the pass, CSV, not written over")
    _source_arguments(verb)
    _sensor_argument(verb)
    verb.set_defaults(offline=_measuresplitterarm)
    verb = verbs.add_parser(
        "reduce-splitter",
        help="a --splitter-table from two measure-splitter-arm passes of the same"
        " sensor: the analyzer's arm less the meter's; nothing is opened",
    )
    verb.add_argument(
        "meter_arm", type=Path, help="the pass on the arm the meter's sensor is on"
    )
    verb.add_argument(
        "analyzer_arm",
        type=Path,
        help="the pass on the end of the analyzer's arm, its pad and cable with it",
    )
    verb.add_argument("table", type=Path, help="the table, CSV, not written over")
    verb.set_defaults(offline=_reducesplitter)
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
    resource = cli.resource(args.resource, args, section=CONFIG_SECTION)
    with HP8560E.at(resource) as analyzer:
        args.act(analyzer, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
