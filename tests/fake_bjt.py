"""A transistor in its test circuit, simulated: the B2901A at the
collector, a supply behind a resistor at the base, and the multimeter that
reads the base's current.  Time is the bench's own (`Circuit.now`)."""

import math
from collections.abc import Sequence
from typing import Self

from ee_instruments.dmm import Function as MeterFunction
from ee_instruments.hp_34401a import HP34401A
from ee_instruments.keysight_b2901a import (
    RANGES,
    Function,
    Integration,
    KeysightB2901A,
    ListSweep,
    Measurement,
    MeasurementRanging,
    OutputSettings,
    Pulse,
    Ranging,
    Source,
)
from ee_instruments.power_supply import Limits, PowerSupply, Range
from ee_instruments.power_supply import Measurement as SupplyMeasurement

THERMAL_V = 0.026
SATURATION_A = 1e-14
# What a pulse takes with its commands.
SWEEP_S = 0.1
READING_S = 1e-3


class Circuit:
    """The device and what drives it."""

    def __init__(
        self, *, hfe: float = 40.0, knee_a: float = 5.0, resistor_ohm: float = 100.0
    ) -> None:
        # hFE at low IC, falling to half at the knee.
        self.hfe = hfe
        self.knee_a = knee_a
        self.resistor_ohm = resistor_ohm
        # The device's own polarity.
        self.device_sign = 1
        # The base's and emitter's leads swapped.
        self.swapped = False
        # What the base's lead carried in the last pulse, if reversed.
        self.reversed_ib: float | None = None
        # The collector's lead off.
        self.open = False
        # A collector shorted to the emitter by this, ohms.
        self.short_ohm: float | None = None
        self.supply_v = 0.0
        self.supply_on = False
        self.now = 0.0
        # Each thing done, in order: ("base", on), ("collector", on),
        # ("pulse", level, IC).
        self.log: list[tuple[object, ...]] = []

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def ib(self, *, pulsed: bool) -> float:
        """By the supply, the resistor and the junction, whose voltage is
        lower with the collector at 0 V."""
        if not self.supply_on:
            return 0.0
        low, high = 0.0, self.supply_v / self.resistor_ohm
        for _ in range(60):
            ib = (low + high) / 2
            vbe = THERMAL_V * math.log1p(ib * self.hfe / SATURATION_A)
            if not pulsed:
                vbe -= 0.1
            if ib * self.resistor_ohm + max(vbe, 0.0) > self.supply_v:
                high = ib
            else:
                low = ib
        return low

    def ic(self, ib: float) -> float:
        """Out of saturation."""
        ideal = ib * self.hfe
        return ideal / (1 + ideal / self.knee_a)

    def pulse(self, function: Function, level: float, limit: float) -> Measurement:
        size, ib = abs(level), self.ib(pulsed=True)
        ic = self.ic(ib)
        if level * self.device_sign < 0:
            # Its base-collector junction, through the base's resistor.
            self.reversed_ib = max(0.0, size - 0.6) / self.resistor_ohm
            ic = self.reversed_ib
            if self.swapped:
                self.reversed_ib, ic = 0.0, max(0.0, size - 0.6) / 0.1
        else:
            self.reversed_ib = None
        if self.open:
            ic = 0.0
        if self.short_ohm is not None:
            ic += size / self.short_ohm
        if function is Function.VOLTAGE:
            wanted = ic * min(1.0, size / 0.2)
            current, voltage, limited = min(wanted, limit), size, wanted >= limit
            if limited:
                voltage = size / 2
        else:
            limited = size > ic
            voltage, current = (limit, ic) if limited else (0.05 + 0.1 * size, size)
        self.log.append(("pulse", level, current))
        sign = math.copysign(1, level)
        return Measurement(
            voltage_v=sign * voltage,
            current_a=sign * current,
            resistance_ohm=None,
            limited=limited,
        )


class FakeSmu(KeysightB2901A):
    """What the bench uses of the B2901A."""

    def __init__(self, circuit: Circuit) -> None:
        self.circuit = circuit
        self.on = False
        self.level = math.nan
        self.current_range = 0.0
        self.settings: OutputSettings | None = None
        self.shape: Pulse | None = None
        # Raised by the pulse of this number, from 1.
        self.fails: tuple[int, BaseException] | None = None
        self.pulses = 0

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None: ...

    def identity(self) -> str:
        return "Agilent Technologies,B2901A,MY0,1.0"

    def preset(self) -> None:
        self.on = False

    def line_frequency(self) -> int:
        return 60

    def set_output(self, *, on: bool) -> None:
        if on != self.on:
            self.circuit.log.append(("collector", on))
        self.on = on

    def set_output_settings(self, *, settings: OutputSettings) -> None:
        assert not self.on
        self.settings = settings

    def set_integration(self, *, integration: Integration) -> None: ...

    def set_pulse(self, *, pulse: Pulse | None) -> None:
        self.shape = pulse

    def set_triggering(self, **_: object) -> None: ...

    def set_source_ranging(self, *, function: Function, ranging: Ranging) -> None:
        assert ranging.range in RANGES[function]

    def set_measurement_ranging(
        self, *, function: Function, ranging: MeasurementRanging
    ) -> None:
        assert ranging.range in RANGES[function]
        if function is Function.CURRENT:
            self.current_range = ranging.range

    def set_source(self, *, source: Source) -> None:
        self.level = source.level

    def sweep(self, *, sweep: object, timeout_s: float = 0.0) -> list[Measurement]:
        assert isinstance(sweep, ListSweep)
        assert self.on
        assert self.level == 0
        self.pulses += 1
        self.circuit.now += SWEEP_S
        if self.fails is not None and self.pulses == self.fails[0]:
            raise self.fails[1]
        [level] = sweep.levels
        found = self.circuit.pulse(sweep.function, level, sweep.limit)
        assert found.current_a is not None
        if abs(found.current_a) > self.current_range:
            return [
                Measurement(
                    voltage_v=found.voltage_v,
                    current_a=None,
                    resistance_ohm=None,
                    overflow=True,
                )
            ]
        return [found]


class FakeMeter(HP34401A):
    """What the base's drive uses of the multimeter."""

    def __init__(self, circuit: Circuit, *, model: str = "34461A") -> None:
        self.circuit = circuit
        self.model = model
        self.ranges: list[float | None] = []
        self.samples = 1
        self.started = 0.0

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None: ...

    def identity(self) -> str:
        return f"Agilent Technologies,{self.model},MY0,1.0"

    def configure(
        self,
        function: MeterFunction,
        *,
        range_: float | None = None,
        nplc: float | None = None,
        aperture_s: float | None = None,
    ) -> None:
        assert function is MeterFunction.DC_CURRENT
        self.ranges.append(range_)

    def set_autozero(self, on: bool) -> None: ...

    def configure_trigger(self, *, samples: int = 1, **_: object) -> None:
        self.samples = samples

    def clear(self) -> None: ...

    def initiate(self) -> None:
        self.started = self.circuit.now

    def fetch_values(self, *, timeout_s: float | None = None) -> list[float | None]:
        """The current through the last pulse, which was 5 readings, with
        a ripple of one part in a thousand."""
        idle, pulsed = (self.circuit.ib(pulsed=each) for each in (False, True))
        if self.circuit.reversed_ib is not None:
            pulsed = self.circuit.reversed_ib
        middle = self.samples // 4
        return [
            (pulsed if middle <= at < middle + 5 else idle) * (1 + 1e-3 * (at % 2))
            for at in range(self.samples)
        ]


class FakeSupply(PowerSupply):
    """The base's supply, of one channel."""

    RANGES = {"CH1": Range(voltage_v=(0.0, 30.0), current_a=(0.0, 5.0))}

    def __init__(self, circuit: Circuit) -> None:
        self.circuit = circuit
        self.set: list[Limits] = []

    def open(self) -> Self:
        return self

    def close(self) -> None: ...

    def identity(self) -> str:
        return "Siglent Technologies,SPD1305X,SPD0,1.0"

    def _set_limits(self, limits: Limits, *, channel: str) -> None:
        self.set.append(limits)
        self.circuit.supply_v = limits.voltage_v

    def _limits(self, *, channel: str) -> Limits:
        return self.set[-1]

    def _measure(self, *, channel: str) -> SupplyMeasurement:
        raise NotImplementedError

    def _set_output(self, on: bool, *, channel: str | None) -> None:
        if on != self.circuit.supply_on:
            self.circuit.log.append(("base", on))
        self.circuit.supply_on = on

    def _output(self, *, channel: str | None) -> bool:
        return self.circuit.supply_on


def switches(circuit: Circuit) -> Sequence[tuple[object, ...]]:
    """What was turned on or off, in order."""
    return [each for each in circuit.log if each[0] != "pulse"]
