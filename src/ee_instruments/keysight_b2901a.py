"""Keysight (Agilent) B2901A precision source/measure unit, one channel, by
SCPI.

Commands are from the B2900 Series SCPI command reference, B2910-90030,
edition 8 (third_party/agilent/); the ranges are its tables 2-4 and 2-6
and the data sheet's, 5990-7009EN.  The user's guide is B2910-90010.

`set_source()` checks a `Source`, a voltage with a current limit
(compliance) or a current with a voltage limit, against the ranges below,
then sends the source function, the fixed (not swept) mode, the limit and
the level; it raises `ScpiError` if the SMU queues an error, and nothing is
read back.  `source()` reads what the SMU has.  `set_output()` turns the
output on or off.

`measure()` is a spot measurement (`MEASure?`) of the voltage, the current
and the resistance, in one.  It sets the resistance's manual mode, voltage
over current, then enables the three measurement functions: enabled in
its automatic mode, the resistance would set the source to a current of
its own.

`sweep()` checks a `Sweep`, a linear staircase from a start to a stop
level in a number of points, with a limit, then sets it, triggered by the
SMU's own choice (`TRIGger:SOURce AINT`) once per point, starts it
(`INITiate`), waits for it and returns the measurement at each point.  The
source stays in its sweep mode until `set_source()`, and `measure()`
measures in it.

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
the trigger and arm layers beyond the sweep's, ranges and integration
time, and the B2902A, B2911A and B2912A.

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


# The units of each function's level and limit, for messages: a voltage
# source's limit is a current, a current source's a voltage.
LEVEL_UNIT = {Function.VOLTAGE: "V", Function.CURRENT: "A"}
LIMIT_UNIT = {Function.VOLTAGE: "A", Function.CURRENT: "V"}
# Each function's level, least and most (tables 2-4 and 2-6), in its unit.
LEVEL_RANGE = {
    Function.VOLTAGE: (-210.0, 210.0),
    Function.CURRENT: (-3.03, 3.03),
}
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


def _source_parameters(source: str, sense: str) -> SourceParameters:
    """`source` sourced, `sense` limited: VOLT and CURR, or CURR and VOLT."""
    return SourceParameters(
        level=Parameter(header=f":SOUR:{source}", codec=FLOAT),
        mode=Parameter(header=f":SOUR:{source}:MODE", codec=keyword(SourceMode)),
        start=Parameter(header=f":SOUR:{source}:STAR", codec=FLOAT),
        stop=Parameter(header=f":SOUR:{source}:STOP", codec=FLOAT),
        points=Parameter(header=f":SOUR:{source}:POIN", codec=INT),
        limit=Parameter(header=f":SENS:{sense}:PROT", codec=FLOAT),
    )


# Each function's settings.
PARAMETERS = {
    Function.VOLTAGE: _source_parameters("VOLT", "CURR"),
    Function.CURRENT: _source_parameters("CURR", "VOLT"),
}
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
# and the resistance, in ASCII; the resistance as voltage over current.
# The resistance's manual mode comes first: enabled in its automatic mode,
# it would set the source to a current of its own.
MEASUREMENT_SETUP = (
    ":SENS:RES:MODE MAN",
    ':SENS:FUNC "VOLT","CURR","RES"',
    ":FORM:ELEM:SENS VOLT,CURR,RES",
    ":FORM ASC",
)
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
        self.set(*sweep_commands(sweep), *MEASUREMENT_SETUP)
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
