"""A SCPI digital multimeter: a function, its range and integration time (or
aperture), triggering, and readings.

A setter sends its commands and raises `ScpiError` if the meter queues an
error; nothing is read back, so a value the meter rounds or coerces (a range
of 3 V becomes the 10 V range) is taken without complaint.  The getters read
what the meter has.  Commands follow the SENSe and TRIGger subsystems common
to SCPI meters (the Keithley 2015 manual, 2015-900-01, sections 3 and 5).

A reading is waited for as long as the caller says (`timeout_s`), the
class's `TIMEOUT_S` by default.  One that does not come raises `TimeoutError`,
after `recover()`: the measurement is ended by a device clear and a late
answer dropped.
"""

import logging
import math
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, TypeVar

from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INT,
    MS_PER_S,
    Codec,
    Parameter,
    ScpiInstrument,
    keyword,
    same_keyword,
)

logger = logging.getLogger(__name__)

# A parameter's value.
T = TypeVar("T")

# A function's default last node, which a meter may leave out of its answer:
# the 34401A family reads back "VOLT" for VOLTage:DC.
DEFAULT_NODE = ":DC"


class Function(StrEnum):
    """A measurement function, as SCPI names it in mixed case."""

    DC_VOLTS = "VOLTage:DC"
    AC_VOLTS = "VOLTage:AC"
    DC_CURRENT = "CURRent:DC"
    AC_CURRENT = "CURRent:AC"
    RESISTANCE = "RESistance"
    FOUR_WIRE_RESISTANCE = "FRESistance"
    FREQUENCY = "FREQuency"
    PERIOD = "PERiod"

    @property
    def header(self) -> str:
        """Its SENSe header, as `:SENS:<header>:RANG` takes it."""
        return ":".join(
            "".join(c for c in mnemonic if not c.islower())
            for mnemonic in self.value.split(":")
        )


# Functions measured by counting over an aperture, with no range or
# integration time.
COUNTED = {Function.FREQUENCY, Function.PERIOD}


def _same_function(expected: str, actual: str) -> bool:
    """same_keyword, or the answer without the default node."""
    return same_keyword(expected, actual) or (
        expected.endswith(DEFAULT_NODE)
        and same_keyword(expected.removesuffix(DEFAULT_NODE), actual)
    )


class TriggerSource(StrEnum):
    """Where a meter's triggers come from, as SCPI names it."""

    IMMEDIATE = "IMMediate"
    # trigger() (*TRG), after initiate().
    BUS = "BUS"
    # The rear-panel trigger input.
    EXTERNAL = "EXTernal"


class Terminals(StrEnum):
    """The input terminals the front-panel switch selects, as SCPI names
    them."""

    FRONT = "FRONt"
    REAR = "REAR"


def readings(answer: str) -> list[float]:
    """READ? or FETCh?'s comma-separated readings."""
    return [float(reading) for reading in answer.split(",")]


def _quoted(function: Function) -> str:
    return f"'{function.value}'"


def _function(answer: str) -> Function:
    for function in Function:
        if _same_function(function.value, answer):
            return function
    raise ValueError(f"not a Function: {answer!r}")


FUNCTION = Parameter(header=":SENS:FUNC", codec=Codec(_quoted, _function))
TRIGGER_SOURCE = Parameter(header=":TRIG:SOUR", codec=keyword(TriggerSource))
TRIGGER_COUNT = Parameter(header=":TRIG:COUN", codec=INT)
SAMPLE_COUNT = Parameter(header=":SAMP:COUN", codec=INT)
AUTO_DELAY = Parameter(header=":TRIG:DEL:AUTO", codec=BOOL)
TRIGGER_DELAY_S = Parameter(header=":TRIG:DEL", codec=FLOAT)


def _sense(function: Function, node: str, codec: Codec[T]) -> Parameter[T]:
    """A setting of one function: `:SENS:<function>:<node>`."""
    return Parameter(header=f":SENS:{function.header}:{node}", codec=codec)


def _range(function: Function) -> Parameter[float]:
    return _sense(function, "RANG", FLOAT)


def _auto_range(function: Function) -> Parameter[bool]:
    return _sense(function, "RANG:AUTO", BOOL)


def _nplc(function: Function) -> Parameter[float]:
    return _sense(function, "NPLC", FLOAT)


def _aperture(function: Function) -> Parameter[float]:
    return _sense(function, "APER", FLOAT)


@dataclass(frozen=True, kw_only=True)
class TriggerState:
    """Triggering as the meter has it.  The delay is the one in use, the
    meter's own when `auto_delay`."""

    source: TriggerSource
    count: int
    samples: int
    auto_delay: bool
    delay_s: float


class Dmm(ScpiInstrument):
    """A SCPI multimeter."""

    # Upper limits of the trigger and sample counts and the trigger delay; a
    # model narrows them.
    MAX_TRIGGER_COUNT: ClassVar[float] = math.inf
    MAX_SAMPLE_COUNT: ClassVar[float] = math.inf
    MAX_TRIGGER_DELAY_S: ClassVar[float] = math.inf
    # Autozero: a zero reading with every reading, or none.
    AUTOZERO: ClassVar[Parameter[bool]] = Parameter(
        header=":SENS:ZERO:AUTO", codec=BOOL
    )

    def function_commands(
        self,
        function: Function,
        *,
        range_: float | None = None,
        nplc: float | None = None,
        aperture_s: float | None = None,
    ) -> list[str]:
        """The function; then its range (None for auto) and integration time,
        in power-line cycles, or for frequency and period its aperture (gate
        time); None leaves either.  Raises ValueError for a setting the
        function lacks."""
        commands = [FUNCTION.command(function)]
        if function in COUNTED:
            if range_ is not None or nplc is not None:
                raise ValueError(f"{function}: no range or NPLC.")
            if aperture_s is not None:
                commands.append(_aperture(function).command(aperture_s))
            return commands
        if aperture_s is not None:
            raise ValueError(f"{function}: no aperture.")
        if range_ is None:
            commands.append(_auto_range(function).command(True))
        else:
            commands.append(_range(function).command(range_))
        if nplc is not None:
            commands.append(_nplc(function).command(nplc))
        return commands

    def configure(
        self,
        function: Function,
        *,
        range_: float | None = None,
        nplc: float | None = None,
        aperture_s: float | None = None,
    ) -> None:
        self.set(
            *self.function_commands(
                function, range_=range_, nplc=nplc, aperture_s=aperture_s
            )
        )

    def function(self) -> Function:
        """The function selected; raises ValueError for one that is not a
        Function (the Keithley 2015's distortion)."""
        return self.get(FUNCTION)

    def range_(self, function: Function) -> float:
        """A function's range, as the meter rounds it up to one it has."""
        return self.get(_range(function))

    def auto_range(self, function: Function) -> bool:
        return self.get(_auto_range(function))

    def nplc(self, function: Function) -> float:
        """A function's integration time, in power-line cycles."""
        return self.get(_nplc(function))

    def aperture_s(self, function: Function) -> float:
        """The aperture (gate time) of frequency or period."""
        return self.get(_aperture(function))

    def set_autozero(self, on: bool) -> None:
        self.set(self.AUTOZERO.command(on))

    def autozero(self) -> bool:
        return self.get(self.AUTOZERO)

    def terminals(self) -> Terminals:
        """Raises ValueError for an answer naming neither."""
        answer = self.query(":ROUT:TERM?")
        for terminals in Terminals:
            if same_keyword(terminals.value, answer):
                return terminals
        raise ValueError(f"{self.resource_name}: terminals {answer!r}")

    def trigger_commands(
        self,
        *,
        source: TriggerSource = TriggerSource.IMMEDIATE,
        delay_s: float | None = None,
        count: int = 1,
        samples: int = 1,
    ) -> list[str]:
        """`count` triggers from `source`, each taking `samples` readings, each
        after the delay (None for the meter's automatic one).  Raises
        ValueError outside the model's limits."""
        for name, value, most in (
            ("Trigger count", count, self.MAX_TRIGGER_COUNT),
            ("Sample count", samples, self.MAX_SAMPLE_COUNT),
        ):
            if not 1 <= value <= most:
                raise ValueError(f"{name} {value} not from 1 to {most}.")
        if delay_s is not None and not 0 <= delay_s <= self.MAX_TRIGGER_DELAY_S:
            raise ValueError(
                f"Trigger delay {delay_s} s not from 0 to {self.MAX_TRIGGER_DELAY_S}."
            )
        commands = [
            TRIGGER_SOURCE.command(source),
            TRIGGER_COUNT.command(count),
            SAMPLE_COUNT.command(samples),
            AUTO_DELAY.command(delay_s is None),
        ]
        # After auto delay is off.
        if delay_s is not None:
            commands.append(TRIGGER_DELAY_S.command(delay_s))
        return commands

    def configure_trigger(
        self,
        *,
        source: TriggerSource = TriggerSource.IMMEDIATE,
        delay_s: float | None = None,
        count: int = 1,
        samples: int = 1,
    ) -> None:
        self.set(
            *self.trigger_commands(
                source=source, delay_s=delay_s, count=count, samples=samples
            )
        )

    def trigger_state(self) -> TriggerState:
        return TriggerState(
            source=self.get(TRIGGER_SOURCE),
            count=self.get(TRIGGER_COUNT),
            samples=self.get(SAMPLE_COUNT),
            auto_delay=self.get(AUTO_DELAY),
            delay_s=self.get(TRIGGER_DELAY_S),
        )

    def initiate(self) -> None:
        """Wait for triggers; fetch_values() then returns the readings."""
        self.write(":INIT")

    def trigger(self) -> None:
        """A bus trigger, for TriggerSource.BUS, after initiate().  A meter
        may ignore one sent while it is still measuring (the Keithley 2015
        does)."""
        self.write("*TRG")

    def fetch_values(self, *, timeout_s: float | None = None) -> list[float]:
        """The readings initiate() took, once all are in; of several
        triggers, a meter may keep the last one's only (the Keithley 2015
        does).  `timeout_s` and TimeoutError are as read_values() has
        them."""
        return readings(self._measured(":FETC?", timeout_s))

    def read_values(self, *, timeout_s: float | None = None) -> list[float]:
        """Initiate and return every reading: the trigger count times the
        sample count.  Not for TriggerSource.BUS: use initiate(), trigger()
        and fetch_values().

        `timeout_s` is how long to wait for the answer, None for the
        class's TIMEOUT_S: give one that covers the measurement (the
        readings times the integration time, twice that with autozero, and
        the trigger delays).  Raises TimeoutError if the answer does not
        come in time, after recover(), so a late answer is not taken for
        the next query's."""
        return readings(self._measured(":READ?", timeout_s))

    def read_value(self, *, timeout_s: float | None = None) -> float:
        """One reading, in the function's units; `timeout_s` and
        TimeoutError are as read_values() has them."""
        return float(self._measured(":READ?", timeout_s))

    def _measured(self, query: str, timeout_s: float | None) -> str:
        """A measurement query's answer, waited for `timeout_s` (None: the
        class's TIMEOUT_S); the resource's timeout is then as it was."""
        if timeout_s is not None and not timeout_s > 0:
            raise ValueError(f"Timeout {timeout_s} s not above 0.")
        resource = self._resource()
        saved = resource.timeout
        resource.timeout = (self.TIMEOUT_S if timeout_s is None else timeout_s) * (
            MS_PER_S
        )
        try:
            try:
                return self.query(query)
            finally:
                resource.timeout = saved
        except TimeoutError:
            self.recover()
            raise

    def recover(self) -> None:
        """After a query timed out: end the pending operation and the
        measurement (settle(), a device clear), drop any late answer, and
        read the errors the timeout left."""
        self.settle()
        for stale in self.flush():
            logger.warning("%s: dropped late reply %r", self.resource_name, stale)
        self.clear_errors()
