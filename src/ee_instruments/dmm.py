"""A SCPI digital multimeter: a function, its range and integration time (or
aperture), and readings.

configure() sets and verifies every setting it is given.  Commands follow the
SENSe subsystem common to SCPI meters (the Keithley 2015 manual, 2015-900-01,
section 3).
"""

from enum import StrEnum

from ee_instruments.scpi import (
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


def function_setting(function: str) -> Setting:
    """Selects a SENSe function, named in SCPI's mixed case."""
    return Setting(
        "function", f":SENS:FUNC '{function}'", ":SENS:FUNC?", function, same_function
    )


class Dmm(ScpiInstrument):
    """A SCPI multimeter."""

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

    def read_value(self) -> float:
        """One reading, in the function's units."""
        return float(self.query(":READ?"))
