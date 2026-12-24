"""A fake HP 436A, for tests of what uses one: its settled readings are
`readings` in turn."""

from typing import ClassVar, Self

from ee_instruments.hp_436a import HP436A, CalFactor, Code, Mode, Range
from ee_instruments.power_meter import Corrections


class FakeMeter:
    """An HP436A, in place of the class: `at()` and the constructor open
    it.  Each settled reading is the next of `readings`, dBm or the error
    it raises; a subclass sets its own `readings` and `settings`."""

    REFERENCE_ADJUSTMENT: ClassVar[str] = HP436A.REFERENCE_ADJUSTMENT
    readings: ClassVar[list[float | Exception]] = []
    # The range, mode and cal factor set, in order, by every instance.
    settings: ClassVar[list[Code]] = []

    def __init__(self, *args: object) -> None:
        pass

    @classmethod
    def at(cls, resource_name: str) -> Self:
        return cls(object(), resource_name)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        pass

    def set_range(self, range_: Range) -> None:
        self.settings.append(range_)

    def set_mode(self, mode: Mode) -> None:
        self.settings.append(mode)

    def set_cal_factor(self, cal_factor: CalFactor) -> None:
        self.settings.append(cal_factor)

    def set_dBm(self) -> None:
        self.set_range(Range.AUTO)
        self.set_mode(Mode.DBM)
        self.set_cal_factor(CalFactor.DISABLED)

    def corrections(self) -> Corrections:
        return Corrections(cal_factor_percent=100)

    def zero_meter(self) -> None:
        pass

    def read_with_settling_dBm(self) -> float:
        reading = self.readings.pop(0)
        if isinstance(reading, Exception):
            raise reading
        return reading
