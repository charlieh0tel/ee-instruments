"""Time-interval counters: a time interval from a start channel to a stop
channel, one reading per pulse pair, for a 1 PPS logger.

configure() sets every setting the measurement depends on, after a reset,
and verifies each one.  set_channel() and set_reference() set and verify one
input's settings or the timebase and nothing else, leaving the rest as it is.

The timebase source is set explicitly, never left to automatic selection:
an external reference that fails would otherwise go unnoticed.  The 53230A
keeps it in non-volatile memory through *RST; the 53132A's *RST turns
automatic selection on.
"""

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar

from ee_instruments.scpi import (
    EXACT,
    Numeric,
    ScpiError,
    ScpiInstrument,
    Setting,
    SettingsMismatch,
    same_boolean,
    same_text,
)

logger = logging.getLogger(__name__)

# At or above this a reading means no measurement (SCPI's 9.91e37).
NO_MEASUREMENT = 9.9e37
# Longer than a 1 PPS period, so one pulse pair is always caught.
MEASUREMENT_TIMEOUT_S = 5.0
# The inputs: start, then stop.
CHANNELS = (1, 2)
# Allows for the counter rounding a level to a 5 mV step.
LEVEL_TOLERANCE_V = 0.0025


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


@dataclass(frozen=True)
class Channel:
    """One input's trigger: level in volts, input impedance in ohms."""

    level_v: float
    slope: Slope
    coupling: Coupling
    impedance_ohm: float


@dataclass(frozen=True)
class Measurement:
    """A time interval from `start` on channel 1 to `stop` on channel 2."""

    start: Channel
    stop: Channel
    reference: Reference

    def channels(self) -> dict[int, Channel]:
        """Each input's settings, by channel number."""
        return dict(zip(CHANNELS, (self.start, self.stop), strict=True))


class NoExternalReference(ScpiError):
    """The counter found no valid signal at its external reference input."""


class TimeIntervalCounter(ScpiInstrument, ABC):
    """A counter measuring the time interval from channel 1 to channel 2."""

    # The resource's timeout covers one measurement.
    TIMEOUT_S: ClassVar[float] = MEASUREMENT_TIMEOUT_S
    # The model number, as *IDN? gives it.
    MODEL: ClassVar[str]
    # The subsystem holding input c's level, slope and auto level, for
    # str.format with c.
    EVENT_HEADER: ClassVar[str]

    def prepare(self) -> list[str]:
        """Commands that stop the counter and reset it; nothing to verify."""
        return ["ABOR", "*RST", "*CLS"]

    @abstractmethod
    def function_settings(self) -> list[Setting]:
        """The measurement function, first: setting it may reset the inputs."""

    def reference_settings(self, reference: Reference) -> list[Setting]:
        """The timebase source, with automatic selection off."""
        return [
            Setting.scpi("reference auto", "ROSC:SOUR:AUTO", "OFF", same_boolean),
            Setting.scpi("reference", "ROSC:SOUR", reference, same_text),
        ]

    @abstractmethod
    def input_settings(self, c: int) -> list[Setting]:
        """Input `c`'s settings of this model alone, before its filter."""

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
            Setting.scpi(f"{name} filter", f"INP{c}:FILT", "OFF", same_boolean),
            Setting.scpi(
                f"{name} auto level", f"{event}:LEV:AUTO", "OFF", same_boolean
            ),
            Setting.scpi(f"{name} slope", f"{event}:SLOP", channel.slope, same_text),
            Setting.scpi(
                f"{name} level",
                f"{event}:LEV",
                f"{channel.level_v:.3f}",
                Numeric(abs_tol=LEVEL_TOLERANCE_V),
            ),
        ]

    @abstractmethod
    def trigger_settings(self) -> list[Setting]:
        """Arming and counts, after the inputs."""

    def settings(self, measurement: Measurement) -> list[Setting]:
        """Every setting of the measurement."""
        return [
            *self.function_settings(),
            *self.reference_settings(measurement.reference),
            *(
                s
                for c, channel in measurement.channels().items()
                for s in self.channel_settings(c, channel)
            ),
            *self.trigger_settings(),
        ]

    def configure(self, measurement: Measurement) -> None:
        """Reset, set and verify, then check an external reference; raises
        SettingsMismatch on any difference, NoExternalReference if the
        external reference is not valid."""
        self._check_model()
        for command in self.prepare():
            self.write(command)
        self.wait()
        self.set_and_verify(self.settings(measurement))
        if measurement.reference is Reference.EXTERNAL:
            self.check_reference()

    def set_reference(self, reference: Reference) -> None:
        """Set and verify the timebase alone, with no abort or reset, then
        check an external reference; raises as configure() does."""
        self._check_model()
        self.set_and_verify(self.reference_settings(reference))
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
        if errors := self.errors():
            raise NoExternalReference(
                f"{self.resource_name}: no valid external reference", errors
            )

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

    def read_ti(self) -> float | None:
        """One time interval in seconds; None for no measurement in time."""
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
