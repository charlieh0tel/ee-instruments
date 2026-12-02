"""Time-interval counters: a time interval from a start channel to a stop
channel, one reading per pulse pair, for a 1 PPS logger.

configure() sets every setting the measurement depends on, after a reset,
and verifies each one.  set_channel() and set_reference() set and verify one
input's settings or the timebase and nothing else, leaving the rest as it is.

A measurement's timebase, when given, is set explicitly with automatic
selection off: an external reference that fails would otherwise go unnoticed.
Without one, the counter's timebase settings are left exactly as they are.
The 53230A keeps them in non-volatile memory through *RST, so each is
written only when it differs; the 53132A's *RST turns automatic selection on.
"""

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from typing import ClassVar

from ee_instruments.scpi import (
    EXACT,
    MS_PER_S,
    Numeric,
    ScpiError,
    ScpiInstrument,
    Setting,
    SettingsMismatch,
    on_off,
    same_boolean,
    same_text,
)

logger = logging.getLogger(__name__)

# At or above this a reading means no measurement (SCPI's 9.91e37).
NO_MEASUREMENT = 9.9e37
# Longer than a 1 PPS period, so one pulse pair is always caught.
MEASUREMENT_TIMEOUT_S = 5.0
# The measurement timeouts there are: the 53230A's SYST:TIM range.
MIN_TIMEOUT_S = 0.01
MAX_TIMEOUT_S = 2000.0
# What NoExternalReference says.
NO_REFERENCE = "no valid external reference"
# The inputs: start, then stop.
CHANNELS = (1, 2)
# Allows for the counter rounding a level to a 5 mV step, at x1 attenuation.
LEVEL_TOLERANCE_V = 0.0025
# The highest level magnitude, at x1 attenuation, on both models.
MAX_LEVEL_V = 5.125
# The input impedances both models have.
IMPEDANCES_OHM = (50.0, 1e6)


class Slope(StrEnum):
    """The edge a channel triggers on, as SCPI spells it."""

    POSITIVE = "POS"
    NEGATIVE = "NEG"


class Reference(StrEnum):
    """The timebase: the internal oscillator or the external reference input."""

    INTERNAL = "INT"
    EXTERNAL = "EXT"


class Coupling(StrEnum):
    AC = "AC"
    DC = "DC"


class Attenuation(IntEnum):
    """An input's attenuation, which scales its level range and step: the
    53132A's INP:ATT, the 53230A's 5 V and 50 V ranges."""

    X1 = 1
    X10 = 10


@dataclass(frozen=True)
class Channel:
    """One input: trigger level in volts, input impedance in ohms,
    attenuation, the 100 kHz low-pass filter, and noise rejection (the most
    hysteresis, the least sensitivity).  Raises ValueError for an impedance
    or level neither model takes."""

    level_v: float
    slope: Slope
    coupling: Coupling
    impedance_ohm: float
    attenuation: Attenuation = Attenuation.X1
    low_pass: bool = False
    noise_rejection: bool = False

    def __post_init__(self) -> None:
        if self.impedance_ohm not in IMPEDANCES_OHM:
            raise ValueError(
                f"impedance {self.impedance_ohm:g} ohm: not one of"
                f" {', '.join(f'{z:g}' for z in IMPEDANCES_OHM)}"
            )
        if abs(self.level_v) > (limit := MAX_LEVEL_V * self.attenuation):
            raise ValueError(
                f"level {self.level_v} V: beyond +/-{limit} V"
                f" at x{self.attenuation} attenuation"
            )


class ArmSource(StrEnum):
    """What starts a measurement: the counter at once, or an edge at its
    external arm input (the 53230A's Gate In/Out)."""

    IMMEDIATE = "IMM"
    EXTERNAL = "EXT"


@dataclass(frozen=True)
class Arm:
    """When a measurement starts; `slope` is the external arm edge."""

    source: ArmSource = ArmSource.IMMEDIATE
    slope: Slope = Slope.POSITIVE


@dataclass(frozen=True)
class Measurement:
    """A time interval from `start` on channel 1 to `stop` on channel 2, on
    the `reference` timebase (None: as the counter has it), armed by `arm`;
    a reading not done within `timeout_s` is no measurement.  Raises
    ValueError for a timeout out of range."""

    start: Channel
    stop: Channel
    reference: Reference | None = None
    arm: Arm = Arm()
    timeout_s: float = MEASUREMENT_TIMEOUT_S

    def __post_init__(self) -> None:
        if not MIN_TIMEOUT_S <= self.timeout_s <= MAX_TIMEOUT_S:
            raise ValueError(
                f"timeout {self.timeout_s} s: not {MIN_TIMEOUT_S}-{MAX_TIMEOUT_S} s"
            )

    def channels(self) -> dict[int, Channel]:
        """Each input's settings, by channel number."""
        return dict(zip(CHANNELS, (self.start, self.stop), strict=True))


class NoExternalReference(ScpiError):
    """The counter found no valid signal at its external reference input."""


class TimeIntervalCounter(ScpiInstrument, ABC):
    """A counter measuring the time interval from channel 1 to channel 2."""

    # The resource's timeout until configure(): one default measurement.
    TIMEOUT_S: ClassVar[float] = MEASUREMENT_TIMEOUT_S
    # The model number, as *IDN? gives it.
    MODEL: ClassVar[str]
    # The subsystem holding input c's level, slope and auto level, for
    # str.format with c.
    EVENT_HEADER: ClassVar[str]
    # The timebase settings are kept in non-volatile memory, so each is
    # written only when it differs.
    NONVOLATILE_REFERENCE: ClassVar[bool] = False

    def prepare(self) -> list[str]:
        """Commands that stop the counter and reset it; nothing to verify."""
        return ["ABOR", "*RST", "*CLS"]

    @abstractmethod
    def function_settings(self, measurement: Measurement) -> list[Setting]:
        """The measurement function, first: setting it may reset the inputs."""

    def resource_timeout_s(self, timeout_s: float) -> float:
        """How long the resource waits for a reading, given the measurement
        timeout."""
        return timeout_s

    def reference_settings(self, reference: Reference) -> list[Setting]:
        """The timebase source, with automatic selection off.  The source
        first: selecting one turns automatic selection off, while turning it
        off first goes to the source last selected, which a 53132A without
        an external reference answers with an error."""
        return [
            Setting.scpi("reference", "ROSC:SOUR", reference, same_text),
            Setting.scpi("reference auto", "ROSC:SOUR:AUTO", "OFF", same_boolean),
        ]

    @abstractmethod
    def attenuation_setting(self, c: int, attenuation: Attenuation) -> Setting:
        """Input `c`'s attenuation or range."""

    @abstractmethod
    def noise_rejection_setting(self, c: int, on: bool) -> Setting:
        """Input `c`'s noise rejection or hysteresis."""

    def input_settings(self, c: int) -> list[Setting]:
        """Input `c`'s settings of this model alone, before its attenuation."""
        return []

    def channel_settings(self, c: int, channel: Channel) -> list[Setting]:
        """Every setting of input `c`: the level last, once nothing else
        that bounds it can change."""
        name = f"CH{c}"
        event = self.EVENT_HEADER.format(c=c)
        return [
            Setting.scpi(
                f"{name} impedance", f"INP{c}:IMP", f"{channel.impedance_ohm:g}", EXACT
            ),
            Setting.scpi(
                f"{name} coupling", f"INP{c}:COUP", channel.coupling, same_text
            ),
            *self.input_settings(c),
            self.attenuation_setting(c, channel.attenuation),
            Setting.scpi(
                f"{name} filter", f"INP{c}:FILT", on_off(channel.low_pass), same_boolean
            ),
            self.noise_rejection_setting(c, channel.noise_rejection),
            Setting.scpi(
                f"{name} auto level", f"{event}:LEV:AUTO", "OFF", same_boolean
            ),
            Setting.scpi(f"{name} slope", f"{event}:SLOP", channel.slope, same_text),
            Setting.scpi(
                f"{name} level",
                f"{event}:LEV",
                f"{channel.level_v:.3f}",
                Numeric(abs_tol=LEVEL_TOLERANCE_V * channel.attenuation),
            ),
        ]

    @abstractmethod
    def trigger_settings(self, arm: Arm) -> list[Setting]:
        """Arming and counts, after the inputs."""

    def settings(self, measurement: Measurement) -> list[Setting]:
        """Every setting of the measurement but its timebase."""
        return [
            *self.function_settings(measurement),
            *(
                s
                for c, channel in measurement.channels().items()
                for s in self.channel_settings(c, channel)
            ),
            *self.trigger_settings(measurement.arm),
        ]

    def configure(self, measurement: Measurement) -> None:
        """Reset, set and verify, then set the timebase if given; raises
        SettingsMismatch on any difference, NoExternalReference if the
        external reference is not valid.  The resource then waits as long
        as a measurement can take."""
        self._check_model()
        settings = self.settings(measurement)
        for command in self.prepare():
            self.write(command)
        self.wait()
        self.set_and_verify(settings)
        self._resource().timeout = (
            self.resource_timeout_s(measurement.timeout_s) * MS_PER_S
        )
        if measurement.reference is not None:
            self._set_reference(measurement.reference)

    def set_reference(self, reference: Reference) -> None:
        """Set and verify the timebase alone, with no abort or reset, then
        check an external reference; raises as configure() does.  After
        NoExternalReference the counter is still on the external timebase,
        and measures nothing until a signal is there."""
        self._check_model()
        self._set_reference(reference)

    def _set_reference(self, reference: Reference) -> None:
        settings = self.reference_settings(reference)
        try:
            if self.NONVOLATILE_REFERENCE:
                self.set_changed_and_verify(settings)
            else:
                self.set_and_verify(settings)
        except SettingsMismatch:
            raise
        except ScpiError as error:
            # A 53132A refuses the external source itself when no signal is
            # there (+2009), and stays on it.
            if reference is Reference.EXTERNAL:
                raise NoExternalReference(
                    f"{self.resource_name}: {NO_REFERENCE}", error.errors
                ) from error
            raise
        if reference is Reference.EXTERNAL:
            self.check_reference()

    def reference(self) -> Reference:
        """The timebase in use."""
        return Reference(self.query("ROSC:SOUR?").strip('"').upper())

    def check_reference(self) -> None:
        """Check, once, for a valid signal at the external reference input,
        which must be selected; raises NoExternalReference if there is none."""
        self.write("ROSC:EXT:CHEC ONCE")
        self.wait()
        self.check_errors(NO_REFERENCE, NoExternalReference)

    def set_channel(self, c: int, channel: Channel) -> None:
        """Set and verify input `c` alone: no abort or reset, so the rest of
        a running measurement stays as it is.  Raises SettingsMismatch on any
        difference."""
        if c not in CHANNELS:
            raise ValueError(f"channel {c}: not one of {CHANNELS}")
        self._check_model()
        self.set_and_verify(self.channel_settings(c, channel))

    def _check_model(self) -> None:
        if self.MODEL not in (identity := self.identity()):
            raise SettingsMismatch(
                f"{self.resource_name}: not a {self.MODEL}", [identity]
            )
        self._identified(identity)

    def _identified(self, identity: str) -> None:
        """What the model takes from its *IDN? answer, before any setting is
        built."""

    def read_ti(self) -> float | None:
        """One time interval in seconds; None for no measurement in time.

        It does not check for a lost external reference."""
        started = time.monotonic()
        try:
            value = float(self.query("READ?"))
        except TimeoutError:
            self.recover()
            # A gateway can stay busy well past the timeout; the time
            # explains the gap in a log.
            logger.warning(
                "%s: no measurement in time; recovered after %.1f s",
                self.resource_name,
                time.monotonic() - started,
            )
            return None
        if value >= NO_MEASUREMENT:
            logger.warning("%s: no measurement", self.resource_name)
            # The counter queues an error for it (53230A: +321 measurement
            # timeout), which a later apply() would take for a refusal.
            self.clear_errors()
            return None
        return value

    def stop(self) -> None:
        """Abort a measurement in progress."""
        self.write("ABOR")

    def recover(self) -> None:
        """After a query timed out: abort, and drop any late reply."""
        self.settle()
        for stale in self.flush():
            logger.warning("%s: dropped late reply %r", self.resource_name, stale)
        self.stop()
        # A timed-out query leaves an error (e.g. -410 query interrupted).
        self.clear_errors()
