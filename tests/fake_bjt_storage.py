"""An NPN transistor in its storage time circuit, simulated: a supply and a
load at the collector, a generator's two outputs at the base, and a scope."""

from typing import Self

import numpy as np

from ee_instruments.bjt_storage import BASE, COLLECTOR, DRIVE, SOURCE_OHM
from ee_instruments.function_generator import Waveform
from ee_instruments.keysight_33500b import Channel, Keysight33500B
from ee_instruments.keysight_mso import (
    AcquireType,
    ChannelSetup,
    EdgeTrigger,
    KeysightMSO,
    Timebase,
)
from ee_instruments.power_supply import Limits, Measurement
from ee_instruments.sampled import FloatArray
from ee_instruments.sampled import Waveform as Trace
from ee_instruments.siglent_spd1000x import SiglentSPD1000X

BASE_OHM = 1.0
VBE_V, STORED_V, VCE_ON_V = 0.8, 0.7, 0.1
# The collector's rise is straight, over this.
RISE_S = 0.5e-6
SAMPLES = 16000


class Circuit:
    """The device, its leads and what drives it."""

    def __init__(self) -> None:
        self.storage_s = 4e-6
        # The collector's peak, times the supply's voltage.
        self.peak = 2.0
        self.shorted = False
        # The leads off, and base and emitter swapped.
        self.collector_open = False
        self.base_open = False
        self.drive_open = False
        self.swapped = False
        self.supply_v = 0.0
        self.supply_on = False
        self.waveforms: dict[int, Waveform] = {}
        self.outputs: dict[int, bool] = {}
        self.now = 0.0
        # What was turned on or off, and the phases started, in order.
        self.log: list[tuple[str, bool]] = []

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def switch(self, name: str, on: bool) -> None:
        self.log.append((name, on))

    def off(self) -> bool:
        return not self.supply_on and not any(self.outputs.values())


class FakeSupply(SiglentSPD1000X):
    def __init__(self, circuit: Circuit) -> None:
        self.circuit = circuit
        self.resource_name = "supply"

    def __enter__(self) -> Self:
        return self

    def close(self) -> None: ...

    def identity(self) -> str:
        return "Siglent Technologies,SPD1305X,SPD0,1.0"

    def _set_limits(self, limits: Limits, *, channel: str) -> None:
        self.circuit.supply_v = limits.voltage_v

    def _set_output(self, on: bool, *, channel: str | None) -> None:
        self.circuit.supply_on = on
        self.circuit.switch("supply", on)

    def _measure(self, *, channel: str) -> Measurement:
        if self.circuit.shorted:
            return Measurement(voltage_v=0.8, current_a=0.1)
        return Measurement(voltage_v=self.circuit.supply_v, current_a=0.0)


class FakeChannel(Channel):
    circuit: Circuit

    def _set_waveform(self, waveform: Waveform) -> None:
        assert not self.circuit.outputs.get(self.channel)
        self.circuit.waveforms[self.channel] = waveform

    def set_output(self, on: bool) -> None:
        self.circuit.outputs[self.channel] = on
        self.circuit.switch(f"drive {self.channel}", on)


class FakeGenerator(Keysight33500B):
    def __init__(self, circuit: Circuit) -> None:
        self.circuit = circuit
        self.resource_name = "generator"

    def __enter__(self) -> Self:
        return self

    def close(self) -> None: ...

    def identity(self) -> str:
        return "Agilent Technologies,33512B,MY0,5.03"

    def channel(self, *, channel: int) -> Channel:
        made = FakeChannel(self, channel=channel)
        made.circuit = self.circuit
        return made

    def synchronize_phases(self) -> None:
        self.circuit.switch("phases", True)


class FakeScope(KeysightMSO):
    def __init__(self, circuit: Circuit) -> None:
        self.circuit = circuit
        self.resource_name = "scope"
        self.channels: dict[int, ChannelSetup] = {}
        # The averages of each acquisition; None for a pulse alone.
        self.counts: list[int | None] = []
        self.times: FloatArray = np.zeros(0)
        self.trigger: EdgeTrigger | None = None
        # Raised by an acquisition.
        self.fails: BaseException | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None: ...

    def identity(self) -> str:
        return "AGILENT TECHNOLOGIES,MSO-X 4054A,MY0,7.6"

    def set_main_timebase(self) -> None: ...

    def set_real_time(self) -> None: ...

    def set_channel(self, setup: ChannelSetup, *, channel: int) -> None:
        self.channels[channel] = setup

    def set_timebase(self, timebase: Timebase) -> None:
        half_s = 5 * timebase.scale_s
        self.times = np.linspace(
            timebase.position_s - half_s, timebase.position_s + half_s, SAMPLES
        )

    def set_edge_trigger(self, trigger: EdgeTrigger) -> None:
        self.trigger = trigger

    def set_acquire_type(
        self, acquire_type: AcquireType, *, averages: int | None = None
    ) -> None:
        self.counts.append(averages)

    def acquire_single(self, *, timeout_s: float, cancelled: object = None) -> bool:
        circuit = self.circuit
        assert circuit.supply_on
        assert circuit.outputs == {1: True, 2: True}
        assert circuit.waveforms[1] == circuit.waveforms[2]
        if self.fails is not None:
            raise self.fails
        assert self.trigger is not None
        if self.trigger.channel == DRIVE:
            return not circuit.drive_open
        return not circuit.collector_open

    def waveform(self, channel: int, *, points: int | None = None) -> Trace:
        """The pulse from 0 s, as the leads let it be, held to the
        screen."""
        circuit, t = self.circuit, self.times
        pulses = circuit.waveforms[1]
        assert pulses.amplitude is not None
        assert pulses.duty_cycle_pct is not None
        assert pulses.frequency_hz is not None
        high_v = pulses.offset_v + pulses.amplitude / 2
        low_v = pulses.offset_v - pulses.amplitude / 2
        end_s = pulses.duty_cycle_pct / 100 / pulses.frequency_hz
        risen_s = end_s + circuit.storage_s
        within = (t >= 0) & (t < end_s)
        stored = (t >= end_s) & (t < risen_s + RISE_S)
        ohm = SOURCE_OHM + BASE_OHM
        ib = np.where(within, (high_v - VBE_V) / ohm, 0.0)
        ib = np.where(stored, (low_v - STORED_V) / ohm, ib)
        if circuit.base_open:
            ib = np.zeros_like(t)
        drive = np.where(within, high_v, low_v) - SOURCE_OHM * ib
        supply_v = circuit.supply_v
        up_s = risen_s + RISE_S
        collector = np.interp(
            t,
            [0, 1e-9, risen_s, up_s, up_s + 1e-7, up_s + 2e-7],
            [supply_v, *[VCE_ON_V] * 2, supply_v, circuit.peak * supply_v, supply_v],
        )
        if circuit.base_open:
            collector = np.full_like(t, supply_v)
        if circuit.swapped:
            collector = np.where(within, 0.8 * supply_v, supply_v)
        if circuit.collector_open:
            collector = np.zeros_like(t)
        volts = {DRIVE: drive, BASE: drive - BASE_OHM * ib, COLLECTOR: collector}
        setup = self.channels[channel]
        half_v = 4 * setup.scale_v
        low, high = setup.offset_v - half_v, setup.offset_v + half_v
        found = volts[channel].copy()
        found[volts[channel] < low] = -np.inf
        found[volts[channel] > high] = np.inf
        return Trace(t, found)
