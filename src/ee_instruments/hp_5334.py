"""HP 5334A and 5334B universal counters, 100 MHz, by HP-IB program codes.

Written from the manual, then tried on a 5334B; "Tried" below says what.

Codes are from the operating and programming manual, 05334-90028
(third_party/hp/), section III, "Remote Programming via HP-IB" (paragraphs
3-260 to 3-361): Table 3-12 lists the codes, Table 3-13 what each function
presets and refuses, paragraph 3-333 the output formats.  The counter does
not speak SCPI.  A code is two letters, and a number where it takes one
(`FN5`, `AT+1.50`, `GA0.300`); there are no queries of settings.  Each code
goes in a message of its own, ended CR LF, as the manual's HP-85 examples
end theirs.

It stands apart from `tic.TimeIntervalCounter`, which is SCPI throughout
(`INP`, `ROSC`, `READ?`, `*RST`) and reads its settings back; the 5334 has
no setting to read back, its timebase is a rear-panel switch and only its
input A has a filter.  It shares `tic`'s Slope, Coupling and Attenuation,
and read_ti() answers as `tic`'s does: seconds, or None.

configure() checks a Setup against the limits below and Table 3-13, then
sends the function first, since selecting one presets the gate, the arming
and the math (and for some the triggering), then the inputs, the gate and
the arming, then a restart (`RE`; not in a totalize), which drops the
measurement begun with the settings from before.  set_inputs(),
set_gate() and set_arming() send one group
alone; they check ranges only, not knowing the function, and the counter
refuses what the function disallows.  A setter then reads the status
byte by a serial poll and, if it has the error or the failure bit, asks
for the error (`TE`) and raises InstrumentError.  `TE` is not asked
otherwise: it and `ID` restart the measurement, and in a totalize every
code but the function's own zeroes the count.  So configure() sends a
totalize function alone unless inputs, a gate or arming are given:
TOTALIZE_STOP alone holds the count, TOTALIZE_START alone resumes it.

In an error state the counter ignores every code but `IN`, `TE` and `ID`
until a device clear, `IN` or the RESET/LOCAL key (3-354).  So errors()
sends a device clear after reading one.  Errors 5.0X to 5.2 and the
failures, 6.0 to 9.4, are cleared only by the RESET/LOCAL key: they are
reported at every setter until it is pressed.

A device clear aborts the measurement, starts a new one and clears errors
1.0 to 4.4 (3-276, 3-291); the manual lists no setting it changes.  So
open() sends one, and the setup made at the front panel stays.  Every
open, and so every run of the command, thereby aborts the measurement in
progress, however long its gate, and zeroes a totalize count: a count
started by one run of the command cannot be read by the next.  Before
the device clear, open() asks for the error (`TE`), if the status byte
says there is one, and keeps it, described, as `error_at_open`.  open()
does not
read stale output: the counter measures continuously and sends its next
measurement whenever it is read.

reading() reads the next measurement, with a bound, and parses the 19
characters of 3-334: a letter for the kind, then a number.  An overflow is
kind `O`.  After a TimeoutError a device clear has been sent.  The counter
is not held between readings unless set_hold(True) (`WA1`): it measures
on, and a read gets the measurement that completes next (example 5 B).
levels() and peaks() select the read-levels functions, and leave the
counter in them.

For 1 PPS from input A to input B: function TIME_INTERVAL, auto trigger
off (it needs 100 Hz, Table 1-1), levels given.  The gate time is then the
time between measurements (3-67), 0.3 s after `IN`.

The command, `hp_5334`, does each of these from the shell; `--help` lists
its verbs.

Not here: the high speed output (`HS`, eight binary bytes a measurement),
the calibration data it needs (`TC`), the service request mask (`SM`), and
CIIL, the 5334B Option 700's other language.

The 5334B differs from the 5334A (Table 1-2, and where noted):

- no setup memory: `MS` and `MR` are not valid (3-319), store() and
  recall() raise;
- no DVM (Options 020 and 050 are the 5334A's), so no function VOLTAGE;
- no front-panel entry of the internal trigger levels (dACS); the
  verification program (Table 4-4, checkpoint 6) sends `TR1`, `AT` and
  `BT` to both models, as here;
- its address is a rear-panel switch, the 5334A's is entered at the front
  panel and kept by a battery (3-282, 3-284); talk only is address 31, the
  5334A's 50 (Table 1-1);
- no gate output, no adjustment of the arm input's level (fixed at 1.5 V,
  the 5334A's is -4 to +4 V), no outside adjustment of the Option 010 oven;
- its channel C (Option 030) takes 5 V rms and +/-50 V dc and has no
  sensitivity control, fuse or probe power; the 5334A's takes less
  (Table 1-1);
- Option 700 (MATE): it may power up in CIIL, by a jumper; `GAL` selects
  these codes and `CIIL` the other language (3-361).

Tried on a 5334B without Option 030 (rear-panel address 10) through an
82357A, a 53132A at address 3 on the same bus, with 1 PPS on input A and
nothing on input B:

- a write puts the counter in remote: the status byte has the local bit
  before the first write and not after;
- CR LF ends a code, one that takes a number too; an answer and a
  measurement end CR LF, and are read to the LF;
- `ID` answers "HP5334B"; `TE` answers "0.0", and "4.0", "4.3" and "1.0"
  after an unknown code, `GA200` and math in a totalize;
- a code is done when its write returns, about 40 ms, and the first
  serial poll after a refused one has the error bit.  In an error the
  counter sends no measurement.  A device clear ends it and changes no
  setting: the levels set by one run of the command were read by the
  next;
- `TE` and `ID` restart the measurement.  In a totalize they, `GS0`,
  `GV0`, `XA2` and `XO2` each zero the count, counting or stopped; a
  serial poll does not.  `FN8` alone holds the count and `FN9` alone
  resumes it;
- the number `AT` and `BT` take is the level at x1: at x10 the level at
  the connector is ten times it (`AT+0.50` reads back 5.0 V, `AT+5.10`
  51 V).  levels() reads the level at the connector;
- `AT`, `BT`, `TR1` and `TR1`, `AT`, `BT` set the same levels;
- configure() of FREQUENCY_A, PERIOD_A, TIME_INTERVAL (common) and both
  totalizes, with `SE0`, `AU0`, `GS0` and `GV0`, no error; the reading
  after each was made with the setup;
- with no signal a read times out and no error is set (FREQUENCY_B;
  RISE_FALL_TIME_A at 1 PPS).  FREQUENCY_C without Option 030 is the
  same: no error, and no reading;
- RATIO with common inputs reads 1;
- TIME_INTERVAL with common inputs, input A rising and input B falling,
  reads the pulse's width, 0.4 us; TIME_INTERVAL_DELAY, the same inputs
  and a delay of 1 ms or 0.5 s, reads 1 s more: the falling edge of the
  next pulse;
- PULSE_WIDTH_A at 1 PPS, which is below auto trigger's 100 Hz, sends a
  reading and sets no error; the reading was not the pulse's width;
- a single cycle: one reading at configure() and one at each restart(),
  and a read after it times out;
- the average of 100 with a gate of 0.1 s at 1 PPS sent its first
  reading after 200 s, with one more digit;
- external arming of the start or of the stop, nothing at the ARM input:
  no reading, and no error;
- AC coupling, the low-pass filter and 50 ohm of input A: PERIOD_A reads
  as without them, 50 ohm at levels of 1.0 and 0.5 V;
- a totalize sends `t` while counting, and `T` once when stopped, then
  nothing;
- after `IN` the 1 PPS, below auto trigger's 100 Hz, reads about 10 MHz;
- set_hold(), set_math() (a reading of 1 with normalize 2 and offset 1
  is 1.5), levels(), peaks(), status(), and each verb of the command but
  `store` and `recall`.

Tried on the same 5334B through an E5810A gateway (firmware A.01.10), a
53132A at address 3 on its bus: open(), identity(), status(), errors(),
configure() of PERIOD_A, FREQUENCY_A, TIME_INTERVAL and both totalizes,
reading(), read_ti() and levels() answered as through the 82357A.  A code
takes about 0.15 s, so configure() about 2 s.  A read with no signal
raised TimeoutError after 10 s, asked for 3 and 4 s, and the next
configure() and reading() worked.  `*IDN?` sent to the counter leaves
error 4.2.

With 10 MHz, +3.0 to -2.8 V, on input B as well (through the gateway):

- peaks() of input B read those peaks; FREQUENCY_B read 9999999.91 Hz
  with auto trigger and with a level of 0 V, DC and AC coupled, at 50 ohm,
  and in 0.2 s with a gate of 0.1 s;
- with auto trigger at 10 MHz levels() read 25.4 V for input B;
- RATIO, input A's 1 PPS to input B's 10 MHz, read 0 with a gate of 2 s
  and 9E-08 with one of 10 s: the counter sends one digit;
- TIME_INTERVAL from input A to input B read 37 to 39 ns, and
  TIME_INTERVAL_DELAY with a delay of 1 ms read 1.097 and 1.106 ms.

Not tried: a 5334A, and so VOLTAGE, store() and recall(); PULSE_WIDTH_A
and RISE_FALL_TIME_A at 100 Hz or more; arming with a signal at the ARM
input; an error of 5.0 or above.  The manual does not say, and it is not
tried, that `XA2` and `XO2` are taken in VOLTAGE, TRIGGER_LEVELS, PEAKS_A
and PEAKS_B, where Table 3-13 disallows the other states: configure()
sends neither there.
"""

import argparse
import dataclasses
import logging
import re
import sys
from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import ClassVar, Self, TypeVar

from ee_instruments.scpi import MS_PER_S, MessageInstrument, resource_manager
from ee_instruments.tic import Attenuation, Coupling, Slope

logger = logging.getLogger(__name__)

# The address a counter ships at (3-281), behind the bench's gateway.
DEFAULT_RESOURCE = "TCPIP::e5810a::gpib0,3::INSTR"
# What ends a message sent, as an HP-85's OUTPUT ends it, and a message read
# (3-338).
WRITE_TERMINATION = "\r\n"
READ_TERMINATION = "\n"

# Table 3-12, "Misc and special function".
INITIALIZE = "IN"
RESTART = "RE"
IDENTITY = "ID"
ERROR = "TE"
# What TE answers when there is no error (Table 3-3).
NO_ERROR = "0.0"
# A device clear clears the errors below this (3-354).
FIRST_KEPT_ERROR = 5.0
# The first number in TE's answer: one digit before the point, as every
# error of Tables 3-3 and 3-4 has.
ERROR_NUMBER = re.compile(r"(?<![\d.])\d(\.\d+)?(?![\d.])")
# Each error and failure the counter displays (Tables 3-3 and 3-4, and the
# manual changes of June 1989 for 9.4); 5.0X and 5.1X are by their first
# three characters.
ERRORS = {
    "1.0": "parameter disallowed in present mode",
    "1.1": "attenuators controlled by AUTO TRIG",
    "1.2": "50-ohm B, AC B settings preset by COM A",
    "1.3": "slope B set by slope A in rise/fall mode",
    "1.4": "parameter disallowed in high speed mode",
    "1.5": "calibration data unaccessible in present mode",
    "2.0": "invalid key entry",
    "2.1": "data outside valid range",
    "2.2": "data exceeds maximum resolution",
    "2.3": "mantissa digit buffer full",
    "2.4": "decimal point previously entered",
    "3.0": "multiple key closures",
    "4.0": "mnemonic not recognizable",
    "4.1": "numeric syntax error",
    "4.2": "alpha character expected",
    "4.3": "data exceeds valid range",
    "4.4": "attention (ATN) asserted in talk-only mode",
    "5.0": "store instrument setup operation failed",
    "5.1": "recall instrument setup operation failed",
    "5.2": "HP-IB address cannot be recalled at power-up; address defaults to 03",
    "6.0": "internal ROM (U19) failure",
    "6.1": "internal RAM (U19) failure",
    "7.0": "internal ROM (U29) or RAM (U29) failure",
    "7.1": "MRC (U20) register problem",
    "7.2": "(U29) I/O port 5 failure",
    "7.3": "(U29) I/O port 1 failure",
    "7.4": "(U29) I/O port 0 failure",
    "7.5": "(U29) I/O port 4 failure",
    "8.0": "ROM (U17) failure",
    "8.1": "RAM (U17) failure",
    "9.0": "executive processor (U19) not responding",
    "9.1": "measurement processor (U29) not responding",
    "9.2": "HP-IB processor (U17) not responding",
    "9.3": "exec/meas CPU data communications failure",
    "9.4": "inter-processor handshake failure",
}
# What follows the description of an error a device clear does not clear.
KEPT = "cleared only by the RESET/LOCAL key"

# How far from a whole number of steps a value may be, in steps, and still
# be on a step: the error of a decimal fraction held in binary.
STEP_TOLERANCE = 1e-6

# The status byte's bits (Table 3-11).
DATA_READY = 1
ERROR_BIT = 4
FAILURE = 8
LOCAL = 16
NO_OSCILLATOR = 32
SERVICE_REQUEST = 64

# A member of an enumeration, for choice().
M = TypeVar("M", bound=Enum)


class Function(StrEnum):
    """A measurement function, named as the command names it."""

    FREQUENCY_A = "frequency-a"
    FREQUENCY_B = "frequency-b"
    # Option 030.
    FREQUENCY_C = "frequency-c"
    PERIOD_A = "period-a"
    # From input A to input B.
    TIME_INTERVAL = "time-interval"
    # The same, input B ignored for the gate time after input A.
    TIME_INTERVAL_DELAY = "time-interval-delay"
    RATIO = "ratio"
    # Stop and hold the count of input A; start or resume it.
    TOTALIZE_STOP = "totalize-stop"
    TOTALIZE_START = "totalize-start"
    PULSE_WIDTH_A = "pulse-width-a"
    RISE_FALL_TIME_A = "rise-fall-time-a"
    # The DVM: the 5334A's Option 020.
    VOLTAGE = "voltage"
    TRIGGER_LEVELS = "trigger-levels"
    PEAKS_A = "peaks-a"
    PEAKS_B = "peaks-b"


# Each function's number after `FN` (Table 3-12).
FUNCTION_NUMBERS = {function: n for n, function in enumerate(Function, start=1)}

# What Table 3-13 disallows, by function.  Auto trigger off:
AUTO_TRIGGER_ONLY = frozenset(
    {
        Function.PULSE_WIDTH_A,
        Function.RISE_FALL_TIME_A,
        Function.PEAKS_A,
        Function.PEAKS_B,
    }
)
# Auto trigger on.
NO_AUTO_TRIGGER = frozenset(
    {
        Function.FREQUENCY_C,
        Function.TOTALIZE_STOP,
        Function.TOTALIZE_START,
        Function.VOLTAGE,
        Function.TRIGGER_LEVELS,
    }
)
# Separate inputs and the filter; input B's slope follows input A's.
COMMON_ONLY = frozenset({Function.RISE_FALL_TIME_A})
_TOTALIZE = frozenset({Function.TOTALIZE_STOP, Function.TOTALIZE_START})
_LEVELS = frozenset({Function.TRIGGER_LEVELS, Function.PEAKS_A, Function.PEAKS_B})
# A gate time, and the 100-gate average.
NO_GATE_TIME = _TOTALIZE | _LEVELS | {Function.VOLTAGE}
# Single cycle.
NO_SINGLE_CYCLE = _TOTALIZE | {Function.VOLTAGE}
# External arming, and `XA2` and `XO2`, which turn it off.
NO_ARMING = _LEVELS | {Function.VOLTAGE}


@dataclass(frozen=True, kw_only=True)
class Channel:
    """Input A or B.  `level_v` is the number `AT` or `BT` takes, used
    when auto trigger is off; `attenuation` likewise.  At x10 the trigger
    level at the connector is ten times `level_v`."""

    level_v: float = 0.0
    slope: Slope = Slope.POSITIVE
    coupling: Coupling = Coupling.DC
    impedance_ohm: float = 1e6
    attenuation: Attenuation = Attenuation.X1


@dataclass(frozen=True, kw_only=True)
class Inputs:
    """Both inputs.  With `auto_trigger` the counter sets the levels and
    the attenuation itself, from a signal of 100 Hz or more.  With `common`
    input A's signal goes to both, input B's connector is disconnected and
    input B's coupling and impedance are input A's.  The 100 kHz low-pass
    filter is input A's alone."""

    a: Channel = Channel()
    b: Channel = Channel()
    auto_trigger: bool = False
    common: bool = False
    low_pass_a: bool = False


@dataclass(frozen=True, kw_only=True)
class Gate:
    """The gate.  `time_s` is the gate time of a frequency, period or
    ratio, the time between measurements of a time interval, pulse width or
    rise time, and the delay of TIME_INTERVAL_DELAY; None leaves it as it
    is.  With `single_cycle` one measurement is made at each restart().
    `average_100` averages 100 gates, for one more digit."""

    time_s: float | None = None
    single_cycle: bool = False
    average_100: bool = False


@dataclass(frozen=True, kw_only=True)
class Arming:
    """The edge at the ARM input that lets a measurement start, and the
    one that lets it stop; None is no external arming of that end."""

    start: Slope | None = None
    stop: Slope | None = None


@dataclass(frozen=True, kw_only=True)
class Setup:
    """A measurement to set up.  `inputs` None leaves the inputs as they
    are, or as the function presets them."""

    function: Function
    inputs: Inputs | None = None
    gate: Gate = Gate()
    arming: Arming = Arming()


class Kind(StrEnum):
    """What a reading is: the letter it starts with (3-335)."""

    FREQUENCY = "F"
    TIME = "S"
    VOLTAGE = "V"
    RATIO = "R"
    # The count once stopped, and while counting.
    TOTALIZE_FINAL = "T"
    TOTALIZE_INTERIM = "t"
    # The measurement overflowed; the value is 9.99999999999E+99.
    OVERFLOW = "O"


@dataclass(frozen=True, kw_only=True)
class Reading:
    """A measurement as the counter sent it: hertz, seconds, volts, a
    ratio or a count, by `kind`."""

    kind: Kind
    value: float


@dataclass(frozen=True, kw_only=True)
class Levels:
    """The trigger levels of inputs A and B, as the counter reads them."""

    a_v: float
    b_v: float


@dataclass(frozen=True, kw_only=True)
class Peaks:
    """The upper and lower peaks of an input's signal; with `overflow`
    they are 9999999, not a measurement."""

    upper_v: float
    lower_v: float
    overflow: bool


@dataclass(frozen=True, kw_only=True)
class Status:
    """The status byte (Table 3-11).  `data_ready` may not be set at a
    measurement's end unless the counter is held (3-305)."""

    data_ready: bool
    error: bool
    failure: bool
    local: bool
    no_oscillator: bool
    service_request: bool


# The letters before the two numbers of a split display (3-340, 3-341).
TRIGGER_LEVEL_LETTERS = "AB"
PEAK_LETTERS = "HL"
OVERFLOW_LETTERS = Kind.OVERFLOW * 2


def _on_off(mnemonic: str, on: bool) -> str:
    """A binary code: the mnemonic and 1 or 0 (3-309)."""
    return f"{mnemonic}{int(on)}"


# What follows `AS` and `BS`, and `XA` and `XO` (Table 3-12).
SLOPES = {Slope.POSITIVE: 0, Slope.NEGATIVE: 1}
ARM_SLOPES = {Slope.POSITIVE: 1, None: 2, Slope.NEGATIVE: 3}
# The impedance `AZ1` and `BZ1` select; 0 selects the other.
FIFTY_OHM = 50.0
HIGH_IMPEDANCE_OHM = 1e6


def channel_commands(letter: str, channel: Channel, *, follows_a: bool) -> list[str]:
    """Input `letter`'s coupling, slope and impedance; with `follows_a`,
    the slope alone, input A's coupling and impedance being input B's."""
    slope = f"{letter}S{SLOPES[channel.slope]}"
    if follows_a:
        return [slope]
    return [
        _on_off(f"{letter}A", channel.coupling is Coupling.AC),
        slope,
        _on_off(f"{letter}Z", channel.impedance_ohm == FIFTY_OHM),
    ]


def input_commands(inputs: Inputs, function: Function | None = None) -> list[str]:
    """Common or separate first, since it decides what input B takes.
    Auto trigger off before the attenuation and the levels, which it
    controls; the levels last, then `TR1`, which makes them the trigger
    levels in place of the front panel's knobs."""
    commands = [
        _on_off("CO", inputs.common),
        *channel_commands("A", inputs.a, follows_a=False),
    ]
    if function not in COMMON_ONLY:
        commands += channel_commands("B", inputs.b, follows_a=inputs.common)
    commands.append(_on_off("FI", inputs.low_pass_a))
    if inputs.auto_trigger:
        return [*commands, "AU1"]
    return [
        *commands,
        "AU0",
        "SE0",
        _on_off("AX", inputs.a.attenuation is Attenuation.X10),
        _on_off("BX", inputs.b.attenuation is Attenuation.X10),
        f"AT{inputs.a.level_v:+.2f}",
        f"BT{inputs.b.level_v:+.2f}",
        "TR1",
    ]


def _gate_commands(gate: Gate) -> list[str]:
    time = [] if gate.time_s is None else [f"GA{gate.time_s:.3f}"]
    return [
        *time,
        _on_off("GS", gate.single_cycle),
        _on_off("GV", gate.average_100),
    ]


def _arming_commands(arming: Arming) -> list[str]:
    return [f"XA{ARM_SLOPES[arming.start]}", f"XO{ARM_SLOPES[arming.stop]}"]


def commands(setup: Setup) -> list[str]:
    """The function first: selecting one presets the gate, the arming and
    the math.  The arming last: a totalize must be armed after `FN9`
    (manual changes, page 3-49).  No arming code goes to a function of
    NO_ARMING, which the function itself leaves off.  In a totalize any
    code after the function zeroes the count, so the gate and the arming
    go only when they are not what the function presets: TOTALIZE_STOP
    alone holds the count and TOTALIZE_START alone resumes it."""
    totalize = setup.function in _TOTALIZE
    gate = [] if totalize and setup.gate == Gate() else _gate_commands(setup.gate)
    if setup.function in NO_ARMING or (totalize and setup.arming == Arming()):
        arming = []
    else:
        arming = _arming_commands(setup.arming)
    return [
        f"FN{FUNCTION_NUMBERS[setup.function]}",
        *([] if setup.inputs is None else input_commands(setup.inputs, setup.function)),
        *gate,
        *arming,
    ]


def _parse_reading(answer: str) -> Reading:
    """A measurement as 3-334 gives it: a letter, blanks, a number.
    Raises ValueError for any other."""
    try:
        return Reading(kind=Kind(answer[:1]), value=float(answer[1:]))
    except ValueError as error:
        raise ValueError(f"not a measurement: {answer!r}") from error


def _parse_pair(answer: str) -> tuple[str, float, float]:
    """The two fields of a split display (3-340): their letters, and the
    number after each.  Raises ValueError for any other answer."""
    fields = [field.strip() for field in answer.split(",")]
    try:
        first, second = (float(field[1:]) for field in fields)
    except ValueError as error:
        raise ValueError(f"not a pair of levels: {answer!r}") from error
    return "".join(field[:1] for field in fields), first, second


def parse_levels(answer: str) -> Levels:
    """`A +2.30,B -2.00` (3-340).  Raises ValueError for any other."""
    letters, a_v, b_v = _parse_pair(answer)
    if letters != TRIGGER_LEVEL_LETTERS:
        raise ValueError(f"not trigger levels: {answer!r}")
    return Levels(a_v=a_v, b_v=b_v)


def _parse_peaks(answer: str) -> Peaks:
    """`H +40.4,L +2.1`, or the overflow `O+9999999,O+9999999` (3-340,
    3-341).  Raises ValueError for any other."""
    letters, upper_v, lower_v = _parse_pair(answer)
    if letters not in (PEAK_LETTERS, OVERFLOW_LETTERS):
        raise ValueError(f"not peaks: {answer!r}")
    return Peaks(upper_v=upper_v, lower_v=lower_v, overflow=letters != PEAK_LETTERS)


def _is_measurement(answer: str) -> bool:
    """Whether an answer is a measurement, of one number or of two."""
    for parse in (_parse_reading, _parse_pair):
        try:
            parse(answer)
        except ValueError:
            continue
        return True
    return False


def _parse_error(answer: str) -> str:
    """The error number in TE's answer, as the display shows it (`4.0`).
    Raises ValueError for an answer with no number, and for a
    measurement, whose number is no error's."""
    if _is_measurement(answer):
        raise ValueError(f"a measurement, not an error number: {answer!r}")
    if (match := ERROR_NUMBER.search(answer)) is None:
        raise ValueError(f"not an error number: {answer!r}")
    number = match.group()
    return number if "." in number else f"{number}.0"


def describe(error: str) -> str:
    """An error number and what Tables 3-3 and 3-4 say of it."""
    text = ERRORS.get(error) or ERRORS.get(error[:3], "unknown error")
    kept = f"; {KEPT}" if float(error) >= FIRST_KEPT_ERROR else ""
    return f"{error} {text}{kept}"


def _on_step(value: float, step: float) -> bool:
    """Whether a value is a whole number of steps, within STEP_TOLERANCE
    of a step: 0.3 is not three times 0.1 exactly."""
    steps = value / step
    return abs(steps - round(steps)) <= STEP_TOLERANCE


def parse_status(byte: int) -> Status:
    return Status(
        data_ready=bool(byte & DATA_READY),
        error=bool(byte & ERROR_BIT),
        failure=bool(byte & FAILURE),
        local=bool(byte & LOCAL),
        no_oscillator=bool(byte & NO_OSCILLATOR),
        service_request=bool(byte & SERVICE_REQUEST),
    )


class HP5334A(MessageInstrument):
    MODEL: ClassVar[str] = "5334A"
    # Opening must not read output: a measurement always comes.
    CLEAR_ON_OPEN = False
    # FREQUENCY_C needs Option 030 and VOLTAGE Option 020.
    FUNCTIONS: ClassVar[frozenset[Function]] = frozenset(Function)
    # What MS and MR take (Table 3-12).
    MEMORY_REGISTERS: ClassVar[range] = range(10)
    # What AT and BT take, in 20 mV steps (Table 1-1, "Hewlett-Packard
    # Interface Bus").
    LEVEL_RANGE_V: ClassVar[tuple[float, float]] = (-5.1, 5.1)
    LEVEL_STEP_V: ClassVar[float] = 0.02
    IMPEDANCES_OHM: ClassVar[tuple[float, ...]] = (FIFTY_OHM, HIGH_IMPEDANCE_OHM)
    # What GA takes, in 1 ms steps (Table 3-12).
    GATE_TIME_RANGE_S: ClassVar[tuple[float, float]] = (0.001, 99.999)
    GATE_TIME_STEP_S: ClassVar[float] = 0.001
    # The magnitude MN and MO take (Table 3-12); MO takes zero too.
    MATH_RANGE: ClassVar[tuple[float, float]] = (1e-10, 9.999999999e9)

    def open(self) -> Self:
        """Open, read the error the counter is in (`error_at_open`), send a
        device clear, which ends an error state and an answer left unread
        and changes no setting, and drop the error left after it.  The
        device clear aborts the measurement in progress and zeroes a
        totalize count."""
        super().open()
        resource = self._resource()
        resource.write_termination = WRITE_TERMINATION
        resource.read_termination = READ_TERMINATION
        # The error or failure the counter was in when opened, described;
        # None for none, or if TE was not answered with an error number.
        self.error_at_open: str | None = self._error_before_clear()
        self.clear()
        self.clear_errors()
        return self

    def _error_before_clear(self) -> str | None:
        """What TE answers before open()'s device clear, which clears
        errors 1.0 to 4.4.  An answer that is no error number, as one left
        unread from before, and no answer are logged: the device clear
        follows either.  None, and nothing asked, unless the status byte
        says there is one."""
        if not self._in_error():
            return None
        try:
            number = self._error()
        except TimeoutError:
            logger.warning("%s: %s not answered", self.resource_name, ERROR)
            self.settle()
            return None
        except ValueError as error:
            logger.warning("%s: %s", self.resource_name, error)
            return None
        return None if float(number) == float(NO_ERROR) else describe(number)

    def _cleared(self) -> None:
        """Nothing: open() sends its own device clear."""

    def _error(self) -> str:
        """The error number TE answers.  A measurement read in the
        answer's place is dropped and the answer read after it; raises
        ValueError if that is a measurement too, or no error number."""
        if _is_measurement(answer := self.query(ERROR)):
            # One that waited to be read; TE's answer is the next.
            logger.info("%s: dropped measurement %r", self.resource_name, answer)
            answer = self.read()
        return _parse_error(answer)

    def _in_error(self) -> bool:
        """Whether the status byte, by a serial poll, has its error or its
        failure bit.  `TE` is asked only then: it and `ID` restart the
        measurement, which zeroes a totalize count."""
        status = self.status()
        return status.error or status.failure

    def errors(self) -> list[str]:
        """The error or failure the counter is in, if any, described, and
        a device clear to end the error state.  One a device clear does
        not clear is listed again at every call.  Raises ValueError as
        _error() does."""
        if not self._in_error():
            return []
        if float(error := self._error()) == float(NO_ERROR):
            return []
        self.clear()
        return [describe(error)]

    def wait(self) -> None:
        """Nothing: a code is done when its write returns, and the status
        byte has the error bit by the first serial poll after."""

    def identity(self) -> str:
        """What `ID` answers: the model.  It restarts the measurement,
        which zeroes a totalize count."""
        return self.query(IDENTITY)

    def status(self) -> Status:
        """The status byte, by a serial poll."""
        return parse_status(self.serial_poll())

    def initialize(self) -> None:
        """`IN`, the power-on state (3-325): frequency A, auto trigger on,
        a gate time of 0.3 s, the gate, math and input keys all off, the
        trigger levels 0 V and not from `AT` and `BT`."""
        self.set(INITIALIZE)

    def restart(self) -> None:
        """`RE`: drop the measurement in progress and start a new one, the
        one measurement of a single cycle (3-326)."""
        self.set(RESTART)

    def configure(self, setup: Setup) -> None:
        """Set a measurement up, then restart (`RE`, 3-326), so that the
        measurement in progress, made with the settings from before, is
        dropped; not in a totalize, whose count a restart would zero.
        Raises ValueError, before anything is sent, for what the model or
        the function does not take, and InstrumentError if the counter
        reports an error."""
        self._check(setup)
        restart = [] if setup.function in _TOTALIZE else [RESTART]
        self.set(*commands(setup), *restart)

    def set_inputs(self, inputs: Inputs) -> None:
        """The inputs alone.  Raises as configure() does; what the
        function selected disallows, the counter refuses."""
        self._check_inputs(inputs)
        self.set(*input_commands(inputs))

    def set_gate(self, gate: Gate) -> None:
        """The gate alone.  Raises as set_inputs() does."""
        self._check_gate(gate)
        self.set(*_gate_commands(gate))

    def set_arming(self, arming: Arming) -> None:
        """The external arming alone.  Raises InstrumentError if the
        counter refuses it."""
        self.set(*_arming_commands(arming))

    def set_math(self, *, normalize: float = 1.0, offset: float = 0.0) -> None:
        """Enable math: a reading is the measurement over `normalize`,
        plus `offset` (Table 1-1).  Selecting a function disables it.
        Raises ValueError for a value out of range, InstrumentError in a
        function without math (a totalize, the read-levels functions)."""
        least, most = self.MATH_RANGE
        for name, value, zero in (
            ("normalize", normalize, False),
            ("offset", offset, True),
        ):
            if not (least <= abs(value) <= most or (zero and value == 0)):
                raise ValueError(f"{name} {value}: magnitude not {least:g} to {most:g}")
        self.set(f"MN{normalize:+.9E}", f"MO{offset:+.9E}", "MD0")

    def disable_math(self) -> None:
        self.set("MD1")

    def set_hold(self, on: bool) -> None:
        """`WA1`: after a measurement, wait until it is read before the
        next is made.  `WA0`: measure on, read or not (3-331)."""
        self.set(_on_off("WA", on))

    def store(self, register: int) -> None:
        """Store the setup in a register (`MS`).  Raises ValueError for a
        register the model has not."""
        self.set(f"MS{self._register(register)}")

    def recall(self, register: int) -> None:
        """Recall a register's setup (`MR`).  Raises as store() does."""
        self.set(f"MR{self._register(register)}")

    def reading(self, *, timeout_s: float | None = None) -> Reading:
        """The next measurement, waited for `timeout_s` (TIMEOUT_S if
        None).  Raises TimeoutError, after a device clear, if none comes,
        and ValueError for an answer that is no measurement."""
        return _parse_reading(self._read_within(timeout_s))

    def read_ti(self, *, timeout_s: float | None = None) -> float | None:
        """One time in seconds; None, logged, for none in time or an
        overflow.  Raises ValueError for a reading of another kind."""
        try:
            reading = self.reading(timeout_s=timeout_s)
        except TimeoutError:
            logger.warning("%s: no measurement in time", self.resource_name)
            return None
        if reading.kind is Kind.OVERFLOW:
            logger.warning("%s: overflow", self.resource_name)
            return None
        if reading.kind is not Kind.TIME:
            raise ValueError(f"{self.resource_name}: not a time: {reading}")
        return reading.value

    def levels(self, *, timeout_s: float | None = None) -> Levels:
        """The trigger levels of both inputs.  It selects the function
        TRIGGER_LEVELS, which turns auto trigger off, and leaves the
        counter in it.  Raises as reading() does."""
        self.set(f"FN{FUNCTION_NUMBERS[Function.TRIGGER_LEVELS]}")
        return parse_levels(self._read_within(timeout_s))

    def peaks(self, function: Function, *, timeout_s: float | None = None) -> Peaks:
        """The peaks of input A's signal or input B's, for PEAKS_A or
        PEAKS_B.  It selects that function, which turns auto trigger on,
        and leaves the counter in it.  Raises as reading() does."""
        if function not in (Function.PEAKS_A, Function.PEAKS_B):
            raise ValueError(f"{function}: not a peaks function")
        self.set(f"FN{FUNCTION_NUMBERS[function]}")
        return _parse_peaks(self._read_within(timeout_s))

    def _read_within(self, timeout_s: float | None) -> str:
        """read(), with the resource's timeout `timeout_s` meanwhile."""
        resource = self._resource()
        saved = resource.timeout
        if timeout_s is not None:
            resource.timeout = timeout_s * MS_PER_S
        try:
            return self.read()
        except TimeoutError:
            self.settle()
            raise
        finally:
            resource.timeout = saved

    def _register(self, register: int) -> int:
        if register not in self.MEMORY_REGISTERS:
            raise ValueError(
                f"register {register}: the {self.MODEL} has"
                f" {len(self.MEMORY_REGISTERS)} registers"
            )
        return register

    def _check_inputs(self, inputs: Inputs) -> None:
        least, most = self.LEVEL_RANGE_V
        for name, channel in (("A", inputs.a), ("B", inputs.b)):
            if channel.impedance_ohm not in self.IMPEDANCES_OHM:
                raise ValueError(
                    f"input {name} impedance {channel.impedance_ohm:g} ohm: not one"
                    f" of {', '.join(f'{z:g}' for z in self.IMPEDANCES_OHM)}"
                )
            if not inputs.auto_trigger and not least <= channel.level_v <= most:
                raise ValueError(
                    f"input {name} level {channel.level_v} V: not {least} to {most} V"
                )
            if not inputs.auto_trigger and not _on_step(
                channel.level_v, self.LEVEL_STEP_V
            ):
                raise ValueError(
                    f"input {name} level {channel.level_v} V: not a multiple of"
                    f" {self.LEVEL_STEP_V} V"
                )

    def _check_gate(self, gate: Gate) -> None:
        least, most = self.GATE_TIME_RANGE_S
        if gate.time_s is not None and not least <= gate.time_s <= most:
            raise ValueError(f"gate time {gate.time_s} s: not {least} to {most} s")
        if gate.time_s is not None and not _on_step(gate.time_s, self.GATE_TIME_STEP_S):
            raise ValueError(
                f"gate time {gate.time_s} s: not a multiple of"
                f" {self.GATE_TIME_STEP_S} s"
            )

    def _check(self, setup: Setup) -> None:
        """Raises ValueError for what the model has not or Table 3-13
        disallows in the function."""
        function, inputs, gate = setup.function, setup.inputs, setup.gate
        if function not in self.FUNCTIONS:
            raise ValueError(f"{function}: the {self.MODEL} has no such function")
        self._check_gate(gate)
        armed = setup.arming != Arming()
        refused = [
            (gate.time_s is not None and function in NO_GATE_TIME, "a gate time"),
            (gate.average_100 and function in NO_GATE_TIME, "a 100-gate average"),
            (gate.single_cycle and function in NO_SINGLE_CYCLE, "single cycle"),
            (armed and function in NO_ARMING, "external arming"),
        ]
        if inputs is not None:
            self._check_inputs(inputs)
            auto = inputs.auto_trigger
            refused += [
                (not auto and function in AUTO_TRIGGER_ONLY, "auto trigger off"),
                (auto and function in NO_AUTO_TRIGGER, "auto trigger"),
                (not inputs.common and function in COMMON_ONLY, "separate inputs"),
                (inputs.low_pass_a and function in COMMON_ONLY, "the filter"),
            ]
        for is_refused, what in refused:
            if is_refused:
                raise ValueError(f"{function} does not take {what}")


class HP5334B(HP5334A):
    MODEL = "5334B"
    # No DVM option.
    FUNCTIONS = frozenset(Function) - {Function.VOLTAGE}
    # No setup memory.
    MEMORY_REGISTERS = range(0)


# The drivers by model, for --model.
MODELS: dict[str, type[HP5334A]] = {cls.MODEL: cls for cls in (HP5334A, HP5334B)}


def choice(enum: type[M]) -> dict[str, M]:
    """An enumeration's members by their names in lower case, for an
    option's choices."""
    return {member.name.lower(): member for member in enum}


SLOPE_CHOICES = choice(Slope)
COUPLING_CHOICES = choice(Coupling)
ATTENUATION_CHOICES = {str(int(member)): member for member in Attenuation}
# The functions whose signal is not at input A or B: the command sends no
# input settings with them.
OTHER_INPUT = frozenset({Function.FREQUENCY_C, Function.VOLTAGE})


def _identify(counter: HP5334A, args: argparse.Namespace) -> None:
    print(counter.identity())


def _status(counter: HP5334A, args: argparse.Namespace) -> None:
    for name, value in dataclasses.asdict(counter.status()).items():
        print(f"{name}: {value}")


def _errors(counter: HP5334A, args: argparse.Namespace) -> None:
    """The error the counter was in when opened, which opening cleared if
    a device clear does; one still there after is the same one."""
    found = [] if counter.error_at_open is None else [counter.error_at_open]
    for error in dict.fromkeys([*found, *counter.errors()]):
        print(error)


def _initialize(counter: HP5334A, args: argparse.Namespace) -> None:
    counter.initialize()


def _restart(counter: HP5334A, args: argparse.Namespace) -> None:
    counter.restart()


def _channel(args: argparse.Namespace, letter: str) -> Channel:
    return Channel(
        level_v=getattr(args, f"level_{letter}"),
        slope=SLOPE_CHOICES[getattr(args, f"slope_{letter}")],
        coupling=COUPLING_CHOICES[getattr(args, f"coupling_{letter}")],
        impedance_ohm=getattr(args, f"impedance_{letter}"),
        attenuation=ATTENUATION_CHOICES[getattr(args, f"attenuation_{letter}")],
    )


def _arm(name: str | None) -> Slope | None:
    return None if name is None else SLOPE_CHOICES[name]


def _configure(counter: HP5334A, args: argparse.Namespace) -> None:
    inputs = None
    if args.function not in OTHER_INPUT:
        inputs = Inputs(
            a=_channel(args, "a"),
            b=_channel(args, "b"),
            auto_trigger=args.auto_trigger,
            common=args.common,
            low_pass_a=args.filter,
        )
    counter.configure(
        Setup(
            function=args.function,
            inputs=inputs,
            gate=Gate(
                time_s=args.gate_time,
                single_cycle=args.single_cycle,
                average_100=args.average,
            ),
            arming=Arming(start=_arm(args.start_arm), stop=_arm(args.stop_arm)),
        )
    )


def _read(counter: HP5334A, args: argparse.Namespace) -> None:
    """Each reading's value on a line; an overflow is `overflow`."""
    for _ in range(args.count):
        reading = counter.reading(timeout_s=args.timeout)
        overflow = reading.kind is Kind.OVERFLOW
        print("overflow" if overflow else repr(reading.value), flush=True)


def _levels(counter: HP5334A, args: argparse.Namespace) -> None:
    levels = counter.levels()
    print(f"{levels.a_v} {levels.b_v}")


def _peaks(counter: HP5334A, args: argparse.Namespace) -> None:
    peaks = counter.peaks(args.function)
    print("overflow" if peaks.overflow else f"{peaks.upper_v} {peaks.lower_v}")


def _hold(counter: HP5334A, args: argparse.Namespace) -> None:
    counter.set_hold(args.state == "on")


def _store(counter: HP5334A, args: argparse.Namespace) -> None:
    counter.store(args.register)


def _recall(counter: HP5334A, args: argparse.Namespace) -> None:
    counter.recall(args.register)


def _add_configure(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> None:
    verb = verbs.add_parser(
        "configure",
        help="select a function and set the inputs, the gate and the arming",
    )
    verb.add_argument("function", type=Function, choices=list(Function))
    verb.add_argument(
        "--auto-trigger",
        action="store_true",
        help="the counter sets the levels and attenuation (signals of 100 Hz up)",
    )
    verb.add_argument(
        "--common", action="store_true", help="input A's signal to both inputs"
    )
    verb.add_argument(
        "--filter", action="store_true", help="input A's 100 kHz low-pass filter"
    )
    for letter in "ab":
        name = f"input {letter.upper()}"
        verb.add_argument(
            f"--level-{letter}",
            type=float,
            default=0.0,
            metavar="V",
            help=f"{name}'s trigger level (default 0)",
        )
        verb.add_argument(
            f"--slope-{letter}", choices=list(SLOPE_CHOICES), default="positive"
        )
        verb.add_argument(
            f"--coupling-{letter}", choices=list(COUPLING_CHOICES), default="dc"
        )
        verb.add_argument(
            f"--impedance-{letter}",
            type=float,
            default=HIGH_IMPEDANCE_OHM,
            metavar="OHM",
            help="50 or 1e6 (default 1e6)",
        )
        verb.add_argument(
            f"--attenuation-{letter}", choices=list(ATTENUATION_CHOICES), default="1"
        )
    verb.add_argument("--gate-time", type=float, metavar="S", help="default: as it is")
    verb.add_argument("--single-cycle", action="store_true")
    verb.add_argument("--average", action="store_true", help="100-gate average")
    for end in ("start", "stop"):
        verb.add_argument(
            f"--{end}-arm",
            choices=list(SLOPE_CHOICES),
            help=f"the ARM input's edge that arms the {end} (default: none)",
        )
    verb.set_defaults(act=_configure)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An HP 5334A or 5334B universal counter, by HP-IB.  Opening"
        " it sends a device clear, which keeps the front panel's setup, aborts"
        " the measurement in progress and zeroes a totalize count."
    )
    parser.add_argument(
        "--counter",
        metavar="RESOURCE",
        default=DEFAULT_RESOURCE,
        help=f"VISA resource (default {DEFAULT_RESOURCE})",
    )
    parser.add_argument("--model", choices=sorted(MODELS), default=HP5334A.MODEL)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("identify", help="print what ID answers")
    verb.set_defaults(act=_identify)
    verb = verbs.add_parser("status", help="print the status byte's bits")
    verb.set_defaults(act=_status)
    verb = verbs.add_parser(
        "errors",
        help="print the error the counter was in when opened, if any; opening"
        " clears errors 1.0 to 4.4",
    )
    verb.set_defaults(act=_errors)
    verb = verbs.add_parser("initialize", help="the power-on state (IN)")
    verb.set_defaults(act=_initialize)
    _add_configure(verbs)
    verb = verbs.add_parser("read", help="print readings, one a line")
    verb.add_argument("--count", type=int, default=1, metavar="N")
    verb.add_argument(
        "--timeout", type=float, metavar="S", help="for each reading (default 10)"
    )
    verb.set_defaults(act=_read)
    verb = verbs.add_parser("restart", help="start a new measurement (RE)")
    verb.set_defaults(act=_restart)
    verb = verbs.add_parser(
        "levels", help="print the trigger levels of A and B; selects that function"
    )
    verb.set_defaults(act=_levels)
    verb = verbs.add_parser(
        "peaks", help="print an input's upper and lower peaks; selects that function"
    )
    verb.add_argument(
        "function", type=Function, choices=[Function.PEAKS_A, Function.PEAKS_B]
    )
    verb.set_defaults(act=_peaks)
    verb = verbs.add_parser("hold", help="wait for each reading to be read (WA)")
    verb.add_argument("state", choices=["on", "off"])
    verb.set_defaults(act=_hold)
    for name, act in (("store", _store), ("recall", _recall)):
        verb = verbs.add_parser(name, help=f"{name} the setup (5334A)")
        verb.add_argument("register", type=int)
        verb.set_defaults(act=act)
    args = parser.parse_args(argv)
    with MODELS[args.model](resource_manager(args.counter), args.counter) as counter:
        args.act(counter, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
