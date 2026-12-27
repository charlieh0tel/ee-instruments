"""Keysight (Agilent) B2901A precision source/measure unit, one channel, by
SCPI.

Commands are from the B2900 Series SCPI command reference, B2910-90030,
edition 8 (third_party/agilent/); the ranges are its tables 2-4 and 2-6
and the data sheet's, 5990-7009EN.  The user's guide is B2910-90010.

`set_source()` checks a `Source`, a voltage with a current limit
(compliance) or a current with a voltage limit, against the ranges below,
then sends that function's fixed (not swept) mode, limit and level, and
the source function last: a function selected with the output on has its
new limit and level already.  It raises `ScpiError` if the SMU queues an
error, and nothing is read back.  `source()` reads what the SMU has, and
`limited()` whether the source is at its limit
(`SENSe:<CURRent|VOLTage>:PROTection:TRIPped?`).  `set_output()` turns
the output on or off.

`measure()` is a spot measurement (`MEASure?`) of the voltage, the current
and the resistance, in one: it enables the three measurement functions
(`enable_measurements()`), in the resistance mode `set_resistance()` set.
The answer is waited for the connection's timeout, `TIMEOUT_S`, or the
one given, such as `measurement_timeout_s()`, which adds
`INTEGRATIONS_ALLOWED` integration times; a measurement that times out
is followed by a device clear, so that a late answer is not the next
query's.

`set_resistance()` sets `ResistanceSettings`: the resistance mode,
offset compensation (`SENSe:RESistance:OCOMpensated`) and the automatic
mode's range.  In the manual mode, `*RST`'s, the resistance is the
voltage over the current, the source as set.  In the automatic mode the
SMU sets the source itself once the resistance is enabled, as
`measure()` does: a fixed current source, the range's test current
(table 2-9, 1 A in the 2 ohm range to 10 nA in the 200 Mohm range), at a
2.1 V limit in the 2 V voltage range.  The automatic mode's range is
held, or auto range between a lower and an upper limit, which are sent
so that they never cross on the way (the SMU refuses a lower limit above
the upper, -221).  The lower limit bounds the test current, it does not
set it: in auto range from 2 kohm, the output off, the SMU set 10 nA, the
200 Mohm range's, not the 2 kohm range's 1 mA
(docs/testing/keysight_b2901a.md).

`sweep()` checks a `Sweep`, a staircase from a start to a stop level in
a number of points, with a limit, or a `ListSweep`, levels in turn with
a limit, then sets it, armed once (`ARM:COUNt 1`) and triggered once per
measurement, both by the SMU's own choice (`ARM:SOURce AINT`,
`TRIGger:SOURce AINT`), starts it (`INITiate`), waits for it and returns
each measurement.  The layers' delays stay as `set_triggering()` set
them.  A `Sweep` is linear or
logarithmic (its start and stop of one sign, not 0), up from the start
or down from the stop, single or double (start to stop and back: twice
the points, the stop measured twice), and its source ranged as
`SweepRanging` says.  The source stays in its sweep or list mode until
`set_source()`, and `measure()` measures in it.  A sweep sets the
resistance's manual mode: in the automatic mode the SMU would set the
source itself.  A sweep that ends leaves the output on.  One that fails
once anything is sent, by an error, a timeout or Ctrl-C, is stopped
(a device clear, then `ABORt`) and the output turned off.

`set_pulse()` sets a `Pulse`, the source pulsed (`FUNCtion:SHAPe PULSe`)
with a delay and a width (in 1 us steps, the reference says), or with
None the DC source.  Pulsed, each trigger of the source's action outputs
the peak for the width after the delay, and the base, the level
`set_source()` sets, otherwise; the peak is a fixed source's triggered
level, `set_triggered_level()`, or a sweep's level at each point.
`pulse()` and `triggered_level()` read what the SMU has.  The pulsed
source's 10 A range, and limits beyond the DC ones, are not here.

`set_output_settings()` sets an `OutputSettings`: remote sense (the
4-wire connection, `SENSe:REMote`), the low terminal floating or
grounded (`OUTPut:LOW`), the automatic output on and off
(`OUTPut:ON:AUTO`, `OUTPut:OFF:AUTO`), what the output is left at when it
is turned off (`OUTPut:OFF:MODE`) and the over-voltage/current
protection (`OUTPut:PROTection`).  The SMU changes the low terminal only
with the output off: a change sent with it on is refused (+211, "Cannot
switch low sense terminal with output on") and the setter raises
`ScpiError`, the settings sent with it taken.  `output_settings()` reads
what the SMU has.

`set_source_ranging()` sets a source function's `Ranging`, a held range
or auto range from a lowest range up; `set_measurement_ranging()` a
voltage or current measurement's `MeasurementRanging`, which adds auto
range's mode and threshold.  A range is one of `RANGES`, a B2901A's DC
ranges: held, it turns auto range off.  `RESET_SOURCE_RANGING` and
`RESET_MEASUREMENT_RANGING` are `*RST`'s.  A held measurement range is
taken below the limit's range (the 0.2 V range at a 2 V limit).  The
getters read what the SMU has.

`set_integration()` sets an `Integration`, each measurement's
integration time in power line cycles (`SENSe:VOLTage:NPLCycles`, common
to the three functions), or the SMU's own choice for the range (auto
aperture).  It reads the line frequency (`SYSTem:LFRequency?`) first and
checks the count against that frequency's range, `NPLC_RANGE`, since the
SMU sets a count out of it to its least or most without an error.
The integration time in seconds (`APERture`) is the same setting.

`set_triggering()` sets a device action's `Triggering`, its arm and
trigger layers (figure 2-8): each a `LayerSettings`, the event source,
the TIMer source's period, the delay and the count, and the arm count
times the trigger count at most `MAX_TRIGGERS`, as the reference gives
(the SMU takes more without an error).  The action is the measurement
(ACQuire) or the source's (TRANsient).  `triggering()` reads what the
SMU has.  `initiate()` starts both actions or one (`INITiate`),
`trigger()` sends one an immediate trigger (for the BUS source),
`abort()` stops them (`ABORt`), and `fetch()` returns every measurement
taken since (`FETCh:ARRay?`).  `acquire()` enables the three measurement
functions, starts the measurement alone, waits for it and fetches: a
measurement for each of its triggers, so a count of readings at the
TIMer's period.  It leaves the source's action idle: started, a fixed
source's action outputs its triggered level
(`SOURce:<CURRent|VOLTage>:TRIGgered`), not the level `set_source()`
set.  An acquisition that fails, by an error, a timeout or Ctrl-C, is
stopped (a device clear, then `ABORt:ACQuire`), the output as it is.
`sweep()` sets both
actions' arm layers (`ARM`) to the automatic source and a count of 1,
their trigger layers (`TRIGger`) to the automatic source and its count,
and starts both.

`INITiate` and `MEASure?` (so `sweep()` and `measure()`) turn the output
on if it is off while the automatic output on is set, as it is after
`*RST`.

A limit is checked against the measurement's range only, as the
reference gives (`SENSe:CURRent:PROTection`); the output's DC envelope,
+-6 V at +-3.03 A, +-21 V at +-1.515 A and +-210 V at +-105 mA, is not
checked against it.  The minimum limits are the data sheet's: 1% of the
range, 1 nA in the 100 nA range and 20 mV in the 200 mV range.

A value the SMU has not, +9.91E+37, is None.  Each measurement says
whether the source was at its limit and whether it was beyond its range,
by the SMU's status of that measurement: `limited()` is the source as it
is when asked, which after a pulse is its base.

Opening sends a device clear and no reset: the output and the source stay
as they are.

Not here: the sweep's center, span and step, the list's start index and
appending, the trigger outputs, bypasses and LXI events, and the B2902A,
B2911A and B2912A.

# Command

`keysight_b2901a` (`--resource`, by default the settings'
`[keysight_b2901a] resource`): `identify`, `errors`, `status` (every
setting above, read back), `output on|off`, `set-source FUNCTION --level
--limit` and `measure-resistance`.

`measure-resistance` turns the output off, sets the SMU up, the
measurement functions enabled last (`enable_measurements()`: with
`--auto`, the source is then the SMU's test current before the output
goes on), turns the output on, prints each reading's voltage, current and resistance, a
line each, then the count, mean and standard deviation of the
resistances, and turns the output off however it ends: after `--count`
readings (by default 10), on Ctrl-C (`--count 0` reads until then), or on
an error.  A reading at the source's limit is marked `limited` and, like
one without a resistance, left out of the summary, as stderr says.  By
default it is a 4-wire measurement (remote sense on; `--two-wire` turns
it off) with the low terminal floating (`--grounded` grounds it), at
`--nplc` 1 power line cycle, each reading waited for
`measurement_timeout_s()`.  It sources a test current, `--current`
(1 mA), at a voltage limit, `--limit` (2 V), in the manual resistance
mode, the voltage measured in auto range or the `--voltage-range` held;
or with `--auto`, the SMU's automatic resistance mode, auto range from
`--lower` (2 kohm, whose 1 mA is the most the test current gets) to
`--upper` (200 Mohm, whose 10 nA is what the SMU set before the output
went on), or the `--range` held.  `--offset-compensation` turns offset compensation on.
The other output settings are set to `*RST`'s.  The output settings,
remote sense and the low terminal among them, are read once the output
is off at the start and put back as they were once it is off at the
end.  Ctrl-C before `--count`
readings exits 130 after the summary.

# Testing

.. include:: ../../docs/testing/keysight_b2901a.md
   :start-line: 2
"""

import argparse
import dataclasses
import itertools
import logging
import statistics
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum

import pyvisa

from ee_instruments import cli, common_cli
from ee_instruments.cli import (
    ON_OFF,
    add_resource_argument,
)
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    FLOATS,
    INT,
    InstrumentError,
    Parameter,
    PresetInstrument,
    keyword,
    reading,
    readings,
)
from ee_instruments.units import SI_EPILOG, arguments, check_range, si_number

logger = logging.getLogger(__name__)

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "keysight_b2901a"
# measure-resistance's defaults: a 1 mA test current at a 2 V limit, 1
# power line cycle, 10 readings, and in the automatic mode, auto range
# from the 2 kohm range up: a test current of 1 mA at most.
TEST_CURRENT_A = 1e-3
TEST_LIMIT_V = 2.0
TEST_NPLC = 1.0
TEST_READINGS = 10
TEST_LOWER_LIMIT_OHM = 2e3
# How long a sweep is waited for by default.
SWEEP_TIMEOUT_S = 60.0
# The most points of a staircase sweep: 2500 on a unit without the "SWS"
# license or with firmware 3.0 or earlier, 100000 on the others
# (reference, "Sweep Steps").
MAX_SWEEP_POINTS = 2500


class Function(StrEnum):
    """What the channel sources, as SCPI names it."""

    VOLTAGE = "VOLTage"
    CURRENT = "CURRent"


class SourceMode(StrEnum):
    """A source's mode: a fixed level, a staircase sweep or a list."""

    FIXED = "FIXed"
    SWEEP = "SWEep"
    LIST = "LIST"


class Spacing(StrEnum):
    """A staircase sweep's steps: equal, or in equal ratios."""

    LINEAR = "LINear"
    LOGARITHMIC = "LOGarithmic"


class SweepDirection(StrEnum):
    """From the start to the stop, or from the stop to the start."""

    UP = "UP"
    DOWN = "DOWN"


class Stair(StrEnum):
    """A sweep once, or there and back."""

    SINGLE = "SINGle"
    DOUBLE = "DOUBle"


class SweepRanging(StrEnum):
    """A sweep's source range (reference, `SOURce:SWEep:RANGing`): the
    range that covers every level of a linear sweep and the best for
    each point of a logarithmic one (BEST), the best for each point
    (AUTO), or the range at the start (FIXED)."""

    BEST = "BEST"
    AUTO = "AUTO"
    FIXED = "FIXed"


class Shape(StrEnum):
    """The source's output: constant, or pulsed."""

    DC = "DC"
    PULSE = "PULSe"


class LowTerminal(StrEnum):
    """The low terminal: floating, or connected to the chassis ground."""

    FLOATING = "FLOat"
    GROUND = "GROund"


class OffMode(StrEnum):
    """What turning the output off leaves (reference, `OUTPut:OFF:MODE`)."""

    # A 0 V source limited to 100 uA in the 100 uA range, the output relay
    # open.
    NORMAL = "NORMal"
    # The output relay open, the source as it is if it is at most 40 V or
    # in the 100 mA range or a lower one.
    HIGH_IMPEDANCE = "HIZ"
    # A 0 V source limited to 100 uA in the 100 uA range, the relay closed.
    ZERO = "ZERO"


class ResistanceMode(StrEnum):
    """How the resistance is measured (reference,
    `SENSe:RESistance:MODE`): voltage over current with the source as set,
    or with a test current the SMU sets for the range."""

    MANUAL = "MANual"
    AUTO = "AUTO"


class AutoRangeMode(StrEnum):
    """How a measurement's auto range moves (reference,
    `SENSe:<CURRent|VOLTage>:RANGe:AUTO:MODE`): down at once below a
    thousandth of the threshold times the range (NORMAL, SPEED), and up
    after a measurement at or above the threshold's percent of it
    (RESOLUTION, SPEED)."""

    NORMAL = "NORMal"
    RESOLUTION = "RESolution"
    SPEED = "SPEed"


class Action(StrEnum):
    """A device action, as the trigger system names it."""

    # The measurement.
    ACQUIRE = "ACQ"
    # The source's output.
    TRANSIENT = "TRAN"


class Layer(StrEnum):
    """A layer of the trigger system: an action is armed, then triggered."""

    ARM = "ARM"
    TRIGGER = "TRIG"


class TriggerSource(StrEnum):
    """What a layer waits for (reference, `TRIGger:SOURce`)."""

    # Each event as soon as the action is ready.
    AUTOMATIC = "AINT"
    # *TRG, or an immediate trigger (`trigger()`).
    BUS = "BUS"
    # A period, the layer's timer_s.
    TIMER = "TIMer"
    INTERNAL_1 = "INT1"
    INTERNAL_2 = "INT2"
    LAN = "LAN"
    EXTERNAL_1 = "EXT1"
    EXTERNAL_2 = "EXT2"
    EXTERNAL_3 = "EXT3"
    EXTERNAL_4 = "EXT4"
    EXTERNAL_5 = "EXT5"
    EXTERNAL_6 = "EXT6"
    EXTERNAL_7 = "EXT7"
    EXTERNAL_8 = "EXT8"
    EXTERNAL_9 = "EXT9"
    EXTERNAL_10 = "EXT10"
    EXTERNAL_11 = "EXT11"
    EXTERNAL_12 = "EXT12"
    EXTERNAL_13 = "EXT13"
    EXTERNAL_14 = "EXT14"


# The units of each function's level and limit, for messages: a voltage
# source's limit is a current, a current source's a voltage.
LEVEL_UNIT = {Function.VOLTAGE: "V", Function.CURRENT: "A"}
LIMIT_UNIT = {Function.VOLTAGE: "A", Function.CURRENT: "V"}
# Each function's level, least and most (tables 2-4 and 2-6), in its unit.
LEVEL_RANGE = {
    Function.VOLTAGE: (-210.0, 210.0),
    Function.CURRENT: (-3.03, 3.03),
}
# Each function's DC ranges on a B2901A, source and measurement alike
# (tables 2-4, 2-6, 2-7 and 2-8), in its unit; the 10 nA range is the
# B2911A's and B2912A's, the 10 A range the pulsed source's.
RANGES = {
    Function.VOLTAGE: (0.2, 2.0, 20.0, 200.0),
    Function.CURRENT: (1e-7, 1e-6, 1e-5, 1e-4, 1e-3, 1e-2, 0.1, 1.0, 1.5, 3.0),
}
# The automatic resistance mode's ranges, ohms (table 2-9).
RESISTANCE_RANGES_OHM = (2.0, 20.0, 200.0, 2e3, 2e4, 2e5, 2e6, 2e7, 2e8)
# A measurement's auto range threshold, least and most, percent.
AUTO_RANGE_THRESHOLD_RANGE = (11.0, 100.0)
# The power line cycles of a measurement, least and most, at each line
# frequency, Hz (reference, NPLCycles): 8 us to 2 s.
NPLC_RANGE = {50: (4e-4, 100.0), 60: (4.8e-4, 120.0)}
# A pulse's width and delay, least and most, s (reference, PULSe:WIDTh
# and PULSe:DELay).
PULSE_WIDTH_RANGE_S = (5e-5, 1e5)
PULSE_DELAY_RANGE_S = (0.0, 99999.9)
# A layer's count, least and most (table 2-10); infinity is not here.
TRIGGER_COUNT_RANGE = (1, 100000)
# The most arm count times trigger count of an action.
MAX_TRIGGERS = 100000
# A layer's TIMer period and its delay, least and most, s.  The
# reference's least period is 10 us; a B2901A answers `TIMer? MIN` and
# `DEFault` 20 us, and refuses less (-222).
TIMER_RANGE_S = (2e-5, 1e5)
DELAY_RANGE_S = (0.0, 1e5)
# The integration times measurement_timeout_s() adds: a measurement in
# each range the resistance's auto range may pass through, twice with
# offset compensation.  The SMU's own count is not in the reference.
INTEGRATIONS_ALLOWED = 2 * len(RESISTANCE_RANGES_OHM)
# How long acquire() waits by default.
ACQUIRE_TIMEOUT_S = 60.0
# Each function's limit, least and most (data sheet), in its limit's unit;
# it applies to both polarities.
LIMIT_RANGE = {
    Function.VOLTAGE: (1e-9, 3.03),
    Function.CURRENT: (0.02, 210.0),
}


@dataclass(frozen=True, kw_only=True)
class SourceParameters:
    """A source function's settings: its level, mode and sweep, and its
    limit (compliance), which is the other quantity's."""

    level: Parameter[float]
    # The level a trigger of the source's action outputs: a fixed pulsed
    # source's peak.
    triggered_level: Parameter[float]
    mode: Parameter[SourceMode]
    start: Parameter[float]
    stop: Parameter[float]
    points: Parameter[int]
    # A list sweep's levels.
    levels: Parameter[tuple[float, ...]]
    limit: Parameter[float]
    # Whether the source is at its limit (in compliance); a query only.
    limited: Parameter[bool]


def _source_parameters(source: str, sense: str) -> SourceParameters:
    """`source` sourced, `sense` limited: VOLT and CURR, or CURR and VOLT."""
    return SourceParameters(
        level=Parameter(header=f":SOUR:{source}", codec=FLOAT),
        triggered_level=Parameter(header=f":SOUR:{source}:TRIG", codec=FLOAT),
        mode=Parameter(header=f":SOUR:{source}:MODE", codec=keyword(SourceMode)),
        start=Parameter(header=f":SOUR:{source}:STAR", codec=FLOAT),
        stop=Parameter(header=f":SOUR:{source}:STOP", codec=FLOAT),
        points=Parameter(header=f":SOUR:{source}:POIN", codec=INT),
        levels=Parameter(header=f":SOUR:LIST:{source}", codec=FLOATS),
        limit=Parameter(header=f":SENS:{sense}:PROT", codec=FLOAT),
        limited=Parameter(header=f":SENS:{sense}:PROT:TRIP", codec=BOOL),
    )


# Each function's settings.
PARAMETERS = {
    Function.VOLTAGE: _source_parameters("VOLT", "CURR"),
    Function.CURRENT: _source_parameters("CURR", "VOLT"),
}


@dataclass(frozen=True, kw_only=True)
class RangingParameters:
    """A source's or a measurement's range settings."""

    range: Parameter[float]
    auto: Parameter[bool]
    auto_lower_limit: Parameter[float]


def _ranging_parameters(root: str) -> RangingParameters:
    """`root` is `:SOUR:VOLT` and so on."""
    return RangingParameters(
        range=Parameter(header=f"{root}:RANG", codec=FLOAT),
        auto=Parameter(header=f"{root}:RANG:AUTO", codec=BOOL),
        auto_lower_limit=Parameter(header=f"{root}:RANG:AUTO:LLIM", codec=FLOAT),
    )


# Each function's source range settings.
SOURCE_RANGING = {
    Function.VOLTAGE: _ranging_parameters(":SOUR:VOLT"),
    Function.CURRENT: _ranging_parameters(":SOUR:CURR"),
}
# Each function's measurement range settings.
MEASUREMENT_RANGING = {
    Function.VOLTAGE: _ranging_parameters(":SENS:VOLT"),
    Function.CURRENT: _ranging_parameters(":SENS:CURR"),
}
# Each measurement function's auto range mode and threshold, percent.
AUTO_RANGE_MODE = {
    function: Parameter(
        header=f":SENS:{name}:RANG:AUTO:MODE", codec=keyword(AutoRangeMode)
    )
    for function, name in ((Function.VOLTAGE, "VOLT"), (Function.CURRENT, "CURR"))
}
AUTO_RANGE_THRESHOLD = {
    function: Parameter(header=f":SENS:{name}:RANG:AUTO:THR", codec=FLOAT)
    for function, name in ((Function.VOLTAGE, "VOLT"), (Function.CURRENT, "CURR"))
}
# The integration time, power line cycles, and auto aperture: common to
# the three measurement functions.
NPLC = Parameter(header=":SENS:VOLT:NPLC", codec=FLOAT)
AUTO_APERTURE = Parameter(header=":SENS:VOLT:NPLC:AUTO", codec=BOOL)
LINE_FREQUENCY = Parameter(header=":SYST:LFR", codec=INT)
RESISTANCE_MODE = Parameter(header=":SENS:RES:MODE", codec=keyword(ResistanceMode))
OFFSET_COMPENSATION = Parameter(header=":SENS:RES:OCOM", codec=BOOL)
RESISTANCE_RANGING = _ranging_parameters(":SENS:RES")
RESISTANCE_AUTO_UPPER_LIMIT = Parameter(header=":SENS:RES:RANG:AUTO:ULIM", codec=FLOAT)
FUNCTION = Parameter(header=":SOUR:FUNC:MODE", codec=keyword(Function))
SPACING = Parameter(header=":SOUR:SWE:SPAC", codec=keyword(Spacing))
DIRECTION = Parameter(header=":SOUR:SWE:DIR", codec=keyword(SweepDirection))
STAIR = Parameter(header=":SOUR:SWE:STA", codec=keyword(Stair))
SWEEP_RANGING = Parameter(header=":SOUR:SWE:RANG", codec=keyword(SweepRanging))
SHAPE = Parameter(header=":SOUR:FUNC:SHAP", codec=keyword(Shape))
PULSE_DELAY = Parameter(header=":SOUR:PULS:DEL", codec=FLOAT)
PULSE_WIDTH = Parameter(header=":SOUR:PULS:WIDT", codec=FLOAT)
OUTPUT = Parameter(header=":OUTP", codec=BOOL)
REMOTE_SENSE = Parameter(header=":SENS:REM", codec=BOOL)
LOW_TERMINAL = Parameter(header=":OUTP:LOW", codec=keyword(LowTerminal))
AUTO_ON = Parameter(header=":OUTP:ON:AUTO", codec=BOOL)
AUTO_OFF = Parameter(header=":OUTP:OFF:AUTO", codec=BOOL)
OFF_MODE = Parameter(header=":OUTP:OFF:MODE", codec=keyword(OffMode))
PROTECTION = Parameter(header=":OUTP:PROT", codec=BOOL)


@dataclass(frozen=True, kw_only=True)
class LayerParameters:
    """A trigger layer's settings, for one action."""

    source: Parameter[TriggerSource]
    timer_s: Parameter[float]
    delay_s: Parameter[float]
    count: Parameter[int]


def _layer_parameters(layer: Layer, action: Action) -> LayerParameters:
    root = f":{layer}:{action}"
    return LayerParameters(
        source=Parameter(header=f"{root}:SOUR", codec=keyword(TriggerSource)),
        timer_s=Parameter(header=f"{root}:TIM", codec=FLOAT),
        delay_s=Parameter(header=f"{root}:DEL", codec=FLOAT),
        count=Parameter(header=f"{root}:COUN", codec=INT),
    )


# Each action's layers' settings.
LAYERS = {
    action: {layer: _layer_parameters(layer, action) for layer in Layer}
    for action in Action
}
# The trigger count of both the source and the measurement.
TRIGGER_COUNT = Parameter(header=":TRIG:COUN", codec=INT)
# Triggers as the SMU chooses: one a point, as soon as it is ready.
AUTOMATIC_TRIGGER = ":TRIG:SOUR AINT"
# The arm source and count of both: a sweep is armed at once, and once.
AUTOMATIC_ARM = ":ARM:SOUR AINT"
ARM_COUNT = Parameter(header=":ARM:COUN", codec=INT)
SWEEP_ARM_COUNT = 1
# What each measurement answers, in this order: the voltage, the current,
# the resistance and the status, in ASCII.
MEASUREMENT_SETUP = (
    ':SENS:FUNC "VOLT","CURR","RES"',
    ":FORM:ELEM:SENS VOLT,CURR,RES,STAT",
    ":FORM ASC",
)
# What a sweep sets first: in the automatic mode, enabling the resistance
# would set the source to a current of the SMU's own.
MANUAL_RESISTANCE = RESISTANCE_MODE.command(ResistanceMode.MANUAL)
# The numbers in each measurement MEASUREMENT_SETUP has answered.
ELEMENTS = 4
# The status's bits (reference, table 1-2): the source at its limit, and
# the measurement beyond its range.
STATUS_LIMITED = 0b110
STATUS_OVERFLOW = 1 << 13
MEASURE = ":MEAS?"
INITIATE = ":INIT"
FETCH = ":FETC:ARR?"
ABORT = ":ABOR"
# An immediate trigger.
TRIGGER = ":TRIG"


@dataclass(frozen=True, kw_only=True)
class Source:
    """A fixed source: a voltage, V, limited to a current, A, or a current,
    A, limited to a voltage, V."""

    function: Function
    level: float
    limit: float


@dataclass(frozen=True, kw_only=True)
class Sweep:
    """A staircase sweep of `points` levels, `start` to `stop` (one
    point: `start`), each limited to `limit`; units as `Source`'s.  The
    defaults are `*RST`'s."""

    function: Function
    start: float
    stop: float
    points: int
    limit: float
    spacing: Spacing = Spacing.LINEAR
    direction: SweepDirection = SweepDirection.UP
    # DOUBLE: start to stop and back, a measurement at each of twice the
    # points.
    stair: Stair = Stair.SINGLE
    ranging: SweepRanging = SweepRanging.BEST

    @property
    def count(self) -> int:
        """The measurements the sweep takes."""
        return self.points * (2 if self.stair is Stair.DOUBLE else 1)


@dataclass(frozen=True, kw_only=True)
class ListSweep:
    """A sweep through `levels` in turn, each limited to `limit`; units as
    `Source`'s."""

    function: Function
    levels: tuple[float, ...]
    limit: float

    @property
    def count(self) -> int:
        """The measurements the sweep takes."""
        return len(self.levels)


@dataclass(frozen=True, kw_only=True)
class Pulse:
    """A pulsed source's timing: from each trigger, the base for `delay_s`,
    then the peak for `width_s`.  The defaults are `*RST`'s."""

    delay_s: float = PULSE_DELAY_RANGE_S[0]
    width_s: float = PULSE_WIDTH_RANGE_S[0]


@dataclass(frozen=True, kw_only=True)
class Ranging:
    """A function's range: held, or auto from a lowest range up; ranges
    are `RANGES`', in the function's unit."""

    # The held range; None for auto range.
    range: float | None
    # The lowest range auto range takes.
    auto_lower_limit: float


@dataclass(frozen=True, kw_only=True)
class MeasurementRanging(Ranging):
    """A voltage or current measurement's range, and how its auto range
    moves."""

    auto_mode: AutoRangeMode = AutoRangeMode.NORMAL
    # Percent of the range.
    auto_threshold_percent: float = 90.0


# *RST's ranging of each function's source and measurement: auto range
# from 0.2 V or 1 uA up.
RESET_SOURCE_RANGING = {
    Function.VOLTAGE: Ranging(range=None, auto_lower_limit=0.2),
    Function.CURRENT: Ranging(range=None, auto_lower_limit=1e-6),
}
RESET_MEASUREMENT_RANGING = {
    Function.VOLTAGE: MeasurementRanging(range=None, auto_lower_limit=0.2),
    Function.CURRENT: MeasurementRanging(range=None, auto_lower_limit=1e-6),
}


@dataclass(frozen=True, kw_only=True)
class ResistanceSettings:
    """How the resistance is measured; the defaults are `*RST`'s.  The
    ranges are the automatic mode's, one of `RESISTANCE_RANGES_OHM`."""

    mode: ResistanceMode = ResistanceMode.MANUAL
    # Each measurement less one at no source: thermal EMFs cancel.
    offset_compensation: bool = False
    # The held range; None for auto range.
    range_ohm: float | None = None
    auto_lower_limit_ohm: float = RESISTANCE_RANGES_OHM[0]
    auto_upper_limit_ohm: float = RESISTANCE_RANGES_OHM[-1]


@dataclass(frozen=True, kw_only=True)
class Integration:
    """How long each measurement integrates; the default is `*RST`'s."""

    # Power line cycles; None for auto aperture, the SMU's choice for the
    # range.
    nplc: float | None = None


@dataclass(frozen=True, kw_only=True)
class LayerSettings:
    """A trigger layer of an action; the defaults are `*RST`'s."""

    source: TriggerSource = TriggerSource.AUTOMATIC
    # The TIMer source's period.
    timer_s: float = TIMER_RANGE_S[0]
    # From each event to the action.
    delay_s: float = 0.0
    count: int = 1


@dataclass(frozen=True, kw_only=True)
class Triggering:
    """An action's arm and trigger layers; the defaults are `*RST`'s."""

    arm: LayerSettings = LayerSettings()
    trigger: LayerSettings = LayerSettings()


@dataclass(frozen=True, kw_only=True)
class OutputSettings:
    """How the output is connected, turned on and turned off; the defaults
    are `*RST`'s."""

    # Remote sense: the 4-wire (Kelvin) connection, the voltage sensed at
    # Sense High and Sense Low.
    remote_sense: bool = False
    low_terminal: LowTerminal = LowTerminal.GROUND
    # The output turned on by INITiate and MEASure?.
    auto_on: bool = True
    # The output turned off when the channel goes from busy to idle.
    auto_off: bool = False
    off_mode: OffMode = OffMode.NORMAL
    # The over-voltage/current protection: at its limit, the output set to
    # 0 V and turned off.
    protection: bool = False


@dataclass(frozen=True, kw_only=True)
class Measurement:
    """What a measurement found; None for what the SMU has not."""

    voltage_v: float | None
    current_a: float | None
    resistance_ohm: float | None
    # The source was at its limit (in compliance) as it was measured.
    limited: bool = False
    # Beyond the measurement's range.
    overflow: bool = False


def _check_level(function: Function, name: str, level: float) -> None:
    check_range(
        f"{function.name.lower()} {name}",
        level,
        LEVEL_RANGE[function],
        unit=LEVEL_UNIT[function],
    )


def _check_limit(function: Function, limit: float) -> None:
    check_range(
        f"{function.name.lower()} source's limit",
        limit,
        LIMIT_RANGE[function],
        unit=LIMIT_UNIT[function],
    )


def source_commands(source: Source) -> list[str]:
    """What sets `source`, in order: the function's mode, limit and level
    before the function is selected.  Raises ValueError for a value outside
    its range."""
    _check_level(source.function, "level", source.level)
    _check_limit(source.function, source.limit)
    parameters = PARAMETERS[source.function]
    return [
        parameters.mode.command(SourceMode.FIXED),
        parameters.limit.command(source.limit),
        parameters.level.command(source.level),
        FUNCTION.command(source.function),
    ]


def _sweep_trigger_commands(count: int) -> list[str]:
    """What arms and triggers a sweep of `count` measurements, in order:
    whatever set_triggering() left, armed once, or the sweep would repeat
    or wait."""
    return [
        AUTOMATIC_ARM,
        ARM_COUNT.command(SWEEP_ARM_COUNT),
        AUTOMATIC_TRIGGER,
        TRIGGER_COUNT.command(count),
    ]


def sweep_commands(sweep: Sweep) -> list[str]:
    """What sets `sweep` and its triggers, in order: the start and stop
    before the points, which then keep them, and the function's limit and
    sweep before the function is selected.  Raises ValueError for a value
    outside its range, or a logarithmic sweep's start and stop not of one
    sign."""
    _check_level(sweep.function, "start", sweep.start)
    _check_level(sweep.function, "stop", sweep.stop)
    _check_limit(sweep.function, sweep.limit)
    check_range("sweep points", sweep.points, (1, MAX_SWEEP_POINTS))
    if sweep.spacing is Spacing.LOGARITHMIC and sweep.start * sweep.stop <= 0:
        raise ValueError(
            f"logarithmic sweep from {sweep.start} to {sweep.stop}:"
            " not of one sign, or 0"
        )
    parameters = PARAMETERS[sweep.function]
    return [
        parameters.limit.command(sweep.limit),
        parameters.mode.command(SourceMode.SWEEP),
        SPACING.command(sweep.spacing),
        DIRECTION.command(sweep.direction),
        STAIR.command(sweep.stair),
        SWEEP_RANGING.command(sweep.ranging),
        parameters.start.command(sweep.start),
        parameters.stop.command(sweep.stop),
        parameters.points.command(sweep.points),
        FUNCTION.command(sweep.function),
        *_sweep_trigger_commands(sweep.count),
    ]


def list_sweep_commands(sweep: ListSweep) -> list[str]:
    """What sets `sweep` and its triggers, in order: the function's limit
    and list before the function is selected.  Raises ValueError for
    a level outside its range, or a count of levels outside 1 to
    MAX_SWEEP_POINTS."""
    check_range("list sweep levels", len(sweep.levels), (1, MAX_SWEEP_POINTS))
    for level in sweep.levels:
        _check_level(sweep.function, "list level", level)
    _check_limit(sweep.function, sweep.limit)
    parameters = PARAMETERS[sweep.function]
    return [
        parameters.limit.command(sweep.limit),
        parameters.mode.command(SourceMode.LIST),
        parameters.levels.command(sweep.levels),
        FUNCTION.command(sweep.function),
        *_sweep_trigger_commands(sweep.count),
    ]


def pulse_commands(pulse: Pulse | None) -> list[str]:
    """What sets `pulse`, or with None the DC source, in order: the delay
    and width before the shape.  Raises ValueError for a delay or width
    outside its range."""
    if pulse is None:
        return [SHAPE.command(Shape.DC)]
    check_range("pulse delay", pulse.delay_s, PULSE_DELAY_RANGE_S, unit="s")
    check_range("pulse width", pulse.width_s, PULSE_WIDTH_RANGE_S, unit="s")
    return [
        PULSE_DELAY.command(pulse.delay_s),
        PULSE_WIDTH.command(pulse.width_s),
        SHAPE.command(Shape.PULSE),
    ]


def _check_ranging(what: str, function: Function, ranging: Ranging) -> None:
    ranges = RANGES[function]
    unit = LEVEL_UNIT[function]
    for name, value in (
        ("range", ranging.range),
        ("auto range lower limit", ranging.auto_lower_limit),
    ):
        if value is not None and value not in ranges:
            raise ValueError(
                f"{function.name.lower()} {what} {name} {value} {unit}: one of {ranges}"
            )


def _ranging_commands(parameters: RangingParameters, ranging: Ranging) -> list[str]:
    """The lower limit, then auto range on or the held range, which turns
    it off."""
    return [
        parameters.auto_lower_limit.command(ranging.auto_lower_limit),
        parameters.auto.command(True)
        if ranging.range is None
        else parameters.range.command(ranging.range),
    ]


def source_ranging_commands(function: Function, ranging: Ranging) -> list[str]:
    """What sets `function`'s source ranging, in order.  Raises ValueError
    for a range not one of `RANGES`'."""
    _check_ranging("source", function, ranging)
    return _ranging_commands(SOURCE_RANGING[function], ranging)


def measurement_ranging_commands(
    function: Function, ranging: MeasurementRanging
) -> list[str]:
    """What sets `function`'s measurement ranging, in order: auto range's
    mode and threshold first.  Raises ValueError for a range not one of
    `RANGES`' or a threshold out of its range."""
    _check_ranging("measurement", function, ranging)
    check_range(
        f"{function.name.lower()} auto range threshold",
        ranging.auto_threshold_percent,
        AUTO_RANGE_THRESHOLD_RANGE,
        unit="%",
    )
    return [
        AUTO_RANGE_MODE[function].command(ranging.auto_mode),
        AUTO_RANGE_THRESHOLD[function].command(ranging.auto_threshold_percent),
        *_ranging_commands(MEASUREMENT_RANGING[function], ranging),
    ]


def resistance_commands(settings: ResistanceSettings) -> list[str]:
    """What sets `settings`, in order: the mode, offset compensation, the
    auto range limits, then auto range on or the held range.  The lower
    limit is set to the least range before the upper limit is sent, so
    the two never cross.  Raises ValueError for a range not one of
    `RESISTANCE_RANGES_OHM` or a lower limit above the upper."""
    for name, value in (
        ("range", settings.range_ohm),
        ("auto range lower limit", settings.auto_lower_limit_ohm),
        ("auto range upper limit", settings.auto_upper_limit_ohm),
    ):
        if value is not None and value not in RESISTANCE_RANGES_OHM:
            raise ValueError(
                f"resistance {name} {value} ohm: one of {RESISTANCE_RANGES_OHM}"
            )
    if settings.auto_lower_limit_ohm > settings.auto_upper_limit_ohm:
        raise ValueError(
            f"resistance auto range lower limit {settings.auto_lower_limit_ohm}"
            f" ohm above the upper, {settings.auto_upper_limit_ohm} ohm"
        )
    lower_limit = RESISTANCE_RANGING.auto_lower_limit
    return [
        RESISTANCE_MODE.command(settings.mode),
        OFFSET_COMPENSATION.command(settings.offset_compensation),
        lower_limit.command(RESISTANCE_RANGES_OHM[0]),
        RESISTANCE_AUTO_UPPER_LIMIT.command(settings.auto_upper_limit_ohm),
        *_ranging_commands(
            RESISTANCE_RANGING,
            Ranging(
                range=settings.range_ohm,
                auto_lower_limit=settings.auto_lower_limit_ohm,
            ),
        ),
    ]


def integration_commands(
    integration: Integration, *, line_frequency_hz: int
) -> list[str]:
    """What sets `integration` at a line frequency: auto aperture on, or
    the count of cycles, which turns it off.  Raises ValueError for a
    line frequency not one of `NPLC_RANGE`'s or a count out of its
    range."""
    if (limits := NPLC_RANGE.get(line_frequency_hz)) is None:
        raise ValueError(
            f"line frequency {line_frequency_hz} Hz: one of {tuple(NPLC_RANGE)}"
        )
    if integration.nplc is None:
        return [AUTO_APERTURE.command(True)]
    check_range(
        f"integration at {line_frequency_hz} Hz",
        integration.nplc,
        limits,
        unit="PLC",
    )
    return [NPLC.command(integration.nplc)]


def output_settings_commands(settings: OutputSettings) -> list[str]:
    """What sets `settings`, in order."""
    return [
        REMOTE_SENSE.command(settings.remote_sense),
        LOW_TERMINAL.command(settings.low_terminal),
        AUTO_ON.command(settings.auto_on),
        AUTO_OFF.command(settings.auto_off),
        OFF_MODE.command(settings.off_mode),
        PROTECTION.command(settings.protection),
    ]


def triggering_commands(action: Action, triggering: Triggering) -> list[str]:
    """What sets `action`'s `triggering`, in order: each layer's source,
    period and delay, then the counts.  Raises ValueError for a value out
    of its range or counts whose product is more than MAX_TRIGGERS."""
    layers = {Layer.ARM: triggering.arm, Layer.TRIGGER: triggering.trigger}
    for layer, settings in layers.items():
        name = f"{action.name.lower()} {layer.name.lower()}"
        check_range(f"{name} count", settings.count, TRIGGER_COUNT_RANGE)
        check_range(f"{name} timer", settings.timer_s, TIMER_RANGE_S, unit="s")
        check_range(f"{name} delay", settings.delay_s, DELAY_RANGE_S, unit="s")
    triggers = triggering.arm.count * triggering.trigger.count
    if triggers > MAX_TRIGGERS:
        raise ValueError(
            f"{action.name.lower()} arm count times trigger count {triggers}:"
            f" at most {MAX_TRIGGERS}"
        )
    parameters = LAYERS[action]
    commands = [
        command
        for layer, settings in layers.items()
        for command in (
            parameters[layer].source.command(settings.source),
            parameters[layer].timer_s.command(settings.timer_s),
            parameters[layer].delay_s.command(settings.delay_s),
        )
    ]
    return [
        *commands,
        *(
            parameters[layer].count.command(settings.count)
            for layer, settings in layers.items()
        ),
    ]


def measurements(answer: str, *, count: int | None = None) -> list[Measurement]:
    """`count` measurements, or with None as many as there are, in the
    order MEASUREMENT_SETUP gives.  Raises ValueError for an answer of
    another count of numbers."""
    values = readings(answer)
    if count is None and len(values) % ELEMENTS:
        raise ValueError(f"{len(values)} numbers, not {ELEMENTS} each: {answer!r}")
    if count is not None and len(values) != ELEMENTS * count:
        raise ValueError(
            f"{len(values)} numbers, not {ELEMENTS} for each of {count}: {answer!r}"
        )
    return [
        Measurement(
            voltage_v=reading(voltage),
            current_a=reading(current),
            resistance_ohm=reading(resistance),
            limited=bool(int(status) & STATUS_LIMITED),
            overflow=bool(int(status) & STATUS_OVERFLOW),
        )
        for voltage, current, resistance, status in zip(
            *(values[element::ELEMENTS] for element in range(ELEMENTS)), strict=True
        )
    ]


class KeysightB2901A(PresetInstrument):
    def set_source(self, *, source: Source) -> None:
        """Source a fixed level with its limit.  Raises ValueError, before
        anything is sent, for a value outside its range, and ScpiError if
        the SMU queues an error."""
        self.set(*source_commands(source))

    def source(self) -> Source:
        """What the SMU sources: its function, that function's level and
        its limit."""
        function = self.get(FUNCTION)
        parameters = PARAMETERS[function]
        return Source(
            function=function,
            level=self.get(parameters.level),
            limit=self.get(parameters.limit),
        )

    def limited(self, *, function: Function) -> bool:
        """Whether a source of `function` is at its limit (in compliance):
        a current source at its voltage limit, or a voltage source at its
        current limit."""
        return self.get(PARAMETERS[function].limited)

    def set_output(self, *, on: bool) -> None:
        self.set(OUTPUT.command(on))

    def output(self) -> bool:
        return self.get(OUTPUT)

    def set_output_settings(self, *, settings: OutputSettings) -> None:
        """Set how the output is connected, turned on and turned off.
        Raises ScpiError if the SMU queues an error, as it does for a
        change of the low terminal with the output on."""
        self.set(*output_settings_commands(settings))

    def output_settings(self) -> OutputSettings:
        return OutputSettings(
            remote_sense=self.get(REMOTE_SENSE),
            low_terminal=self.get(LOW_TERMINAL),
            auto_on=self.get(AUTO_ON),
            auto_off=self.get(AUTO_OFF),
            off_mode=self.get(OFF_MODE),
            protection=self.get(PROTECTION),
        )

    def set_source_ranging(self, *, function: Function, ranging: Ranging) -> None:
        """Set `function`'s source range.  Raises ValueError, before
        anything is sent, for a range not one of `RANGES`', and ScpiError
        if the SMU queues an error."""
        self.set(*source_ranging_commands(function, ranging))

    def source_ranging(self, *, function: Function) -> Ranging:
        return self._ranging(SOURCE_RANGING[function])

    def set_measurement_ranging(
        self, *, function: Function, ranging: MeasurementRanging
    ) -> None:
        """Set `function`'s measurement range.  Raises ValueError, before
        anything is sent, for a range not one of `RANGES`' or a threshold
        out of its range, and ScpiError if the SMU queues an error."""
        self.set(*measurement_ranging_commands(function, ranging))

    def measurement_ranging(self, *, function: Function) -> MeasurementRanging:
        ranging = self._ranging(MEASUREMENT_RANGING[function])
        return MeasurementRanging(
            range=ranging.range,
            auto_lower_limit=ranging.auto_lower_limit,
            auto_mode=self.get(AUTO_RANGE_MODE[function]),
            auto_threshold_percent=self.get(AUTO_RANGE_THRESHOLD[function]),
        )

    def _ranging(self, parameters: RangingParameters) -> Ranging:
        return Ranging(
            range=None if self.get(parameters.auto) else self.get(parameters.range),
            auto_lower_limit=self.get(parameters.auto_lower_limit),
        )

    def set_resistance(self, *, settings: ResistanceSettings) -> None:
        """Set how the resistance is measured.  Raises ValueError, before
        anything is sent, for a range not one of `RESISTANCE_RANGES_OHM`
        or a lower limit above the upper, and ScpiError if the SMU queues
        an error."""
        self.set(*resistance_commands(settings))

    def resistance(self) -> ResistanceSettings:
        ranging = self._ranging(RESISTANCE_RANGING)
        return ResistanceSettings(
            mode=self.get(RESISTANCE_MODE),
            offset_compensation=self.get(OFFSET_COMPENSATION),
            range_ohm=ranging.range,
            auto_lower_limit_ohm=ranging.auto_lower_limit,
            auto_upper_limit_ohm=self.get(RESISTANCE_AUTO_UPPER_LIMIT),
        )

    def line_frequency(self) -> int:
        """The power line frequency the SMU is set for, Hz."""
        return self.get(LINE_FREQUENCY)

    def set_integration(self, *, integration: Integration) -> None:
        """Set each measurement's integration time.  Raises ValueError,
        before any setting is sent, for a count out of the line
        frequency's range, and ScpiError if the SMU queues an error."""
        commands = integration_commands(
            integration, line_frequency_hz=self.line_frequency()
        )
        self.set(*commands)

    def integration(self) -> Integration:
        return Integration(nplc=None if self.get(AUTO_APERTURE) else self.get(NPLC))

    def enable_measurements(self) -> None:
        """Enable the three measurement functions, each measurement
        answered as MEASUREMENT_SETUP has it.  Raises ScpiError if the SMU
        queues an error."""
        self.set(*MEASUREMENT_SETUP)

    def measure(self, *, timeout_s: float | None = None) -> Measurement:
        """A spot measurement of the voltage, the current and the
        resistance.  `timeout_s` is how long the answer is waited for,
        None for the connection's: give one that covers the integration
        time (`measurement_timeout_s()`).  Raises ValueError for an answer
        that is not four numbers, and TimeoutError, after a device
        clear, if none comes in time."""
        self.enable_measurements()
        with self._timeout(timeout_s, settle=True):
            return self._measurements(MEASURE, count=1)[0]

    def sweep(
        self, *, sweep: Sweep | ListSweep, timeout_s: float = SWEEP_TIMEOUT_S
    ) -> list[Measurement]:
        """Run `sweep` and return each point's measurement.  `timeout_s` is
        how long the sweep is waited for: give one that covers it.  Raises
        ValueError, before anything is sent, for a value outside its
        range; ScpiError if the SMU queues an error; TimeoutError if the
        sweep does not end in time.  However it fails once anything is
        sent, Ctrl-C too, the sweep is stopped and the output turned
        off."""
        commands = (
            list_sweep_commands(sweep)
            if isinstance(sweep, ListSweep)
            else sweep_commands(sweep)
        )
        with self._stopped_on_failure(action=None, output_off=True):
            self.set(*commands, MANUAL_RESISTANCE, *MEASUREMENT_SETUP)
            self._run("sweep", timeout_s, action=None)
            return self._measurements(FETCH, count=sweep.count)

    def set_pulse(self, *, pulse: Pulse | None) -> None:
        """Pulse the source as `pulse` says, or with None, not.  Raises
        ValueError, before anything is sent, for a delay or width outside
        its range, and ScpiError if the SMU queues an error."""
        self.set(*pulse_commands(pulse))

    def pulse(self) -> Pulse | None:
        """The source's pulse, or None for the DC source."""
        if self.get(SHAPE) is Shape.DC:
            return None
        return Pulse(delay_s=self.get(PULSE_DELAY), width_s=self.get(PULSE_WIDTH))

    def set_triggered_level(self, *, function: Function, level: float) -> None:
        """Set the level a trigger of `function`'s source action outputs, a
        fixed pulsed source's peak.  Raises ValueError, before anything is
        sent, for a level outside its range, and ScpiError if the SMU
        queues an error."""
        _check_level(function, "triggered level", level)
        self.set(PARAMETERS[function].triggered_level.command(level))

    def triggered_level(self, *, function: Function) -> float:
        """The level a trigger of `function`'s source action outputs."""
        return self.get(PARAMETERS[function].triggered_level)

    def set_triggering(self, *, action: Action, triggering: Triggering) -> None:
        """Set `action`'s arm and trigger layers.  Raises ValueError,
        before anything is sent, for a value out of its range, and
        ScpiError if the SMU queues an error."""
        self.set(*triggering_commands(action, triggering))

    def triggering(self, *, action: Action) -> Triggering:
        arm, trigger = (self._layer(LAYERS[action][layer]) for layer in Layer)
        return Triggering(arm=arm, trigger=trigger)

    def _layer(self, parameters: LayerParameters) -> LayerSettings:
        return LayerSettings(
            source=self.get(parameters.source),
            timer_s=self.get(parameters.timer_s),
            delay_s=self.get(parameters.delay_s),
            count=self.get(parameters.count),
        )

    def initiate(self, *, action: Action | None = None) -> None:
        """Start `action`, or with None both; it runs on, and this does
        not wait for it."""
        self.write(INITIATE if action is None else f"{INITIATE}:{action}")

    def trigger(self, *, action: Action | None = None) -> None:
        """An immediate trigger to `action`, or with None both, as the
        BUS source waits for."""
        self.write(TRIGGER if action is None else f"{TRIGGER}:{action}")

    def abort(self, *, action: Action | None = None) -> None:
        """Stop `action`, or with None both; the trigger system idle."""
        self.set(ABORT if action is None else f"{ABORT}:{action}")

    def fetch(self) -> list[Measurement]:
        """Every measurement taken since the last start.  Raises
        ValueError for an answer that is not four numbers each."""
        return self._measurements(FETCH)

    def acquire(self, *, timeout_s: float = ACQUIRE_TIMEOUT_S) -> list[Measurement]:
        """Enable the three measurement functions, start the measurement,
        wait for it as triggering() has it, and return what it measured.
        `timeout_s` is how long it is waited for: give one that covers
        it.  Raises ScpiError if the SMU queues an error, and
        TimeoutError if it does not end in time.  However it fails,
        Ctrl-C too, the measurement is stopped; the output stays as it
        is."""
        with self._stopped_on_failure(action=Action.ACQUIRE, output_off=False):
            self.enable_measurements()
            self._run("acquisition", timeout_s, action=Action.ACQUIRE)
            return self.fetch()

    @contextmanager
    def _stopped_on_failure(
        self, *, action: Action | None, output_off: bool
    ) -> Iterator[None]:
        """However what is within fails, Ctrl-C too: a device clear, which
        ends the actions and drops an answer left unread (reference,
        "Device Clear"), `action`, or with None both, stopped, and with
        `output_off` the output turned off.  If that fails too it is
        logged, and the first failure is the one raised."""
        try:
            yield
        except BaseException:
            try:
                self.clear()
                self.abort(action=action)
                if output_off:
                    self.set_output(on=False)
            except (InstrumentError, pyvisa.errors.Error, OSError) as error:
                logger.error(
                    "%s: not stopped after the failure: %s", self.resource_name, error
                )
            raise

    def _run(self, what: str, timeout_s: float, *, action: Action | None) -> None:
        """Start `action`, or both with None, and wait up to `timeout_s`
        for it to end."""
        self.initiate(action=action)
        with self._timeout(timeout_s, settle=True):
            self.wait()
        self.check_errors(what)

    def _measurements(
        self, query: str, *, count: int | None = None
    ) -> list[Measurement]:
        answer = self.query(query)
        try:
            return measurements(answer, count=count)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error


def measurement_timeout_s(*, nplc: float, line_frequency_hz: int) -> float:
    """How long measure() is given at `nplc` power line cycles a
    measurement: the connection's timeout and INTEGRATIONS_ALLOWED
    integration times."""
    return KeysightB2901A.TIMEOUT_S + INTEGRATIONS_ALLOWED * nplc / line_frequency_hz


# A source function by its name on the command line.
FUNCTION_CHOICES = cli.choices(Function)
# measure-resistance's options of the manual mode and of the automatic
# mode (--auto): the attribute each sets, by option.
MANUAL_OPTIONS = {
    "--current": "current",
    "--limit": "limit",
    "--voltage-range": "voltage_range",
}
AUTO_OPTIONS = {"--range": "range", "--lower": "lower", "--upper": "upper"}


def _print_settings(name: str, settings: object) -> None:
    """`name: field value, ...` of a dataclass."""
    values = (f"{field} {value}" for field, value in vars(settings).items())
    print(f"{name}: " + ", ".join(values))


def _status(smu: KeysightB2901A, args: argparse.Namespace) -> None:
    print(f"output: {'on' if smu.output() else 'off'}")
    source = smu.source()
    _print_settings("source", source)
    level = smu.triggered_level(function=source.function)
    print(f"triggered level: {level:g} {LEVEL_UNIT[source.function]}")
    pulse = smu.pulse()
    if pulse is None:
        print("pulse: off")
    else:
        _print_settings("pulse", pulse)
    _print_settings("output settings", smu.output_settings())
    for function in Function:
        name = function.name.lower()
        _print_settings(f"{name} source ranging", smu.source_ranging(function=function))
        _print_settings(
            f"{name} measurement ranging", smu.measurement_ranging(function=function)
        )
    for action in Action:
        triggering = smu.triggering(action=action)
        name = action.name.lower()
        _print_settings(f"{name} arm", triggering.arm)
        _print_settings(f"{name} trigger", triggering.trigger)
    _print_settings("integration", smu.integration())
    _print_settings("resistance", smu.resistance())
    print(f"line frequency: {smu.line_frequency()} Hz")


def _output(smu: KeysightB2901A, args: argparse.Namespace) -> None:
    smu.set_output(on=ON_OFF[args.state])


def _set_source(smu: KeysightB2901A, args: argparse.Namespace) -> None:
    smu.set_source(
        source=Source(
            function=FUNCTION_CHOICES[args.function],
            level=args.level,
            limit=args.limit,
        )
    )


def _check_resistance_options(args: argparse.Namespace) -> None:
    """Raises ValueError for an option of the other mode, a held range
    with auto range limits, or a negative count or interval."""
    other, why = (
        (MANUAL_OPTIONS, "not with --auto")
        if args.auto
        else (AUTO_OPTIONS, "only with --auto")
    )
    if given := [o for o, name in other.items() if getattr(args, name) is not None]:
        raise ValueError(f"{', '.join(given)}: {why}")
    if args.range is not None and (args.lower is not None or args.upper is not None):
        raise ValueError("--range: not with --lower or --upper")
    if args.count < 0:
        raise ValueError(f"--count {args.count}: negative")
    if args.interval < 0:
        raise ValueError(f"--interval {args.interval} s: negative")


def _set_up_resistance(smu: KeysightB2901A, args: argparse.Namespace) -> None:
    """Everything but the output, which is off."""
    smu.set_output_settings(
        settings=OutputSettings(
            remote_sense=not args.two_wire,
            low_terminal=LowTerminal.GROUND if args.grounded else LowTerminal.FLOATING,
        )
    )
    if args.auto:
        # A held range keeps *RST's limits.
        reset = ResistanceSettings()
        if args.range is not None:
            lower = reset.auto_lower_limit_ohm
        else:
            lower = TEST_LOWER_LIMIT_OHM if args.lower is None else args.lower
        smu.set_resistance(
            settings=ResistanceSettings(
                mode=ResistanceMode.AUTO,
                offset_compensation=args.offset_compensation,
                range_ohm=args.range,
                auto_lower_limit_ohm=lower,
                auto_upper_limit_ohm=reset.auto_upper_limit_ohm
                if args.upper is None
                else args.upper,
            )
        )
    else:
        smu.set_resistance(
            settings=ResistanceSettings(offset_compensation=args.offset_compensation)
        )
        smu.set_source(
            source=Source(
                function=Function.CURRENT,
                level=TEST_CURRENT_A if args.current is None else args.current,
                limit=TEST_LIMIT_V if args.limit is None else args.limit,
            )
        )
        smu.set_measurement_ranging(
            function=Function.VOLTAGE,
            ranging=dataclasses.replace(
                RESET_MEASUREMENT_RANGING[Function.VOLTAGE], range=args.voltage_range
            ),
        )
    smu.set_integration(integration=Integration(nplc=args.nplc))
    # Last, and before the output goes on: in the automatic mode, enabling
    # the resistance is what sets the source to the SMU's test current.
    smu.enable_measurements()


def _shown(value: float | None) -> str:
    return "none" if value is None else f"{value:.9g}"


def _read_resistances(
    smu: KeysightB2901A,
    args: argparse.Namespace,
    resistances: list[float],
    *,
    timeout_s: float,
) -> None:
    """Print each reading, waited for `timeout_s`, and add each resistance
    that counts to `resistances`."""
    # 1 to the count, or on and on for 0.
    numbers = range(1, args.count + 1) if args.count else itertools.count(1)
    for number in numbers:
        if number > 1:
            time.sleep(args.interval)
        measurement = smu.measure(timeout_s=timeout_s)
        limited = smu.limited(function=Function.CURRENT)
        print(
            f"{_shown(measurement.voltage_v)} V {_shown(measurement.current_a)} A"
            f" {_shown(measurement.resistance_ohm)} ohm"
            + (" limited" if limited else "")
        )
        if limited or measurement.resistance_ohm is None:
            why = "at the limit" if limited else "no resistance"
            print(f"reading {number}: {why}, left out", file=sys.stderr)
        else:
            resistances.append(measurement.resistance_ohm)


def _print_summary(resistances: list[float]) -> None:
    print(f"n {len(resistances)}")
    mean = statistics.fmean(resistances) if resistances else None
    deviation = statistics.stdev(resistances) if len(resistances) > 1 else None
    print(f"mean {_shown(mean)} ohm")
    print(f"standard deviation {_shown(deviation)} ohm")


def _measure_resistance(smu: KeysightB2901A, args: argparse.Namespace) -> None:
    _check_resistance_options(args)
    resistances: list[float] = []
    interrupted = False
    smu.set_output(on=False)
    output_settings = smu.output_settings()
    try:
        _set_up_resistance(smu, args)
        timeout_s = measurement_timeout_s(
            nplc=args.nplc, line_frequency_hz=smu.line_frequency()
        )
        smu.set_output(on=True)
        _read_resistances(smu, args, resistances, timeout_s=timeout_s)
    except KeyboardInterrupt:
        # A query cut short leaves its answer unread: a device clear drops
        # it before the output is turned off.
        smu.clear()
        interrupted = True
    finally:
        smu.set_output(on=False)
        # With the output off, as the low terminal needs.
        smu.set_output_settings(settings=output_settings)
    _print_summary(resistances)
    if interrupted and args.count:
        raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A Keysight B2901A source/measure unit, by SCPI.  Opening it"
        " changes no setting and leaves the output as it is.",
        epilog=SI_EPILOG,
    )
    cli.add_config_argument(parser)
    add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    common_cli.add_verbs(verbs, preset_help=common_cli.PRESET_HELP)
    verb = verbs.add_parser("status", help="print every setting, read back")
    verb.set_defaults(act=_status)
    verb = verbs.add_parser("output", help="turn the output on or off")
    verb.add_argument("state", choices=ON_OFF)
    verb.set_defaults(act=_output)
    verb = verbs.add_parser(
        "set-source", help="source a fixed voltage or current at a limit"
    )
    verb.add_argument("function", choices=FUNCTION_CHOICES)
    verb.add_argument(
        "--level", type=si_number, required=True, metavar="V|A", help="V or A"
    )
    verb.add_argument(
        "--limit",
        type=si_number,
        required=True,
        metavar="A|V",
        help="a voltage source's current limit, A, or a current source's"
        " voltage limit, V",
    )
    verb.set_defaults(act=_set_source)
    _add_measure_resistance(verbs)
    args = parser.parse_args(arguments(argv))
    resource = cli.resource(args.resource, args, section=CONFIG_SECTION)
    with KeysightB2901A.at(resource) as smu:
        args.act(smu, args)
    return 0


def _add_measure_resistance(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> None:
    verb = verbs.add_parser(
        "measure-resistance",
        help="print readings of V, A and ohms, then their count, mean and"
        " standard deviation; at the end the output is off and its settings"
        " as they were",
    )
    verb.add_argument(
        "--two-wire", action="store_true", help="remote sense off (default 4-wire)"
    )
    verb.add_argument(
        "--grounded",
        action="store_true",
        help="the low terminal grounded (default floating)",
    )
    verb.add_argument(
        "--current",
        type=si_number,
        metavar="A",
        help=f"the test current (default {TEST_CURRENT_A:g})",
    )
    verb.add_argument(
        "--limit",
        type=si_number,
        metavar="V",
        help=f"its voltage limit (default {TEST_LIMIT_V:g})",
    )
    verb.add_argument(
        "--voltage-range",
        type=si_number,
        metavar="V",
        help=f"hold the voltage measurement range, one of"
        f" {', '.join(f'{r:g}' for r in RANGES[Function.VOLTAGE])}"
        " (default auto range)",
    )
    verb.add_argument(
        "--auto",
        action="store_true",
        help="the automatic resistance mode: the SMU sets the test current"
        " for the range, at a 2.1 V limit",
    )
    resistance_ranges = ", ".join(f"{r:g}" for r in RESISTANCE_RANGES_OHM)
    verb.add_argument(
        "--range",
        type=si_number,
        metavar="OHM",
        help=f"with --auto, hold the range, one of {resistance_ranges}",
    )
    verb.add_argument(
        "--lower",
        type=si_number,
        metavar="OHM",
        help="with --auto, auto range's lowest range, which bounds the test"
        f" current (default {TEST_LOWER_LIMIT_OHM:g}: 1 mA at most; with the"
        " output off the SMU set 10 nA, the 200M range's)",
    )
    verb.add_argument(
        "--upper",
        type=si_number,
        metavar="OHM",
        help="with --auto, auto range's highest range"
        f" (default {RESISTANCE_RANGES_OHM[-1]:g})",
    )
    verb.add_argument("--offset-compensation", action="store_true", help="turn it on")
    verb.add_argument(
        "--nplc",
        type=float,
        default=TEST_NPLC,
        help=f"power line cycles a reading (default {TEST_NPLC:g})",
    )
    verb.add_argument(
        "--count",
        type=int,
        default=TEST_READINGS,
        help=f"readings (default {TEST_READINGS}); 0 for until Ctrl-C",
    )
    verb.add_argument(
        "--interval",
        type=si_number,
        default=0.0,
        metavar="S",
        help="between readings (default 0)",
    )
    verb.set_defaults(act=_measure_resistance)


if __name__ == "__main__":
    sys.exit(cli.run(main))
