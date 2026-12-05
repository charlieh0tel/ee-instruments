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

download_arbitrary() puts one cycle of a waveform, 8 to 16000 points from
-1 to +1, in volatile memory as DAC codes in a binary block (DATA:DAC
VOLATILE; user's guide, "Arbitrary Waveform Commands").  The amplitude set
is that of a waveform whose points reach -1 and +1.  select_arbitrary()
names the waveform Function.USER makes: a built-in one (SINC, NEG_RAMP,
EXP_RISE, EXP_FALL, CARDIAC), a stored one or VOLATILE.
store_arbitrary() copies the waveform in volatile memory to one of four
places in non-volatile memory, under a name, replacing a stored one of
that name without asking (DATA:COPY); delete_arbitrary() deletes one
(DATA:DELete).  A waveform of
more than 8192 points has a lower maximum frequency than
MAX_FREQUENCY_HZ gives, 2.5 MHz, and 200 kHz from 12288 points (user's
guide, page 57): it is left to the generator, which queues -221, sets the
most it takes and so raises ScpiError.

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
  sine, triangle, ramp and SINC.  A steady level for noise, DC and a
  held output;
- for a square wave the SYNC signal stays with OUTP:SYNC OFF, which
  reads back off: at 100 Hz, 1 kHz, 1 MHz and 10 MHz, turned off before
  or after the square wave was selected, by APPLy or FUNC:SHAP, and
  after *RST; it stops when another function is selected.  The same
  through an 82357A;
- download_arbitrary() of 8, 100, 12000 and 16000 points (0.3, 0.4, 5.7
  and 7.5 s), with VOLATILE selected and output: a pulse of 25% at 2 Vpp
  measured 25% and 2.1 Vpp, the next download replaced it on the output,
  and points of -0.5 and +0.5 made half the amplitude.  While the output
  was held, no signal: it sat at the level of the first point;
- 16000 points at 1 MHz queued -221, "Settings conflict; frequency has
  been adjusted", and left 200 kHz; 12000 points took 2.5 MHz and not
  3 MHz;
- select_arbitrary() of SINC and VOLATILE, arbitrary() and
  arbitrary_names(); a name not in memory queues +785, "Specified arb
  waveform does not exist"; a download of 7 points sent raw queues +790
  and empties volatile memory;
- `APPL:SIN 20e6,0.1,0` queues -222, "Data out of range; frequency", and
  `VOLT:OFFS 5` at 0.1 Vpp -221, "Settings conflict; offset has been
  adjusted"; each raised as ScpiError.

- through an 82357A: store_arbitrary() under two names, the second
  store under a name replacing the first (100 points, then 16000);
  arbitrary_names() listed each and four places were free again after
  delete_arbitrary() of both.  A store takes up to 2.4 s.  With nothing
  in volatile memory a store queues +780, "VOLATILE arb waveform has
  not been loaded"; deleting the waveform selected, though the function
  was a sine, +787, "Cannot delete the currently selected arb
  waveform"; deleting a name not in memory, +785.

Not tried: through the gateway.
"""

import math
import re
import struct
from collections.abc import Sequence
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


# The fewest and the most points of an arbitrary waveform (user's guide,
# DATA:DAC VOLATILE).
ARBITRARY_POINTS = (8, 16000)
# The DAC code of a point at +1.
DAC_PEAK = 2047
# The name of the waveform in volatile memory, which has no short form.
VOLATILE = "VOLATILE"
# A waveform's name: a letter, then letters, digits and underscores, eight
# characters at most (user's guide, FUNCtion:USER).
ARBITRARY_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,7}")
# The built-in waveforms, which cannot be stored over or deleted.
BUILT_IN = frozenset({"SINC", "NEG_RAMP", "EXP_RISE", "EXP_FALL", "CARDIAC"})
# The most significant byte of each point first, as arbitrary_message()
# packs them.
BYTE_ORDER = "FORM:BORD NORM"
# What ends a message of bytes.
TERMINATION = b"\n"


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
# The arbitrary waveform Function.USER makes: a name.
ARBITRARY = Parameter(header="FUNC:USER", codec=Codec(str, str))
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


def arbitrary_message(points: Sequence[float]) -> bytes:
    """What downloads `points`, each from -1 to +1, the waveform's peaks,
    to volatile memory: DAC codes, two bytes a point, in a definite-length
    block.  Raises ValueError for too few or too many points and for a
    point beyond a peak."""
    least, most = ARBITRARY_POINTS
    if not least <= len(points) <= most:
        raise ValueError(f"{len(points)} points: not from {least} to {most}")
    for index, point in enumerate(points):
        if not -1.0 <= point <= 1.0:
            raise ValueError(f"point {index} is {point}: not from -1 to +1")
    data = struct.pack(f">{len(points)}h", *(round(p * DAC_PEAK) for p in points))
    size = str(len(data))
    header = f"DATA:DAC {VOLATILE}, #{len(size)}{size}"
    return header.encode("ascii") + data + TERMINATION


def _name(name: str) -> str:
    """A waveform's name, in the capitals the generator keeps it in.
    Raises ValueError for what cannot be one."""
    if ARBITRARY_NAME.fullmatch(name) is None:
        raise ValueError(f"not a waveform's name: {name!r}")
    return name.upper()


def _parse_names(answer: str) -> list[str]:
    """`"SINC","NEG_RAMP","VOLATILE"`, as DATA:CATalog? answers."""
    return [name.strip().strip('"') for name in answer.split(",")]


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
        """The SYNC terminal's output, on or off.  Off, a square wave's
        SYNC signal stays all the same (see "Tried")."""
        self.set(SYNC.command(on))

    def sync(self) -> bool:
        return self.get(SYNC)

    def download_arbitrary(self, points: Sequence[float]) -> None:
        """Put a waveform in volatile memory, in place of the one there:
        `points`, each from -1 to +1, are one cycle.  It is output if
        VOLATILE is the waveform selected and the function is USER.
        Raises ValueError, with nothing sent, for what arbitrary_message()
        refuses."""
        message = arbitrary_message(points)
        self.write(BYTE_ORDER)
        self.write_bytes(message)
        self.wait()
        self.check_errors("waveform refused")

    def select_arbitrary(self, name: str) -> None:
        """The waveform Function.USER makes: a built-in one, a stored one
        or VOLATILE.  Raises ValueError for what cannot be a name."""
        self.set(ARBITRARY.command(_name(name)))

    def arbitrary(self) -> str:
        """The name of the waveform Function.USER makes."""
        return self.get(ARBITRARY)

    def arbitrary_names(self) -> list[str]:
        """The built-in waveforms, VOLATILE if one is downloaded, and the
        stored ones."""
        return _parse_names(self.query("DATA:CAT?"))

    def store_arbitrary(self, name: str) -> None:
        """Copy the waveform in volatile memory to non-volatile memory as
        `name`, in place of a stored one of that name; four can be stored.
        Raises ValueError, with nothing sent, for VOLATILE, a built-in
        waveform's name and what cannot be a name."""
        name = _name(name)
        if name == VOLATILE or name in BUILT_IN:
            raise ValueError(f"{name}: not a name to store a waveform as")
        self.set(f"DATA:COPY {name}")

    def delete_arbitrary(self, name: str) -> None:
        """Delete a stored waveform, or the one in volatile memory; the
        generator refuses the one selected, output or not.  Raises ValueError, with
        nothing sent, for a built-in waveform's name and what cannot be a
        name."""
        name = _name(name)
        if name in BUILT_IN:
            raise ValueError(f"{name}: a built-in waveform")
        self.set(f"DATA:DEL {name}")
