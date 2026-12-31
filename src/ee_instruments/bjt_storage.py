"""The storage time of an NPN bipolar transistor: a supply and a resistor at
the collector, both outputs of a Keysight 33500B in parallel at the base,
and a Keysight scope.

    with StorageBench(supply=supply, generator=generator, scope=scope,
                      device=device, limits=limits, test=profile.storage) as bench:
        bench.check_leads()
        for record in bench.records():
            storage_times(record, load_ohm=profile.storage.load_ohm)

The wiring is docs/testing/bjt_storage_wiring_npn.png: scope channel 1 at the
generator's side of the base's resistor, 3 at the base, 2 at the collector,
10:1 probes.  The supply has one channel.

The base is driven on with IC / beta for the pulse, then off with as much
reversed.  The storage time is from IB's fall to 90% of its value in the
pulse to the collector's rise by 10% of its way back to the supply's
voltage; the rise time is from there to 90%.  IB is computed from the
generator's set level, channel 1 and the generator's own resistance, not
from the base's resistor: two probes' gains differ by more than its voltage
allows.  The scope triggers on the collector, where the drive's noise does
not reach.

Every output is off at the start.  The supply goes on first and off first:
the pulses then empty the capacitors at the load.
"""

import logging
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Self, TypeVar

import numpy as np
import pyvisa

from ee_instruments import bjt_data
from ee_instruments.bjt_profile import Device, Polarity, RunLimits, StorageTest
from ee_instruments.function_generator import Function, Load, Waveform
from ee_instruments.keysight_33500b import CHANNELS, Keysight33500B
from ee_instruments.keysight_mso import (
    AcquireType,
    ChannelSetup,
    EdgeTrigger,
    KeysightMSO,
    Slope,
    Sweep,
    Timebase,
)
from ee_instruments.power_supply import Limits, PowerSupply
from ee_instruments.sampled import FloatArray
from ee_instruments.sampled import Waveform as Trace
from ee_instruments.scpi import Connection
from ee_instruments.units import PERCENT

logger = logging.getLogger(__name__)

# What a results file says its test is.
TEST = "storage"
# Two 50 ohm outputs in parallel.
SOURCE_OHM = 25.0
# The scope's channels, and their probes' ratio.
DRIVE, COLLECTOR, BASE = 1, 2, 3
PROBE = 10.0
# What the levels allow for: VCE in saturation, and VBE with its leads,
# driven on and while the stored charge holds it.
VCE_ON_V = 0.15
VBE_ON_V = 0.9
VBE_STORED_V = 0.7
# The junction's reverse rating taken where the device's entry has none.
ASSUMED_VEBO_V = 5.0
# The supply's current limit: the capacitors at the load give the pulses.
SUPPLY_A = 0.1
# With the base not driven the supply gives this at most, at this part of
# its voltage at least.
IDLE_A = 0.02
IDLE_PART = 0.95
# For the capacitors: to charge, and for the pulses to empty them.
CHARGE_S = 1.2
DISCHARGE_S = 2.5
# From the pulses' start to an acquisition.
START_S = 0.3
# An acquisition's time, more than its averages take.
ACQUIRE_S = 5.0
ACQUIRE_FACTOR = 4
# The lead check: the supply and the generator's levels, a small base
# current; and what tells a fault.
CHECK_SUPPLY_V = 2.0
CHECK_HIGH_V = 2.0
CHECK_LOW_V = -0.5
CHECK_TRIGGER_V = 0.4
CHECK_FALLEN_V = 0.5
CHECK_LEVEL_V = 0.15
# The drive is at least this with no current drawn from it, and a junction's
# voltage at least this.
CHECK_UNLOADED_V = 1.6
CHECK_VBE_V = 0.4
# Scope scales, volts a division, and the divisions of a screen.
SCALES_V = tuple(
    digit * 10.0**power for power in range(-2, 3) for digit in (1.0, 2.0, 5.0)
)
SCREEN = 8
# The collector's zero is this many divisions from the bottom, and the
# screen reaches this many times the supply's voltage: it peaks as the
# load's and the leads' inductance is cut off.
BELOW_ZERO = 1
PEAK_FACTOR = 4
# The drive's screen goes to this, or more, and spans this much more than
# the drive.
DRIVE_TOP_V = 1.6
DRIVE_MARGIN = 1.1
# A record starts before the pulse and ends after it by these parts of the
# pulse's width.
BEFORE, AFTER = 0.1, 0.5
# Parts of the width: what is before the pulse, where the drive and the
# collector are settled in it, and from where its end is looked for.
IDLE_END = -0.04
DRIVE_SETTLED = (0.6, 0.9)
COLLECTOR_SETTLED = (0.8, 0.96)
END_FROM = 0.94
# The reversed IB is read from this long after the drive's edge, for this
# long or this part of the storage time.
EDGE_S = 0.15e-6
REVERSE_S = 0.3e-6
REVERSE_PART = 0.5
# Averaged over this long, IB's edge and the collector's.
SMOOTH_IB_S = 45e-9
SMOOTH_COLLECTOR_S = 25e-9
# Tries at an instrument that refuses the connection.
OPEN_TRIES = 3
OPEN_RETRY_S = 4.0
COLUMNS = (
    "time",
    "ic_set_a",
    "ic_a",
    "ib_on_a",
    "ib_off_a",
    "vbe_v",
    "storage_s",
    "rise_s",
    "peak_v",
    "waveforms",
)

C = TypeVar("C", bound=Connection)


@dataclass(frozen=True, kw_only=True)
class Levels:
    """What an IC takes: the supply's voltage, and the generator's levels
    with no load on it."""

    ic_a: float
    supply_v: float
    high_v: float
    low_v: float


@dataclass(frozen=True, kw_only=True, eq=False)
class Record:
    """The averaged pulse at an IC: each sample's time from the collector's
    fall, and the voltages of the drive, the collector and the base."""

    time: datetime
    levels: Levels
    width_s: float
    times: FloatArray
    drive: FloatArray
    collector: FloatArray
    base: FloatArray


@dataclass(frozen=True, kw_only=True)
class StorageTimes:
    """What a record shows."""

    ic_a: float
    # In the pulse, and while the stored charge goes, negative.
    ib_on_a: float
    ib_off_a: float
    vbe_v: float
    storage_s: float
    # The collector's, 10% to 90%.
    rise_s: float
    peak_v: float


@dataclass(frozen=True, kw_only=True)
class LeadCheck:
    """The voltages before a small pulse and in it."""

    drive_v: tuple[float, float]
    collector_v: tuple[float, float]
    base_v: tuple[float, float]

    def __str__(self) -> str:
        return ", ".join(
            f"{name} {before:.2f} V then {within:.2f} V"
            for name, (before, within) in (
                ("drive", self.drive_v),
                ("base", self.base_v),
                ("collector", self.collector_v),
            )
        )

    def fault(self) -> str | None:
        """What is wrong with the leads; None if nothing."""
        if abs(self.drive_v[0] - CHECK_LOW_V) > CHECK_LEVEL_V:
            return (
                "the drive is not at the generator's low level: one of its outputs,"
                f" or channel {DRIVE}'s probe, is off"
            )
        if abs(self.base_v[0] - self.drive_v[0]) > CHECK_LEVEL_V:
            return (
                "the base is not at the drive's voltage before the pulse: the base's"
                f" resistor or channel {BASE}'s probe is off, or the junction leaks"
            )
        if self.collector_v[0] < IDLE_PART * CHECK_SUPPLY_V:
            return (
                "no supply voltage at the collector: the lead from the supply's +"
                f" through the load to the collector, or channel {COLLECTOR}'s"
                " probe, is off"
            )
        if self.drive_v[1] > CHECK_UNLOADED_V:
            return "the base draws no current: the base's or the emitter's lead is off"
        if self.base_v[1] < CHECK_VBE_V:
            return "the base is shorted to the emitter"
        if self.collector_v[1] > CHECK_FALLEN_V:
            return (
                "the collector does not fall in the pulse: base and emitter"
                " swapped, or a device with little gain"
            )
        return None


def levels(test: StorageTest, *, ic_a: float) -> Levels:
    """The voltages for an IC, to 10 mV."""
    ib_ohm = ic_a / test.beta * (SOURCE_OHM + test.base_ohm)
    return Levels(
        ic_a=ic_a,
        supply_v=round(ic_a * test.load_ohm + VCE_ON_V, 2),
        high_v=round(VBE_ON_V + ib_ohm, 2),
        low_v=round(VBE_STORED_V - ib_ohm, 2),
    )


def _pulses(test: StorageTest, *, high_v: float, low_v: float) -> Waveform:
    return Waveform(
        function=Function.SQUARE,
        load=Load.HIGH_IMPEDANCE,
        frequency_hz=test.rate_hz,
        amplitude=high_v - low_v,
        offset_v=(high_v + low_v) / 2,
        duty_cycle_pct=test.width_s * test.rate_hz * PERCENT,
    )


def check(run: RunLimits, device: Device, test: StorageTest) -> None:
    """Raises ValueError if the test passes a limit of the run or a rating
    of the device, or the supply's average current its limit."""
    if device.polarity is not Polarity.NPN:
        raise ValueError(f"{device.name}: storage time is wired for NPN only")
    vebo_v = ASSUMED_VEBO_V if device.vebo_v is None else device.vebo_v
    for ic_a in test.ic_points_a:
        needed = levels(test, ic_a=ic_a)
        for what, value, most, unit in (
            ("IC", ic_a, run.ic_a, "A"),
            ("IB", ic_a / test.beta, run.ib_a, "A"),
            ("the supply", needed.supply_v, run.vce_v, "V"),
            ("the base, reversed,", -needed.low_v, vebo_v, "V"),
            ("the duty", test.width_s * test.rate_hz, run.duty, ""),
            (
                "the supply's average current",
                ic_a * test.width_s * test.rate_hz,
                SUPPLY_A / 2,
                "A",
            ),
        ):
            if value > most:
                raise ValueError(
                    f"at IC {ic_a:g} A {what} is {value:.3g} {unit}, above"
                    f" {most:.3g} {unit}"
                )


def _scale(span_v: float, divisions: float) -> float:
    """The least scale that has `span_v` in so many divisions."""
    for scale in SCALES_V:
        if scale * divisions >= span_v:
            return scale
    raise ValueError(f"no scope scale for {span_v:g} V in {divisions:g} divisions")


@contextmanager
def connected(instrument: C) -> Iterator[C]:
    """The instrument open, tried again if it refuses the connection."""
    for left in reversed(range(OPEN_TRIES)):
        try:
            opened = instrument.__enter__()
            break
        except pyvisa.errors.VisaIOError as error:
            refused = pyvisa.constants.StatusCode.error_resource_not_found
            if error.error_code != refused or not left:
                raise
            logger.warning("%s: refused; again", instrument.resource_name)
            time.sleep(OPEN_RETRY_S)
    try:
        yield opened
    finally:
        instrument.close()


class StorageBench:
    """The circuit, its instruments open.  Raises ValueError, when made, for
    a test the device or the instruments do not have the range for."""

    def __init__(
        self,
        *,
        supply: PowerSupply,
        generator: Keysight33500B,
        scope: KeysightMSO,
        device: Device,
        limits: RunLimits,
        test: StorageTest,
    ) -> None:
        check(limits, device, test)
        self.supply = supply
        self.generator = generator
        self.outputs = [generator.channel(channel=each) for each in CHANNELS]
        self.scope = scope
        self.device = device
        self.test = test
        for ic_a in test.ic_points_a:
            needed = levels(test, ic_a=ic_a)
            supply.check_limits(Limits(voltage_v=needed.supply_v, current_a=SUPPLY_A))
            pulses = _pulses(test, high_v=needed.high_v, low_v=needed.low_v)
            for output in self.outputs:
                output.check_waveform(pulses)

    def __enter__(self) -> Self:
        with ExitStack() as stack:
            self._push_off(stack)
        self.scope.set_main_timebase()
        self.scope.set_real_time()
        return self

    def __exit__(self, *args: object) -> None:
        with ExitStack() as stack:
            self._push_off(stack)

    def _push_off(self, stack: ExitStack[bool | None]) -> None:
        """The supply off, then the drive, each whatever the other does."""
        for output in self.outputs:
            stack.callback(output.set_output, False)
        stack.callback(self.supply.set_output, False)

    @contextmanager
    def _pulsing(
        self, *, supply_v: float, high_v: float, low_v: float
    ) -> Iterator[None]:
        """The supply on, found not loaded, then the drive; at the end the
        supply off, then, the capacitors empty, the drive."""
        pulses = _pulses(self.test, high_v=high_v, low_v=low_v)
        for output in self.outputs:
            output.set_waveform(pulses)
        self.generator.synchronize_phases()
        with ExitStack() as stack:
            for output in self.outputs:
                stack.callback(output.set_output, False)
            stack.callback(time.sleep, DISCHARGE_S)
            stack.callback(self.supply.set_output, False)
            self.supply.set_limits(Limits(voltage_v=supply_v, current_a=SUPPLY_A))
            self.supply.set_output(True)
            time.sleep(CHARGE_S)
            idle = self.supply.measure()
            if idle.voltage_v < IDLE_PART * supply_v or idle.current_a > IDLE_A:
                raise RuntimeError(
                    f"the supply, set to {supply_v:g} V, gives {idle.voltage_v:.2f} V"
                    f" and {idle.current_a:.3f} A with the base not driven: collector"
                    " shorted to emitter, or the wiring"
                )
            for output in self.outputs:
                output.set_output(True)
            time.sleep(START_S)
            yield

    def _set_drive_channels(self, *, low_v: float) -> None:
        span_v = DRIVE_TOP_V - low_v
        setup = ChannelSetup(
            scale_v=_scale(span_v * DRIVE_MARGIN, SCREEN),
            offset_v=(DRIVE_TOP_V + low_v) / 2,
            probe=PROBE,
            bandwidth_limit=True,
        )
        for channel in (DRIVE, BASE):
            self.scope.set_channel(setup, channel=channel)

    def _set_collector_channel(self, *, supply_v: float) -> None:
        scale_v = _scale(PEAK_FACTOR * supply_v, SCREEN - BELOW_ZERO)
        self.scope.set_channel(
            ChannelSetup(
                scale_v=scale_v,
                offset_v=(SCREEN / 2 - BELOW_ZERO) * scale_v,
                probe=PROBE,
                bandwidth_limit=True,
            ),
            channel=COLLECTOR,
        )

    def _acquire(self, trigger: EdgeTrigger, *, averages: int | None) -> bool:
        """A record of the pulse, or of `averages` of them.  False if no
        trigger came."""
        width_s = self.test.width_s
        self.scope.set_timebase(
            Timebase.spanning(start_s=-BEFORE * width_s, end_s=(1 + AFTER) * width_s)
        )
        self.scope.set_edge_trigger(trigger)
        self.scope.set_acquire_type(
            AcquireType.NORMAL if averages is None else AcquireType.AVERAGE,
            averages=averages,
        )
        pulses = averages or 1
        return self.scope.acquire_single(
            timeout_s=ACQUIRE_S + ACQUIRE_FACTOR * pulses / self.test.rate_hz
        )

    def check_leads(self) -> LeadCheck:
        """A pulse with a low voltage and a small base current.  Raises
        RuntimeError, naming the lead most likely off, unless the collector
        is at the supply's voltage before it and falls in it."""
        self._set_drive_channels(low_v=CHECK_LOW_V)
        self._set_collector_channel(supply_v=CHECK_SUPPLY_V)
        trigger = EdgeTrigger(
            channel=DRIVE,
            level_v=CHECK_TRIGGER_V,
            slope=Slope.POSITIVE,
            sweep=Sweep.NORMAL,
        )
        with self._pulsing(
            supply_v=CHECK_SUPPLY_V, high_v=CHECK_HIGH_V, low_v=CHECK_LOW_V
        ):
            if not self._acquire(trigger, averages=None):
                raise RuntimeError(
                    f"no pulse at channel {DRIVE}: the generator's leads or the probe"
                    " is off"
                )
            found = LeadCheck(
                drive_v=self._before_and_within(DRIVE),
                collector_v=self._before_and_within(COLLECTOR),
                base_v=self._before_and_within(BASE),
            )
        if (fault := found.fault()) is not None:
            raise RuntimeError(f"{fault} ({found})")
        return found

    def _waveform(self, channel: int) -> Trace:
        """A channel's record, a clipped sample infinite.  Raises
        RuntimeError for one with samples not acquired."""
        wave = self.scope.waveform(channel)
        if holes := np.count_nonzero(np.isnan(wave.volts)):
            raise RuntimeError(f"channel {channel}: {holes} samples not acquired")
        return wave

    def _before_and_within(self, channel: int) -> tuple[float, float]:
        wave, width_s = self._waveform(channel), self.test.width_s
        return (
            _median(wave.times, wave.volts, before_s=IDLE_END * width_s),
            _median(
                wave.times,
                wave.volts,
                after_s=DRIVE_SETTLED[0] * width_s,
                before_s=DRIVE_SETTLED[1] * width_s,
            ),
        )

    def record(self, *, ic_a: float) -> Record:
        """The pulse at an IC.  Raises RuntimeError if the collector does
        not fall."""
        needed = levels(self.test, ic_a=ic_a)
        self._set_drive_channels(low_v=needed.low_v)
        self._set_collector_channel(supply_v=needed.supply_v)
        trigger = EdgeTrigger(
            channel=COLLECTOR,
            level_v=needed.supply_v / 2,
            slope=Slope.NEGATIVE,
            sweep=Sweep.NORMAL,
        )
        with self._pulsing(
            supply_v=needed.supply_v, high_v=needed.high_v, low_v=needed.low_v
        ):
            if not self._acquire(trigger, averages=self.test.averages):
                raise RuntimeError(f"no pulse at the collector at IC {ic_a:g} A")
            drive, collector, base = (
                self._waveform(each) for each in (DRIVE, COLLECTOR, BASE)
            )
        return Record(
            time=datetime.now().astimezone(),
            levels=needed,
            width_s=self.test.width_s,
            times=drive.times,
            drive=drive.volts,
            collector=collector.volts,
            base=base.volts,
        )

    def records(self) -> Iterator[Record]:
        """Each IC's, from the least, as often as the test repeats it.
        Raises RuntimeError before an IC at which the collector's peak, in
        proportion to IC, would pass VCEO, or was off the scope's screen,
        so is not known."""
        ratio = 0.0
        for ic_a in self.test.ic_points_a:
            if ratio == np.inf:
                raise RuntimeError(
                    f"not run at IC {ic_a:g} A: the collector's peak was off the"
                    " scope's screen"
                )
            if (peak_v := ratio * ic_a) > self.device.vceo_v:
                raise RuntimeError(
                    f"not run at IC {ic_a:g} A: the collector would peak near"
                    f" {peak_v:.0f} V, above {self.device.name}'s"
                    f" {self.device.vceo_v:g} V"
                )
            for _ in range(self.test.repeats):
                found = self.record(ic_a=ic_a)
                ratio = max(ratio, float(found.collector.max()) / ic_a)
                yield found


def _median(
    times: FloatArray,
    volts: FloatArray,
    *,
    after_s: float = -np.inf,
    before_s: float = np.inf,
) -> float:
    """Of the samples between two times.  Raises RuntimeError if there are
    none."""
    within = volts[(times > after_s) & (times < before_s)]
    if not within.size:
        raise RuntimeError(f"no samples from {after_s:g} s to {before_s:g} s")
    return float(np.median(within))


def _smooth(record: Record, volts: FloatArray, over_s: float) -> FloatArray:
    """The running mean over about `over_s`."""
    step_s = float(record.times[1] - record.times[0])
    count = max(1, round(over_s / step_s))
    return np.convolve(volts, np.ones(count) / count, "same")


def _crossing(
    times: FloatArray, values: FloatArray, level: float, *, after_s: float, what: str
) -> float:
    """When `values` first rises through `level` after a time."""
    [found] = np.nonzero((times > after_s) & (values > level))
    if not found.size or found[0] == 0:
        raise RuntimeError(f"{what}: not in the record")
    at = int(found[0])
    before, after = float(values[at - 1]), float(values[at])
    if before > level:
        raise RuntimeError(f"{what}: before it was looked for")
    if not (np.isfinite(before) and np.isfinite(after)):
        raise RuntimeError(f"{what}: clipped by the scope's screen")
    part = (level - before) / (after - before)
    return float(times[at - 1] + part * (times[at] - times[at - 1]))


def storage_times(record: Record, *, load_ohm: float) -> StorageTimes:
    """Raises RuntimeError for a record without the pulse's end or the
    collector's rise."""
    times, width_s = record.times, record.width_s

    def settled(volts: FloatArray, parts: tuple[float, float]) -> float:
        return _median(
            times, volts, after_s=parts[0] * width_s, before_s=parts[1] * width_s
        )

    idle_s = IDLE_END * width_s
    # Across the base's resistor: its shape is IB's, whatever its scale.
    across = record.drive - record.base
    ib = _smooth(record, across - _median(times, across, before_s=idle_s), SMOOTH_IB_S)
    end_s = _crossing(
        times,
        -ib,
        -0.9 * settled(ib, DRIVE_SETTLED),
        after_s=END_FROM * width_s,
        what="the end of the drive",
    )
    off_v = _median(times, record.collector, before_s=idle_s)
    on_v = settled(record.collector, COLLECTOR_SETTLED)
    collector = _smooth(record, record.collector, SMOOTH_COLLECTOR_S)
    tenth_s, ninetieth_s = (
        _crossing(
            times,
            collector,
            on_v + part * (off_v - on_v),
            after_s=end_s,
            what=f"the collector's rise by {part * PERCENT:g}%",
        )
        for part in (0.1, 0.9)
    )
    storage_s = tenth_s - end_s
    reversed_v = _median(
        times,
        record.drive,
        after_s=end_s + EDGE_S,
        before_s=end_s + max(REVERSE_S, REVERSE_PART * storage_s),
    )
    return StorageTimes(
        ic_a=(off_v - on_v) / load_ohm,
        ib_on_a=(record.levels.high_v - settled(record.drive, DRIVE_SETTLED))
        / SOURCE_OHM,
        ib_off_a=(record.levels.low_v - reversed_v) / SOURCE_OHM,
        vbe_v=settled(record.base, DRIVE_SETTLED),
        storage_s=storage_s,
        rise_s=ninetieth_s - tenth_s,
        peak_v=float(record.collector[times > end_s].max()),
    )


def write_waveforms(record: Record, path: Path) -> None:
    """A record as a NumPy .npz, not over one there."""
    with path.open("xb") as file:
        np.savez_compressed(
            file,
            times_s=record.times,
            drive_v=record.drive,
            collector_v=record.collector,
            base_v=record.base,
            ic_set_a=record.levels.ic_a,
            supply_v=record.levels.supply_v,
            high_v=record.levels.high_v,
            low_v=record.levels.low_v,
            width_s=record.width_s,
        )


def write_times(
    path: Path,
    notes: Mapping[str, str],
    found: Sequence[tuple[Record, StorageTimes, str]],
) -> None:
    """The results of a device: a row each record, with its waveforms'
    file name."""
    shown = bjt_data.shown
    bjt_data.write_rows(
        path,
        notes,
        COLUMNS,
        (
            (
                record.time.isoformat(timespec="milliseconds"),
                shown(record.levels.ic_a),
                shown(each.ic_a),
                shown(each.ib_on_a),
                shown(each.ib_off_a),
                shown(each.vbe_v),
                shown(each.storage_s),
                shown(each.rise_s),
                shown(each.peak_v),
                waveforms,
            )
            for record, each, waveforms in found
        ),
    )
