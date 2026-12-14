"""A signal generator, whatever its command language.

SCPI models (the SMB100A) build on `ScpiInstrument` as well; the HP 8662A and
8663A speak HP-IB program codes.  Each model gives its frequency and power
ranges as class data, checked here before anything is sent.
"""

from abc import ABC, abstractmethod
from typing import ClassVar, Self

from ee_instruments.units import check_range


class SignalGenerator(ABC):
    """A CW source: frequency, power and output on or off."""

    # Lowest and highest settable frequency, Hz, and power, dBm.
    FREQUENCY_RANGE_HZ: ClassVar[tuple[float, float]]
    POWER_RANGE_DBM: ClassVar[tuple[float, float]]

    def __enter__(self) -> Self:
        return self.open()

    def __exit__(self, *args: object) -> None:
        self.close()

    @abstractmethod
    def open(self) -> Self: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def reset(self) -> None:
        """Clear the instrument's interface or state."""

    @abstractmethod
    def system_preset(self) -> None:
        """The instrument's preset settings, output off."""

    @abstractmethod
    def set_output(self, on: bool) -> None: ...

    @abstractmethod
    def set_fm(self, *, rate_hz: float, deviation_hz: float) -> None:
        """FM from the internal modulation source.  Raises ValueError for a
        rate the model's source cannot make."""

    @abstractmethod
    def _set_frequency(self, frequency_hz: float) -> None: ...

    @abstractmethod
    def _set_power(self, power_dBm: float) -> None: ...

    def set_frequency(self, frequency_hz: float) -> None:
        """Raises ValueError outside the model's range."""
        check_range("frequency", frequency_hz, self.FREQUENCY_RANGE_HZ, unit="Hz")
        self._set_frequency(frequency_hz)

    def set_power(self, power_dBm: float) -> None:
        """Raises ValueError outside the model's range."""
        check_range("power", power_dBm, self.POWER_RANGE_DBM, unit="dBm")
        self._set_power(power_dBm)
