"""HP/Agilent E4418B single-channel power meter, by SCPI.

Commands are from the E4418B/E4419B programming guide, E4418-90029
(third_party/hp/); page numbers here are its.  The meter has to be in its
SCPI language, not HP 437B.  Of the E4419B, the two-channel model, only
what is the E4418B's is here: channel A, in the upper window.

Readings are in dBm: each sets the upper window's unit to dBm first.
`triggered_dBm()` is a new measurement (READ?), which the meter delays until
its filter has settled (TRIG:DEL:AUTO, on after a preset).  The guide warns
that after a large change of power the delay may not be enough, and to
compare two readings (12-9): `read_with_settling_dBm()` triggers until two
in a row are within `SETTLED_DB`.  `latest_dBm()` is the measurement the
meter has (FETCh?), in free run the last one.

After each reading the error queue is read: the meter marks a reading
taken over range, or of a power below zero, which has no logarithm, only by
an error (-231).  An error, or an answer that stands for no number
(9.91E37), raises `InvalidReading`; no answer raises `NoReading`.

READ? is refused in free run, and *OPC? may never answer there (INIT is an
overlapped command, 12-4).  So a triggered reading, a zero and a
calibration turn free run (INIT:CONT) off, and back on after if it was on;
one that times out leaves it off, and closing, which returns the meter to
its front panel, turns it on.  Settings are not waited for: the
meter carries out commands in order, the overlapped ones apart.

`zero_meter()` and `calibrate()` wait by *OPC?, as the guide does (1-90),
and raise `ScpiError` for the meter's ZERO ERROR or CAL ERROR (-231).
Zeroing turns POWER REF off and puts it back as it was after (1-11), so the
sensor may stay on POWER REF; it needs no power at the sensor from anything
else.  Calibrating takes the sensor to be on POWER REF, turns it on, and
puts it back as it was.  Neither does the other: zero first.

Two factors correct a sensor of the 8480 series.  The reference cal factor
is used by calibrate() alone: set the REF CF of the sensor's label first.
The cal factor corrects every reading.  With it at 100% and nothing else on,
the meter reads what a 436A does with its cal factor off: on POWER REF, 10
log10(REF CF) dBm (rf_sensor.expected_reference_dBm()).  measure_power,
cal_rf_sensor and the 8560E's flatness measurement correct by the sensor's
file, so they set the cal factor to 100% meanwhile and put it back
(`meter_correction.uncorrected()`), and refuse a meter with an offset or a
duty cycle on.  `corrections()` says what the meter corrects by: the cal
factor, and the tables, channel or display offset or duty cycle that are on.
A preset sets both factors to 100% and turns the offsets and the duty cycle
off, and leaves the tables as they are (11-28).

Turning a sensor table on sets the cal factor and the reference cal factor
to the table's, over any set before.  With one on the meter takes either
from `set_cal_factor()` and `set_reference_cal_factor()` too, in place of
the table's, though the guide has it refuse (-221, 9-28); the cal factor is
the table's again once the frequency is set, or the table turned on again.
Turning the table off sets the reference cal factor to 100%, and the cal
factor stays what it was: set both after, then calibrate.

The meter holds 20 sensor calibration tables of up to 80 points, under names
that `rename_table()` changes, and none can be added (1-33).  With one
selected and on, it takes the reference cal factor from it at a
calibration, and the cal factor from it at the frequency set
(`set_frequency()`): `cal_factor()` and `reference_cal_factor()` say which.
Between points it is linear, as `rf_sensor.SensorInfo.cf_at()` is; outside
them the meter holds the end point's (1-39), where `cf_at()` raises.

Ten frequency dependent offset tables are in the same memory, for what is
before the sensor; with one selected and on the meter corrects readings by
it as well as by the sensor's (1-40).  Its offsets are factors in %, 1 to
150, not dB (1-43): what is before the sensor passes, 10% for a 10 dB pad,
which raises a reading by 10 dB.  They are taken at the frequency set as cal
factors are: `table_offset_percent()`.

The catalog does not say which kind a table is.  `read_table()` knows a
sensor table by its one factor more than its frequencies, the reference cal
factor, and an offset table by as many of each; an empty table is known only
by its name, so `write_table()` refuses a table of one kind under a name the
other kind is shipped with (`SENSOR_TABLES`, `OFFSET_TABLES`).  It clears a
table before it writes one, so that one cut short holds no factors, not a
mixture.

The channel offset is one correction for every frequency, in dB, -100 to
100, added to each reading: `set_channel_gain_dB()`, 10 for a 10 dB pad
before the sensor, which raises a reading by 10 dB.  Setting it turns it on
(9-26).  The meter's LOSS2 is the same setting with its sign changed, and is
not used here.

The command's `table-load`, `offset-table-load`, `table-restore` and
`table-clear` first save what the table holds to a file
(`correction_table`), in cal_backups/ unless told (`--out-dir`), named
`E4418B_<yyyymmdd>T<hhmmss>_table_<name>.json`, and change nothing if that
fails.

Without a NAME, `table-load` names the table for the sensor, its model and
the last SERIAL_DIGITS of its serial number (`sensor_table_name()`).  If the
meter has no such table, an empty one that still has its shipped custom name
is renamed; if none is empty, nothing is written.

`dump-cal DIR` saves every table that holds factors, each to a file as
`table-save` does, and what else the guide's queries read of the
battery-backed memory: the serial number, the options and the processor
board's and the system's versions.  `restore-tables FILE...` writes such
files' tables back.  A table that holds the same is left alone.  One not in
memory, as a renamed one is not once the battery has failed, takes an empty
table of its kind, renamed.  All of it is settled before anything is
written.

`dump-ram FILE` writes the whole battery-backed RAM, the serial number and
the options in it, to a file, by DIAG:PEEK:BLOCK?, which is not in the guide.
The meter's program goes on writing its variables meanwhile, so two dumps
differ.  It takes half an hour.  Nothing here writes that RAM back.

Opening sends a device clear, which ends a measurement and changes no
setting (1-92), and reads nothing unasked: the meter queues -420 for such a
read, and it leaves an E5810A busy for 8.5 s.

`versions()` reads the DSP's and the gate array's revisions, which *IDN?
leaves out, from the DSP's memory with DIAG:DSP?, which is not in the guide.
DIAG:DSP without the ? writes that memory, and is not used here.  The boot
ROM's revision and the firmware's date are by queries not in the guide
either, DIAG:VERS:BOOT? and DIAG:VERS:FW?, in firmware A1.08.04 and A1.09.01
by their code; None of a firmware that refuses them.

The command, `hp_e4418b`, does each of these from the shell; `--help`
lists its verbs.

The meter counts readings outside a lower and an upper limit; one equal to a
limit passes (1-53, 3-13, 9-44).  `LimitSet.CHANNEL`'s are of the power at
channel A, in dBm; `LimitSet.WINDOW`'s of what the upper window shows, in its
unit (`window_unit()`).  The guide has only one of the two on at a time
(1-53), and does not say what the meter does with the other.  The count goes
back to 0 at each reading triggered and each time free run is turned on,
unless `set_limits_auto_clear()` turns that off: do so before counting over
several readings of `triggered_dBm()`.

For a pulsed signal the meter divides the average power it reads by a duty
cycle, 0.001 to 99.999% (1-58): `set_duty_cycle()`, 10 for 10%, which raises
a reading by 10 dB.  Setting it turns it on (9-20).  With an E-series sensor
the meter queues -310 for it (9-22), raised as `ScpiError`.

Not here: setting the display offset, relative readings,
clearing the limits' count once (CLE:AUTO ONCE), the recorder and TTL
outputs, saved states, and the E-series sensors' ranges and 200 readings a
second.

# Testing

.. include:: ../../docs/testing/hp_e4418b.md
   :start-line: 2
"""

import argparse
import csv
import hashlib
import logging
import re
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from enum import IntFlag, StrEnum
from itertools import pairwise
from pathlib import Path
from typing import ClassVar, Self, TypeVar

import pyvisa

from ee_instruments import checkout, cli, common_cli, memory_dump, power_meter
from ee_instruments.checkout import CAL_BACKUPS
from ee_instruments.cli import ON_OFF, add_resource_argument
from ee_instruments.correction_table import (
    OFFSET_COLUMNS,
    CorrectionTable,
    SavedTable,
    from_sensor,
    parse_offsets,
)
from ee_instruments.idn import parse_idn
from ee_instruments.power_meter import Corrections, NoReading
from ee_instruments.rf_sensor import SensorInfo, load_sensor
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    FLOATS,
    INFINITY,
    INT,
    Codec,
    Parameter,
    PresetInstrument,
    ScpiError,
    keyword,
)
from ee_instruments.units import (
    HZ_PER_MHZ,
    SI_EPILOG,
    arguments,
    check_range,
    si_number,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_e4418b"

# What the meter takes (9-37, 9-27 and 4-12, 9-6, 5-14).
FREQUENCY_RANGE_HZ = (1e3, 999.999e9)
CAL_FACTOR_RANGE_PERCENT = (1.0, 150.0)
AVERAGING_RANGE = (1, 1024)
RESOLUTION_RANGE = (1, 4)
# The channel offset (9-27).
CHANNEL_GAIN_RANGE_DB = (-100.0, 100.0)
# The duty cycle (9-21).
DUTY_CYCLE_RANGE_PERCENT = (0.001, 99.999)
# The channel limits (9-46).
CHANNEL_LIMIT_RANGE_DBM = (-150.0, 230.0)

# A table's points (7-22): how many, the frequencies' range, and the
# step the meter truncates them to (7-23).  Its factors are in
# CAL_FACTOR_RANGE_PERCENT (7-27).
MAX_TABLE_POINTS = 80
TABLE_FREQUENCY_RANGE_HZ = (1e3, 999.9e9)
TABLE_FREQUENCY_STEP_HZ = 1e3
# A table's name (1-36).
TABLE_NAME = re.compile(r"[A-Za-z0-9_]{1,12}", re.ASCII)
# The names the tables are shipped with, by kind (7-8).
STANDARD_TABLES = frozenset(
    [
        "DEFAULT",
        "HP8481A",
        "HP8482A",
        "HP8483A",
        "HP8481D",
        "HP8485A",
        "R8486A",
        "Q8486A",
        "R8486D",
        "HP8487A",
    ]
)
CUSTOM_SENSOR_TABLES = frozenset(f"CUSTOM_{digit}" for digit in range(10))
SENSOR_TABLES = STANDARD_TABLES | CUSTOM_SENSOR_TABLES
OFFSET_TABLES = frozenset(f"CUSTOM_{letter}" for letter in "ABCDEFGHIJ")

# How much of a sensor's serial number its table's name has.
SERIAL_DIGITS = 5

# How long a reading may take: the longest filter, 1024 readings at 20 a
# second (9-54), is 51 s.
READING_TIMEOUT_S = 70.0
# How long read_with_settling_dBm() may take, and how near two readings in a
# row have to be: the 436A's one count.
SETTLE_TIMEOUT_S = 100.0
SETTLED_DB = 0.01
# How long a zero, about 10 s (1-11), or a calibration may take.
ZERO_TIMEOUT_S = 40.0
CALIBRATE_TIMEOUT_S = 40.0


class Unit(StrEnum):
    """A window's unit."""

    DBM = "DBM"
    W = "W"


class WindowUnit(StrEnum):
    """What a window shows, and its limits are in (3-15)."""

    DBM = "dBm"
    W = "W"
    # Relative.
    DB = "dB"
    PERCENT = "%"


# What a window's limits may be, by its unit (1-55).
WINDOW_LIMIT_RANGES = {
    WindowUnit.DBM: CHANNEL_LIMIT_RANGE_DBM,
    WindowUnit.W: (1e-18, 100e18),
    WindowUnit.DB: (-180.0, 200.0),
    WindowUnit.PERCENT: (100e-18, 999.9e18),
}


class LimitSet(StrEnum):
    """Which limits: of the power at the channel, or of what the upper
    window shows."""

    CHANNEL = "channel"
    WINDOW = "window"


def _unquoted(answer: str) -> str:
    return answer.strip().strip('"')


# A quoted string.
QUOTED = Codec(lambda text: f'"{text}"', _unquoted)

UNIT = Parameter(header="UNIT1:POW", codec=keyword(Unit))
FREQUENCY = Parameter(header="SENS1:FREQ", codec=FLOAT)
CAL_FACTOR = Parameter(header="SENS1:CORR:CFAC", codec=FLOAT)
REFERENCE_CAL_FACTOR = Parameter(header="CAL1:RCF", codec=FLOAT)
REFERENCE_OUTPUT = Parameter(header="OUTP:ROSC", codec=BOOL)
AVERAGING_ON = Parameter(header="SENS1:AVER", codec=BOOL)
AVERAGING_COUNT = Parameter(header="SENS1:AVER:COUN", codec=INT)
AVERAGING_AUTO = Parameter(header="SENS1:AVER:COUN:AUTO", codec=BOOL)
RESOLUTION = Parameter(header="DISP:WIND1:RES", codec=INT)
FREE_RUN = Parameter(header="INIT1:CONT", codec=BOOL)

# The sensor table used and whether it is (9-15, 9-17).
SENSOR_TABLE = Parameter(header="SENS1:CORR:CSET1:SEL", codec=QUOTED)
SENSOR_TABLE_ON = Parameter(header="SENS1:CORR:CSET1:STAT", codec=BOOL)
# The offset table used, whether it is, and the offset it gives (9-15, 9-31).
OFFSET_TABLE = Parameter(header="SENS1:CORR:CSET2:SEL", codec=QUOTED)
OFFSET_TABLE_ON = Parameter(header="SENS1:CORR:CSET2:STAT", codec=BOOL)
TABLE_OFFSET = Parameter(header="SENS1:CORR:GAIN4", codec=FLOAT)
# The channel offset (9-26, 9-29).
CHANNEL_GAIN = Parameter(header="SENS1:CORR:GAIN2", codec=FLOAT)
CHANNEL_GAIN_ON = Parameter(header="SENS1:CORR:GAIN2:STAT", codec=BOOL)
# The table read and written, its lists and their lengths (chapter 7).
EDITED_TABLE = Parameter(header="MEM:TABL:SEL", codec=QUOTED)
TABLE_FREQUENCIES = Parameter(header="MEM:TABL:FREQ", codec=FLOATS)
TABLE_FACTORS = Parameter(header="MEM:TABL:GAIN", codec=FLOATS)
FREQUENCY_COUNT = Parameter(header="MEM:TABL:FREQ:POIN", codec=INT)
FACTOR_COUNT = Parameter(header="MEM:TABL:GAIN:POIN", codec=INT)
CATALOG_QUERY = "MEM:CAT:TABL?"
# Clears the table read and written; the other, the one it names.
CLEAR_TABLE_COMMAND = "MEM:CLE:TABL"
CLEAR_NAMED_COMMAND = "MEM:CLE"
RENAME_TABLE_COMMAND = "MEM:TABL:MOVE"

ZERO_COMMAND = "CAL1:ZERO:AUTO ONCE"
CALIBRATE_COMMAND = "CAL1:AUTO ONCE"
TRIGGERED_QUERY = "READ1?"
LATEST_QUERY = "FETC1?"

# The duty cycle (9-20, 9-23) and the display offset, the upper window's
# (3-5, 3-7).
DUTY_CYCLE = Parameter(header="SENS1:CORR:DCYC", codec=FLOAT)
DUTY_CYCLE_ON = Parameter(header="SENS1:CORR:DCYC:STAT", codec=BOOL)
DISPLAY_OFFSET = Parameter(header="CALC1:GAIN", codec=FLOAT)
DISPLAY_OFFSET_ON = Parameter(header="CALC1:GAIN:STAT", codec=BOOL)

# Whether the upper window shows readings relative to a reference (3-28).
RELATIVE_ON = Parameter(header="CALC1:REL:STAT", codec=BOOL)


@dataclass(frozen=True, kw_only=True)
class LimitCommands:
    """The commands of a set of limits."""

    lower: Parameter[float]
    upper: Parameter[float]
    on: Parameter[bool]
    # Whether the count of failures is cleared at each measurement started.
    auto_clear: Parameter[bool]
    clear: str
    count_query: str

    @classmethod
    def under(cls, node: str) -> Self:
        return cls(
            lower=Parameter(header=f"{node}:LOW", codec=FLOAT),
            upper=Parameter(header=f"{node}:UPP", codec=FLOAT),
            on=Parameter(header=f"{node}:STAT", codec=BOOL),
            auto_clear=Parameter(header=f"{node}:CLE:AUTO", codec=BOOL),
            clear=f"{node}:CLE:IMM",
            count_query=f"{node}:FCO?",
        )


# Channel A's (9-39 to 9-50) and the upper window's (3-8 to 3-19).
LIMIT_COMMANDS = {
    LimitSet.CHANNEL: LimitCommands.under("SENS1:LIM"),
    LimitSet.WINDOW: LimitCommands.under("CALC1:LIM"),
}

# The condition registers of the device status and of the questionable power
# and calibration status.
DEVICE_CONDITION = "STAT:DEV:COND?"
POWER_CONDITION = "STAT:QUES:POW:COND?"
CALIBRATION_CONDITION = "STAT:QUES:CAL:COND?"

# What the battery-backed memory holds besides tables and saved states, with
# the queries (chapter 14).
SERVICE_QUERIES = {
    "serial number": "SERV:SNUM?",
    "options": "SERV:OPT?",
    "processor board version": "SERV:VERS:PROC?",
    "system version": "SERV:VERS:SYST?",
}

# Those of them `version` prints: the serial number is `identify`'s.
VERSION_ITEMS = ("options", "processor board version", "system version")

# The boot ROM's revision, and when the firmware was built: not in the guide,
# and not known of every firmware.
BOOT_VERSION_QUERY = "DIAG:VERS:BOOT?"
BUILD_QUERY = "DIAG:VERS:FW?"
# How long one the meter may not have is waited for.
OPTIONAL_TIMEOUT_S = 2.0

# Reads a word of the DSP's data memory, by its address.
DSP_WORD_QUERY = "DIAG:DSP?"
# Where the revisions are, two characters a word, the first in the high byte.
DSP_VERSION_ADDRESSES = range(0x3807, 0x380C)
# The DSP's, then the gate array's: a0111a0103 is A.01.11 and A.01.03.
DSP_VERSIONS = re.compile(r"([a-z])(\d\d)(\d\d)([a-z])(\d\d)(\d\d)", re.ASCII)

# Reads words of the processor's memory, by their address and count: two
# bytes each, high first, then a newline, with no block header.
PEEK_QUERY = "DIAG:PEEK:BLOCK?"
PEEK_END = b"\n"
WORD_BYTES = 2
PEEK_WORDS = 256
# The battery-backed RAM: its address and size, bytes.
RAM_ADDRESS = 0xE00000
RAM_BYTES = 512 * 1024


class DeviceBit(IntFlag):
    """Of the device status register, channel A's (10-8)."""

    CONNECTED = 1 << 1
    ERROR = 1 << 3


class PowerBit(IntFlag):
    """Of the questionable power register, channel A's (10-22)."""

    QUESTIONABLE = 1 << 1
    PLEASE_ZERO = 1 << 5


class CalibrationBit(IntFlag):
    """Of the questionable calibration register, channel A's (10-21)."""

    FAILED = 1 << 1


@dataclass(frozen=True, kw_only=True)
class Status:
    """What the meter's condition registers say now."""

    sensor_connected: bool
    sensor_error: bool
    # The last reading is questionable: over range, stale.
    power_questionable: bool
    # The meter asks to be zeroed.
    please_zero: bool
    # The last zero or calibration failed.
    calibration_failed: bool


@dataclass(frozen=True, kw_only=True)
class Limits:
    """A set of limits as the meter has it."""

    lower: float
    upper: float
    unit: WindowUnit
    on: bool
    # Whether the count goes back to 0 at each measurement started.
    auto_clear: bool
    # Measurements outside the limits.
    failures: int


@dataclass(frozen=True, kw_only=True)
class Versions:
    """The revisions of what runs in the meter, as its front panel has them."""

    firmware: str
    dsp: str
    gate_array: str
    # None of a firmware that does not have the query.
    boot_rom: str | None
    firmware_built: str | None


@dataclass(frozen=True, kw_only=True)
class CatalogEntry:
    """A table in the meter's memory, a sensor's or an offset table."""

    name: str
    size_bytes: int


def check_table_name(name: str) -> None:
    if not TABLE_NAME.fullmatch(name):
        raise ValueError(
            f"table name {name!r}: not 1 to 12 letters, digits and underscores"
        )


def sensor_table_name(sensor: SensorInfo) -> str:
    """A table's name for a sensor: 8482A_12432 for the 8482A 2652A12432.
    Raises ValueError for one the meter would refuse."""
    name = f"{sensor.model}_{sensor.serial[-SERIAL_DIGITS:]}"
    check_table_name(name)
    return name


def _kind(table: CorrectionTable) -> str:
    return (
        "an offset table"
        if table.reference_cal_factor_percent is None
        else "a sensor table"
    )


def check_table(table: CorrectionTable) -> None:
    """Raises ValueError for a table the meter would refuse or would not
    hold as given, or under a name shipped for the other kind."""
    check_table_name(table.name)
    reference = table.reference_cal_factor_percent
    if table.name in (SENSOR_TABLES if reference is None else OFFSET_TABLES):
        raise ValueError(f"{table.name} is not {_kind(table)}'s name")
    if not 1 <= len(table.points) <= MAX_TABLE_POINTS:
        raise ValueError(f"{len(table.points)} points, not 1 to {MAX_TABLE_POINTS}")
    if reference is not None:
        check_range(
            "reference cal factor", reference, CAL_FACTOR_RANGE_PERCENT, unit="%"
        )
    factor = "offset" if reference is None else "cal factor"
    for frequency_hz, percent in table.points:
        check_range("frequency", frequency_hz, TABLE_FREQUENCY_RANGE_HZ, unit="Hz")
        if frequency_hz % TABLE_FREQUENCY_STEP_HZ:
            raise ValueError(f"frequency {frequency_hz:.12g} Hz: not a whole kHz")
        check_range(factor, percent, CAL_FACTOR_RANGE_PERCENT, unit="%")
    for (low_hz, _), (high_hz, _) in pairwise(table.points):
        if low_hz >= high_hz:
            raise ValueError(
                f"frequencies not ascending: {low_hz:.12g} Hz, then {high_hz:.12g} Hz"
            )


class InvalidReading(ScpiError, power_meter.InvalidReading):
    """The meter queued an error with the reading, or answered that there
    is none; `errors` has them."""


class HPE4418B(PresetInstrument):
    # The device clear drops stale output; a read with nothing to say queues
    # -420 and costs 10 s behind an E5810A.
    FLUSH_ON_OPEN = False
    REFERENCE_ADJUSTMENT: ClassVar[str] = "the reference cal factor, and calibrate"

    def close(self) -> None:
        """Return the meter to its front panel, which starts free run, and
        close.  A meter that cannot be returned is logged."""
        try:
            if self.inst:
                self.local()
        except (pyvisa.errors.VisaIOError, OSError) as error:
            logger.warning("%s: not returned to local (%r)", self.resource_name, error)
        finally:
            super().close()

    def wait(self) -> None:
        """Nothing: a setting is done before the next command is read, and
        *OPC? may not answer in free run."""

    # Readings.

    def triggered_dBm(self, *, timeout_s: float = READING_TIMEOUT_S) -> float:
        """A new measurement, dBm, delayed until the filter has settled if
        the trigger delay is on, as a preset leaves it."""
        return self._reading_dBm(TRIGGERED_QUERY, timeout_s=timeout_s)

    def latest_dBm(self, *, timeout_s: float = READING_TIMEOUT_S) -> float:
        """The measurement the meter has, dBm.  Raises InvalidReading if it
        has none."""
        return self._reading_dBm(LATEST_QUERY, timeout_s=timeout_s)

    def read_with_settling_dBm(self, *, timeout_s: float = SETTLE_TIMEOUT_S) -> float:
        """The second of two triggered measurements in a row within
        SETTLED_DB, dBm.  Raises TimeoutError if there are none in
        `timeout_s`."""
        deadline = time.monotonic() + timeout_s
        last_dBm = self.triggered_dBm()
        while time.monotonic() < deadline:
            reading_dBm = self.triggered_dBm()
            if abs(reading_dBm - last_dBm) <= SETTLED_DB:
                return reading_dBm
            last_dBm = reading_dBm
        raise TimeoutError(f"{self.resource_name}: not settled in {timeout_s:g} s")

    def _reading_dBm(self, query: str, *, timeout_s: float) -> float:
        self.write(UNIT.command(Unit.DBM))
        try:
            if query == TRIGGERED_QUERY:
                with self.free_run_off():
                    answer = self._answer(query, timeout_s)
            else:
                answer = self._answer(query, timeout_s)
        except TimeoutError as error:
            # An error can be why: a meter that has to be zeroed and
            # calibrated first answers no reading (4-11).
            if errors := self._errors_if_any():
                raise InvalidReading(f"{self.resource_name}: {query}", errors) from None
            raise NoReading(f"{self.resource_name}: {query}") from error
        self.check_errors(query, raises=InvalidReading)
        try:
            value = float(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error
        # Written so that a NaN is refused too.
        if not abs(value) < INFINITY:
            raise InvalidReading(f"{self.resource_name}: {query}", [f"read {answer}"])
        return value

    def _answer(self, query: str, timeout_s: float) -> str:
        with self._timeout(timeout_s, settle=True):
            return self.query(query)

    def _errors_if_any(self) -> list[str]:
        """The errors after a reading that did not come; none, logged, if
        the meter does not answer for them either."""
        try:
            return self.errors()
        except TimeoutError as error:
            logger.warning("%s: no answer for its errors", error)
            return []

    @contextmanager
    def free_run_off(self) -> Iterator[None]:
        """Free run off within, then on again if it was on; left off by
        what raises within."""
        free_running = self.free_run()
        if free_running:
            self.write(FREE_RUN.command(False))
        yield
        if free_running:
            self.write(FREE_RUN.command(True))

    # Zero and calibration.

    def zero_meter(self, *, timeout_s: float = ZERO_TIMEOUT_S) -> None:
        """Zero, with no power at the sensor but POWER REF's, which is off
        meanwhile.  Raises ScpiError if the meter reports that it failed,
        TimeoutError if it is not done in `timeout_s`."""
        self._calibration(ZERO_COMMAND, timeout_s=timeout_s)

    def calibrate(self, *, timeout_s: float = CALIBRATE_TIMEOUT_S) -> None:
        """Set the gain on POWER REF, 1 mW at 50 MHz, the sensor on it, by
        the reference cal factor set.  Raises as zero_meter() does."""
        self._calibration(CALIBRATE_COMMAND, timeout_s=timeout_s)

    def _calibration(self, command: str, *, timeout_s: float) -> None:
        try:
            with self.free_run_off(), self._timeout(timeout_s, settle=True):
                self.write(command)
                self.query("*OPC?")
        except TimeoutError as error:
            raise TimeoutError(
                f"{self.resource_name}: {command} not done in {timeout_s:g} s"
            ) from error
        self.check_errors(command)

    # Settings.

    def set_dBm(self) -> None:
        self.set(UNIT.command(Unit.DBM))

    def set_frequency(self, frequency_hz: float) -> None:
        """The signal's frequency, by which the meter takes a cal factor from
        a table that is on.  It changes no reading otherwise."""
        check_range("frequency", frequency_hz, FREQUENCY_RANGE_HZ, unit="Hz")
        self.set(FREQUENCY.command(frequency_hz))

    def frequency(self) -> float:
        return self.get(FREQUENCY)

    def set_cal_factor(self, percent: float) -> None:
        """The cal factor every reading is corrected by."""
        check_range("cal factor", percent, CAL_FACTOR_RANGE_PERCENT, unit="%")
        self.set(CAL_FACTOR.command(percent))

    def cal_factor(self) -> float:
        """The cal factor in use, %: a table's, if one is on."""
        return self.get(CAL_FACTOR)

    def set_reference_cal_factor(self, percent: float) -> None:
        """The cal factor at POWER REF, which calibrate() uses."""
        check_range("reference cal factor", percent, CAL_FACTOR_RANGE_PERCENT, unit="%")
        self.set(REFERENCE_CAL_FACTOR.command(percent))

    def reference_cal_factor(self) -> float:
        return self.get(REFERENCE_CAL_FACTOR)

    def set_reference_output(self, on: bool) -> None:
        """Turn the POWER REF output on or off."""
        self.set(REFERENCE_OUTPUT.command(on))

    def reference_output(self) -> bool:
        return self.get(REFERENCE_OUTPUT)

    def set_averaging(self, count: int | None) -> None:
        """Average `count` readings, or with None as many as the meter
        chooses by the level and the resolution."""
        if count is None:
            self.set(AVERAGING_AUTO.command(True))
            return
        check_range("averaging", count, AVERAGING_RANGE)
        self.set(AVERAGING_COUNT.command(count))

    def averaging(self) -> int | None:
        """The count averaged, 1 if averaging is off; None if the meter
        chooses it."""
        if not self.get(AVERAGING_ON):
            return 1
        if self.get(AVERAGING_AUTO):
            return None
        return self.get(AVERAGING_COUNT)

    def set_resolution(self, resolution: int) -> None:
        """The upper window's resolution: 1 to 4 for 1, 0.1, 0.01 and
        0.001 dB.  It rounds the display, not the readings, and sets how
        much automatic averaging averages."""
        check_range("resolution", resolution, RESOLUTION_RANGE)
        self.set(RESOLUTION.command(resolution))

    def resolution(self) -> int:
        return self.get(RESOLUTION)

    def free_run(self) -> bool:
        """Whether the meter measures without being triggered."""
        return self.get(FREE_RUN)

    # The sensor calibration tables and the offset tables.

    def tables(self) -> list[CatalogEntry]:
        """Every table in memory, the offset tables too."""
        answer = self.query(CATALOG_QUERY)
        try:
            # The bytes used and free, then "name,TABL,size" for each.
            _, _, *entries = next(csv.reader([answer], skipinitialspace=True))
            found = []
            for entry in entries:
                name, _, size = entry.split(",")
                found.append(CatalogEntry(name=name, size_bytes=int(size)))
        except (ValueError, StopIteration) as error:
            raise ValueError(
                f"{self.resource_name}: {CATALOG_QUERY} answered {answer!r}"
            ) from error
        return found

    def _check_there(self, name: str) -> None:
        """Raises ValueError for a table not in memory: commands to the
        table chosen would otherwise go to the one chosen before."""
        check_table_name(name)
        names = [entry.name for entry in self.tables()]
        if name not in names:
            raise ValueError(
                f"{self.resource_name}: no table {name!r}; it has {', '.join(names)}"
            )

    def read_table(self, name: str) -> CorrectionTable | None:
        """A sensor table, or an offset table, which has no reference cal
        factor; None if it holds no factors.  Raises ValueError for a table
        not in memory, or whose lists are neither's."""
        self._check_there(name)
        self.set(EDITED_TABLE.command(name))
        frequency_count = self.get(FREQUENCY_COUNT)
        factor_count = self.get(FACTOR_COUNT)
        if factor_count == 0:
            return None
        if factor_count not in (frequency_count, frequency_count + 1):
            raise ValueError(
                f"{self.resource_name}: {name} has {frequency_count} frequencies and"
                f" {factor_count} factors: neither a sensor nor an offset table"
            )
        frequencies_hz = self.get(TABLE_FREQUENCIES) if frequency_count else ()
        factors = self.get(TABLE_FACTORS)
        if (len(frequencies_hz), len(factors)) != (frequency_count, factor_count):
            raise ValueError(
                f"{self.resource_name}: {name}: {len(frequencies_hz)} frequencies and"
                f" {len(factors)} factors read, not {frequency_count} and"
                f" {factor_count}"
            )
        is_sensor = factor_count > frequency_count
        return CorrectionTable(
            name=name,
            reference_cal_factor_percent=factors[0] if is_sensor else None,
            points=tuple(
                zip(frequencies_hz, factors[1:] if is_sensor else factors, strict=True)
            ),
        )

    def write_table(self, table: CorrectionTable) -> None:
        """Replace the contents of the table of `table`'s name.  What it held
        is lost: read it first to keep it.  Raises ValueError, before
        anything is sent, for what `check_table()` refuses, and
        before anything is changed, for a table not in memory."""
        check_table(table)
        self._check_there(table.name)
        self.set(EDITED_TABLE.command(table.name))
        self.set(CLEAR_TABLE_COMMAND)
        self.set(TABLE_FREQUENCIES.command(tuple(hz for hz, _ in table.points)))
        factors = tuple(percent for _, percent in table.points)
        if table.reference_cal_factor_percent is not None:
            factors = (table.reference_cal_factor_percent, *factors)
        self.set(TABLE_FACTORS.command(factors))

    def clear_table(self, name: str) -> None:
        """Empty a table; what it held is lost.  Its name stays.  Raises
        ValueError for a table not in memory: the command would clear a
        saved state of that name (7-10)."""
        self._check_there(name)
        self.set(f'{CLEAR_NAMED_COMMAND} "{name}"')

    def rename_table(self, name: str, new_name: str) -> None:
        """Raises ScpiError if there is no table `name`, or `new_name` is
        another table's or a saved state's."""
        for each in (name, new_name):
            check_table_name(each)
        self.set(f'{RENAME_TABLE_COMMAND} "{name}","{new_name}"')

    def select_sensor_table(self, name: str) -> None:
        """The table used when set_sensor_table_on(True), at once if one is
        on already.  Raises ScpiError if there is none of that name, or it
        is empty or not a sensor's."""
        check_table_name(name)
        self.set(SENSOR_TABLE.command(name))

    def selected_sensor_table(self) -> str | None:
        return self.get(SENSOR_TABLE) or None

    def set_sensor_table_on(self, on: bool) -> None:
        """Whether the meter corrects readings, and calibrates, by the
        selected table.  Turning it on sets the cal factor and the reference
        cal factor to the table's; turning it off sets the reference cal
        factor to 100% and leaves the cal factor as it was.  Raises
        ScpiError if none is selected."""
        self.set(SENSOR_TABLE_ON.command(on))

    def sensor_table_on(self) -> bool:
        return self.get(SENSOR_TABLE_ON)

    def select_offset_table(self, name: str) -> None:
        """The offset table used when set_offset_table_on(True), at once if
        one is on already.  Raises ScpiError if there is none of that name;
        an empty one is taken."""
        check_table_name(name)
        self.set(OFFSET_TABLE.command(name))

    def selected_offset_table(self) -> str | None:
        return self.get(OFFSET_TABLE) or None

    def set_offset_table_on(self, on: bool) -> None:
        """Whether the meter corrects readings by the selected offset table.
        Raises ScpiError if none is selected."""
        self.set(OFFSET_TABLE_ON.command(on))

    def offset_table_on(self) -> bool:
        return self.get(OFFSET_TABLE_ON)

    def table_offset_percent(self) -> float:
        """The offset in use, the table's at the frequency set, %."""
        return self.get(TABLE_OFFSET)

    # The channel offset.

    def set_channel_gain_dB(self, gain_dB: float) -> None:
        """What is added to each reading, dB: 10 for a 10 dB pad before the
        sensor.  Setting it turns the channel offset on."""
        check_range("channel gain", gain_dB, CHANNEL_GAIN_RANGE_DB, unit="dB")
        self.set(CHANNEL_GAIN.command(gain_dB))

    def channel_gain_dB(self) -> float:
        return self.get(CHANNEL_GAIN)

    def set_channel_gain_on(self, on: bool) -> None:
        """Whether the meter corrects readings by the channel offset."""
        self.set(CHANNEL_GAIN_ON.command(on))

    def channel_gain_on(self) -> bool:
        return self.get(CHANNEL_GAIN_ON)

    # The duty cycle.

    def set_duty_cycle(self, percent: float) -> None:
        """What each reading is divided by, for the power of a rectangular
        pulse.  Setting it turns it on."""
        check_range("duty cycle", percent, DUTY_CYCLE_RANGE_PERCENT, unit="%")
        self.set(DUTY_CYCLE.command(percent))

    def duty_cycle(self) -> float:
        return self.get(DUTY_CYCLE)

    def set_duty_cycle_on(self, on: bool) -> None:
        """Whether the meter divides readings by the duty cycle."""
        self.set(DUTY_CYCLE_ON.command(on))

    def duty_cycle_on(self) -> bool:
        return self.get(DUTY_CYCLE_ON)

    # The limits.

    def window_unit(self) -> WindowUnit:
        """What the upper window shows: dBm or W, or relative, dB or %."""
        watts = self.get(UNIT) == Unit.W
        if self.get(RELATIVE_ON):
            return WindowUnit.PERCENT if watts else WindowUnit.DB
        return WindowUnit.W if watts else WindowUnit.DBM

    def _limit_unit(self, which: LimitSet) -> WindowUnit:
        return WindowUnit.DBM if which is LimitSet.CHANNEL else self.window_unit()

    def set_limits(self, which: LimitSet, *, lower: float, upper: float) -> None:
        """The limits readings are counted outside of, the channel's in dBm,
        the window's in `window_unit()`.  They are turned on by
        `set_limits_on()`.  Raises ValueError, with neither set, for one
        the meter does not take or a lower one above the upper."""
        unit = self._limit_unit(which)
        limits = WINDOW_LIMIT_RANGES[unit]
        check_range(f"lower {which} limit", lower, limits, unit=unit)
        check_range(f"upper {which} limit", upper, limits, unit=unit)
        if lower > upper:
            raise ValueError(
                f"lower {which} limit {lower:g} {unit} above the upper, {upper:g}"
            )
        commands = LIMIT_COMMANDS[which]
        self.set(commands.lower.command(lower), commands.upper.command(upper))

    def set_limits_on(self, which: LimitSet, *, on: bool) -> None:
        """Whether readings are checked against the limits.  The guide has
        only one set on at a time; the other is not turned off here."""
        self.set(LIMIT_COMMANDS[which].on.command(on))

    def set_limits_auto_clear(self, which: LimitSet, *, on: bool) -> None:
        """Whether the count of failures goes back to 0 at each reading
        triggered and each time free run is turned on."""
        self.set(LIMIT_COMMANDS[which].auto_clear.command(on))

    def clear_limit_failures(self, which: LimitSet) -> None:
        """Set the count of failures to 0."""
        self.set(LIMIT_COMMANDS[which].clear)

    def limit_failures(self, which: LimitSet) -> int:
        """The measurements outside the limits; after 65535 the count starts
        at 0 again."""
        return self._integer(LIMIT_COMMANDS[which].count_query)

    def limits(self, which: LimitSet) -> Limits:
        commands = LIMIT_COMMANDS[which]
        return Limits(
            lower=self.get(commands.lower),
            upper=self.get(commands.upper),
            unit=self._limit_unit(which),
            on=self.get(commands.on),
            auto_clear=self.get(commands.auto_clear),
            failures=self.limit_failures(which),
        )

    # What the meter says of itself.

    def corrections(self) -> Corrections:
        """What the meter corrects its readings by now."""
        return Corrections(
            cal_factor_percent=self.cal_factor(),
            sensor_table=self._if_on(SENSOR_TABLE_ON, SENSOR_TABLE),
            offset_table=self._if_on(OFFSET_TABLE_ON, OFFSET_TABLE),
            channel_offset_dB=self._if_on(CHANNEL_GAIN_ON, CHANNEL_GAIN),
            display_offset_dB=self._if_on(DISPLAY_OFFSET_ON, DISPLAY_OFFSET),
            duty_cycle_percent=self._if_on(DUTY_CYCLE_ON, DUTY_CYCLE),
        )

    def _if_on(self, state: Parameter[bool], value: Parameter[T]) -> T | None:
        return self.get(value) if self.get(state) else None

    def status(self) -> Status:
        device = self._condition(DEVICE_CONDITION)
        power = self._condition(POWER_CONDITION)
        calibration = self._condition(CALIBRATION_CONDITION)
        return Status(
            sensor_connected=bool(device & DeviceBit.CONNECTED),
            sensor_error=bool(device & DeviceBit.ERROR),
            power_questionable=bool(power & PowerBit.QUESTIONABLE),
            please_zero=bool(power & PowerBit.PLEASE_ZERO),
            calibration_failed=bool(calibration & CalibrationBit.FAILED),
        )

    def service_data(self) -> dict[str, str]:
        """What the meter was given at the factory or in service, by
        SERVICE_QUERIES' names; an empty string for none."""
        return {
            name: _unquoted(answer) for name, answer in self.service_answers().items()
        }

    def service_answers(self) -> dict[str, str]:
        """service_data() as the meter answers it, quotes and all."""
        return {name: self.query(query) for name, query in SERVICE_QUERIES.items()}

    def versions(self) -> Versions:
        """The firmware's, the DSP's, the gate array's and the boot ROM's
        revisions, and the firmware's date.  Raises ValueError if the DSP's
        memory does not hold them where expected."""
        firmware = parse_idn(self.identity()).firmware
        words = [
            self._integer(f"{DSP_WORD_QUERY} {address}")
            for address in DSP_VERSION_ADDRESSES
        ]
        # A word is 16 bits; masked, in case one is answered signed.
        text = b"".join((word & 0xFFFF).to_bytes(2, "big") for word in words)
        match = DSP_VERSIONS.fullmatch(text.decode("latin-1"))
        if match is None:
            raise ValueError(
                f"{self.resource_name}: the DSP's memory holds {text!r}, not its"
                " and the gate array's revisions"
            )
        letter, major, minor, *gate_array = match.groups()
        return Versions(
            firmware=firmware,
            dsp=f"{letter.upper()}.{major}.{minor}",
            gate_array=".".join(gate_array).upper(),
            boot_rom=self.boot_rom_version(),
            firmware_built=self._optional(BUILD_QUERY),
        )

    def boot_rom_version(self) -> str | None:
        """The boot ROM's revision; None of a firmware that does not tell."""
        return self._optional(BOOT_VERSION_QUERY)

    def _optional(self, query: str) -> str | None:
        """The answer without its quotes; None of a query the meter refuses,
        its errors read.  Raises TimeoutError for no answer and no error."""
        try:
            with self._timeout(OPTIONAL_TIMEOUT_S, settle=True):
                return self.query(query).replace('"', "")
        except TimeoutError:
            if not self.errors():
                raise
            return None

    def read_ram(self, words: range) -> bytes:
        """Words `words` of the battery-backed RAM, counted from 0, two
        bytes each, high first; PEEK_WORDS at most.  Raises ValueError for
        others, before anything is sent, and for an answer that does not end
        where it should; ScpiError if the meter queues an error."""
        if (
            words.step != 1
            or not 0 <= words.start < words.stop <= RAM_BYTES // WORD_BYTES
            or len(words) > PEEK_WORDS
        ):
            raise ValueError(f"words {words}: not up to {PEEK_WORDS} of the RAM's")
        address = RAM_ADDRESS + words.start * WORD_BYTES
        query = f"{PEEK_QUERY} {address},{len(words)}"
        self.write(query)
        size = len(words) * WORD_BYTES
        answer = self.read_bytes(size + len(PEEK_END))
        # More left unread queues an error at the next query.
        self.check_errors(f"{query} refused")
        if answer[size:] != PEEK_END:
            raise ValueError(
                f"{self.resource_name}: {query} answered {size} bytes, then"
                f" {answer[size:]!r}, not {PEEK_END!r}"
            )
        return answer[:size]

    def _condition(self, query: str) -> int:
        return self._integer(query)

    def _integer(self, query: str) -> int:
        answer = self.query(query)
        try:
            return INT.parse(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error


# How `read` reads.
TRIGGERED, SETTLED, LATEST = "triggered", "settled", "latest"
READERS = {
    TRIGGERED: HPE4418B.triggered_dBm,
    SETTLED: HPE4418B.read_with_settling_dBm,
    LATEST: HPE4418B.latest_dBm,
}
# `averaging`'s word for the count the meter chooses.
AUTO = "auto"


def _averaging(text: str) -> int | None:
    return None if text == AUTO else int(text)


def _yes(state: bool) -> str:
    return "yes" if state else "no"


def _on(state: bool) -> str:
    return "on" if state else "off"


def _use(table: str | None, on: bool) -> str:
    return "none selected" if table is None else f"{table}, {_on(on)}"


# What `version` prints of a query the firmware does not have.
UNSUPPORTED = "not supported by this firmware"


def _version(meter: HPE4418B, args: argparse.Namespace) -> None:
    versions = meter.versions()
    print(f"firmware: {versions.firmware}")
    print(f"DSP: {versions.dsp}")
    print(f"gate array: {versions.gate_array}")
    print(f"boot ROM: {versions.boot_rom or UNSUPPORTED}")
    print(f"firmware built: {versions.firmware_built or UNSUPPORTED}")
    service_data = meter.service_data()
    for name in VERSION_ITEMS:
        print(f"{name}: {service_data[name] or 'none'}")


def _status(meter: HPE4418B, args: argparse.Namespace) -> None:
    status = meter.status()
    print(f"sensor connected: {_yes(status.sensor_connected)}")
    print(f"sensor error: {_yes(status.sensor_error)}")
    print(f"last reading questionable: {_yes(status.power_questionable)}")
    print(f"zero wanted: {_yes(status.please_zero)}")
    print(f"zero or calibration failed: {_yes(status.calibration_failed)}")
    print(f"frequency: {meter.frequency():g} Hz")
    print(f"cal factor: {meter.cal_factor():g}%")
    print(f"reference cal factor: {meter.reference_cal_factor():g}%")
    print(
        f"sensor table: {_use(meter.selected_sensor_table(), meter.sensor_table_on())}"
    )
    offset_table_on = meter.offset_table_on()
    print(f"offset table: {_use(meter.selected_offset_table(), offset_table_on)}")
    if offset_table_on:
        print(f"offset by the table: {meter.table_offset_percent():g}%")
    print(
        f"channel gain: {meter.channel_gain_dB():g} dB, {_on(meter.channel_gain_on())}"
    )
    print(f"duty cycle: {meter.duty_cycle():g}%, {_on(meter.duty_cycle_on())}")
    print(
        f"corrects its readings: {'; '.join(meter.corrections().described()) or 'no'}"
    )
    for which in LimitSet:
        limits = meter.limits(which)
        print(
            f"{which} limits: {limits.lower:g} to {limits.upper:g} {limits.unit},"
            f" {_on(limits.on)}, {limits.failures} failures,"
            f" auto-clear {_on(limits.auto_clear)}"
        )
    print(f"averaging: {meter.averaging() or AUTO}")
    print(f"resolution: {meter.resolution()}")
    print(f"POWER REF: {_on(meter.reference_output())}")
    print(f"free run: {_on(meter.free_run())}")


def _read(meter: HPE4418B, args: argparse.Namespace) -> None:
    for _ in range(args.count):
        print(f"{READERS[args.how](meter):.3f}")


def _zero(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.zero_meter()


def _calibrate(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.calibrate()


def _reference(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_reference_output(ON_OFF[args.state])


def _frequency(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_frequency(args.frequency)


def _cal_factor(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_cal_factor(args.percent)


def _reference_cal_factor(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_reference_cal_factor(args.percent)


def _set_averaging(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_averaging(args.averaging)


def _resolution(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_resolution(args.resolution)


def _tables(meter: HPE4418B, args: argparse.Namespace) -> None:
    for entry in meter.tables():
        print(f"{entry.name}: {entry.size_bytes} bytes")


def _summary(table: CorrectionTable) -> str:
    reference = table.reference_cal_factor_percent
    kind = "offsets" if reference is None else f"reference cal factor {reference:g}%"
    return f"{kind}, {len(table.points)} points"


def _table_print(meter: HPE4418B, args: argparse.Namespace) -> None:
    table = meter.read_table(args.name)
    if table is None:
        print(f"{args.name}: empty")
        return
    print(f"{args.name}: {_summary(table)}")
    for frequency_hz, percent in table.points:
        print(f"{frequency_hz / HZ_PER_MHZ:g} MHz: {percent:g}%")


def _save_table(meter: HPE4418B, table: CorrectionTable, path: Path) -> None:
    """Write a table read from the meter to a file, never over one."""
    identity = parse_idn(meter.identity())
    saved = SavedTable(
        table=table,
        model=identity.model,
        firmware=identity.firmware,
        when=_now(),
    )
    text = saved.json()
    with path.open("x", encoding="ascii") as file:
        file.write(text)


def _now() -> datetime:
    return datetime.now().astimezone()


def _table_save(meter: HPE4418B, args: argparse.Namespace) -> None:
    table = meter.read_table(args.name)
    if table is None:
        raise ValueError(f"{args.name} is empty; nothing written")
    _save_table(meter, table, args.file)
    print(f"{args.name}: {_summary(table)}; saved to {args.file}")


def _save_held(
    meter: HPE4418B, name: str, held: CorrectionTable | None, out_dir: Path
) -> None:
    """Save what a table held, read just before, to a file of its own."""
    if held is None:
        print(f"{name} was empty")
        return
    path = out_dir / f"E4418B_{_now():%Y%m%dT%H%M%S}_table_{name}.json"
    _save_table(meter, held, path)
    print(f"{name} held {_summary(held)}; saved to {path}")


def _replace_table(meter: HPE4418B, table: CorrectionTable, out_dir: Path) -> None:
    """Write a table, what the meter's held saved to a file first; one that
    holds the same is left alone."""
    held = meter.read_table(table.name)
    if held == table:
        print(f"{table.name}: the same; left alone")
        return
    # Refused before the save too, which else leaves a file for nothing.
    check_table(table)
    if held is not None and _kind(held) != _kind(table):
        raise ValueError(f"{table.name} is {_kind(held)}, not {_kind(table)}")
    _save_held(meter, table.name, held, out_dir)
    meter.write_table(table)
    print(f"{table.name} written: {_summary(table)}")


def _table_clear(meter: HPE4418B, args: argparse.Namespace) -> None:
    _save_held(meter, args.name, meter.read_table(args.name), args.out_dir)
    meter.clear_table(args.name)
    print(f"{args.name} cleared")


def _table_load(meter: HPE4418B, args: argparse.Namespace) -> None:
    sensor = load_sensor(args.sensor)
    for point in sensor.cal_points:
        if point.cf_confidence != "read":
            print(
                f"warning: the CF% at {point.hz / HZ_PER_MHZ:g} MHz is not fully"
                " legible on the label",
                file=sys.stderr,
            )
    if args.name is not None:
        _replace_table(meter, from_sensor(sensor, name=args.name), args.out_dir)
        return
    table = from_sensor(sensor, name=sensor_table_name(sensor))
    check_table(table)
    in_memory = [entry.name for entry in meter.tables()]
    _rename_spare(meter, table, _spare_tables(meter, [table], in_memory))
    _replace_table(meter, table, args.out_dir)


def _offset_table_load(meter: HPE4418B, args: argparse.Namespace) -> None:
    try:
        table = parse_offsets(args.file.read_text(encoding="ascii"), name=args.name)
    except ValueError as error:
        raise ValueError(f"{args.file}: {error}") from error
    _replace_table(meter, table, args.out_dir)


def load_table(file: Path) -> CorrectionTable:
    try:
        return SavedTable.parse(file.read_text(encoding="ascii")).table
    except ValueError as error:
        raise ValueError(f"{file}: not a table's file: {error}") from error


def dump_cal(meter: HPE4418B, directory: Path) -> None:
    """Every table that holds factors, each to a file in `directory`, and a
    summary with what else SERVICE_QUERIES read.  Raises FileExistsError,
    with nothing written, if one of them is there."""
    serial = parse_idn(meter.identity()).serial
    prefix = f"E4418B_SN{serial}_{_now():%Y%m%d}"
    tables = [
        table
        for entry in meter.tables()
        if (table := meter.read_table(entry.name)) is not None
    ]
    files = [directory / f"{prefix}_table_{table.name}.json" for table in tables]
    summary = directory / f"{prefix}_calibration.txt"
    # Refused before any is written, which else leaves a part of a dump.
    for file in (*files, summary):
        if file.exists():
            raise FileExistsError(f"{file} is there already; nothing written")
    lines = [
        "HP E4418B calibration backup",
        "",
        f"Instrument:   {meter.identity().strip()} (*IDN?)",
        f"Read:         {_now().isoformat(timespec='seconds')}, `hp_e4418b dump-cal`",
        "",
        *(
            f"{name}: {value or 'none'} ({SERVICE_QUERIES[name]})"
            for name, value in meter.service_data().items()
        ),
        "",
        "Tables, each with its file; those not listed are empty:",
        "",
    ]
    for table, file in zip(tables, files, strict=True):
        _save_table(meter, table, file)
        lines.append(f"  {table.name}: {_summary(table)}; {file.name}")
        print(f"{table.name}: {_summary(table)}; saved to {file}")
    lines += [
        "",
        "Restore the tables: `hp_e4418b restore-tables FILE...`.  The saved states",
        "are not here.",
    ]
    with summary.open("x", encoding="ascii") as text:
        text.write("\n".join(lines) + "\n")
    print(f"what else it holds: saved to {summary}")


def _dump_cal(meter: HPE4418B, args: argparse.Namespace) -> None:
    dump_cal(meter, args.dir)


def dump_ram(meter: HPE4418B, file: Path) -> None:
    """The battery-backed RAM to `file`, free run off meanwhile, and what it
    is to a text file beside it.  Raises FileExistsError, with nothing read,
    if either is there."""
    note = file.with_name(f"{file.name}.txt")
    if note.exists():
        raise FileExistsError(f"{note}: there already, not written over")
    idn = parse_idn(meter.identity())
    with meter.free_run_off():
        data = memory_dump.dump(
            file,
            meter.read_ram,
            name="RAM",
            units=RAM_BYTES // WORD_BYTES,
            chunk=PEEK_WORDS,
            unit="word",
            unit_bytes=WORD_BYTES,
        )
    with note.open("x", encoding="ascii") as text:
        text.write(
            f"HP {idn.model} battery-backed RAM, firmware {idn.firmware}\n"
            f"Read: {_now().isoformat(timespec='seconds')}, `hp_e4418b dump-ram`,"
            f" {len(data)} bytes from 0x{RAM_ADDRESS:X}, high byte first\n"
            f"SHA-256 {hashlib.sha256(data).hexdigest()}\n"
        )


def _dump_ram(meter: HPE4418B, args: argparse.Namespace) -> None:
    dump_ram(meter, args.file)


def _spare_tables(
    meter: HPE4418B, tables: list[CorrectionTable], in_memory: list[str]
) -> dict[str, str]:
    """For each of `tables` not in memory, by its name, the empty table that
    is to take it.  Raises ValueError if there are too few."""
    wanted = {table.name for table in tables}
    spares: dict[str, str] = {}
    for shipped, is_sensor in ((CUSTOM_SENSOR_TABLES, True), (OFFSET_TABLES, False)):
        missing = [
            table.name
            for table in tables
            if table.name not in in_memory
            and (table.reference_cal_factor_percent is not None) == is_sensor
        ]
        # Read only as many as are needed.
        empty = (
            name
            for name in in_memory
            if name in shipped and name not in wanted and meter.read_table(name) is None
        )
        for name in missing:
            spare = next(empty, None)
            if spare is None:
                there = [each for each in in_memory if each not in STANDARD_TABLES]
                raise ValueError(
                    f"{name} is not in the meter, nor an empty table to take it;"
                    f" nothing written.  Besides the standard ones it has"
                    f" {', '.join(there)}"
                )
            spares[name] = spare
    return spares


def _rename_spare(
    meter: HPE4418B, table: CorrectionTable, spares: dict[str, str]
) -> None:
    """Give the empty table that is to take `table`, if one is, its name."""
    if spare := spares.get(table.name):
        meter.rename_table(spare, table.name)
        print(f"{spare} renamed {table.name}")


def restore_tables(
    meter: HPE4418B, tables: list[CorrectionTable], out_dir: Path
) -> None:
    """Write the tables, what each held saved to `out_dir` first; one the
    meter does not have takes an empty table, renamed.  Raises ValueError,
    with nothing written, if one cannot be.  What ends it after that, an
    interrupt included, is logged with the tables done and not."""
    names = [table.name for table in tables]
    if repeated := sorted({name for name in names if names.count(name) > 1}):
        raise ValueError(f"more than one of {', '.join(repeated)}")
    in_memory = [entry.name for entry in meter.tables()]
    held = {name: meter.read_table(name) for name in names if name in in_memory}
    changed = [table for table in tables if held.get(table.name) != table]
    for table in changed:
        check_table(table)
        there = held.get(table.name)
        if there is not None and _kind(there) != _kind(table):
            raise ValueError(f"{table.name} is {_kind(there)}, not {_kind(table)}")
    spares = _spare_tables(meter, changed, in_memory)
    done: list[str] = []
    try:
        for table in tables:
            _rename_spare(meter, table, spares)
            _replace_table(meter, table, out_dir)
            done.append(table.name)
    except BaseException:
        logger.error(
            "tables as in their files: %s; not known to be: %s",
            ", ".join(done) or "none",
            ", ".join(names[len(done) :]),
        )
        raise


def _restore_tables(meter: HPE4418B, args: argparse.Namespace) -> None:
    restore_tables(meter, [load_table(file) for file in args.files], args.out_dir)


def _table_restore(meter: HPE4418B, args: argparse.Namespace) -> None:
    table = load_table(args.file)
    if args.name is not None:
        table = replace(table, name=args.name)
    _replace_table(meter, table, args.out_dir)


def _table_rename(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.rename_table(args.name, args.new_name)


def _table_select(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.select_sensor_table(args.name)


def _table_use(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_sensor_table_on(ON_OFF[args.state])


def _offset_table_select(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.select_offset_table(args.name)


def _offset_table_use(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_offset_table_on(ON_OFF[args.state])


def _channel_gain(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_channel_gain_dB(args.gain)


def _channel_gain_use(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_channel_gain_on(ON_OFF[args.state])


def _duty_cycle(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_duty_cycle(args.percent)


def _duty_cycle_use(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_duty_cycle_on(ON_OFF[args.state])


def _limits(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_limits(LimitSet(args.which), lower=args.lower, upper=args.upper)


def _limits_use(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_limits_on(LimitSet(args.which), on=ON_OFF[args.state])


def _limits_auto_clear(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_limits_auto_clear(LimitSet(args.which), on=ON_OFF[args.state])


def _limits_clear(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.clear_limit_failures(LimitSet(args.which))


def _add_limits_verb(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    name: str,
    act: Callable[[HPE4418B, argparse.Namespace], None],
    summary: str,
) -> argparse.ArgumentParser:
    """A verb whose first argument is the set of limits."""
    verb = verbs.add_parser(name, help=summary)
    verb.add_argument(
        "which",
        choices=[str(which) for which in LimitSet],
        help="the power at the channel, or what the upper window shows",
    )
    verb.set_defaults(act=act)
    return verb


def _add_out_dir_argument(verb: argparse.ArgumentParser) -> None:
    verb.add_argument(
        "--out-dir",
        type=checkout.path,
        default=str(CAL_BACKUPS),
        metavar="DIR",
        help="where what the table held is saved first (default: cal_backups/)",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An HP E4418B power meter, by SCPI.  Opening it changes no"
        " setting.",
        epilog=SI_EPILOG,
    )
    cli.add_config_argument(parser)
    add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    common_cli.add_verbs(
        verbs,
        reset_help="the preset settings, but idle, not in free run (*RST)",
        preset_help="the preset settings: both cal factors 100%%, POWER REF off,"
        " free run; tables stay as they are (SYST:PRES)",
    )
    verb = verbs.add_parser(
        "version",
        help="print the firmware's, the DSP's, the gate array's and the boot ROM's"
        " revisions, the firmware's date, the options, and the processor board's"
        " and the system's versions",
    )
    verb.set_defaults(act=_version)
    verb = verbs.add_parser(
        "status",
        help="print whether a sensor is connected and what the meter flags, and"
        " its settings",
    )
    verb.set_defaults(act=_status)
    verb = verbs.add_parser(
        "read", help="print readings, dBm, as the meter's own corrections leave them"
    )
    verb.add_argument(
        "--how",
        choices=READERS,
        default=TRIGGERED,
        help=f"a new measurement; the second of two within {SETTLED_DB:g} dB; or the"
        " one the meter has (default: %(default)s)",
    )
    verb.add_argument("--count", type=int, default=1, help="default: %(default)s")
    verb.set_defaults(act=_read)
    verb = verbs.add_parser(
        "zero",
        help="zero, about 10 s; the sensor may be on POWER REF, which is off"
        " meanwhile, but on no other source",
    )
    verb.set_defaults(act=_zero)
    verb = verbs.add_parser(
        "calibrate",
        help="set the gain with the sensor on POWER REF, by the reference cal"
        " factor; zero first",
    )
    verb.set_defaults(act=_calibrate)
    verb = verbs.add_parser("reference", help="turn POWER REF on or off")
    verb.add_argument("state", choices=ON_OFF)
    verb.set_defaults(act=_reference)
    verb = verbs.add_parser(
        "reference-cal-factor",
        help="set the cal factor calibrate uses, REF CF on the sensor's label",
    )
    verb.add_argument("percent", type=float, metavar="PERCENT")
    verb.set_defaults(act=_reference_cal_factor)
    verb = verbs.add_parser(
        "cal-factor",
        help="set the cal factor the meter corrects readings by; 100 for"
        " measure_power, which corrects them itself",
    )
    verb.add_argument("percent", type=float, metavar="PERCENT")
    verb.set_defaults(act=_cal_factor)
    verb = verbs.add_parser(
        "frequency", help="set the frequency a table's cal factor is taken at"
    )
    verb.add_argument("frequency", type=si_number, metavar="HZ")
    verb.set_defaults(act=_frequency)
    verb = verbs.add_parser("averaging", help="set how many readings are averaged")
    verb.add_argument(
        "averaging",
        type=_averaging,
        metavar="COUNT",
        help=f"1 to {AVERAGING_RANGE[1]}, or {AUTO}",
    )
    verb.set_defaults(act=_set_averaging)
    verb = verbs.add_parser(
        "resolution",
        help="set the display's resolution, which automatic averaging goes by",
    )
    verb.add_argument(
        "resolution",
        type=int,
        choices=range(RESOLUTION_RANGE[0], RESOLUTION_RANGE[1] + 1),
        help="1, 0.1, 0.01 or 0.001 dB",
    )
    verb.set_defaults(act=_resolution)
    verb = verbs.add_parser(
        "tables", help="list the tables in memory, sensor and offset tables"
    )
    verb.set_defaults(act=_tables)
    verb = verbs.add_parser("table-print", help="print a table, sensor or offset")
    verb.add_argument("name", metavar="NAME")
    verb.set_defaults(act=_table_print)
    verb = verbs.add_parser("table-save", help="save a table, sensor or offset")
    verb.add_argument("name", metavar="NAME")
    verb.add_argument("file", type=Path, metavar="FILE", help="a new file, JSON")
    verb.set_defaults(act=_table_save)
    verb = verbs.add_parser(
        "table-load",
        help="write a sensor file's label to a table, what it held saved first",
    )
    verb.add_argument(
        "sensor",
        type=Path,
        metavar="SENSOR",
        help="the sensor's file, in rf_sensors/sensors/",
    )
    verb.add_argument(
        "name",
        nargs="?",
        metavar="NAME",
        help="a table there already (default: the sensor's, as 8482A_12432; an empty"
        " custom one is renamed if there is none)",
    )
    _add_out_dir_argument(verb)
    verb.set_defaults(act=_table_load)
    verb = verbs.add_parser(
        "table-restore",
        help="write a table table-save saved, what it held saved first",
    )
    verb.add_argument("file", type=Path, metavar="FILE")
    verb.add_argument(
        "--name", help="the table written (default: of the name in the file)"
    )
    _add_out_dir_argument(verb)
    verb.set_defaults(act=_table_restore)
    verb = verbs.add_parser(
        "dump-cal",
        help="save every table that holds factors, and the serial number, options and"
        " versions the meter's battery keeps",
    )
    verb.add_argument(
        "dir",
        type=checkout.path,
        nargs="?",
        default=str(CAL_BACKUPS),
        metavar="DIR",
        help="default: cal_backups/",
    )
    verb.set_defaults(act=_dump_cal)
    verb = verbs.add_parser(
        "dump-ram",
        help="write the battery-backed RAM, 512 KiB, to a new file, and its"
        " SHA-256 to FILE.txt; it cannot be written back",
    )
    verb.add_argument("file", type=Path, metavar="FILE")
    verb.set_defaults(act=_dump_ram)
    verb = verbs.add_parser(
        "restore-tables",
        help="write tables dump-cal or table-save saved, what each held saved first;"
        " one not in the meter takes an empty table, renamed",
    )
    verb.add_argument("files", type=Path, nargs="+", metavar="FILE")
    _add_out_dir_argument(verb)
    verb.set_defaults(act=_restore_tables)
    verb = verbs.add_parser("table-rename", help="rename a table")
    verb.add_argument("name", metavar="NAME")
    verb.add_argument("new_name", metavar="NEW", help="up to 12 of A-Z a-z 0-9 _")
    verb.set_defaults(act=_table_rename)
    verb = verbs.add_parser("table-select", help="select the sensor table to use")
    verb.add_argument("name", metavar="NAME")
    verb.set_defaults(act=_table_select)
    verb = verbs.add_parser(
        "table-use",
        help="have the meter correct by the selected table, or not; off leaves the"
        " cal factor as it was and sets the reference cal factor to 100%%: set"
        " both again.  On takes the table's cal factor again if it is on already,"
        " as a meter left at 100%% may need",
    )
    verb.add_argument("state", choices=ON_OFF)
    verb.set_defaults(act=_table_use)
    verb = verbs.add_parser(
        "table-clear", help="empty a table, sensor or offset, what it held saved first"
    )
    verb.add_argument("name", metavar="NAME")
    _add_out_dir_argument(verb)
    verb.set_defaults(act=_table_clear)
    verb = verbs.add_parser(
        "offset-table-load",
        help="write a CSV file of offsets to a frequency dependent offset table,"
        " what it held saved first",
    )
    verb.add_argument(
        "file",
        type=Path,
        metavar="FILE",
        help=f"CSV with {', '.join(OFFSET_COLUMNS)}: what the pad or the cable"
        " passes, 1 to 150%%,"
        " not dB: 10 for a 10 dB pad",
    )
    verb.add_argument(
        "name",
        metavar="NAME",
        help="a table there already; CUSTOM_A to CUSTOM_J are shipped empty",
    )
    _add_out_dir_argument(verb)
    verb.set_defaults(act=_offset_table_load)
    verb = verbs.add_parser(
        "offset-table-select", help="select the frequency dependent offset table to use"
    )
    verb.add_argument("name", metavar="NAME")
    verb.set_defaults(act=_offset_table_select)
    verb = verbs.add_parser(
        "offset-table-use",
        help="have the meter correct by the selected offset table, or not;"
        " measure_power, cal_rf_sensor and the flatness measurement refuse it on",
    )
    verb.add_argument("state", choices=ON_OFF)
    verb.set_defaults(act=_offset_table_use)
    verb = verbs.add_parser(
        "channel-gain",
        help="add DB to each reading, at every frequency: 10 for a 10 dB pad before"
        " the sensor",
    )
    verb.add_argument(
        "gain", type=float, metavar="DB", help="-100 to 100; setting it turns it on"
    )
    verb.set_defaults(act=_channel_gain)
    verb = verbs.add_parser(
        "channel-gain-use",
        help="have the meter correct by the channel gain, or not; measure_power,"
        " cal_rf_sensor and the flatness measurement refuse it on",
    )
    verb.add_argument("state", choices=ON_OFF)
    verb.set_defaults(act=_channel_gain_use)
    verb = verbs.add_parser(
        "duty-cycle",
        help="divide each reading by a duty cycle, for the power of a rectangular"
        " pulse",
    )
    verb.add_argument(
        "percent",
        type=float,
        metavar="PERCENT",
        help="0.001 to 99.999; setting it turns it on",
    )
    verb.set_defaults(act=_duty_cycle)
    verb = verbs.add_parser(
        "duty-cycle-use",
        help="have the meter divide by the duty cycle, or not; measure_power,"
        " cal_rf_sensor and the flatness measurement refuse it on",
    )
    verb.add_argument("state", choices=ON_OFF)
    verb.set_defaults(act=_duty_cycle_use)
    verb = _add_limits_verb(
        verbs,
        "limits",
        _limits,
        "set the lower and the upper limit readings are counted outside of",
    )
    for end in ("lower", "upper"):
        verb.add_argument(
            end,
            type=si_number,
            metavar=end.upper(),
            help="dBm, or for the window its unit",
        )
    verb = _add_limits_verb(
        verbs,
        "limits-use",
        _limits_use,
        "have the meter count readings outside the limits, or not; one set at a time",
    )
    verb.add_argument("state", choices=ON_OFF)
    verb = _add_limits_verb(
        verbs,
        "limits-auto-clear",
        _limits_auto_clear,
        "clear the count, which status prints, at each measurement started, or not",
    )
    verb.add_argument("state", choices=ON_OFF)
    _add_limits_verb(
        verbs, "limits-clear", _limits_clear, "clear the count of readings outside"
    )
    args = parser.parse_args(arguments(argv))
    resource = cli.resource(args.resource, args, section=CONFIG_SECTION)
    with HPE4418B.at(resource) as meter:
        args.act(meter, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
