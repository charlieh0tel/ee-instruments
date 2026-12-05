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
and noise and DC, which cannot be burst, cannot be held off.  A burst's
carrier is 10 mHz to 5 MHz, and a sine, square or arbitrary carrier above
1 MHz needs a burst count of at least 2, up to 5 above 4 MHz (user's
guide, "Burst Carrier Frequency", pages 84 and 85).  So set_output(False)
reads the function and frequency, refuses a frequency a burst cannot have
(ValueError, nothing sent), and sets the burst count (BM:NCYC) to the
least the carrier takes; set_output(True) leaves that count.

Frequencies are 100 uHz to each function's maximum (user's guide, "Output
Frequency", page 57).

APPLy ends the burst.  So set_waveform() reads whether the output is held
off, and if it is sends each setting alone in place of APPLy, which leaves
it held: no signal appears.  A setting not valid with the others then
queues -221 and raises ScpiError; a waveform a burst cannot hold raises
ValueError with nothing sent.  A held square wave's output is not at its
offset but at one of its two levels.

Tried on a 33120A (firmware 8.0-5.0-1.0) through an 82357B, by what the
generator read back and by its output on an oscilloscope (MSO-X 4054A,
1 Mohm):

- set_waveform() and waveform() of every function, in volts peak to peak,
  volts RMS and dBm, into 50 ohm and high impedance, with an offset and
  with a square wave's duty cycle of 30%;
- set_output(False) and output() for a sine at 1 kHz, 1.5 MHz (a burst
  count of 2) and 4.5 MHz (5) and for a triangle, then set_output(True);
  the refusals at 10 MHz and for noise;
- on the oscilloscope: a sine, a square wave of 30% duty cycle, a
  triangle with an offset, a ramp and DC each measured as set, 100 Hz to
  15 MHz; 0.5 Vpp set for 50 ohm measured 1.04 Vpp into 1 Mohm; a held
  output was at its offset, 0.2 V, with no signal, and the signal was
  back after set_output(True);
- set_waveform() of a held output, the oscilloscope armed for a signal:
  none for a sine, triangle or ramp, 100 Hz to 4.5 MHz, in volts peak to
  peak and dBm, and the output still held; with APPLy and the burst set
  again the signal showed for 40 to 100 ms;
- set_sync() and sync(), and the SYNC terminal on the oscilloscope
  (50 ohm): on, 0 to 1.8 V at the waveform's frequency, of 50% duty cycle
  for a sine and a triangle, of the square wave's own (30%), and one
  narrow pulse a cycle for the built-in SINC; off, a steady level for a
  sine, triangle, ramp and SINC, and for a square wave the signal as
  when on.  A steady level for noise, DC and a held output;
- `APPL:SIN 20e6,0.1,0` queues -222, "Data out of range; frequency", and
  `VOLT:OFFS 5` at 0.1 Vpp -221, "Settings conflict; offset has been
  adjusted"; each raised as ScpiError.

Not tried: through the gateway; a downloaded arbitrary waveform.
"""

import math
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
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INT,
    Codec,
    Parameter,
    ScpiInstrument,
    keyword,
)

# The address a generator ships at (user's guide 33120-90006), behind the
# bench's gateway.
DEFAULT_RESOURCE = "TCPIP::e5810a::gpib0,10::INSTR"
# What a query of the termination answers for high impedance, at least.
HIGH_IMPEDANCE_OHM = 9.9e37
# Duty cycle limits, percent, and the narrower ones above a frequency.
DUTY_CYCLE_PCT = (20.0, 80.0)
FAST_DUTY_CYCLE_PCT = (40.0, 60.0)
# The duty cycle APPLy sets.
DEFAULT_DUTY_PCT = 50.0
FAST_HZ = 5e6
# The most an offset may be, in amplitudes peak to peak (user's guide,
# VOLTage:OFFSet).
MAX_OFFSET_AMPLITUDES = 2
# What APPLy takes for a value the function ignores.
DEFAULT = "DEF"
# A burst's carrier frequencies, Hz: (least, most).
BURST_CARRIER_HZ = (10e-3, 5e6)
# A sine, square or arbitrary carrier needs one cycle in a burst for each of
# this many Hz, rounded up: 1 to 1 MHz, 2 above it to 2 MHz, up to 5.
BURST_HZ_PER_CYCLE = 1e6
# The carriers whose least burst count is 1 at any frequency they have.
ONE_CYCLE_CARRIERS = frozenset({Function.TRIANGLE, Function.RAMP})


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
# The cycles in a burst.
BURST_COUNT = Parameter(header="BM:NCYC", codec=INT)
BURST_SOURCE = Parameter(header="BM:SOUR", codec=keyword(BurstSource))
TRIGGER_SOURCE = Parameter(header="TRIG:SOUR", codec=keyword(TriggerSource))


def _burst_count(function: Function, frequency_hz: float) -> int:
    """The least burst count a carrier takes.  Raises ValueError for a
    function that cannot be burst or a frequency a burst cannot have."""
    if function in APERIODIC:
        raise ValueError(f"{function}: cannot be held off")
    least, most = BURST_CARRIER_HZ
    if not least <= frequency_hz <= most:
        raise ValueError(
            f"{function} at {frequency_hz} Hz cannot be held off: a burst's"
            f" carrier is from {least} to {most} Hz"
        )
    if function in ONE_CYCLE_CARRIERS:
        return 1
    return max(1, math.ceil(frequency_hz / BURST_HZ_PER_CYCLE))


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
    MIN_FREQUENCY_HZ = 100e-6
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
        """By APPLy, or setting by setting if the output is held off."""
        if self.output():
            self.set(*commands(waveform))
        else:
            self.set(*self._held_commands(waveform))

    def _held_commands(self, waveform: Waveform) -> list[str]:
        """What sets a waveform while a burst holds the output off: APPLy
        would end the burst, so each setting goes alone, and the output
        stays held.  The order is the one in which each is valid with the
        settings from before: toward a higher frequency the function and
        the burst count first, toward a lower one the frequency first; the
        smaller of the old and new offsets while the amplitude changes.
        Raises ValueError, as set_output(False) does, for a waveform a
        burst cannot hold."""
        frequency_hz, amplitude = waveform.frequency_hz, waveform.amplitude
        if frequency_hz is None or amplitude is None:
            raise ValueError(f"{waveform.function}: cannot be held off")
        function = FUNCTION.command(waveform.function)
        frequency = FREQUENCY_HZ.command(frequency_hz)
        count = BURST_COUNT.command(_burst_count(waveform.function, frequency_hz))
        if frequency_hz > self.get(FREQUENCY_HZ):
            carrier = [function, count, frequency]
        else:
            carrier = [frequency, count, function]
        level = [AMPLITUDE.command(amplitude), OFFSET_V.command(waveform.offset_v)]
        offset_before: float = self.get(OFFSET_V)
        if abs(waveform.offset_v) <= abs(offset_before):
            level.reverse()
        if waveform.function is not Function.SQUARE:
            duty_cycle = []
        else:
            duty_cycle = [
                DUTY_CYCLE.command(waveform.duty_cycle_pct or DEFAULT_DUTY_PCT)
            ]
        return [
            LOAD.command(waveform.load),
            UNIT.command(waveform.unit),
            *carrier,
            *level,
            *duty_cycle,
        ]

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
        """Off holds the waveform with a burst of the least count its
        carrier takes, waiting for a bus trigger, the burst enabled last,
        as the user's guide says to; on ends the burst.  Raises ValueError,
        with nothing sent, for turning off a function that cannot be burst
        or a frequency a burst's carrier cannot have."""
        if on:
            self.set(
                BURST.command(False), TRIGGER_SOURCE.command(TriggerSource.IMMEDIATE)
            )
            return
        count = _burst_count(self.get(FUNCTION), self.get(FREQUENCY_HZ))
        self.set(
            BURST_SOURCE.command(BurstSource.INTERNAL),
            BURST_COUNT.command(count),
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
