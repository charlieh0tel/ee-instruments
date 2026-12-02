"""Time-interval counters: a time interval from a start channel to a stop
channel, one reading per pulse pair, for a 1 PPS logger.

configure() sets every setting the measurement depends on, after a reset,
and verifies each one.  set_channel() sets and verifies one input's settings
and nothing else, leaving the rest as it is.
"""

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar

from ee_instruments.scpi import ScpiError, ScpiInstrument, Setting

logger = logging.getLogger(__name__)

# At or above this a reading means no measurement (SCPI's 9.91e37).
NO_MEASUREMENT = 9.9e37
# Longer than a 1 PPS period, so one pulse pair is always caught.
MEASUREMENT_TIMEOUT_S = 5.0
# The inputs: start, then stop.
CHANNELS = (1, 2)


class Slope(StrEnum):
    """The edge a channel triggers on, as SCPI spells it."""

    POSITIVE = "POS"
    NEGATIVE = "NEG"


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


class SettingsMismatch(ScpiError):
    """Settings read back differently from how they were set."""


class TimeIntervalCounter(ScpiInstrument, ABC):
    """A counter measuring the time interval from channel 1 to channel 2."""

    # The resource's timeout covers one measurement.
    TIMEOUT_S: ClassVar[float] = MEASUREMENT_TIMEOUT_S
    # The model number, as *IDN? gives it.
    MODEL: ClassVar[str]

    def prepare(self) -> list[str]:
        """Commands that stop the counter and reset it; nothing to verify."""
        return ["ABOR", "*RST", "*CLS"]

    @abstractmethod
    def function_settings(self) -> list[Setting]:
        """The measurement function, first: setting it may reset the inputs."""

    @abstractmethod
    def channel_settings(self, c: int, channel: Channel) -> list[Setting]:
        """Every setting of input `c`."""

    @abstractmethod
    def trigger_settings(self) -> list[Setting]:
        """Arming and counts, after the inputs."""

    def settings(self, start: Channel, stop: Channel) -> list[Setting]:
        """Every setting of the measurement, start on 1 and stop on 2."""
        return [
            *self.function_settings(),
            *self.channel_settings(1, start),
            *self.channel_settings(2, stop),
            *self.trigger_settings(),
        ]

    def configure(self, start: Channel, stop: Channel) -> None:
        """Reset, set and verify; raises SettingsMismatch on any difference."""
        self._check_model()
        for command in self.prepare():
            self.write(command)
        self.wait()
        self._set(self.settings(start, stop))

    def set_channel(self, c: int, channel: Channel) -> None:
        """Set and verify input `c` alone: no abort or reset, so the rest of
        a running measurement stays as it is.  Raises SettingsMismatch on any
        difference."""
        if c not in CHANNELS:
            raise ValueError(f"channel {c}: not one of {CHANNELS}")
        self._check_model()
        self._set(self.channel_settings(c, channel))

    def _check_model(self) -> None:
        if self.MODEL not in (identity := self.identity()):
            raise SettingsMismatch(
                f"{self.resource_name}: not a {self.MODEL}", [identity]
            )

    def _set(self, settings: list[Setting]) -> None:
        self.apply(settings)
        if mismatches := self.verify(settings):
            raise SettingsMismatch(
                f"{self.resource_name}: settings differ",
                [str(m) for m in mismatches],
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

    def clear_errors(self) -> None:
        """Drain the error queue, logging what it held."""
        for error in self.errors():
            logger.info("%s: cleared queued error %s", self.resource_name, error)
