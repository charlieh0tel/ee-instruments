"""Keysight (Agilent) B2901A precision source/measure unit, one channel, by
SCPI.

Commands are from the B2900 Series SCPI command reference, B2910-90030,
edition 8 (third_party/agilent/); the ranges are its tables 2-4 and 2-6
and the data sheet's, 5990-7009EN.  The user's guide is B2910-90010.

`set_source()` checks a `Source`, a voltage with a current limit
(compliance) or a current with a voltage limit, against the ranges below,
then sends the source function, the fixed (not swept) mode, the limit and
the level; it raises `ScpiError` if the SMU queues an error, and nothing is
read back.  `source()` reads what the SMU has, and `limited()` whether
the source is at its limit
(`SENSe:<CURRent|VOLTage>:PROTection:TRIPped?`).  `set_output()` turns
the output on or off.

`measure()` is a spot measurement (`MEASure?`) of the voltage, the current
and the resistance, in one: it enables the three measurement functions,
in the resistance mode `set_resistance()` set.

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
the upper, -221).

`sweep()` checks a `Sweep`, a linear staircase from a start to a stop
level in a number of points, with a limit, then sets it, triggered by the
SMU's own choice (`TRIGger:SOURce AINT`) once per point, starts it
(`INITiate`), waits for it and returns the measurement at each point.  The
source stays in its sweep mode until `set_source()`, and `measure()`
measures in it.  A sweep sets the resistance's manual mode: in the
automatic mode the SMU would set the source itself.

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

`INITiate` and `MEASure?` (so `sweep()` and `measure()`) turn the output
on if it is off while the automatic output on is set, as it is after
`*RST`.

A limit is checked against the measurement's range only, as the
reference gives (`SENSe:CURRent:PROTection`); the output's DC envelope,
+-6 V at +-3.03 A, +-21 V at +-1.515 A and +-210 V at +-105 mA, is not
checked against it.  The minimum limits are the data sheet's: 1% of the
range, 1 nA in the 100 nA range and 20 mV in the 200 mV range.

A value the SMU has not, +9.91E+37, is None.

Opening sends a device clear and no reset: the output and the source stay
as they are.

Not here: the pulsed source, list sweeps, logarithmic and double sweeps,
the trigger and arm layers beyond the sweep's, and the B2902A, B2911A and B2912A.

# Testing

.. include:: ../../docs/testing/keysight_b2901a.md
   :start-line: 2
"""

from dataclasses import dataclass
from enum import StrEnum

from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INT,
    Parameter,
    ScpiInstrument,
    keyword,
    reading,
    readings,
)
from ee_instruments.units import check_range

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "keysight_b2901a"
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
    """A source's mode: a fixed level or a staircase sweep."""

    FIXED = "FIXed"
    SWEEP = "SWEep"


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
    mode: Parameter[SourceMode]
    start: Parameter[float]
    stop: Parameter[float]
    points: Parameter[int]
    limit: Parameter[float]
    # Whether the source is at its limit (in compliance); a query only.
    limited: Parameter[bool]


def _source_parameters(source: str, sense: str) -> SourceParameters:
    """`source` sourced, `sense` limited: VOLT and CURR, or CURR and VOLT."""
    return SourceParameters(
        level=Parameter(header=f":SOUR:{source}", codec=FLOAT),
        mode=Parameter(header=f":SOUR:{source}:MODE", codec=keyword(SourceMode)),
        start=Parameter(header=f":SOUR:{source}:STAR", codec=FLOAT),
        stop=Parameter(header=f":SOUR:{source}:STOP", codec=FLOAT),
        points=Parameter(header=f":SOUR:{source}:POIN", codec=INT),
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
OUTPUT = Parameter(header=":OUTP", codec=BOOL)
REMOTE_SENSE = Parameter(header=":SENS:REM", codec=BOOL)
LOW_TERMINAL = Parameter(header=":OUTP:LOW", codec=keyword(LowTerminal))
AUTO_ON = Parameter(header=":OUTP:ON:AUTO", codec=BOOL)
AUTO_OFF = Parameter(header=":OUTP:OFF:AUTO", codec=BOOL)
OFF_MODE = Parameter(header=":OUTP:OFF:MODE", codec=keyword(OffMode))
PROTECTION = Parameter(header=":OUTP:PROT", codec=BOOL)
# The trigger count of both the source and the measurement.
TRIGGER_COUNT = Parameter(header=":TRIG:COUN", codec=INT)
# Triggers as the SMU chooses: one a point, as soon as it is ready.
AUTOMATIC_TRIGGER = ":TRIG:SOUR AINT"
# What each measurement answers, in this order: the voltage, the current
# and the resistance, in ASCII.
MEASUREMENT_SETUP = (
    ':SENS:FUNC "VOLT","CURR","RES"',
    ":FORM:ELEM:SENS VOLT,CURR,RES",
    ":FORM ASC",
)
# What a sweep sets first: in the automatic mode, enabling the resistance
# would set the source to a current of the SMU's own.
MANUAL_RESISTANCE = RESISTANCE_MODE.command(ResistanceMode.MANUAL)
# The numbers in each measurement MEASUREMENT_SETUP has answered.
ELEMENTS = 3
MEASURE = ":MEAS?"
INITIATE = ":INIT"
FETCH = ":FETC:ARR?"


@dataclass(frozen=True, kw_only=True)
class Source:
    """A fixed source: a voltage, V, limited to a current, A, or a current,
    A, limited to a voltage, V."""

    function: Function
    level: float
    limit: float


@dataclass(frozen=True, kw_only=True)
class Sweep:
    """A linear staircase sweep of `points` levels, `start` to `stop`
    (one point: `start`), each limited to `limit`; units as `Source`'s."""

    function: Function
    start: float
    stop: float
    points: int
    limit: float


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
    """What sets `source`, in order.  Raises ValueError for a value outside
    its range."""
    _check_level(source.function, "level", source.level)
    _check_limit(source.function, source.limit)
    parameters = PARAMETERS[source.function]
    return [
        FUNCTION.command(source.function),
        parameters.mode.command(SourceMode.FIXED),
        parameters.limit.command(source.limit),
        parameters.level.command(source.level),
    ]


def sweep_commands(sweep: Sweep) -> list[str]:
    """What sets `sweep` and its triggers, in order: the start and stop
    before the points, which then keep them.  Raises ValueError for a value
    outside its range."""
    _check_level(sweep.function, "start", sweep.start)
    _check_level(sweep.function, "stop", sweep.stop)
    _check_limit(sweep.function, sweep.limit)
    check_range("sweep points", sweep.points, (1, MAX_SWEEP_POINTS))
    parameters = PARAMETERS[sweep.function]
    return [
        FUNCTION.command(sweep.function),
        parameters.limit.command(sweep.limit),
        parameters.mode.command(SourceMode.SWEEP),
        parameters.start.command(sweep.start),
        parameters.stop.command(sweep.stop),
        parameters.points.command(sweep.points),
        AUTOMATIC_TRIGGER,
        TRIGGER_COUNT.command(sweep.points),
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


def measurements(answer: str, *, count: int) -> list[Measurement]:
    """`count` measurements in the order MEASUREMENT_SETUP gives.  Raises
    ValueError for an answer of another count of numbers."""
    values = [reading(value) for value in readings(answer)]
    if len(values) != ELEMENTS * count:
        raise ValueError(
            f"{len(values)} numbers, not {ELEMENTS} for each of {count}: {answer!r}"
        )
    return [
        Measurement(voltage_v=voltage, current_a=current, resistance_ohm=resistance)
        for voltage, current, resistance in zip(
            values[0::ELEMENTS], values[1::ELEMENTS], values[2::ELEMENTS], strict=True
        )
    ]


class KeysightB2901A(ScpiInstrument):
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

    def measure(self) -> Measurement:
        """A spot measurement of the voltage, the current and the
        resistance.  Raises ValueError for an answer that is not three
        numbers."""
        self.set(*MEASUREMENT_SETUP)
        return self._measurements(MEASURE, count=1)[0]

    def sweep(
        self, *, sweep: Sweep, timeout_s: float = SWEEP_TIMEOUT_S
    ) -> list[Measurement]:
        """Run `sweep` and return each point's measurement.  `timeout_s` is
        how long the sweep is waited for: give one that covers it.  Raises
        ValueError, before anything is sent, for a value outside its
        range; ScpiError if the SMU queues an error; TimeoutError, after a
        device clear, if the sweep does not end in time."""
        self.set(*sweep_commands(sweep), MANUAL_RESISTANCE, *MEASUREMENT_SETUP)
        self.write(INITIATE)
        with self._timeout(timeout_s, settle=True):
            self.wait()
        self.check_errors("sweep")
        return self._measurements(FETCH, count=sweep.points)

    def _measurements(self, query: str, *, count: int) -> list[Measurement]:
        answer = self.query(query)
        try:
            return measurements(answer, count=count)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error
