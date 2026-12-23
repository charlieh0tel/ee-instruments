"""HP/Agilent 4263B LCR meter, by SCPI.

Commands, frequencies, levels, ranges and measurement times are from the
operation manual, 9018-01378 (third_party/agilent/), chapter 5, "GPIB
Reference", and chapter 4, "Remote Operation".

`set_settings()` checks a `Settings` against the meter's limits, then sends
each setting; it raises `ScpiError` if the meter queues an error, and
nothing is read back.  `change_settings()` sends only the settings given
(a `SettingsChange`), leaving the others as the meter has them: it reads
the meter's settings first, to check the change against them (a
frequency against the cable length, a range against the frequency and
level).  `settings()` reads what the meter has.  The order is one in which
each setting is valid with those before it:

- auto range first, when a range is sent, as the 100 kohm and 1 Mohm
  ranges are not available at 100 kHz, nor the 100 mohm range below
  315 mV, and a level set below 315 mV on the 100 mohm range moves the
  range to 1 ohm;
- the cable length before the frequency, as a cable length moves a
  frequency it does not have to one it has, and a frequency is refused at
  a cable length that lacks it;
- the sensor function before the two parameters' formats, which the meter
  refuses unless they suit the function (manual, `CALCulate1:FORMat`);
- the frequency, the level and the measurement time;
- a held range last: range hold, then the range.

`measure()` triggers one measurement and returns its status and both
parameters, by the bus trigger the manual's examples use: ASCII transfer,
`TRIG:SOUR BUS` and `INIT:CONT ON`, then `*TRG`, which triggers and
answers the reading.  It then sends `TRIG:SOUR INT`, also when it raises,
so the meter is left measuring continuously and its display updating; the
trigger source it found is not read.

A mode is one of the measurement parameter pairs of Table 5-2 without
Option 001 (Rdc, and the transformer's L2, N, M and R2).  On a meter with
Option 001, `SENS:FUNC:CONC ON` takes two sensor functions; set it off
before `set_settings()`.  20 kHz is Option 002's only: a meter without it
sets 10 kHz and queues no error.

Correction (manual, chapter 7, "Correction Functions of the 4263B"):
`set_correction_method()` picks OPEN/SHORT or OPEN/SHORT/LOAD, `collect()`
measures a standard on the fixture, which turns correction on, and
`set_correction()` turns it on or off.  The OPEN and SHORT standards are
measured at every frequency at the long measurement time and the present
level, so they hold for any frequency set after; the LOAD standard is
measured at the present settings, against the reference
`set_load_reference()` gives, and corrects at its frequency only.  `*RST`
turns correction off but keeps the data and the LOAD reference.  The meter
stores a reference part of magnitude below `LOAD_REFERENCE_MIN_OHM`, zero
included, as that minimum, and queues no error.

Correction data is taken at the cable length set, and the meter keeps
the OPEN and SHORT data of each cable length apart.  It is kept through a
power cycle.  A change of frequency sets the method to OPEN/SHORT, keeping
the LOAD data, and a return to the LOAD standard's frequency does not set
it back: set OPEN/SHORT/LOAD again there.
`CORRection:DATA?` answers a standard's data at the present frequency, and
cannot be written back.

`calibrate()` takes a correction with an operator: it prompts for the OPEN
and SHORT standards and, for OPEN/SHORT/LOAD, the LOAD standard, collecting
the LOAD standard at each frequency asked for (the meter keeps the last),
then reads the OPEN and SHORT data at every frequency the meter has and
returns all of it as a `SavedCorrection`, which `json()` writes as a file
of the format CORRECTION_FORMAT.  One that does not finish (a timeout, an
error, an interrupt) leaves correction off: the meter then holds standards
of two corrections.

A correction is of one fixture at one cable length: the file's cable
length is the fixture's, and correction is never turned on at another.
The meter cannot be given a correction back, so `restore_correction()`
checks that the meter's is a file's and turns it on: the file's fixture,
if one is asked for, and the meter's identity (serial number and
firmware) and options, before anything is set; then it sets the file's
cable length and checks the OPEN and SHORT data at every frequency the
meter has at that length (each set in turn) and the LOAD point it keeps
(answered at any frequency) against the file's, number for number as the
meter answers them, and its last LOAD point's.  The frequency is then set
back to the one found, if the cable length has it, else left where the
cable length moved it (4 m moves 100 kHz to 1 kHz).  A difference is
refused (`CalibrationMismatch`), naming each, the method set back as it
was found and the cable length left at the file's.  Otherwise it sets the
file's LOAD reference, the method (the file's at the LOAD standard's
frequency, the last it was collected at, and OPEN/SHORT at any other, as
the meter sets it on a change of frequency), and correction on.

Not here: the comparator, DC bias, the contact check, averaging, the
trigger delay, the level monitor and the data buffers.

The command `hp_4263b [--config FILE] [--resource RESOURCE]
[--calibration FILE | --no-calibration] [--fixture ID] VERB`:

    identify       the meter's *IDN? answer
    errors         the errors queued
    status         the settings, the options and the correction's state
    set            set the measurement's settings given; the others are
                   left as the meter has them, and with a correction file
                   named, a cable length not its own, or a frequency its
                   cable length lacks, is refused
    measure        restore the correction file, if one is named, then
                   trigger readings and print them; the trigger source
                   is left internal
    correction     turn correction off, or on: with a correction file
                   named, by restoring it
    calibrate      take OPEN/SHORT (and LOAD) with prompts, write a
                   correction file naming the fixture; the file is made
                   before the first prompt, and removed if the correction
                   is not finished
    cal-restore    restore a correction file: FILE, else the one named
    dump-eeprom    write the calibration EEPROM, 8 KiB, to a new file
    enable-option  enable Option 001 or 002 in the EEPROM; power-cycle after
    disable-option disable Option 001 or 002 in the EEPROM; power-cycle after

The correction file named is `--calibration`'s, else the settings'
`[hp_4263b] calibration` unless `--no-calibration` (ee_instruments.cli);
the fixture, `--fixture`'s, else the settings' `[hp_4263b] fixture`.  To
restore one is `restore_correction()`, which a file of another fixture,
meter or setup, or whose data the meter lacks, fails.  With one named,
`measure`, `cal-restore` and `correction on` restore it, setting its
cable length, `set --cable` refuses another length and `set --frequency`
a frequency above the highest the file's cable length has (100 kHz with a
2 m file).

The EEPROM, an AT28HC64B on the CPU's odd bytes at EEPROM_ADDRESS, holds
the model, serial number, calibration date, options and calibration
constants (firmware 1.06 analysis; the option unlocker of the EEVblog
thread "I've got a hacking challenge for you guys!").  `read_eeprom()`
reads it by the firmware's memory test commands, `:TEST:MEM:ADDR` then
`:TEST:MEM:WORD?`, which answers two EEPROM bytes, high first, and moves
the address on by EEPROM_STEP_PER_WORD.  `write_eeprom()` writes words by
`:TEST:MEM:ADDR` then `:TEST:MEM:WORD`, which the firmware writes to the
EEPROM and reads back itself; it writes only the words that differ from
those it reads first, and reads them all again after, refusing a
difference (`SettingsMismatch`); an EEPROM write is the one thing this
driver reads back.

Options (firmware 1.06 analysis): the firmware enables Option 001 at
power-on when EEPROM offset EEPROM_OPTION_001_FLAG holds `001` and a NUL
and the 8 bytes at EEPROM_OPTION_CODE are `option_code()` of the serial
number, and Option 002 when EEPROM_OPTION_002_FLAG holds `002` and a NUL.
Neither is under a check word.  A meter without options holds `000` and a
NUL, eight zero bytes, and `000` and a NUL there.  `set_option()` writes
those fields with the serial number of `*IDN?`; it takes effect at the
next power-on.  It writes nothing unless the firmware revision is one of
EEPROM_LAYOUT_FIRMWARE, the EEPROM's serial number field is `*IDN?`'s and
the option's flag there is one of the two a flag can be.

Credits: the option code's algorithm is Miek's (EEVblog forum, the thread
above).  The memory commands and the procedure are those of the
MIT-licensed "HP / Agilent 4263B Option Unlocker Script" by Jared Cabot
(Near Far Media), whose README credits nfmax (EEVblog) with the memory
commands.

# Testing

.. include:: ../../docs/testing/hp_4263b.md
   :start-line: 2
"""

import argparse
import json
import math
import sys
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime
from enum import Enum, IntEnum, StrEnum
from pathlib import Path
from typing import Any, NamedTuple, Self, TypedDict, Unpack

from ee_instruments import cli, json_fields, memory_dump
from ee_instruments.calibration import CalibrationMismatch, check_fixture
from ee_instruments.idn import parse_idn
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INT,
    Codec,
    Mismatch,
    Parameter,
    ScpiInstrument,
    SettingsMismatch,
    keyword,
)
from ee_instruments.units import SI_EPILOG, arguments, check_range, si_number

# A meter ships at GPIB address 17 (manual, "Reading the GPIB Address").
# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_4263b"
# The test signal frequencies, Hz; 20 kHz with Option 002 only.
FREQUENCIES_HZ = (100.0, 120.0, 1e3, 10e3, 20e3, 100e3)
# The test signal level, Vrms: (least, most), and its step.
LEVEL_RANGE_V = (0.02, 1.0)
LEVEL_STEP_V = 0.005
# How far from a step a level may be, as a fraction of a step.
LEVEL_STEP_TOLERANCE = 1e-6
# The cable lengths the phase is corrected for, m (`CALibration:CABLe`),
# and the highest frequency each has, Hz.
CABLE_LENGTHS_M = (0, 1, 2, 4)
MAX_FREQUENCY_HZ_BY_CABLE_M = {0: 100e3, 1: 100e3, 2: 20e3, 4: 1e3}
# What set's --range takes for auto range.
AUTO = "auto"
# The measurement ranges, ohms.
RANGES_OHM = (0.1, 1.0, 10.0, 100.0, 1e3, 10e3, 100e3, 1e6)
# The 100 mohm range needs a level of at least this, V.
LOWEST_RANGE_MIN_LEVEL_V = 0.315
# The 100 kohm and 1 Mohm ranges are not available at this frequency, Hz.
HIGH_RANGES_OHM = (100e3, 1e6)
HIGH_RANGES_EXCLUDED_HZ = 100e3
# How long measure() waits for its reading by default, s: the longest
# trigger delay, 9.999 s, then auto range's five measurements at the
# longest measurement time, 1.205 s (manual, Table 8-4), with averaging
# off.
MEASURE_TIMEOUT_S = 20.0
# What measure() sends before it triggers: ASCII transfer, the bus trigger,
# the trigger system initiated continuously.
TRIGGER_SETUP = ("FORM ASC", "TRIG:SOUR BUS", "INIT:CONT ON")
# Triggers a measurement and answers its reading.
TRIGGER_QUERY = "*TRG"
# What measure() sends last: the internal trigger, so the meter measures
# continuously and its display updates.
TRIGGER_INTERNAL = "TRIG:SOUR INT"
# How long collect() waits for a standard's data by default, s: the OPEN
# and SHORT standards are measured at every frequency at the long
# measurement time.
CORRECTION_TIMEOUT_S = 60.0
# The LOAD standard's reference: the magnitude of its resistance and of its
# reactance, ohms, least and most.  The meter stores a smaller magnitude as
# the least.
LOAD_REFERENCE_MIN_OHM = 1e-7
LOAD_REFERENCE_MAX_OHM = 1e9
# Measures a standard (no query).
COLLECT = "SENS:CORR:COLL"
# A standard's correction data: two numbers.
CORRECTION_DATA_QUERY = "SENS:CORR:DATA?"
# The option that adds a frequency, as `*OPT?` answers it, and the
# frequency, Hz.
OPTION_20_KHZ = "002"
OPTION_20_KHZ_HZ = 20e3
# What `*OPT?` answers for a meter with no options.
NO_OPTIONS = "0"
# The EEPROM: its CPU address, its size, bytes, the CPU address step a
# `:TEST:MEM:WORD?` moves on by (two bytes, on odd addresses), the bytes it
# answers, how many words dump-eeprom reads at a time, and where the
# serial number field is.
EEPROM_ADDRESS = 0x1E0000
EEPROM_BYTES = 8192
EEPROM_STEP_PER_WORD = 4
EEPROM_WORD_BYTES = 2
EEPROM_CHUNK_WORDS = 256
EEPROM_SERIAL = slice(6, 16)
# The firmware revisions, as `*IDN?` answers them, whose EEPROM layout
# this is: set_option() writes to no other.
EEPROM_LAYOUT_FIRMWARE = ("01.06",)
MEMORY_ADDRESS = Parameter(header=":TEST:MEM:ADDR", codec=INT)
MEMORY_WORD = Parameter(header=":TEST:MEM:WORD", codec=INT)
MEMORY_WORD_QUERY = MEMORY_WORD.query()
# What a `:TEST:MEM:WORD?` answer is masked with: the meter answers a
# signed 16-bit number.
WORD_MASK = 0xFFFF
# Option 001, Rdc and the transformer measurements, as `*OPT?` answers it.
OPTION_TRANSFORMER = "001"
# The options enable-option and disable-option set in the EEPROM.
EEPROM_OPTIONS = (OPTION_TRANSFORMER, OPTION_20_KHZ)
# The EEPROM's option fields, offsets: Option 001's flag, then its code,
# and Option 002's flag.  A flag is the option's number and a NUL when it
# is enabled, else OPTION_FLAG_OFF.
EEPROM_OPTION_001_FLAG = 0x1E
EEPROM_OPTION_CODE = 0x22
EEPROM_OPTION_002_FLAG = 0x2A
OPTION_FLAG_OFF = b"000\0"
# The option code: its bytes, all zero when Option 001 is disabled; the
# key it is computed from with the serial number; and its characters,
# OPTION_CODE_FIRST plus a sum modulo OPTION_CODE_MODULUS.
OPTION_CODE_BYTES = 8
OPTION_CODE_KEY = b"YHP Kobe-Instrument-Division HP4263A.   "
OPTION_CODE_FIRST = 0x20
OPTION_CODE_MODULUS = 0x5F
# A correction file (SavedCorrection.json()): its format and version.
CORRECTION_FORMAT = "ee-instruments 4263B correction"
CORRECTION_VERSION = 1
# The fields of *TRG's answer: status and two parameters, and with the
# comparator on, its two results.
READING_FIELDS = (3, 5)


class SensorFunction(StrEnum):
    """What the meter measures, as `SENSe:FUNCtion` names it."""

    # Equivalent series circuit.
    IMPEDANCE = "FIMPedance"
    # Equivalent parallel circuit.
    ADMITTANCE = "FADMittance"


class Format(StrEnum):
    """A parameter computed from the measured vector, as
    `CALCulate{1|2}:FORMat` names it."""

    REAL = "REAL"
    IMAGINARY = "IMAGinary"
    MAGNITUDE = "MLINear"
    PHASE = "PHASe"
    CP = "CP"
    CS = "CS"
    LP = "LP"
    LS = "LS"
    D = "D"
    Q = "Q"
    RP = "RP"


class ModeCommands(NamedTuple):
    """The sensor function and the primary and secondary parameters'
    formats that select a mode (manual, Table 5-2)."""

    function: SensorFunction
    primary: Format
    secondary: Format


class Mode(Enum):
    """A measurement parameter pair: primary, then secondary."""

    Z_THETA = ModeCommands(SensorFunction.IMPEDANCE, Format.MAGNITUDE, Format.PHASE)
    R_X = ModeCommands(SensorFunction.IMPEDANCE, Format.REAL, Format.IMAGINARY)
    Y_THETA = ModeCommands(SensorFunction.ADMITTANCE, Format.MAGNITUDE, Format.PHASE)
    G_B = ModeCommands(SensorFunction.ADMITTANCE, Format.REAL, Format.IMAGINARY)
    CP_D = ModeCommands(SensorFunction.ADMITTANCE, Format.CP, Format.D)
    CP_Q = ModeCommands(SensorFunction.ADMITTANCE, Format.CP, Format.Q)
    CP_G = ModeCommands(SensorFunction.ADMITTANCE, Format.CP, Format.REAL)
    CP_RP = ModeCommands(SensorFunction.ADMITTANCE, Format.CP, Format.RP)
    CS_D = ModeCommands(SensorFunction.IMPEDANCE, Format.CS, Format.D)
    CS_Q = ModeCommands(SensorFunction.IMPEDANCE, Format.CS, Format.Q)
    CS_RS = ModeCommands(SensorFunction.IMPEDANCE, Format.CS, Format.REAL)
    LP_D = ModeCommands(SensorFunction.ADMITTANCE, Format.LP, Format.D)
    LP_Q = ModeCommands(SensorFunction.ADMITTANCE, Format.LP, Format.Q)
    LP_G = ModeCommands(SensorFunction.ADMITTANCE, Format.LP, Format.REAL)
    LP_RP = ModeCommands(SensorFunction.ADMITTANCE, Format.LP, Format.RP)
    LS_D = ModeCommands(SensorFunction.IMPEDANCE, Format.LS, Format.D)
    LS_Q = ModeCommands(SensorFunction.IMPEDANCE, Format.LS, Format.Q)
    LS_RS = ModeCommands(SensorFunction.IMPEDANCE, Format.LS, Format.REAL)


class MeasurementTime(Enum):
    """The measurement time mode, by the aperture, s, that
    `FIMPedance:APERture` sets it with."""

    SHORT = 0.025
    MEDIUM = 0.065
    LONG = 0.5


class Status(IntEnum):
    """A measurement's status, as the meter answers it."""

    NORMAL = 0
    OVERLOAD = 1
    NO_CONTACT = 2


class Standard(StrEnum):
    """A correction standard on the fixture, as `CORRection:COLLect`
    names it."""

    OPEN = "STAN1"
    SHORT = "STAN2"
    LOAD = "STAN3"


class CorrectionMethod(StrEnum):
    """The standards a correction uses, as `CORRection:COLLect:METHod`
    names them."""

    OPEN_SHORT = "REFL2"
    OPEN_SHORT_LOAD = "REFL3"


# Each method's standards, in the order calibrate() takes them by default.
METHOD_STANDARDS = {
    CorrectionMethod.OPEN_SHORT: (Standard.OPEN, Standard.SHORT),
    CorrectionMethod.OPEN_SHORT_LOAD: (Standard.OPEN, Standard.SHORT, Standard.LOAD),
}
# What calibrate() asks the operator to put on the fixture for a standard.
STANDARD_PROMPTS = {
    Standard.OPEN: "open the fixture",
    Standard.SHORT: "short the fixture",
    Standard.LOAD: "put the LOAD standard on the fixture",
}
# The letter that names a standard in calibrate's --order.
STANDARD_LETTERS = {"o": Standard.OPEN, "s": Standard.SHORT, "l": Standard.LOAD}


def parse_order(text: str) -> tuple[Standard, ...]:
    """Standards named by letters of STANDARD_LETTERS, in turn: `sol` is
    SHORT, OPEN, LOAD.  Raises ValueError for another letter."""
    try:
        return tuple(STANDARD_LETTERS[letter] for letter in text.lower())
    except KeyError as error:
        raise ValueError(
            f"order {text!r}: letters of {''.join(STANDARD_LETTERS)}"
        ) from error


@dataclass(frozen=True, kw_only=True)
class Settings:
    """What a measurement is made with; the defaults are `*RST`'s."""

    mode: Mode = Mode.CP_D
    frequency_hz: float = 1e3
    # Test signal level, Vrms.
    level_v: float = 1.0
    # A held range, ohms; None for auto range.
    range_ohm: float | None = None
    measurement_time: MeasurementTime = MeasurementTime.MEDIUM
    # The test cable's length, m: one of CABLE_LENGTHS_M.
    cable_length_m: int = 0


# The names of Settings' fields.
SETTINGS_FIELDS = frozenset(field.name for field in fields(Settings))


class SettingsChange(TypedDict, total=False):
    """Settings to change, by `Settings`' field names and types; one left
    out is left as the meter has it, and `range_ohm` None is auto range."""

    mode: Mode
    frequency_hz: float
    level_v: float
    range_ohm: float | None
    measurement_time: MeasurementTime
    cable_length_m: int


@dataclass(frozen=True, kw_only=True)
class Reading:
    """One measurement: its status and the mode's two parameters, as the
    meter answers them."""

    status: Status
    primary: float
    secondary: float


def _quoted(function: SensorFunction) -> str:
    return f"'{keyword(SensorFunction).format(function)}'"


def _format_time(time: MeasurementTime) -> str:
    return FLOAT.format(time.value)


def _parse_time(answer: str) -> MeasurementTime:
    aperture_s = float(answer)
    for time in MeasurementTime:
        if aperture_s == time.value:
            return time
    raise ValueError(f"not a MeasurementTime: {answer!r}")


SENSOR_FUNCTION = Parameter(
    header="SENS:FUNC",
    codec=Codec(_quoted, keyword(SensorFunction).parse),
)
PRIMARY = Parameter(header="CALC1:FORM", codec=keyword(Format))
SECONDARY = Parameter(header="CALC2:FORM", codec=keyword(Format))
FREQUENCY_HZ = Parameter(header="SOUR:FREQ", codec=FLOAT)
LEVEL_V = Parameter(header="SOUR:VOLT", codec=FLOAT)
AUTO_RANGE = Parameter(header="SENS:FIMP:RANG:AUTO", codec=BOOL)
RANGE_OHM = Parameter(header="SENS:FIMP:RANG", codec=FLOAT)
CABLE_LENGTH_M = Parameter(header="CAL:CABL", codec=INT)
MEASUREMENT_TIME = Parameter(
    header="SENS:FIMP:APER", codec=Codec(_format_time, _parse_time)
)


def _format_impedance(impedance: complex) -> str:
    return f"{FLOAT.format(impedance.real)},{FLOAT.format(impedance.imag)}"


def parse_pair(answer: str) -> complex:
    """Two numbers, `<first>,<second>`, as first + j second.  Raises
    ValueError for anything else."""
    fields = answer.split(",")
    if len(fields) != 2:
        raise ValueError(f"not two numbers: {answer!r}")
    return complex(float(fields[0]), float(fields[1]))


CORRECTION = Parameter(header="SENS:CORR", codec=BOOL)
CORRECTION_METHOD = Parameter(
    header="SENS:CORR:COLL:METH", codec=keyword(CorrectionMethod)
)
# The LOAD standard's reference: R + jX, ohms.
LOAD_REFERENCE_OHM = Parameter(
    header="SENS:CORR:CKIT:STAN3", codec=Codec(_format_impedance, parse_pair)
)


def check_load_reference(impedance_ohm: complex) -> None:
    """Raises ValueError for a resistance or reactance of magnitude above
    LOAD_REFERENCE_MAX_OHM."""
    for name, part in (
        ("resistance", impedance_ohm.real),
        ("reactance", impedance_ohm.imag),
    ):
        if abs(part) > LOAD_REFERENCE_MAX_OHM:
            raise ValueError(
                f"LOAD reference {name} {part} ohm: magnitude at most"
                f" {LOAD_REFERENCE_MAX_OHM} ohm"
            )


def max_frequency_hz_at(cable_length_m: int) -> float:
    """The highest frequency the meter has at this cable length, Hz.
    Raises ValueError for a cable length not one of CABLE_LENGTHS_M."""
    try:
        return MAX_FREQUENCY_HZ_BY_CABLE_M[cable_length_m]
    except KeyError as error:
        raise ValueError(
            f"cable length {cable_length_m} m: one of {CABLE_LENGTHS_M}"
        ) from error


def frequencies_hz(options: Sequence[str], cable_length_m: int) -> list[float]:
    """The frequencies a meter of these options has at this cable length."""
    return [
        frequency_hz
        for frequency_hz in FREQUENCIES_HZ
        if (frequency_hz != OPTION_20_KHZ_HZ or OPTION_20_KHZ in options)
        and frequency_hz <= max_frequency_hz_at(cable_length_m)
    ]


def parse_options(answer: str) -> tuple[str, ...]:
    """What `*OPT?` answers: the options, none for `0`."""
    return tuple(
        option for option in answer.strip().split(",") if option not in ("", NO_OPTIONS)
    )


def option_code(serial: str) -> bytes:
    """The Option 001 code of a meter of this serial number, as the
    firmware computes it (Miek's algorithm, EEVblog).  Raises
    UnicodeEncodeError for a serial number not ASCII."""
    sums = [0] * OPTION_CODE_BYTES
    for position, character in enumerate(serial.encode("ascii")):
        for index in range(OPTION_CODE_BYTES):
            sums[index] += OPTION_CODE_KEY[
                (character * position + index) % len(OPTION_CODE_KEY)
            ]
    return bytes(OPTION_CODE_FIRST + total % OPTION_CODE_MODULUS for total in sums)


def option_fields(option: str, *, enabled: bool, serial: str) -> tuple[int, bytes]:
    """The EEPROM offset and bytes that enable or disable `option`, one of
    EEPROM_OPTIONS: for Option 001 its flag and code, for Option 002 its
    flag.  Raises ValueError for another option."""
    flag = option.encode("ascii") + b"\0" if enabled else OPTION_FLAG_OFF
    if option == OPTION_TRANSFORMER:
        code = option_code(serial) if enabled else bytes(OPTION_CODE_BYTES)
        return EEPROM_OPTION_001_FLAG, flag + code
    if option == OPTION_20_KHZ:
        return EEPROM_OPTION_002_FLAG, flag
    raise ValueError(f"option {option!r}: one of {EEPROM_OPTIONS}")


@dataclass(frozen=True, kw_only=True)
class SavedCorrection:
    """A correction taken by calibrate(): the data of each standard at
    each frequency, Hz, as `CORRection:DATA?` answers it (first + j
    second), and what it was taken with.  Raises ValueError for
    OPEN/SHORT/LOAD without a LOAD reference or LOAD data, which
    restore_correction() checks the meter's against, or OPEN/SHORT with
    either."""

    identity: str
    options: tuple[str, ...]
    when: datetime
    # The fixture's label, or None.
    fixture: str | None
    method: CorrectionMethod
    cable_length_m: int
    level_v: float
    open: Mapping[float, complex]
    short: Mapping[float, complex]
    # The LOAD standard's value, R + jX, ohms; None for OPEN/SHORT.
    load_reference_ohm: complex | None
    # The LOAD data at each frequency it was collected at, in that order;
    # the meter keeps the last.  Empty for OPEN/SHORT.
    load: Mapping[float, complex]

    def __post_init__(self) -> None:
        has_load = Standard.LOAD in METHOD_STANDARDS[self.method]
        for name, given in (
            ("a LOAD reference", self.load_reference_ohm is not None),
            ("LOAD data", bool(self.load)),
        ):
            if given != has_load:
                raise ValueError(
                    f"{self.method.name} {'without' if has_load else 'with'} {name}"
                )

    def json(self) -> str:
        """The file's text."""
        reference = self.load_reference_ohm
        return (
            json.dumps(
                {
                    **json_fields.header(
                        format=CORRECTION_FORMAT, version=CORRECTION_VERSION
                    ),
                    "identity": self.identity,
                    "options": list(self.options),
                    "date": self.when.isoformat(timespec="seconds"),
                    "fixture": self.fixture,
                    "method": self.method.name,
                    "cable_length_m": self.cable_length_m,
                    "level_v": self.level_v,
                    "open": _points(self.open),
                    "short": _points(self.short),
                    "load_reference_ohm": None
                    if reference is None
                    else [reference.real, reference.imag],
                    "load": _points(self.load),
                },
                indent=1,
                allow_nan=False,
            )
            + "\n"
        )

    @classmethod
    def parse(cls, text: str) -> Self:
        """A file's text as a correction.  Raises ValueError for text that
        is not JSON, not this format or version, a field missing or of
        the wrong type, or a method and LOAD fields that do not agree."""
        file = json_fields.document(
            text, format=CORRECTION_FORMAT, version=CORRECTION_VERSION
        )
        try:
            method = CorrectionMethod[json_fields.string(file, "method")]
        except KeyError as error:
            raise ValueError(f"method: not a CorrectionMethod: {error}") from error
        options = json_fields.rows(file.get("options"), "options")
        if not all(isinstance(option, str) for option in options):
            raise ValueError(f"options are not all strings: {options!r}")
        reference = file.get("load_reference_ohm")
        return cls(
            identity=json_fields.string(file, "identity"),
            options=tuple(options),
            when=json_fields.timestamp(file, "date"),
            fixture=json_fields.optional_string(file, "fixture"),
            method=method,
            cable_length_m=json_fields.whole(file, "cable_length_m"),
            level_v=json_fields.number(file, "level_v"),
            open=_parse_points(file.get("open"), "open"),
            short=_parse_points(file.get("short"), "short"),
            load_reference_ohm=None
            if reference is None
            else _parse_complex(reference, "load_reference_ohm"),
            load=_parse_points(file.get("load"), "load"),
        )


def _differing(
    found: Mapping[float, complex], saved: Mapping[float, complex]
) -> list[float]:
    """The frequencies at which `found` and `saved` differ, or one lacks."""
    return sorted(
        frequency_hz
        for frequency_hz in found.keys() | saved.keys()
        if found.get(frequency_hz) != saved.get(frequency_hz)
    )


def _points(points: Mapping[float, complex]) -> dict[str, list[float]]:
    return {repr(frequency_hz): [z.real, z.imag] for frequency_hz, z in points.items()}


def _parse_complex(value: object, what: str) -> complex:
    pair = json_fields.rows(value, what)
    if len(pair) != 2:
        raise ValueError(f"{what} is not two numbers: {pair!r}")
    return complex(
        json_fields.finite(pair[0], f"{what}[0]"),
        json_fields.finite(pair[1], f"{what}[1]"),
    )


def _parse_points(value: object, what: str) -> dict[float, complex]:
    points: dict[str, Any] = json_fields.table(value, what)
    parsed: dict[float, complex] = {}
    for key, pair in points.items():
        try:
            frequency_hz = float(key)
        except ValueError as error:
            raise ValueError(f"{what}: {key!r} is not a frequency") from error
        parsed[frequency_hz] = _parse_complex(pair, f"{what}: {key}")
    return parsed


def check_settings(settings: Settings) -> None:
    """Raises ValueError for a frequency, level, range or cable length the
    meter does not have, a frequency not available at the cable length, or
    a range not available at the frequency or level."""
    if settings.frequency_hz not in FREQUENCIES_HZ:
        raise ValueError(
            f"frequency {settings.frequency_hz} Hz: one of {FREQUENCIES_HZ}"
        )
    max_frequency_hz = max_frequency_hz_at(settings.cable_length_m)
    if settings.frequency_hz > max_frequency_hz:
        raise ValueError(
            f"frequency {settings.frequency_hz} Hz: at most {max_frequency_hz} Hz"
            f" with a {settings.cable_length_m} m cable"
        )
    check_range("level", settings.level_v, LEVEL_RANGE_V, unit="V")
    steps = settings.level_v / LEVEL_STEP_V
    if not math.isclose(steps, round(steps), abs_tol=LEVEL_STEP_TOLERANCE):
        raise ValueError(f"level {settings.level_v} V: not in {LEVEL_STEP_V} V steps")
    range_ohm = settings.range_ohm
    if range_ohm is None:
        return
    if range_ohm not in RANGES_OHM:
        raise ValueError(f"range {range_ohm} ohm: one of {RANGES_OHM}")
    if range_ohm == RANGES_OHM[0] and settings.level_v < LOWEST_RANGE_MIN_LEVEL_V:
        raise ValueError(
            f"range {range_ohm} ohm: needs a level of at least"
            f" {LOWEST_RANGE_MIN_LEVEL_V} V"
        )
    if (
        range_ohm in HIGH_RANGES_OHM
        and settings.frequency_hz == HIGH_RANGES_EXCLUDED_HZ
    ):
        raise ValueError(
            f"range {range_ohm} ohm: not available at {HIGH_RANGES_EXCLUDED_HZ} Hz"
        )


def settings_commands(
    settings: Settings, *, changed: Collection[str] = SETTINGS_FIELDS
) -> list[str]:
    """What sets the settings named in `changed` (by default all) to
    `settings`', in the order the module's docstring gives.  Raises
    ValueError as check_settings() does, of all of `settings`, and for a
    name not a field of Settings."""
    if unknown := set(changed) - SETTINGS_FIELDS:
        raise ValueError(f"not settings: {sorted(unknown)}")
    check_settings(settings)
    mode = settings.mode.value
    ranged = "range_ohm" in changed
    commands = []
    if ranged:
        commands.append(AUTO_RANGE.command(True))
    if "cable_length_m" in changed:
        commands.append(CABLE_LENGTH_M.command(settings.cable_length_m))
    if "mode" in changed:
        commands += [
            SENSOR_FUNCTION.command(mode.function),
            PRIMARY.command(mode.primary),
            SECONDARY.command(mode.secondary),
        ]
    if "frequency_hz" in changed:
        commands.append(FREQUENCY_HZ.command(settings.frequency_hz))
    if "level_v" in changed:
        commands.append(LEVEL_V.command(settings.level_v))
    if "measurement_time" in changed:
        commands.append(MEASUREMENT_TIME.command(settings.measurement_time))
    if ranged and settings.range_ohm is not None:
        commands += [AUTO_RANGE.command(False), RANGE_OHM.command(settings.range_ohm)]
    return commands


def parse_reading(answer: str) -> Reading:
    """What `*TRG` or `FETCh?` answers: `<status>,<primary>,<secondary>`,
    then the comparator's two results if it is on, which are dropped.
    Raises ValueError for anything else."""
    fields = answer.split(",")
    if len(fields) not in READING_FIELDS:
        raise ValueError(f"not a reading: {answer!r}")
    status, primary, secondary = fields[:3]
    return Reading(
        status=Status(INT.parse(status)),
        primary=float(primary),
        secondary=float(secondary),
    )


class HP4263B(ScpiInstrument):
    def set_settings(self, *, settings: Settings) -> None:
        """Set what a measurement is made with.  Raises ValueError, before
        anything is sent, for a setting check_settings() refuses, and
        ScpiError if the meter queues an error."""
        self.set(*settings_commands(settings))

    def change_settings(self, **changes: Unpack[SettingsChange]) -> None:
        """Set the settings given, leaving the others as the meter has
        them, which are read to check the change against.  Raises
        ValueError, before anything is set, for settings check_settings()
        refuses with the change, or for a mode settings() refuses; and
        ScpiError if the meter queues an error."""
        settings = replace(self.settings(), **changes)
        self.set(*settings_commands(settings, changed=changes.keys()))

    def settings(self) -> Settings:
        """What the meter has.  Raises ValueError for a sensor function and
        formats that are not one of `Mode`'s (an Option 001 mode)."""
        commands = ModeCommands(
            self.get(SENSOR_FUNCTION), self.get(PRIMARY), self.get(SECONDARY)
        )
        try:
            mode = Mode(commands)
        except ValueError as error:
            raise ValueError(f"{self.resource_name}: no mode {commands}") from error
        return Settings(
            mode=mode,
            frequency_hz=self.get(FREQUENCY_HZ),
            level_v=self.get(LEVEL_V),
            range_ohm=None if self.get(AUTO_RANGE) else self.get(RANGE_OHM),
            measurement_time=self.get(MEASUREMENT_TIME),
            cable_length_m=self.get(CABLE_LENGTH_M),
        )

    def measure(self, *, timeout_s: float = MEASURE_TIMEOUT_S) -> Reading:
        """Trigger one measurement and return it, the trigger source left
        internal, also when this raises.  Raises ScpiError if the meter
        refuses the trigger's setup, TimeoutError if the reading does not
        come within `timeout_s`, after settle(), and ValueError for an
        answer that is not a reading."""
        try:
            self.set(*TRIGGER_SETUP)
            with self._timeout(timeout_s, settle=True):
                answer = self.query(TRIGGER_QUERY)
        finally:
            self.set(TRIGGER_INTERNAL)
        try:
            return parse_reading(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {TRIGGER_QUERY} answered {answer!r}"
            ) from error

    def set_correction_method(self, *, method: CorrectionMethod) -> None:
        """Which standards the correction uses.  Raises ScpiError if the
        meter queues an error."""
        self.set(CORRECTION_METHOD.command(method))

    def correction_method(self) -> CorrectionMethod:
        return self.get(CORRECTION_METHOD)

    def set_load_reference(self, *, impedance_ohm: complex) -> None:
        """The LOAD standard's value, R + jX, ohms.  Raises ValueError,
        before anything is sent, for a part check_load_reference() refuses,
        and ScpiError if the meter queues an error."""
        check_load_reference(impedance_ohm)
        self.set(LOAD_REFERENCE_OHM.command(impedance_ohm))

    def load_reference(self) -> complex:
        """The LOAD standard's value, R + jX, ohms."""
        return self.get(LOAD_REFERENCE_OHM)

    def collect(
        self, *, standard: Standard, timeout_s: float = CORRECTION_TIMEOUT_S
    ) -> None:
        """Measure `standard`, on the fixture now, for the correction, and
        turn correction on.  Raises TimeoutError if it is not done within
        `timeout_s`, after settle(), and ScpiError if the meter queues an
        error."""
        self.write(f"{COLLECT} {standard}")
        with self._timeout(timeout_s, settle=True):
            self.wait()
        self.check_errors(f"{COLLECT} {standard} refused")

    def correction_data(self, *, standard: Standard) -> complex:
        """A standard's correction data, the meter's two numbers as first +
        j second.  Raises ValueError for an answer that is not two
        numbers."""
        query = f"{CORRECTION_DATA_QUERY} {standard}"
        answer = self.query(query)
        try:
            return parse_pair(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error

    def read_open_short(
        self, *, frequencies_hz: Sequence[float], end_hz: float | None = None
    ) -> tuple[dict[float, complex], dict[float, complex]]:
        """The OPEN and SHORT data at each of `frequencies_hz`, set in
        turn, then the frequency set to `end_hz`, by default set back,
        also when a frequency is refused or its data not read; a change
        of frequency sets the method to OPEN/SHORT.  Raises ValueError as
        correction_data() does."""
        found_hz = self.get(FREQUENCY_HZ) if end_hz is None else end_hz
        open_data: dict[float, complex] = {}
        short_data: dict[float, complex] = {}
        try:
            for frequency_hz in frequencies_hz:
                self.set(FREQUENCY_HZ.command(frequency_hz))
                open_data[frequency_hz] = self.correction_data(standard=Standard.OPEN)
                short_data[frequency_hz] = self.correction_data(standard=Standard.SHORT)
        finally:
            self.set(FREQUENCY_HZ.command(found_hz))
        return open_data, short_data

    def restore_correction(
        self, *, saved: SavedCorrection, fixture: str | None
    ) -> CorrectionMethod:
        """Check that the meter's correction is `saved`, of `fixture` if
        that is given, at the file's cable length, which it sets, and turn
        it on, as the module's docstring says; the method set.  Raises
        ValueError for a file's cable length not one of CABLE_LENGTHS_M,
        and CalibrationMismatch for a fixture not the file's, before
        anything is sent; CalibrationMismatch for a meter or options not
        the file's, before anything is set, or for data that differ,
        naming each; ScpiError if the meter queues an error; and
        ValueError as correction_data() does."""
        check_fixture(saved=saved.fixture, asked=fixture)
        max_frequency_hz_at(saved.cable_length_m)
        options = self.options()
        found = {
            "identity": (self.identity(), saved.identity),
            "options": (options, saved.options),
        }
        if differences := [
            f"{name} {mine!r}, the file's {theirs!r}"
            for name, (mine, theirs) in found.items()
            if mine != theirs
        ]:
            raise CalibrationMismatch(f"{self.resource_name}: {'; '.join(differences)}")
        method = self.correction_method()
        found_hz = self.get(FREQUENCY_HZ)
        available = frequencies_hz(options, saved.cable_length_m)
        # A cable length moves a frequency it does not have to one it has.
        self.set(CABLE_LENGTH_M.command(saved.cable_length_m))
        open_data, short_data = self.read_open_short(
            frequencies_hz=available,
            end_hz=found_hz if found_hz in available else None,
        )
        differences = [
            f"{standard.name} differs at {', '.join(map(repr, differing))} Hz"
            for standard, mine, theirs in (
                (Standard.OPEN, open_data, saved.open),
                (Standard.SHORT, short_data, saved.short),
            )
            if (differing := _differing(mine, theirs))
        ]
        if saved.load:
            load = self.correction_data(standard=Standard.LOAD)
            load_hz, saved_load = list(saved.load.items())[-1]
            if load != saved_load:
                differences.append(
                    f"LOAD is {load}, the file's at {load_hz!r} Hz {saved_load}"
                )
        if differences:
            # A change of frequency sets the method to OPEN/SHORT.
            self.set_correction_method(method=method)
            raise CalibrationMismatch(f"{self.resource_name}: {'; '.join(differences)}")
        if saved.load_reference_ohm is not None:
            self.set_load_reference(impedance_ohm=saved.load_reference_ohm)
        method = saved.method
        if saved.load and self.get(FREQUENCY_HZ) != list(saved.load)[-1]:
            method = CorrectionMethod.OPEN_SHORT
        self.set_correction_method(method=method)
        self.set_correction(on=True)
        return method

    def set_correction(self, *, on: bool) -> None:
        """Correct the measurements with the data collected, or not.  Raises
        ScpiError if the meter queues an error."""
        self.set(CORRECTION.command(on))

    def correction(self) -> bool:
        return self.get(CORRECTION)

    def read_eeprom(self, *, words: range) -> bytes:
        """EEPROM words `words`, counted from 0, two bytes each, high first.
        Raises ValueError for a range outside the EEPROM, before anything is
        sent, or for an answer that is not a number."""
        if (
            words.step != 1
            or words.start < 0
            or words.stop * EEPROM_WORD_BYTES > EEPROM_BYTES
        ):
            raise ValueError(f"words {words}: not within the EEPROM's")
        self.set(
            MEMORY_ADDRESS.command(EEPROM_ADDRESS + words.start * EEPROM_STEP_PER_WORD)
        )
        data = bytearray()
        for _ in words:
            answer = self.query(MEMORY_WORD_QUERY)
            try:
                word = int(answer) & WORD_MASK
            except ValueError as error:
                raise ValueError(
                    f"{self.resource_name}: {MEMORY_WORD_QUERY} answered {answer!r}"
                ) from error
            data += word.to_bytes(EEPROM_WORD_BYTES, "big")
        return bytes(data)

    def write_eeprom(self, *, offset: int, data: bytes) -> list[int]:
        """Write `data` to the EEPROM from byte `offset`, both of whole
        words: the words read first, and each that differs written by
        `:TEST:MEM:ADDR` then `:TEST:MEM:WORD`, high byte first, as the
        meter answers it, signed; then all of them read again.  The
        offsets of the words written.  Raises ValueError for an offset or
        length not of whole words or outside the EEPROM, before anything
        is sent; SettingsMismatch, naming each, for words read again
        otherwise than written; ScpiError if the meter queues an error;
        and ValueError as read_eeprom() does."""
        if (
            offset % EEPROM_WORD_BYTES
            or len(data) % EEPROM_WORD_BYTES
            or offset < 0
            or offset + len(data) > EEPROM_BYTES
        ):
            raise ValueError(
                f"{len(data)} bytes at 0x{offset:04X}: not whole words within"
                " the EEPROM's"
            )
        first = offset // EEPROM_WORD_BYTES
        words = range(first, first + len(data) // EEPROM_WORD_BYTES)
        found = self.read_eeprom(words=words)
        written = []
        for start in range(0, len(data), EEPROM_WORD_BYTES):
            value = data[start : start + EEPROM_WORD_BYTES]
            if value == found[start : start + EEPROM_WORD_BYTES]:
                continue
            word = first + start // EEPROM_WORD_BYTES
            # Apart, so that an address refused stops the word.
            self.set(
                MEMORY_ADDRESS.command(EEPROM_ADDRESS + word * EEPROM_STEP_PER_WORD)
            )
            self.set(MEMORY_WORD.command(int.from_bytes(value, "big", signed=True)))
            written.append(offset + start)
        # An EEPROM write is read back, as the firmware's own writes are:
        # the user exempted it from the rule that settings are not.
        reread = self.read_eeprom(words=words)
        if mismatches := [
            str(
                Mismatch(
                    name=f"EEPROM word 0x{offset + start:04X}",
                    expected=data[start : start + EEPROM_WORD_BYTES].hex(),
                    actual=reread[start : start + EEPROM_WORD_BYTES].hex(),
                )
            )
            for start in range(0, len(data), EEPROM_WORD_BYTES)
            if data[start : start + EEPROM_WORD_BYTES]
            != reread[start : start + EEPROM_WORD_BYTES]
        ]:
            raise SettingsMismatch(self.resource_name, mismatches)
        return written

    def set_option(self, *, option: str, enabled: bool) -> list[int]:
        """Enable or disable `option`, one of EEPROM_OPTIONS, in the
        EEPROM, by write_eeprom() of option_fields(), the serial number
        from `*IDN?`; the offsets of the words written.  It takes effect at
        the next power-on.  Raises ValueError for another option, before
        anything is sent; for an `*IDN?` answer not of four fields; and,
        before anything is written, for a firmware revision not in
        EEPROM_LAYOUT_FIRMWARE, an EEPROM whose serial number field is not
        `*IDN?`'s, or an option flag there that is neither the option's nor
        OPTION_FLAG_OFF; and as write_eeprom() does."""
        if option not in EEPROM_OPTIONS:
            raise ValueError(f"option {option!r}: one of {EEPROM_OPTIONS}")
        idn = parse_idn(self.identity())
        if idn.firmware not in EEPROM_LAYOUT_FIRMWARE:
            raise ValueError(
                f"firmware {idn.firmware}: the EEPROM's layout is known for"
                f" {', '.join(EEPROM_LAYOUT_FIRMWARE)} only"
            )
        stored = self._eeprom_bytes(EEPROM_SERIAL)
        if stored != idn.serial.encode("ascii"):
            raise ValueError(
                f"the EEPROM's serial number field holds {stored!r}, not {idn.serial}"
            )
        offset, data = option_fields(option, enabled=enabled, serial=idn.serial)
        flags = (OPTION_FLAG_OFF, option.encode("ascii") + b"\0")
        flag = self._eeprom_bytes(slice(offset, offset + len(OPTION_FLAG_OFF)))
        if flag not in flags:
            raise ValueError(
                f"the EEPROM's Option {option} flag holds {flag!r}, not one of {flags}"
            )
        return self.write_eeprom(offset=offset, data=data)

    def _eeprom_bytes(self, where: slice) -> bytes:
        """The EEPROM's bytes `where`, of whole words."""
        return self.read_eeprom(
            words=range(
                where.start // EEPROM_WORD_BYTES, where.stop // EEPROM_WORD_BYTES
            )
        )

    def options(self) -> tuple[str, ...]:
        """The meter's options, as `*OPT?` answers them."""
        return parse_options(self.query("*OPT?"))

    def calibrate(
        self,
        *,
        method: CorrectionMethod,
        prompt: Callable[[str], None],
        when: datetime,
        fixture: str | None = None,
        load_reference_ohm: complex | None = None,
        load_frequencies_hz: Sequence[float] = (),
        order: Sequence[Standard] | None = None,
        timeout_s: float = CORRECTION_TIMEOUT_S,
    ) -> SavedCorrection:
        """Take a correction with an operator, as the module's docstring
        says, at the present settings, and return it; the frequency is left
        at the last LOAD frequency, or as it was, and the method set again,
        as a change of frequency sets it to OPEN/SHORT.  `prompt` is called with
        what to put on the fixture and returns once it is there, the
        standards in `order` (default: OPEN, SHORT, then LOAD); `when` is
        the time the correction is dated.  Raises ValueError, before
        anything is sent, for an order that is not each of the method's
        standards once, a LOAD reference or frequencies given with
        OPEN/SHORT, missing with OPEN/SHORT/LOAD, refused by
        check_load_reference(), a LOAD frequency given twice, or one the
        meter does not have at the present settings; TimeoutError and
        ScpiError as collect() does.  Whatever is raised once a standard
        has been sent to be measured, an interrupt at a prompt included,
        turns correction off first: the meter then has some standards of
        this correction and some of the one before."""
        standards = METHOD_STANDARDS[method]
        if order is None:
            order = standards
        if sorted(order) != sorted(standards):
            raise ValueError(
                f"order {[standard.name for standard in order]}: each of"
                f" {[standard.name for standard in standards]} once"
            )
        settings = self.settings()
        options = self.options()
        if method is CorrectionMethod.OPEN_SHORT:
            if load_reference_ohm is not None or load_frequencies_hz:
                raise ValueError("a LOAD reference or frequency given for OPEN/SHORT")
        else:
            if load_reference_ohm is None or not load_frequencies_hz:
                raise ValueError("OPEN/SHORT/LOAD needs a LOAD reference and frequency")
            check_load_reference(load_reference_ohm)
            if len(set(load_frequencies_hz)) != len(load_frequencies_hz):
                # The file's last LOAD point is the one the meter keeps: a
                # frequency collected twice would keep its first place.
                raise ValueError(
                    f"LOAD frequencies {list(load_frequencies_hz)} Hz: one given twice"
                )
            available = frequencies_hz(options, settings.cable_length_m)
            for frequency_hz in load_frequencies_hz:
                if frequency_hz not in available:
                    raise ValueError(
                        f"LOAD frequency {frequency_hz} Hz: one of {available}"
                    )
                check_settings(replace(settings, frequency_hz=frequency_hz))
        self.set_correction_method(method=method)
        load: dict[float, complex] = {}
        # Whether a standard has been sent to be measured.
        collecting = False
        try:
            for standard in order:
                prompt(STANDARD_PROMPTS[standard])
                collecting = True
                if standard is not Standard.LOAD:
                    self.collect(standard=standard, timeout_s=timeout_s)
                    continue
                assert load_reference_ohm is not None
                self.set_load_reference(impedance_ohm=load_reference_ohm)
                for frequency_hz in load_frequencies_hz:
                    self.set(FREQUENCY_HZ.command(frequency_hz))
                    self.collect(standard=Standard.LOAD, timeout_s=timeout_s)
                    load[frequency_hz] = self.correction_data(standard=Standard.LOAD)
            open_data, short_data = self.read_open_short(
                frequencies_hz=frequencies_hz(options, settings.cable_length_m)
            )
            # A change of frequency sets the method to OPEN/SHORT.
            self.set_correction_method(method=method)
            identity = self.identity()
        except BaseException:
            if collecting:
                # A standard measured turns correction on, with the other
                # standards' data of the correction before.
                self.set_correction(on=False)
            raise
        return SavedCorrection(
            identity=identity,
            options=options,
            when=when,
            fixture=fixture,
            method=method,
            cable_length_m=settings.cable_length_m,
            level_v=settings.level_v,
            open=open_data,
            short=short_data,
            load_reference_ohm=load_reference_ohm,
            load=load,
        )


def _status(meter: HP4263B, args: argparse.Namespace) -> None:
    print(meter.settings())
    print(f"options: {','.join(meter.options()) or 'none'}")
    print(
        f"correction: {'on' if meter.correction() else 'off'},"
        f" {meter.correction_method().name}, LOAD reference"
        f" {meter.load_reference()} ohm"
    )


def _changes(args: argparse.Namespace) -> SettingsChange:
    """The settings given to set; each option's dest is its field's name,
    and absent when it is not given."""
    given = vars(args)
    changes = SettingsChange()
    if "mode" in given:
        changes["mode"] = Mode[args.mode]
    if "frequency_hz" in given:
        changes["frequency_hz"] = args.frequency_hz
    if "level_v" in given:
        changes["level_v"] = args.level_v
    if "range_ohm" in given:
        changes["range_ohm"] = args.range_ohm
    if "measurement_time" in given:
        changes["measurement_time"] = MeasurementTime[args.measurement_time]
    if "cable_length_m" in given:
        changes["cable_length_m"] = args.cable_length_m
    return changes


def _set(meter: HP4263B, args: argparse.Namespace) -> None:
    """A cable length not the correction file's, with one named, is
    refused before anything is set, and so is a frequency that cable length
    does not have: the file's is the fixture's."""
    changes = _changes(args)
    if ("cable_length_m" in changes or "frequency_hz" in changes) and (
        path := cli.calibration(None, args, section=CONFIG_SECTION)
    ):
        saved = _load(path)
        of_fixture = (
            f"{path}, the correction of fixture {saved.fixture}, is at"
            f" {saved.cable_length_m} m"
        )
        if changes.get("cable_length_m", saved.cable_length_m) != saved.cable_length_m:
            raise CalibrationMismatch(
                f"cable length {changes['cable_length_m']} m: {of_fixture}; give"
                " --no-calibration to set another"
            )
        max_frequency_hz = max_frequency_hz_at(saved.cable_length_m)
        if changes.get("frequency_hz", 0.0) > max_frequency_hz:
            raise CalibrationMismatch(
                f"frequency {changes['frequency_hz']} Hz: {of_fixture}, which has"
                f" at most {max_frequency_hz} Hz; give --no-calibration to set it"
            )
    meter.change_settings(**changes)
    print(meter.settings())


def parse_range(text: str) -> float | None:
    """set's --range: `auto`, as None, or ohms, as si_number() takes them.
    Raises ValueError for anything else."""
    return None if text.lower() == AUTO else si_number(text)


def _measure(meter: HP4263B, args: argparse.Namespace) -> None:
    if (path := cli.calibration(None, args, section=CONFIG_SECTION)) is not None:
        print(_restore(meter, path, args), file=sys.stderr)
    for _ in range(args.count):
        reading = meter.measure()
        print(f"{reading.status.name} {reading.primary:.6g} {reading.secondary:.6g}")


def _correction(meter: HP4263B, args: argparse.Namespace) -> None:
    """On, with a correction file named, restores it: correction is never
    turned on at a cable length not the file's."""
    on = cli.ON_OFF[args.state]
    if on and (path := cli.calibration(None, args, section=CONFIG_SECTION)):
        print(_restore(meter, path, args))
        return
    meter.set_correction(on=on)


def _load(path: Path) -> SavedCorrection:
    """The correction file `path`.  Raises ValueError for one that is not."""
    try:
        return SavedCorrection.parse(path.read_text(encoding="ascii"))
    except ValueError as error:
        raise ValueError(f"{path}: not a correction file") from error


def _restore(meter: HP4263B, path: Path, args: argparse.Namespace) -> str:
    """Restore the correction file `path`; what was restored, a line."""
    saved = _load(path)
    try:
        method = meter.restore_correction(
            saved=saved, fixture=cli.fixture(args, section=CONFIG_SECTION)
        )
    except CalibrationMismatch as error:
        raise CalibrationMismatch(f"{path}: not the meter's correction") from error
    return (
        f"{path}: correction of {saved.when.isoformat()}, fixture {saved.fixture},"
        f" cable length {saved.cable_length_m} m set, checked; {method.name},"
        " correction on"
    )


def _cal_restore(meter: HP4263B, args: argparse.Namespace) -> None:
    path = cli.required_calibration(args.file, args, section=CONFIG_SECTION)
    print(_restore(meter, path, args))


def _ask(message: str) -> None:
    """Ask the operator on standard error, and wait for Enter.  Raises
    EOFError if standard input has ended: nobody is there."""
    print(f"{message}, then press Enter: ", end="", file=sys.stderr, flush=True)
    if not sys.stdin.readline():
        raise EOFError("standard input has ended: no operator")


def _calibrate(meter: HP4263B, args: argparse.Namespace) -> None:
    if args.load is None:
        method = CorrectionMethod.OPEN_SHORT
        reference = None
        load_frequencies: list[float] = []
    else:
        method = CorrectionMethod.OPEN_SHORT_LOAD
        reference = complex(args.load, args.load_reactance)
        load_frequencies = args.load_frequency or [meter.settings().frequency_hz]
    # Made before a standard is asked for: a file that cannot be written
    # is found now, not once the standards are done.
    try:
        file = args.out.open("x", encoding="ascii")
    except FileExistsError as error:
        raise FileExistsError(f"{args.out} exists; nothing taken") from error
    try:
        with file:
            saved = meter.calibrate(
                method=method,
                prompt=_ask,
                when=datetime.now(UTC),
                fixture=cli.fixture(args, section=CONFIG_SECTION),
                load_reference_ohm=reference,
                load_frequencies_hz=load_frequencies,
                order=args.order,
                timeout_s=args.timeout,
            )
            file.write(saved.json())
    except BaseException:
        # This run made the file and no correction is in it.
        args.out.unlink()
        raise
    print(
        f"{method.name} correction taken, correction on; open and short at"
        f" {len(saved.open)} frequencies, LOAD at {len(saved.load)}; {args.out}"
    )


def _dump_eeprom(meter: HP4263B, args: argparse.Namespace) -> None:
    """The serial number field is printed as a check of the read."""
    data = memory_dump.dump(
        args.file,
        lambda words: meter.read_eeprom(words=words),
        name="EEPROM",
        units=EEPROM_BYTES // EEPROM_WORD_BYTES,
        chunk=EEPROM_CHUNK_WORDS,
        unit="word",
        unit_bytes=EEPROM_WORD_BYTES,
    )
    serial = data[EEPROM_SERIAL]
    if serial.isascii() and serial.decode("ascii").isprintable():
        print(f"serial number field: {serial.decode('ascii')}")
    else:
        print(
            f"serial number field is not {len(serial)} printable ASCII"
            f" characters ({serial.hex()}): the read may be wrong"
        )


def _option(meter: HP4263B, args: argparse.Namespace) -> None:
    written = meter.set_option(option=args.option, enabled=args.enabled)
    state = "enabled" if args.enabled else "disabled"
    print(
        f"Option {args.option} {state} in the EEPROM: {len(written)} words"
        " written, all read again as written; power-cycle the meter for it to"
        " take effect"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An HP/Agilent 4263B LCR meter, by SCPI.", epilog=SI_EPILOG
    )
    cli.add_config_argument(parser)
    cli.add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    cli.add_calibration_arguments(parser, section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("identify", help="print the meter's *IDN? answer")
    verb.set_defaults(act=cli.print_identity)
    verb = verbs.add_parser("errors", help="print the errors queued")
    verb.set_defaults(act=cli.print_errors)
    verb = verbs.add_parser(
        "status", help="print the settings, the options and the correction's state"
    )
    verb.set_defaults(act=_status)
    verb = verbs.add_parser(
        "set",
        help="set the measurement's settings given; the others are left as the"
        " meter has them",
        argument_default=argparse.SUPPRESS,
    )
    verb.add_argument("--mode", choices=[mode.name for mode in Mode])
    verb.add_argument(
        "--frequency",
        dest="frequency_hz",
        type=si_number,
        metavar="HZ",
        help="with a correction file named, one its cable length has",
    )
    verb.add_argument("--level", dest="level_v", type=si_number, metavar="V")
    verb.add_argument(
        "--range",
        dest="range_ohm",
        type=parse_range,
        metavar="OHM",
        help=f"hold this range, or {AUTO} for auto range",
    )
    verb.add_argument(
        "--time",
        dest="measurement_time",
        choices=[time.name for time in MeasurementTime],
    )
    verb.add_argument(
        "--cable",
        dest="cable_length_m",
        type=int,
        choices=CABLE_LENGTHS_M,
        metavar="M",
        help=f"cable length, m: one of {CABLE_LENGTHS_M}; with a correction"
        " file named, its own",
    )
    verb.set_defaults(act=_set)
    verb = verbs.add_parser(
        "measure",
        help="restore the correction file named, if any, then trigger readings"
        " at the present settings and print each: status, primary, secondary",
    )
    verb.add_argument("--count", type=int, default=1, metavar="N")
    verb.set_defaults(act=_measure)
    verb = verbs.add_parser(
        "correction",
        help="turn correction off, or on; with a correction file named, on"
        " restores it, as cal-restore does",
    )
    verb.add_argument("state", choices=sorted(cli.ON_OFF))
    verb.set_defaults(act=_correction)
    verb = verbs.add_parser(
        "calibrate",
        help="take OPEN and SHORT, and with --load the LOAD standard, at the"
        " present settings, with prompts, and write the correction to a new"
        " file",
    )
    verb.add_argument("out", type=Path, metavar="FILE")
    verb.add_argument(
        "--load",
        type=si_number,
        metavar="OHM",
        help="the LOAD standard's resistance: take OPEN/SHORT/LOAD",
    )
    verb.add_argument(
        "--load-reactance",
        type=si_number,
        default=0.0,
        metavar="OHM",
        help="the LOAD standard's reactance (default 0)",
    )
    verb.add_argument(
        "--load-frequency",
        type=si_number,
        action="append",
        metavar="HZ",
        help="collect the LOAD standard at this frequency; repeat for more,"
        " the meter keeps the last (default: the present frequency)",
    )
    verb.add_argument(
        "--order",
        type=parse_order,
        metavar="LETTERS",
        help="the standards in the order they are put on the fixture: o OPEN,"
        " s SHORT, l LOAD, each once, e.g. los (default: os, or osl with"
        " --load)",
    )
    verb.add_argument(
        "--timeout",
        type=si_number,
        default=CORRECTION_TIMEOUT_S,
        metavar="S",
        help="how long each standard is waited for",
    )
    verb.set_defaults(act=_calibrate)
    verb = verbs.add_parser(
        "cal-restore",
        help="set a calibrate file's cable length, check that the meter's"
        " correction is the file's, of the fixture, and turn it on: its LOAD"
        " reference, method and correction on",
    )
    verb.add_argument(
        "file",
        type=Path,
        nargs="?",
        metavar="FILE",
        help="the file (default: --calibration's, or the settings')",
    )
    verb.set_defaults(act=_cal_restore)
    verb = verbs.add_parser(
        "dump-eeprom",
        help="write the calibration EEPROM, 8 KiB, read a word at a time, to a"
        " new file, and print the serial number in it (4096 queries)",
    )
    verb.add_argument("file", type=Path)
    verb.set_defaults(act=_dump_eeprom)
    for name, enabled in (("enable-option", True), ("disable-option", False)):
        verb = verbs.add_parser(
            name,
            help=f"{name.split('-')[0]} an option in the EEPROM, writing only the"
            " words that change and reading them again; it takes effect at"
            " the next power-on",
        )
        verb.add_argument("option", choices=EEPROM_OPTIONS)
        verb.set_defaults(act=_option, enabled=enabled)
    args = parser.parse_args(arguments(argv))
    resource = cli.resource(args.resource, args, section=CONFIG_SECTION)
    with HP4263B.at(resource) as meter:
        args.act(meter, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
