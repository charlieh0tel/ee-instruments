"""A SCPI digital multimeter: a function, its range and integration time (or
aperture), triggering, and readings.

configure() and configure_trigger() set and verify every setting they are
given.  Commands follow the SENSe and TRIGger subsystems common to SCPI meters
(the Keithley 2015 manual, 2015-900-01, sections 3 and 5).
"""

import math
from enum import StrEnum
from typing import ClassVar

from ee_instruments.scpi import (
    EXACT,
    Numeric,
    ScpiInstrument,
    Setting,
    same_boolean,
    same_keyword,
)

# Ranges and integration times read back rounded.
REL_TOLERANCE = 1e-6
ROUNDED = Numeric(rel_tol=REL_TOLERANCE)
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


def same_function(expected: str, actual: str) -> bool:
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


def function_setting(function: str) -> Setting:
    """Selects a SENSe function, named in SCPI's mixed case."""
    return Setting(
        "function", f":SENS:FUNC '{function}'", ":SENS:FUNC?", function, same_function
    )


class Dmm(ScpiInstrument):
    """A SCPI multimeter."""

    # Upper limits of the trigger and sample counts and the trigger delay; a
    # model narrows them.
    MAX_TRIGGER_COUNT: ClassVar[float] = math.inf
    MAX_SAMPLE_COUNT: ClassVar[float] = math.inf
    MAX_TRIGGER_DELAY_S: ClassVar[float] = math.inf
    # The step the meter rounds a trigger delay to; it reads back rounded.
    TRIGGER_DELAY_RESOLUTION_S: ClassVar[float] = 0.0
    # The autozero state's header.
    AUTOZERO: ClassVar[str] = ":SENS:ZERO:AUTO"

    def function_settings(
        self,
        function: Function,
        range_: float | None = None,
        nplc: float | None = None,
        aperture_s: float | None = None,
    ) -> list[Setting]:
        """The function; then its range (None for auto) and integration time,
        in power-line cycles, or for frequency and period its aperture (gate
        time); None leaves either.  Raises ValueError for a setting the
        function lacks."""
        settings = [function_setting(function.value)]
        prefix = f":SENS:{function.header}"
        if function in COUNTED:
            if range_ is not None or nplc is not None:
                raise ValueError(f"{function}: no range or NPLC.")
            if aperture_s is not None:
                settings.append(
                    Setting.scpi("aperture", f"{prefix}:APER", aperture_s, ROUNDED)
                )
            return settings
        if aperture_s is not None:
            raise ValueError(f"{function}: no aperture.")
        if range_ is None:
            settings.append(
                Setting.scpi("auto range", f"{prefix}:RANG:AUTO", "ON", same_boolean)
            )
        else:
            settings.append(Setting.scpi("range", f"{prefix}:RANG", range_, ROUNDED))
        if nplc is not None:
            settings.append(Setting.scpi("NPLC", f"{prefix}:NPLC", nplc, ROUNDED))
        return settings

    def configure(
        self,
        function: Function,
        range_: float | None = None,
        nplc: float | None = None,
        aperture_s: float | None = None,
    ) -> None:
        self.set_and_verify(self.function_settings(function, range_, nplc, aperture_s))

    def autozero_settings(self, on: bool) -> list[Setting]:
        """Autozero: a zero reading with every reading, or none."""
        state = "ON" if on else "OFF"
        return [Setting.scpi("autozero", self.AUTOZERO, state, same_boolean)]

    def set_autozero(self, on: bool) -> None:
        self.set_and_verify(self.autozero_settings(on))

    def terminals(self) -> Terminals:
        """Raises ValueError for an answer naming neither."""
        answer = self.query(":ROUT:TERM?")
        for terminals in Terminals:
            if same_keyword(terminals.value, answer):
                return terminals
        raise ValueError(f"{self.resource_name}: terminals {answer!r}")

    def trigger_settings(
        self,
        source: TriggerSource = TriggerSource.IMMEDIATE,
        delay_s: float | None = None,
        count: int = 1,
        samples: int = 1,
    ) -> list[Setting]:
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
        settings = [
            Setting.scpi("trigger source", ":TRIG:SOUR", source.value, same_keyword),
            Setting.scpi("trigger count", ":TRIG:COUN", count, EXACT),
            Setting.scpi("sample count", ":SAMP:COUN", samples, EXACT),
            Setting.scpi(
                "auto delay",
                ":TRIG:DEL:AUTO",
                "ON" if delay_s is None else "OFF",
                same_boolean,
            ),
        ]
        if delay_s is not None:
            rounded = Numeric(
                rel_tol=REL_TOLERANCE, abs_tol=self.TRIGGER_DELAY_RESOLUTION_S / 2
            )
            settings.append(Setting.scpi("delay", ":TRIG:DEL", delay_s, rounded))
        return settings

    def configure_trigger(
        self,
        source: TriggerSource = TriggerSource.IMMEDIATE,
        delay_s: float | None = None,
        count: int = 1,
        samples: int = 1,
    ) -> None:
        self.set_and_verify(self.trigger_settings(source, delay_s, count, samples))

    def initiate(self) -> None:
        """Wait for triggers; fetch_values() then returns the readings."""
        self.write(":INIT")

    def trigger(self) -> None:
        """A bus trigger, for TriggerSource.BUS, after initiate().  A meter
        may ignore one sent while it is still measuring (the Keithley 2015
        does)."""
        self.write("*TRG")

    def fetch_values(self) -> list[float]:
        """The readings initiate() took, once all are in; of several
        triggers, a meter may keep the last one's only (the Keithley 2015
        does)."""
        return readings(self.query(":FETC?"))

    def read_values(self) -> list[float]:
        """Initiate and return every reading: the trigger count times the
        sample count.  Not for TriggerSource.BUS: use initiate(), trigger()
        and fetch_values()."""
        return readings(self.query(":READ?"))

    def read_value(self) -> float:
        """One reading, in the function's units."""
        return float(self.query(":READ?"))
