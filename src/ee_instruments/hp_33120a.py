"""HP/Agilent 33120A 15 MHz function / arbitrary waveform generator, by SCPI.

Commands are from the user's guide, 33120-90006, chapter 4
(third_party/keysight/).

A FunctionGenerator.  set_waveform() checks the waveform against the limits
below, then sends the output termination, the amplitude's unit and one
APPLy command, which sets function, frequency, amplitude and offset together:
set one at a time, a value valid only with the others queues -221,
"Settings conflict".  It raises ScpiError if the generator queues an error;
nothing is read back.  waveform() reads what the generator has.

There is no command for the output itself.  set_output(False) holds it off
with a burst that waits for a bus trigger nobody sends: in triggered burst
mode the generator, waiting, outputs "no signal (zero volts or the dc offset
level)" (user's guide, TRIGger:SOURce).  So an offset stays on the output,
and noise and DC, which cannot be burst, cannot be held off.

Not tried on an instrument.  Not known: whether APPLy leaves the burst, and
so the output, as it was.
"""

from enum import StrEnum

from ee_instruments.function_generator import (
    APERIODIC,
    Function,
    FunctionGenerator,
    Load,
    Unit,
    Waveform,
    WaveformState,
)
from ee_instruments.scpi import BOOL, FLOAT, Codec, Parameter, ScpiInstrument, keyword

# What a query of the termination answers for high impedance, at least.
HIGH_IMPEDANCE_OHM = 9.9e37
# Duty cycle limits, percent, and the narrower ones above a frequency.
DUTY_CYCLE_PCT = (20.0, 80.0)
FAST_DUTY_CYCLE_PCT = (40.0, 60.0)
FAST_HZ = 5e6
# The most an offset may be, in amplitudes peak to peak (user's guide,
# VOLTage:OFFSet).
MAX_OFFSET_AMPLITUDES = 2
# What APPLy takes for a value the function ignores.
DEFAULT = "DEF"


class BurstSource(StrEnum):
    """What makes a burst: a trigger, or the Ext Trig terminal's level."""

    INTERNAL = "INTernal"
    EXTERNAL = "EXTernal"


class TriggerSource(StrEnum):
    """What triggers a burst, as SCPI names it."""

    IMMEDIATE = "IMMediate"
    EXTERNAL = "EXTernal"
    # *TRG.
    BUS = "BUS"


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
BURST = Parameter(header="BM:STAT", codec=BOOL)
BURST_SOURCE = Parameter(header="BM:SOUR", codec=keyword(BurstSource))
TRIGGER_SOURCE = Parameter(header="TRIG:SOUR", codec=keyword(TriggerSource))


def commands(waveform: Waveform) -> list[str]:
    """The termination and unit first: the amplitude is in terms of both.
    APPLy sets a square wave's duty cycle to 50%, so the duty cycle goes
    after it."""
    frequency, amplitude = (
        DEFAULT if value is None else FLOAT.format(value)
        for value in (waveform.frequency_hz, waveform.amplitude)
    )
    apply = f"APPL:{waveform.function} {frequency},{amplitude}"
    sent = [
        LOAD.command(waveform.load),
        UNIT.command(waveform.unit),
        f"{apply},{FLOAT.format(waveform.offset_v)}",
    ]
    if waveform.duty_cycle_pct is not None:
        sent.append(DUTY_CYCLE.command(waveform.duty_cycle_pct))
    return sent


class HP33120A(ScpiInstrument, FunctionGenerator):
    # USER is a built-in waveform's: a longer downloaded one has a lower
    # limit.
    MAX_FREQUENCY_HZ = {
        Function.SINE: 15e6,
        Function.SQUARE: 15e6,
        Function.TRIANGLE: 100e3,
        Function.RAMP: 100e3,
        Function.USER: 5e6,
    }
    MIN_FREQUENCY_HZ = 0.1
    AMPLITUDE_RANGE_VPP = (0.05, 10.0)

    def check_waveform(self, waveform: Waveform) -> None:
        """As FunctionGenerator's, and its duty cycle and offset limits."""
        super().check_waveform(waveform)
        if waveform.duty_cycle_pct is not None and waveform.frequency_hz is not None:
            fast = waveform.frequency_hz > FAST_HZ
            least, most = FAST_DUTY_CYCLE_PCT if fast else DUTY_CYCLE_PCT
            if not least <= waveform.duty_cycle_pct <= most:
                raise ValueError(
                    f"duty cycle {waveform.duty_cycle_pct}% not from {least} to"
                    f" {most} at {waveform.frequency_hz} Hz"
                )
        if (
            waveform.amplitude is not None
            and waveform.unit is Unit.VPP
            and abs(waveform.offset_v) > MAX_OFFSET_AMPLITUDES * waveform.amplitude
        ):
            raise ValueError(
                f"offset {waveform.offset_v} V more than"
                f" {MAX_OFFSET_AMPLITUDES} times {waveform.amplitude} Vpp"
            )

    def _set_waveform(self, waveform: Waveform) -> None:
        self.set(*commands(waveform))

    def waveform(self) -> WaveformState:
        return WaveformState(
            function=self.get(FUNCTION),
            load=self.get(LOAD),
            frequency_hz=self.get(FREQUENCY_HZ),
            amplitude=self.get(AMPLITUDE),
            unit=self.get(UNIT),
            offset_v=self.get(OFFSET_V),
            duty_cycle_pct=self.get(DUTY_CYCLE),
        )

    def set_output(self, on: bool) -> None:
        """Off holds the waveform with a burst waiting for a bus trigger,
        the burst enabled last, as the user's guide says to; on ends the
        burst.  Raises ValueError for turning off a function that cannot be
        burst."""
        if on:
            self.set(
                BURST.command(False), TRIGGER_SOURCE.command(TriggerSource.IMMEDIATE)
            )
            return
        if (function := self.get(FUNCTION)) in APERIODIC:
            raise ValueError(f"{function}: cannot be held off")
        self.set(
            BURST_SOURCE.command(BurstSource.INTERNAL),
            TRIGGER_SOURCE.command(TriggerSource.BUS),
            BURST.command(True),
        )

    def output(self) -> bool:
        """False when a burst waiting for a bus trigger holds the output
        off, as set_output(False) leaves it."""
        held = self.get(BURST) and self.get(TRIGGER_SOURCE) is TriggerSource.BUS
        return not held

    def set_sync(self, on: bool) -> None:
        """The SYNC terminal's output, on or off."""
        self.set(SYNC.command(on))

    def sync(self) -> bool:
        return self.get(SYNC)
