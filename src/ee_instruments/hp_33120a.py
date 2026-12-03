"""HP/Agilent 33120A 15 MHz function / arbitrary waveform generator, by SCPI.

Commands are from the user's guide, 33120-90006, chapter 4
(third_party/keysight/).

set_output() sends the output termination, the amplitude's unit and one
APPLy command, which sets function, frequency, amplitude and offset together:
set one at a time, a value valid only with the others queues -221,
"Settings conflict".  It raises ScpiError if the generator queues an error;
nothing is read back.  output() reads what the generator has.

The output is always on: there is no command to turn it off.

Not tried on an instrument.
"""

from dataclasses import dataclass
from enum import StrEnum

from ee_instruments.scpi import BOOL, FLOAT, Codec, Parameter, ScpiInstrument, keyword

# What a query of the termination answers for high impedance, at least.
HIGH_IMPEDANCE_OHM = 9.9e37
# Amplitude limits, volts peak to peak into 50 ohm; twice these into high
# impedance.
MIN_AMPLITUDE_VPP = 0.05
MAX_AMPLITUDE_VPP = 10.0
# The lowest frequency of every function that has one, Hz.
MIN_FREQUENCY_HZ = 0.1
# Duty cycle limits, percent, and the narrower ones above a frequency.
DUTY_CYCLE_PCT = (20.0, 80.0)
FAST_DUTY_CYCLE_PCT = (40.0, 60.0)
FAST_HZ = 5e6
# What APPLy takes for a value the function ignores.
DEFAULT = "DEF"


class Function(StrEnum):
    """An output function, as SCPI names it."""

    SINE = "SINusoid"
    SQUARE = "SQUare"
    TRIANGLE = "TRIangle"
    RAMP = "RAMP"
    NOISE = "NOISe"
    # A level, set by the offset.
    DC = "DC"
    # The arbitrary waveform selected.
    USER = "USER"


# Each function's highest frequency, Hz; noise and DC have no frequency.
# USER is a built-in waveform's: a longer downloaded one has a lower limit.
MAX_FREQUENCY_HZ = {
    Function.SINE: 15e6,
    Function.SQUARE: 15e6,
    Function.TRIANGLE: 100e3,
    Function.RAMP: 100e3,
    Function.USER: 5e6,
}


class Unit(StrEnum):
    """What an amplitude is in, as SCPI names it."""

    VPP = "VPP"
    VRMS = "VRMS"
    DBM = "DBM"


class Load(StrEnum):
    """The termination the amplitude and offset are for, as the command
    takes it; the output's own impedance is always 50 ohm."""

    FIFTY = "50"
    HIGH_IMPEDANCE = "INFinity"

    @property
    def factor(self) -> int:
        """How many times the level into 50 ohm the load sees."""
        return 2 if self is Load.HIGH_IMPEDANCE else 1


def _parse_load(answer: str) -> Load:
    """The query answers 50 or 9.9E+37."""
    ohms = float(answer)
    if ohms == float(Load.FIFTY.value):
        return Load.FIFTY
    if ohms >= HIGH_IMPEDANCE_OHM:
        return Load.HIGH_IMPEDANCE
    raise ValueError(f"not a Load: {answer!r}")


FUNCTION = Parameter(header="FUNC:SHAP", codec=keyword(Function))
FREQUENCY_HZ = Parameter(header="FREQ", codec=FLOAT)
# In the unit selected.
AMPLITUDE = Parameter(header="VOLT", codec=FLOAT)
UNIT = Parameter(header="VOLT:UNIT", codec=keyword(Unit))
OFFSET_V = Parameter(header="VOLT:OFFS", codec=FLOAT)
# A square wave's time high, percent of the period.
DUTY_CYCLE = Parameter(header="PULS:DCYC", codec=FLOAT)
LOAD = Parameter(header="OUTP:LOAD", codec=Codec(str, _parse_load))
# The SYNC terminal's output.
SYNC = Parameter(header="OUTP:SYNC", codec=BOOL)


@dataclass(frozen=True, kw_only=True)
class Output:
    """A waveform to output, into `load`.  Raises ValueError for what the
    function lacks or the generator does not take; an amplitude in volts RMS
    or dBm is left to the generator to check."""

    function: Function
    load: Load
    # None for noise and DC, which have none.
    frequency_hz: float | None = None
    # In `unit`; None for DC, whose level is the offset.
    amplitude: float | None = None
    unit: Unit = Unit.VPP
    offset_v: float = 0.0
    # A square wave's; None is 50.
    duty_cycle_pct: float | None = None

    def __post_init__(self) -> None:
        self._check_frequency()
        self._check_levels()
        self._check_duty_cycle()

    def _check_frequency(self) -> None:
        highest = MAX_FREQUENCY_HZ.get(self.function)
        if highest is None:
            if self.frequency_hz is not None:
                raise ValueError(f"{self.function}: no frequency")
        elif self.frequency_hz is None:
            raise ValueError(f"{self.function}: needs a frequency")
        elif not MIN_FREQUENCY_HZ <= self.frequency_hz <= highest:
            raise ValueError(
                f"{self.function}: frequency {self.frequency_hz} Hz not from"
                f" {MIN_FREQUENCY_HZ} to {highest}"
            )

    def _check_levels(self) -> None:
        most_vpp = MAX_AMPLITUDE_VPP * self.load.factor
        if self.function is Function.DC:
            if self.amplitude is not None:
                raise ValueError(f"{self.function}: no amplitude; set the offset")
            if abs(self.offset_v) > most_vpp / 2:
                raise ValueError(f"level {self.offset_v} V beyond {most_vpp / 2} V")
            return
        if self.amplitude is None:
            raise ValueError(f"{self.function}: needs an amplitude")
        if self.unit is not Unit.VPP:
            return
        least_vpp = MIN_AMPLITUDE_VPP * self.load.factor
        if not least_vpp <= self.amplitude <= most_vpp:
            raise ValueError(
                f"amplitude {self.amplitude} Vpp not from {least_vpp} to {most_vpp}"
            )
        # User's guide, VOLTage:OFFSet: the peak within the range, and the
        # offset no more than twice the amplitude.
        offset = abs(self.offset_v)
        if offset + self.amplitude / 2 > most_vpp / 2 or offset > 2 * self.amplitude:
            raise ValueError(
                f"offset {self.offset_v} V too large for {self.amplitude} Vpp"
            )

    def _check_duty_cycle(self) -> None:
        if self.duty_cycle_pct is None:
            return
        if self.function is not Function.SQUARE or self.frequency_hz is None:
            raise ValueError(f"{self.function}: no duty cycle")
        fast = self.frequency_hz > FAST_HZ
        least, most = FAST_DUTY_CYCLE_PCT if fast else DUTY_CYCLE_PCT
        if not least <= self.duty_cycle_pct <= most:
            raise ValueError(
                f"duty cycle {self.duty_cycle_pct}% not from {least} to {most}"
                f" at {self.frequency_hz} Hz"
            )

    def commands(self) -> list[str]:
        """The termination and unit first: the amplitude is in terms of
        both.  APPLy sets a square wave's duty cycle to 50%, so the duty
        cycle goes after it."""
        frequency, amplitude = (
            DEFAULT if value is None else FLOAT.format(value)
            for value in (self.frequency_hz, self.amplitude)
        )
        apply = f"APPL:{self.function} {frequency},{amplitude}"
        commands = [
            LOAD.command(self.load),
            UNIT.command(self.unit),
            f"{apply},{FLOAT.format(self.offset_v)}",
        ]
        if self.duty_cycle_pct is not None:
            commands.append(DUTY_CYCLE.command(self.duty_cycle_pct))
        return commands


@dataclass(frozen=True, kw_only=True)
class OutputState:
    """The output as the generator has it.  The frequency, amplitude and
    duty cycle are what it holds even for a function that ignores them."""

    function: Function
    load: Load
    frequency_hz: float
    # In `unit`.
    amplitude: float
    unit: Unit
    offset_v: float
    duty_cycle_pct: float


class HP33120A(ScpiInstrument):
    def set_output(self, output: Output) -> None:
        self.set(*output.commands())

    def output(self) -> OutputState:
        return OutputState(
            function=self.get(FUNCTION),
            load=self.get(LOAD),
            frequency_hz=self.get(FREQUENCY_HZ),
            amplitude=self.get(AMPLITUDE),
            unit=self.get(UNIT),
            offset_v=self.get(OFFSET_V),
            duty_cycle_pct=self.get(DUTY_CYCLE),
        )

    def set_sync(self, on: bool) -> None:
        """The SYNC terminal's output, on or off."""
        self.set(SYNC.command(on))

    def sync(self) -> bool:
        return self.get(SYNC)
