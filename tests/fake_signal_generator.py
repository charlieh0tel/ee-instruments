"""A signal generator that keeps what it is told."""

from typing import Self

from ee_instruments.signal_generator import Coupling, SignalGenerator


class FakeGenerator(SignalGenerator):
    """A SignalGenerator that keeps what it was told, in order."""

    FREQUENCY_RANGE_HZ = (100e3, 2e9)
    POWER_RANGE_DBM = (-100.0, 10.0)

    def __init__(self) -> None:
        # ("open",), ("output", on), ("power", dBm), ("frequency", Hz),
        # ("fm", rate Hz, deviation Hz), ("fm off",), ...
        self.calls: list[tuple[object, ...]] = []

    def open(self) -> Self:
        self.calls.append(("open",))
        return self

    def close(self) -> None:
        self.calls.append(("close",))

    def reset(self) -> None:
        self.calls.append(("reset",))

    def preset(self) -> None:
        self.calls.append(("preset",))

    def set_output(self, on: bool) -> None:
        self.calls.append(("output", on))

    def set_fm(self, *, rate_hz: float, deviation_hz: float) -> None:
        self.calls.append(("fm", rate_hz, deviation_hz))

    def set_external_fm(
        self, *, deviation_hz: float, coupling: Coupling = Coupling.AC
    ) -> None:
        self.calls.append(("external fm", deviation_hz, coupling))

    def set_fm_off(self) -> None:
        self.calls.append(("fm off",))

    def _set_frequency(self, frequency_hz: float) -> None:
        self.calls.append(("frequency", frequency_hz))

    def _set_power(self, power_dBm: float) -> None:
        self.calls.append(("power", power_dBm))
