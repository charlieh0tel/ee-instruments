"""A DC power supply, of one channel or several, whatever its command
language.

    supply.set_limits(Limits(voltage_v=5.0, current_a=0.5))
    supply.set_output(True)
    supply.measure()

`set_limits()` programs a channel's voltage and current limit, checked
against its range (`RANGES`) before anything is sent; `limits()` reads
them, and `measure()` reads the voltage and current at its terminals.
`set_output()` turns the output on or off, and `output()` says which it is.

Each takes `channel=`, one of `RANGES`.  A supply of one channel needs none
named; one of several raises ValueError without it: there is no default.
A supply whose one switch is every channel's (`SWITCHED_TOGETHER`) is the
exception: `set_output()` and `output()` are of all of them, and naming one
raises ValueError.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from typing import ClassVar, Self

from ee_instruments.units import check_range


@dataclass(frozen=True, kw_only=True)
class Range:
    """What a channel can be programmed to: (least, most)."""

    voltage_v: tuple[float, float]
    current_a: tuple[float, float]


@dataclass(frozen=True, kw_only=True)
class Limits:
    """A channel's programmed voltage and its current limit."""

    voltage_v: float
    current_a: float


@dataclass(frozen=True, kw_only=True)
class Measurement:
    """The voltage and current measured at a channel's terminals."""

    voltage_v: float
    current_a: float


class PowerSupply(ABC):
    """A source of DC."""

    # Each channel's range, by its name in the supply's own language, in
    # the supply's order.
    RANGES: Mapping[str, Range]
    # One switch turns every channel on or off.
    SWITCHED_TOGETHER: ClassVar[bool] = False

    def __enter__(self) -> Self:
        return self.open()

    def __exit__(self, *args: object) -> None:
        self.close()

    @abstractmethod
    def open(self) -> Self: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def _set_limits(self, limits: Limits, *, channel: str) -> None: ...

    @abstractmethod
    def _limits(self, *, channel: str) -> Limits: ...

    @abstractmethod
    def _measure(self, *, channel: str) -> Measurement: ...

    @abstractmethod
    def _set_output(self, on: bool, *, channel: str | None) -> None:
        """`channel` is None if SWITCHED_TOGETHER, and only then."""

    @abstractmethod
    def _output(self, *, channel: str | None) -> bool:
        """`channel` as _set_output()'s."""

    def _channel(self, channel: str | None) -> str:
        """The channel named, or the only one."""
        if channel is None:
            if len(self.RANGES) == 1:
                return next(iter(self.RANGES))
            raise ValueError(f"name a channel: one of {', '.join(self.RANGES)}")
        if channel not in self.RANGES:
            raise ValueError(f"channel {channel}: not one of {', '.join(self.RANGES)}")
        return channel

    def _switch(self, channel: str | None) -> str | None:
        """The channel whose switch is meant; None for every channel's."""
        if not self.SWITCHED_TOGETHER:
            return self._channel(channel)
        if channel is not None:
            raise ValueError(f"channel {channel}: the channels switch together")
        return None

    def check_limits(self, limits: Limits, *, channel: str | None = None) -> None:
        """Raises ValueError for limits outside the channel's range."""
        name = self._channel(channel)
        valid = self.RANGES[name]
        check_range(f"{name}: voltage", limits.voltage_v, valid.voltage_v, unit="V")
        check_range(f"{name}: current", limits.current_a, valid.current_a, unit="A")

    def set_limits(self, limits: Limits, *, channel: str | None = None) -> None:
        """Program a channel's voltage and current limit; its output stays
        on or off.  Raises ValueError outside its range, before anything is
        sent."""
        name = self._channel(channel)
        self.check_limits(limits, channel=name)
        self._set_limits(limits, channel=name)

    def limits(self, *, channel: str | None = None) -> Limits:
        """A channel's voltage and current limit as the supply has them."""
        return self._limits(channel=self._channel(channel))

    def measure(self, *, channel: str | None = None) -> Measurement:
        """The voltage and current at a channel's terminals."""
        return self._measure(channel=self._channel(channel))

    def set_output(self, on: bool, *, channel: str | None = None) -> None:
        self._set_output(on, channel=self._switch(channel))

    def output(self, *, channel: str | None = None) -> bool:
        """Whether the output is on."""
        return self._output(channel=self._switch(channel))
