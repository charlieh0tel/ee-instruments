"""What the modes of a Siglent SSA3000X Plus share: the models' limits, the
errors, the wait, and the settings every mode has under one header.

`SiglentAnalyzer` is what each mode's driver is built on
(ee_instruments.siglent_ssa3000x).  Pages are the programming guide's,
PG0703P_E02B, unless another document is named.

# Errors and waiting

`errors()` reads the standard event status register (`*ESR?`, p. 14), which
clears it: the guide has no query for the error queue.  `set()` sends its
commands and reads the errors, with no wait: the analyzer takes commands in
order.

What takes time, a sweep, a scan, `reset()` and `preset()`, is
followed by `*OPC`, which sets bit 0 of the register once it is done, and
`*ESR?` is read every `POLL_S` until then.  The register is read once before
the start, to drop a bit 0 left from before; the error bits met on the way
are kept for `errors()`.  A wait not over in time raises TimeoutError, which
says so if the trigger is not in free run (`:TRIGger:SOURce?`), after a
device clear and `*CLS`, so that the `*OPC` still pending sets no bit in a
later wait.

**`*OPC?` is never sent.**  While a sweep waited for a trigger an SSA3021X
Plus did not answer it, refused every VXI-11 link after and was silent on its
socket, until a preset or a restart at the front panel; `*ESR?` it answered
all along.

# Modes

The analyzer is in one mode at a time (`:INSTrument`, p. 24), and one header
is another setting in another mode: `:FREQuency:CENTer` is the sweep's
center in the spectrum analyzer (p. 26) and the meters' frequency in the EMI
measurement (p. 166).  So the driver of a mode reads the mode as it opens
and raises `WrongMode` in any other, before it sends a setting; one of no
mode (`SiglentAnalyzer` itself) opens in any.  The mode is not read again:
one changed at the front panel while the driver is open is not noticed.

`select_mode()` is the only call that changes the mode, and `mode` the only
verb.  It sends nothing if the analyzer is in the mode already; otherwise
it sends the mode and reads it back until it is the one asked for, as all
after it depends on it.  Then it waits `MODE_SETTLE_S`: an SSA3021X Plus
answers with the new mode long before the change is over, and another change
in that time crashes it, until its power is removed.  The settings of the
mode left are not kept: back in the spectrum analyzer it had a center of
100 MHz and a span of 200 MHz, sweeping continuously, whatever it had before.

The modulation analyzer measures only if the spectrum analyzer was sweeping
continuously as the mode was changed, which `take_sweep()` leaves off.  So
`select_mode()` turns that on before it chooses the modulation analyzer, and
from any mode but the spectrum analyzer goes through that one.

The guide's modes are `SA`, `MA`, `DTF` and `VNA` (p. 24).  `EMI` it does not
give, though the user manual has the mode under the front panel's Mode key
(UG0703P_E02E, 7.1, p. 115); an SSA3021X Plus took it and answered it.  An
answer that is none of the five raises ValueError with the answer.

A mode that is an option (`MODE_OPTIONS`) is refused with `NoOption` unless
`:SYSTem:OPTions?` (p. 21) lists it.  The modulation analyzer is taken for
analog modulation, `AM`: with digital modulation alone, `DM`, it is refused.

# The screen

`screenshot()` reads the screen, a bitmap of 1024 x 600, and returns it as a
PNG.  Its query, `:HCOPy:SDUMp:DATA?`, is not in the guide; it is in the
command table of the V6.3R16 firmware, and was tried on an SSA3021X Plus in
the spectrum and modulation modes.  The answer has no block header: its length
is the one the bitmap's header gives, and a line feed follows.
"""

import logging
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from typing import ClassVar, Self, TypeVar

from ee_instruments import bitmap
from ee_instruments.idn import parse_idn
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INT,
    SYSTEM_PRESET,
    Parameter,
    PresetInstrument,
    in_unit,
    keyword,
    on_off,
    same_keyword,
)
from ee_instruments.spectrum_analyzer import AmplitudeUnit
from ee_instruments.units import check_range, si_number

logger = logging.getLogger(__name__)

# A setting's value.
T = TypeVar("T")
# What separates the points in the trace's answer.
SEPARATOR = ","
# How long a wait sleeps between two *ESR? without OPERATION_COMPLETE_BIT.
POLL_S = 0.1
# How long select_mode() waits after each change of the mode, the last too, as
# the next command may be another change.  An SSA3021X Plus names the new mode
# within 0.05 s, and *OPC completes as early, but the change goes on: another
# begun meanwhile crashed it, until its power was removed.  With 0.5 s between
# them 24 changes did not.
MODE_SETTLE_S = 1.0
# The bit *OPC sets in the standard event status register once what was sent
# before it is done.
OPERATION_COMPLETE_BIT = 0
# The error bits of the standard event status register (IEEE 488.2; the
# guide names them at *ESE, p. 14), each with what errors() calls it.
EVENT_ERRORS = {
    2: "query error",
    3: "device dependent error",
    4: "execution error",
    5: "command error",
}


@dataclass(frozen=True, kw_only=True)
class Limits:
    """What a model can be set to (data sheet DS0703P_E04H, pp. 8 and 9)."""

    # Lowest and highest frequency, Hz: specified from 9 kHz, and the
    # guide takes a start of 0 Hz.
    frequency_range_hz: tuple[float, float]
    # Lowest and highest reference level, dBm.
    reference_level_range_dBm: tuple[float, float]
    # The input attenuator's steps, dB.
    attenuations_dB: tuple[int, ...]
    # The bandwidths there are, Hz, in a 1-3-10 sequence.
    resolution_bandwidths_hz: tuple[float, ...]
    video_bandwidths_hz: tuple[float, ...]
    # Shortest and longest sweep time, seconds.
    sweep_time_range_s: tuple[float, float]
    # Lowest and highest level of the tracking generator, dBm (p. 12).
    tracking_generator_level_range_dBm: tuple[float, float] = (-20.0, 0.0)

    def within(self, other: "Limits") -> bool:
        """Whether everything these allow, `other` allows too."""
        return all(
            theirs[0] <= ours[0] and ours[1] <= theirs[1]
            for ours, theirs in (
                (self.frequency_range_hz, other.frequency_range_hz),
                (self.reference_level_range_dBm, other.reference_level_range_dBm),
                (self.sweep_time_range_s, other.sweep_time_range_s),
                (
                    self.tracking_generator_level_range_dBm,
                    other.tracking_generator_level_range_dBm,
                ),
            )
        ) and all(
            set(ours) <= set(theirs)
            for ours, theirs in (
                (self.attenuations_dB, other.attenuations_dB),
                (self.resolution_bandwidths_hz, other.resolution_bandwidths_hz),
                (self.video_bandwidths_hz, other.video_bandwidths_hz),
            )
        )


def _sequence(decades: int, *, last: float | None = None) -> tuple[float, ...]:
    """A 1-3-10 sequence from 1 Hz over `decades` decades, its last value
    10 to their power, or `last` after that."""
    values = [m * 10.0**e for e in range(decades) for m in (1, 3)]
    return (*values, 10.0**decades, *(() if last is None else (last,)))


# 1 Hz to 1 MHz, and to 3 MHz.
_TO_1_MHZ = _sequence(6)
_TO_3_MHZ = _sequence(6, last=3e6)
_TO_10_MHZ = (*_TO_3_MHZ, 10e6)

# Each model's limits, by the model field of its *IDN? answer.
MODELS = {
    "SSA3015X Plus": Limits(
        frequency_range_hz=(0.0, 1.5e9),
        reference_level_range_dBm=(-200.0, 20.0),
        attenuations_dB=tuple(range(31)),
        resolution_bandwidths_hz=_TO_1_MHZ,
        video_bandwidths_hz=_TO_3_MHZ,
        sweep_time_range_s=(1e-3, 1500.0),
    ),
    "SSA3021X Plus": Limits(
        frequency_range_hz=(0.0, 2.1e9),
        reference_level_range_dBm=(-200.0, 30.0),
        attenuations_dB=tuple(range(51)),
        resolution_bandwidths_hz=_TO_1_MHZ,
        video_bandwidths_hz=_TO_3_MHZ,
        sweep_time_range_s=(1e-3, 2100.0),
    ),
    "SSA3032X Plus": Limits(
        frequency_range_hz=(0.0, 3.2e9),
        reference_level_range_dBm=(-200.0, 30.0),
        attenuations_dB=tuple(range(51)),
        resolution_bandwidths_hz=_TO_1_MHZ,
        video_bandwidths_hz=_TO_3_MHZ,
        sweep_time_range_s=(1e-3, 3200.0),
    ),
    "SSA3075X Plus": Limits(
        frequency_range_hz=(0.0, 7.5e9),
        reference_level_range_dBm=(-200.0, 30.0),
        attenuations_dB=tuple(range(51)),
        resolution_bandwidths_hz=_TO_3_MHZ,
        video_bandwidths_hz=_TO_10_MHZ,
        sweep_time_range_s=(1e-3, 7500.0),
        tracking_generator_level_range_dBm=(-40.0, 0.0),
    ),
}
# The model whose limits take in every other's: the class's, and those of
# an analyzer not yet opened.
WIDEST_MODEL = "SSA3075X Plus"


class PowerUnit(StrEnum):
    """The amplitude unit, as SCPI names it (guide, p. 32)."""

    DBM = "DBM"
    DBMV = "DBMV"
    DBUV = "DBUV"
    DBUA = "DBUA"
    VOLT = "V"
    WATT = "W"


class TraceMode(StrEnum):
    """What a trace does with each sweep, as SCPI names it (guide, p. 43)."""

    WRITE = "WRITe"
    MAX_HOLD = "MAXHold"
    MIN_HOLD = "MINHold"
    VIEW = "VIEW"
    BLANK = "BLANk"
    AVERAGE = "AVERage"


class LimitMode(StrEnum):
    """What a limit line is made of (guide, p. 62)."""

    # One level.
    LEVEL = "LINE"
    POINTS = "POINt"


# Whether a trace passes, by what `:CALCulate:LLINe:FAIL?` answers: words in
# the guide (p. 65), and 1 and 0 from an SSA3021X Plus in the EMI measurement
# mode, where its screen said pass and fail.
LIMIT_RESULTS = {"PASS": True, "FAIL": False, "1": True, "0": False}


class AnalyzerMode(StrEnum):
    """What the analyzer works as, as SCPI names it (guide, p. 24)."""

    SPECTRUM = "SA"
    MODULATION = "MA"
    DISTANCE_TO_FAULT = "DTF"
    NETWORK = "VNA"
    # Not in the guide; taken and answered by an SSA3021X Plus.
    EMI = "EMI"


# What `:SYSTem:OPTions?` lists for each mode that is an option, and the
# option's name (data sheet, p. 18).
MODE_OPTIONS = {
    AnalyzerMode.EMI: ("EMI", "EMI Measurement Mode, SSA3000XP-EMI"),
    # The code an SSA3021X Plus answered, not in the guide.
    AnalyzerMode.MODULATION: ("AM", "Analog Modulation, SSA3000XP-AMA"),
}

# Each amplitude unit the analyzer names.
AMPLITUDE_UNITS = {
    PowerUnit.DBM: AmplitudeUnit.DBM,
    PowerUnit.DBMV: AmplitudeUnit.DBMV,
    PowerUnit.DBUV: AmplitudeUnit.DBUV,
    PowerUnit.DBUA: AmplitudeUnit.DBUA,
    PowerUnit.VOLT: AmplitudeUnit.VOLT,
    PowerUnit.WATT: AmplitudeUnit.WATT,
}

HERTZ = in_unit(" Hz")
# 4.1, pp. 26 to 28.
CENTER_HZ = Parameter(header=":FREQuency:CENTer", codec=HERTZ)
START_HZ = Parameter(header=":FREQuency:STARt", codec=HERTZ)
STOP_HZ = Parameter(header=":FREQuency:STOP", codec=HERTZ)
# 4.2, pp. 30 to 32.
ATTENUATION_DB = Parameter(header=":POWer:ATTenuation", codec=INT)
ATTENUATION_AUTO = Parameter(header=":POWer:ATTenuation:AUTO", codec=BOOL)
PREAMPLIFIER = Parameter(header=":POWer:GAIN", codec=BOOL)
POWER_UNIT = Parameter(header=":UNIT:POWer", codec=keyword(PowerUnit))
# 4.3, pp. 37 and 38.  The sweeps of a single sweep.
SWEEP_COUNT = Parameter(header=":SWEep:COUNt", codec=INT)
CONTINUOUS = Parameter(header=":INITiate:CONTinuous", codec=BOOL)
INITIATE = ":INITiate:IMMediate"
# 4.4, p. 39: what starts a sweep, and the answer for free run.
TRIGGER_SOURCE = ":TRIGger:SOURce?"
FREE_RUN = "IMMediate"
# 4.6, p. 44.
TRACE_FORMAT_ASCII = ":FORMat ASCii"
# The most points of a limit line (user manual, 2.2.6.2, p. 35).
MAX_LIMIT_POINTS = 100
# 4.8, p. 65.
LIMIT_TEST_RESULT = ":CALCulate:LLINe:FAIL?"
# 3.2, p. 21, and 3.5, p. 24.
OPTIONS = ":SYSTem:OPTions?"
MODE = Parameter(header=":INSTrument", codec=keyword(AnalyzerMode))
# 3.1, p. 14.
EVENT_STATUS = "*ESR?"
OPERATION_COMPLETE = "*OPC"
RESET = "*RST"
# Not in the guide: the screen, a bitmap file and a line feed.
SCREEN = ":HCOPy:SDUMp:DATA?"
SCREEN_END = b"\n"


@dataclass(frozen=True, kw_only=True)
class LimitPoint:
    """A point of a limit line."""

    frequency_hz: float
    # In the unit of the method that takes the point.
    level: float


def coupled(value: Parameter[T], auto: Parameter[bool], given: T | None) -> list[str]:
    """A setting coupled to the others for no value; for one, uncoupled
    and then set: the guide does not say that a value uncouples it."""
    if given is None:
        return [auto.command(True)]
    return [auto.command(False), value.command(given)]


def check_limit_points(
    points: Sequence[LimitPoint], *, frequency_range_hz: tuple[float, float]
) -> None:
    """Raises ValueError for no points or over MAX_LIMIT_POINTS, a frequency
    out of range, and frequencies that fall; two at one make a step."""
    if not 1 <= len(points) <= MAX_LIMIT_POINTS:
        raise ValueError(f"{len(points)} limit points not from 1 to {MAX_LIMIT_POINTS}")
    for point in points:
        check_range("limit point", point.frequency_hz, frequency_range_hz, unit="Hz")
    for lower, upper in pairwise(points):
        if upper.frequency_hz < lower.frequency_hz:
            raise ValueError(
                f"limit point {upper.frequency_hz} Hz below the one before it,"
                f" {lower.frequency_hz} Hz"
            )


def limit_points(text: str) -> tuple[LimitPoint, ...]:
    """Points separated by commas, each a frequency, which may end in an
    SI prefix, a colon and a level: `88M:-50,108M:-50`."""
    points = []
    for item in text.split(","):
        frequency, _, level = item.partition(":")
        points.append(LimitPoint(frequency_hz=si_number(frequency), level=float(level)))
    return tuple(points)


def parse_points(answer: str, *, count: int) -> tuple[float, ...]:
    """The points of a trace's answer, a comma after the last passed over.
    Raises ValueError for what is no number, and unless there are `count`
    of them."""
    points = tuple(
        float(point)
        for point in answer.strip().removesuffix(SEPARATOR).split(SEPARATOR)
    )
    if len(points) != count:
        raise ValueError(f"{len(points)} points, not {count}")
    return points


class NoOption(RuntimeError):
    """The analyzer does not list the option a mode needs."""


class WrongMode(RuntimeError):
    """The analyzer is in another mode than the driver's."""


def member_name(member: StrEnum) -> str:
    """An enumeration's member as the command line names it."""
    return member.name.lower().replace("_", "-")


def on_or_off(on: bool) -> str:
    return on_off(on).lower()


def coupling(value: float, unit: str, auto: bool) -> str:
    """A value with whether it is coupled to the other settings."""
    return f"{value:g} {unit} ({'auto' if auto else 'manual'})"


class SiglentAnalyzer(PresetInstrument):
    """An SSA3000X Plus, whatever its mode."""

    # The mode the driver is for, which open() checks; None for any.
    MODE: ClassVar[AnalyzerMode | None] = None

    # The widest model's, until open() finds which model it is.
    FREQUENCY_RANGE_HZ = MODELS[WIDEST_MODEL].frequency_range_hz
    REFERENCE_LEVEL_RANGE_DBM = MODELS[WIDEST_MODEL].reference_level_range_dBm
    ATTENUATIONS_DB = MODELS[WIDEST_MODEL].attenuations_dB

    # The highest reference level over the attenuation, dB, with the
    # preamplifier off, and the preamplifier's gain, which lowers it
    # (user manual, 2.1.3.1, p. 22: Ref <= ATT - PA - 20 dBm).  An
    # SSA3021X Plus set a higher level asked for to this one, with no
    # error.
    MAX_REFERENCE_OVER_ATTENUATION_DB = -20.0
    PREAMPLIFIER_DB = 20.0

    # For each read of the screen, 1.8 MB.
    SCREENSHOT_TIMEOUT_S = 30.0

    # The model field of the *IDN? answer; None until opened.
    model: str | None = None

    # The error bits a wait read, and so cleared, which errors() has still
    # to give.
    _kept_errors: int = 0

    def open(self) -> Self:
        """As ScpiInstrument's, then the limits of the model `*IDN?` names;
        a model not in MODELS is logged and keeps the widest's.  Raises
        NoOption and WrongMode for a driver of one mode."""
        super().open()
        with self._closed_on_failure():
            self.model = parse_idn(self.identity()).model
            limits = MODELS.get(self.model)
            if limits is None:
                logger.warning(
                    "%s: model %r is not one of %s; its limits taken for the %s's",
                    self.resource_name,
                    self.model,
                    ", ".join(MODELS),
                    WIDEST_MODEL,
                )
            else:
                self._limit(limits)
            if self.MODE is not None:
                self.check_option(self.MODE)
                self._check_mode(self.MODE)
        return self

    def options(self) -> tuple[str, ...]:
        """The options the analyzer lists."""
        return tuple(name for name in self.query(OPTIONS).split(SEPARATOR) if name)

    def check_option(self, mode: AnalyzerMode) -> None:
        """Raises NoOption unless the option a mode needs is listed."""
        if mode not in MODE_OPTIONS:
            return
        code, name = MODE_OPTIONS[mode]
        if code not in (listed := self.options()):
            raise NoOption(
                f"{self.resource_name}: the {member_name(mode)} mode needs the option"
                f" {code} ({name}): {OPTIONS} lists {', '.join(listed) or 'none'}"
            )

    def mode(self) -> AnalyzerMode:
        """Raises ValueError for an answer that is none of AnalyzerMode."""
        return self.get(MODE)

    def _check_mode(self, mode: AnalyzerMode) -> None:
        if (found := self.mode()) is not mode:
            raise WrongMode(
                f"{self.resource_name}: the analyzer is in the {member_name(found)}"
                f" mode, not {member_name(mode)}: change it with the verb"
                f" `mode {member_name(mode)}`, select_mode() or the front panel"
            )

    def select_mode(self, *, mode: AnalyzerMode) -> None:
        """Put the analyzer in a mode, if it is not in it, and read it back
        until it is, TIMEOUT_S at most; then wait MODE_SETTLE_S.  Raises
        NoOption, and SettingsMismatch if it stays in another.  For the modulation
        analyzer the spectrum analyzer is first left sweeping continuously,
        without which it does not measure."""
        self.check_option(mode)
        present = self.mode()
        if present is mode:
            return
        if mode is AnalyzerMode.MODULATION:
            if present is not AnalyzerMode.SPECTRUM:
                self._change_mode(AnalyzerMode.SPECTRUM)
            self.set(CONTINUOUS.command(True))
        self._change_mode(mode)

    def _change_mode(self, mode: AnalyzerMode) -> None:
        try:
            self.set(MODE.command(mode))
            deadline = time.monotonic() + self.TIMEOUT_S
            while self.mode() is not mode and time.monotonic() < deadline:
                time.sleep(POLL_S)
            self.expect(MODE, mode)
        finally:
            # After a failure too: the change may have begun.
            time.sleep(MODE_SETTLE_S)

    def _limit(self, limits: Limits) -> None:
        self.FREQUENCY_RANGE_HZ = limits.frequency_range_hz
        self.REFERENCE_LEVEL_RANGE_DBM = limits.reference_level_range_dBm
        self.ATTENUATIONS_DB = limits.attenuations_dB

    def max_reference_level_dBm(
        self, attenuation_dB: int | None, *, preamplifier: bool
    ) -> float:
        """The highest reference level at an attenuation, or for None at
        the model's most, which a coupled attenuation can reach."""
        if attenuation_dB is None:
            attenuation_dB = max(self.ATTENUATIONS_DB)
        gain_dB = self.PREAMPLIFIER_DB if preamplifier else 0.0
        return attenuation_dB + self.MAX_REFERENCE_OVER_ATTENUATION_DB - gain_dB

    def _read_events(self) -> int:
        """The standard event status register, which reading clears; its
        error bits are kept for errors().  Raises ValueError for an answer
        that is no register."""
        answer = self.query(EVENT_STATUS)
        try:
            register = INT.parse(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {EVENT_STATUS} answered {answer!r}"
            ) from error
        self._kept_errors |= register
        return register

    def errors(self) -> list[str]:
        """The error bits set in the standard event status register, and
        those a wait met: the guide has no query for the error queue.
        Raises ValueError for an answer that is no register."""
        self._read_events()
        register, self._kept_errors = self._kept_errors, 0
        return [
            f"{name} ({EVENT_STATUS} bit {bit})"
            for bit, name in EVENT_ERRORS.items()
            if register & 1 << bit
        ]

    def set(self, *commands: str) -> None:
        """Send each command; raises ScpiError if any was refused.  Not
        waited for."""
        for command in commands:
            self.write(command)
        self.check_errors("settings refused")

    def wait(self) -> None:
        """Until the commands sent so far have finished, TIMEOUT_S at
        most.  Raises TimeoutError."""
        self._run(timeout_s=self.TIMEOUT_S)

    def _run(self, *commands: str, timeout_s: float) -> None:
        """Send commands that take time and wait until they are done, by
        *OPC and the register's OPERATION_COMPLETE_BIT.  Raises TimeoutError
        after `timeout_s`, or for no answer, the device then cleared."""
        # Drops a bit left from before.
        self._read_events()
        for command in commands:
            self.write(command)
        self.write(OPERATION_COMPLETE)
        try:
            self._await_completion(timeout_s)
        except TimeoutError:
            self.settle()
            self.clear_errors()
            # Forgets the *OPC still pending.
            self.clear_status()
            raise

    def _await_completion(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while not self._read_events() & 1 << OPERATION_COMPLETE_BIT:
            if time.monotonic() + POLL_S >= deadline:
                raise TimeoutError(
                    f"{self.resource_name}: not done in {timeout_s:g} s"
                    f"{self._waited_for()}"
                )
            time.sleep(POLL_S)

    def _waited_for(self) -> str:
        """For a TimeoutError: that the trigger is not in free run, or
        nothing."""
        try:
            source = self.query(TRIGGER_SOURCE)
        except TimeoutError as error:
            logger.warning("%s: %s: %s", self.resource_name, TRIGGER_SOURCE, error)
            return ""
        if same_keyword(FREE_RUN, source):
            return ""
        return (
            f": the analyzer waits for a trigger, its source being {source}, not"
            f" free run ({TRIGGER_SOURCE})"
        )

    def reset(self) -> None:
        """`*RST`, the factory's settings (guide, p. 14), and wait for it."""
        self._run(RESET, timeout_s=self.TIMEOUT_S)
        self.check_errors("reset refused")

    def preset(self) -> None:
        """`:SYSTem:PRESet`, the settings of the preset type set at the front
        panel (guide, p. 19), and wait for it."""
        self._run(SYSTEM_PRESET, timeout_s=self.TIMEOUT_S)
        self.check_errors("preset refused")

    def screenshot(self) -> bytes:
        """The screen, a PNG.  After a TimeoutError, or a ValueError for an
        answer that is no bitmap, the device is cleared."""
        with self._timeout(self.SCREENSHOT_TIMEOUT_S, settle=True):
            self.write(SCREEN)
            headers = self.read_bytes(bitmap.HEADERS_SIZE)
            try:
                size = bitmap.file_size(headers)
            except ValueError:
                # The rest of the answer is not to be read as the next one's.
                self.settle()
                raise
            rest = self.read_bytes(size - len(headers) + len(SCREEN_END))
        return bitmap.png(headers + rest.removesuffix(SCREEN_END))

    def _unit(self) -> AmplitudeUnit:
        return AMPLITUDE_UNITS[self.get(POWER_UNIT)]

    def _result(self, query: str) -> float:
        """A measurement's result.  Raises ValueError for no number."""
        answer = self.query(query)
        try:
            value = FLOAT.parse(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error
        if not math.isfinite(value):
            raise ValueError(f"{self.resource_name}: {query} answered {answer!r}")
        return value

    def check_reference_over_attenuation(
        self,
        *,
        reference_level_dBm: float,
        attenuation_dB: int | None,
        preamplifier: bool,
    ) -> None:
        """Raises ValueError for a reference level above what an
        attenuation, or for None the model's most, and the preamplifier
        allow, which the analyzer would take and lower."""
        highest = self.max_reference_level_dBm(
            attenuation_dB, preamplifier=preamplifier
        )
        if reference_level_dBm > highest:
            attenuation = (
                "the most attenuation"
                if attenuation_dB is None
                else f"{attenuation_dB} dB of attenuation"
            )
            raise ValueError(
                f"reference level {reference_level_dBm:g} dBm above"
                f" {highest:g}, the highest at {attenuation} with the"
                f" preamplifier {on_or_off(preamplifier)}"
            )

    def set_preamplifier(self, *, on: bool) -> None:
        """The internal preamplifier on or off.  Turned on, the analyzer
        lowers a reference level the attenuation set no longer allows, or
        raises a coupled attenuation, with no error."""
        self.set(PREAMPLIFIER.command(on))

    def _initiate(self, *, timeout_s: float) -> None:
        """Start a sweep or a measurement and wait for it.  After a
        TimeoutError the device is cleared.  Raises ScpiError if the event
        status register shows an error."""
        self._run(INITIATE, timeout_s=timeout_s)
        self.check_errors("sweep failed")

    def _limit_test_passed(self, *, test_on: bool, a_line_on: bool) -> bool:
        """The limit test's result.  Raises ValueError with the test off, or
        no line on."""
        if not test_on:
            raise ValueError(f"{self.resource_name}: the limit test is off")
        if not a_line_on:
            raise ValueError(f"{self.resource_name}: no limit line is on")
        answer = self.query(LIMIT_TEST_RESULT)
        if (passed := LIMIT_RESULTS.get(answer.strip().upper())) is None:
            raise ValueError(
                f"{self.resource_name}: {LIMIT_TEST_RESULT} answered {answer!r}"
            )
        return passed
