"""Pulsed tests of a bipolar transistor: a B2901A at the collector, 4-wire,
and at the base a drive of its own (`BaseDrive`).

    with BjtBench(smu=smu, base=ResistorDrive(...), device=device,
                  limits=limits, pulse=profile.pulse) as bench:
        bench.check_polarity(ic_a=2.0)
        bench.preflight(ib_a=0.01, ic_a=2.0)
        bench.hfe(profile.hfe)

The B2901A's High is the collector and its Low, floating, the emitter; the
base's supply returns to the emitter.  For a PNP device the supply's leads
are reversed.  Currents and voltages are magnitudes, whatever the polarity.

`ResistorDrive` is a power supply in constant voltage, a resistor and a
multimeter, in series.  A supply in constant current does not do: its
output capacitor (about 1 mF in an SPD1305X) holds the base's voltage, not
its current, through a pulse.  VBE rises as the collector is pulsed, so IB
falls by that over the resistance; the meter therefore reads through each
pulse, and IB is what it read within it.  Without a meter IB is computed
from the supply's voltage and the resistance, VBE taken as `ASSUMED_VBE_V`:
it is off by up to `VBE_ERROR_V` over the resistance (`ib_error_a`), and by
the resistance's own error.

Each test turns the base on, then the collector, pulses, and turns the
collector off, then the base, however it ends, Ctrl-C too.  The collector's
source is limited at a current (`bjt_profile.clamp_a()`) at which no limit
of the run is passed, whatever the base does.
"""

import logging
import math
import statistics
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Self, TypeVar

from ee_instruments.bjt_profile import (
    BaseResistor,
    CurvesTest,
    Device,
    HfeTest,
    Polarity,
    Profile,
    PulseTiming,
    RunLimits,
    SaturationTest,
    check_base,
    clamp_a,
)
from ee_instruments.dmm import Function as MeterFunction
from ee_instruments.hp_34401a import HP34401A
from ee_instruments.idn import parse_idn
from ee_instruments.keysight_b2901a import (
    RANGES,
    Action,
    Function,
    Integration,
    KeysightB2901A,
    LayerSettings,
    ListSweep,
    LowTerminal,
    Measurement,
    MeasurementRanging,
    OutputSettings,
    Pulse,
    Ranging,
    Source,
    Triggering,
)
from ee_instruments.power_supply import Limits, PowerSupply

logger = logging.getLogger(__name__)

T = TypeVar("T")

# The B2901A's output at any pulse width: (up to V, A), 5990-7009EN.
SMU_ENVELOPE = ((6.0, 3.03), (21.0, 1.515), (210.0, 0.105))
# The meter's current ranges by model, from the least.  The 3 A range is
# the largest that shares its input.
METER_RANGES_A = {
    "34401A": (10e-3, 0.1, 1.0, 3.0),
    "34461A": (100e-6, 1e-3, 10e-3, 0.1, 1.0, 3.0),
}
# A range is taken for a current up to this part of it.
RANGE_FILL = 0.8
# The least current range the collector is read in: a lower one may not
# settle within a pulse.
LEAST_RANGE_A = 1e-4
# Below this part of its range the meter's offset error is large.
LEAST_OF_RANGE = 0.01
# The meter's fastest: about READING_S from one reading to the next with
# autozero off, never less than LEAST_READING_S.
METER_NPLC = 0.02
READING_S = 1.1e-3
LEAST_READING_S = 0.9e-3
# Readings taken through a pulse: a 34401A stores 512.
METER_READINGS = 500
# The base's supply: how long after a setting its voltage is there, and
# after one that lowers it by more than FALL_V: an SPD1305X's output
# capacitor empties slowly.
SETTLE_S = 1.0
FALL_SETTLE_S = 4.0
FALL_V = 0.1
# The supply's current limit above the largest IB: its accuracy, and more.
SUPPLY_MARGIN_A = 0.05
# The first guess of the base's voltage, and what it moves by for a change
# of IB: a junction's, per factor of e, over at most JUNCTION_STEPS.
FIRST_VBE_V = 0.6
JUNCTION_V = 0.03
JUNCTION_STEPS = 3.0
# The most the base's voltage, its leads and the meter's shunt are taken to
# need: with no current found the supply goes no higher, since a base and
# emitter swapped are reverse biased by it.
MOST_VBE_V = 2.0
# VBE without a meter to tell it, and how far it may be from that.
ASSUMED_VBE_V = 0.8
VBE_ERROR_V = 0.2
# How near IB is brought to the one wanted, and in how many tries.
SWEEP_TOLERANCE = 0.15
FORCED_TOLERANCE = 0.02
TRIES = 8
# The preflight: VCE, and the most a device with its base off may take, of
# the largest current wanted.
PREFLIGHT_VCE_V = 1.0
LEAKAGE_FRACTION = 0.01
# With the base at the emitter's voltage a device blocks one way and the
# other way conducts by its base-collector junction, through the base's
# resistance: at PREFLIGHT_VCE_V, about 0.4 V over it, or more.  Over this
# voltage it is taken to conduct.
CONDUCTING_V = 0.1
# A device passes the preflight with an hFE over this.
LEAST_HFE = 1.0


@dataclass(frozen=True, kw_only=True)
class Reading:
    """A pulse: what was set and what was measured in it, magnitudes.  The
    collector's setting is a voltage or a current, the other None."""

    time: datetime
    ib_set_a: float
    ib_a: float
    vce_set_v: float | None
    ic_set_a: float | None
    vce_v: float
    ic_a: float
    # The collector's source at its limit: the clamp's current, or for a
    # current the voltage limit.
    limited: bool

    @property
    def hfe(self) -> float | None:
        return self.ic_a / self.ib_a if self.ib_a > 0 and self.ic_a > 0 else None


@dataclass(frozen=True, kw_only=True)
class Conduction:
    """What the collector took at `vce_v` each way, the base at the
    emitter's voltage; magnitudes.  Forward is the way the device's
    polarity is used."""

    vce_v: float
    forward_a: float
    reverse_a: float
    # The base's part of the reversed current; None if there is no meter.
    base_a: float | None
    # From this up it conducts.
    least_a: float

    def __str__(self) -> str:
        return (
            f"base off, {self.vce_v:g} V: {self.forward_a:.2g} A forward,"
            f" {self.reverse_a:.2g} A reversed"
            + ("" if self.base_a is None else f", {self.base_a:.2g} A in the base")
        )

    def fault(self, polarity: Polarity) -> str | None:
        """What is wrong with a device that is to be of `polarity`; None if
        nothing."""
        other = Polarity.PNP if polarity is Polarity.NPN else Polarity.NPN
        match self.forward_a >= self.least_a, self.reverse_a >= self.least_a:
            case False, True if (
                self.base_a is not None and self.base_a < self.least_a / 2
            ):
                return (
                    "the base's lead does not carry the reversed current: base and"
                    " emitter swapped, or that lead or the meter's input open"
                )
            case False, True:
                return None
            case True, False:
                return f"it conducts as {other}, not {polarity}"
            case True, True:
                return (
                    "the collector conducts both ways: a shorted device, or the wiring"
                )
            case _:
                return "the collector conducts neither way: an open lead or device"


class BaseDrive(ABC):
    """What drives the base with a current, and reads it in a pulse."""

    @property
    @abstractmethod
    def reads(self) -> bool:
        """Whether read_during() measures the current, not computes it."""

    @property
    @abstractmethod
    def resistance_ohm(self) -> float:
        """From the base to the emitter through the drive, on at no
        current."""

    @abstractmethod
    def turn_on(self, *, most_a: float) -> None:
        """On, at no current; set_current() then takes up to `most_a`."""

    @abstractmethod
    def turn_off(self) -> None: ...

    @abstractmethod
    def set_current(self, ib_a: float) -> None:
        """Set the current, as near as the pulses read so far tell."""

    @abstractmethod
    def read_during(self, pulse: Callable[[], T], *, width_s: float) -> tuple[T, float]:
        """Call `pulse`, which pulses the collector once for `width_s`, and
        return its answer and the base's current within the pulse."""


class ResistorDrive(BaseDrive):
    """A supply in constant voltage, a resistor and, or None, a meter, in
    series."""

    def __init__(
        self,
        *,
        supply: PowerSupply,
        meter: HP34401A | None,
        resistor: BaseResistor,
        channel: str | None = None,
    ) -> None:
        self.supply = supply
        self.meter = meter
        self.resistor = resistor
        self.channel = channel
        self._ranges_a: tuple[float, ...] = ()
        if meter is not None:
            model = parse_idn(meter.identity()).model
            if model not in METER_RANGES_A:
                raise ValueError(f"no current ranges known for a {model}")
            self._ranges_a = METER_RANGES_A[model]
        self._range_a: float | None = None
        # As set: the supply's voltage and its current limit.
        self._voltage_v = 0.0
        self._most_a = 0.0
        # The base's voltage as last found, and the current then; None
        # before a pulse is read.
        self._vbe_v = FIRST_VBE_V
        self._found_a: float | None = None

    @property
    def reads(self) -> bool:
        return self.meter is not None

    @property
    def resistance_ohm(self) -> float:
        return self.resistor.ohm

    @property
    def most_v(self) -> float:
        """The largest voltage the supply has."""
        return self.supply.RANGES[self._channel_name()].voltage_v[1]

    def _channel_name(self) -> str:
        return self.channel or next(iter(self.supply.RANGES))

    def _switch(self, on: bool) -> None:
        together = self.supply.SWITCHED_TOGETHER
        self.supply.set_output(on, channel=None if together else self.channel)

    def _set_voltage(self, voltage_v: float) -> None:
        voltage_v = min(max(voltage_v, 0.0), self.most_v)
        fall_v = self._voltage_v - voltage_v
        self.supply.set_limits(
            Limits(voltage_v=voltage_v, current_a=self._most_a + SUPPLY_MARGIN_A),
            channel=self.channel,
        )
        self._voltage_v = voltage_v
        time.sleep(FALL_SETTLE_S if fall_v > FALL_V else SETTLE_S)

    def turn_on(self, *, most_a: float) -> None:
        self._switch(False)
        self._most_a = most_a
        if self.supply.SWITCHED_TOGETHER:
            for name, valid in self.supply.RANGES.items():
                if name != self._channel_name():
                    lowest = Limits(voltage_v=0.0, current_a=valid.current_a[0])
                    self.supply.set_limits(lowest, channel=name)
        self._set_voltage(0.0)
        self._range_a = None
        self._vbe_v = FIRST_VBE_V
        self._found_a = None
        if self.meter is not None:
            self._take_range(self.meter, most_a)
        self._switch(True)

    def turn_off(self) -> None:
        """The supply off, then the meter as it reads by default."""
        self._switch(False)
        if self.meter is not None and self._range_a is not None:
            self._range_a = None
            # It may be reading still, after a failure.
            self.meter.clear()
            self.meter.set_autozero(True)
            self.meter.configure_trigger()

    def set_current(self, ib_a: float) -> None:
        if self.meter is None:
            self._set_voltage(ASSUMED_VBE_V + ib_a * self.resistor.ohm)
            return
        self._take_range(self.meter, ib_a)
        steps = 0.0
        if self._found_a is not None:
            steps = (
                math.log(ib_a / self._found_a) if self._found_a > 0 else JUNCTION_STEPS
            )
        steps = min(max(steps, -JUNCTION_STEPS), JUNCTION_STEPS)
        vbe_v = min(self._vbe_v + JUNCTION_V * steps, MOST_VBE_V)
        self._set_voltage(vbe_v + ib_a * self.resistor.ohm)

    def _take_range(self, meter: HP34401A, ib_a: float) -> None:
        range_a = next(
            (each for each in self._ranges_a if ib_a <= each * RANGE_FILL),
            self._ranges_a[-1],
        )
        if ib_a < range_a * LEAST_OF_RANGE:
            logger.warning(
                "IB %.3g A is under %g of the meter's %g A range: read poorly",
                ib_a,
                LEAST_OF_RANGE,
                range_a,
            )
        if range_a == self._range_a:
            return
        meter.configure(MeterFunction.DC_CURRENT, range_=range_a, nplc=METER_NPLC)
        meter.set_autozero(False)
        meter.configure_trigger(delay_s=0, samples=METER_READINGS)
        self._range_a = range_a

    def read_during(self, pulse: Callable[[], T], *, width_s: float) -> tuple[T, float]:
        """Raises ValueError for a pulse too short for the meter to read
        in, and RuntimeError if it ended after the readings did or the
        meter read an overload."""
        if self.meter is None:
            answer = pulse()
            return answer, (self._voltage_v - ASSUMED_VBE_V) / self.resistor.ohm
        within = int(width_s / READING_S) - 1
        if within < 1:
            raise ValueError(
                f"a pulse of {width_s:g} s: the meter needs {2 * READING_S:g} s"
            )
        self.meter.initiate()
        started = time.monotonic()
        answer = pulse()
        took_s = time.monotonic() - started
        values = self.meter.fetch_values()
        if took_s > METER_READINGS * LEAST_READING_S:
            raise RuntimeError(
                f"the pulse took {took_s:.2f} s to end, longer than the meter reads"
            )
        found = [abs(value) for value in values if value is not None]
        if len(found) < len(values):
            raise RuntimeError(f"IB is over the multimeter's {self._range_a:g} A range")
        found_a = pulsed_current(found, within)
        self._found_a = found_a
        self._vbe_v = self._voltage_v - found_a * self.resistor.ohm
        return answer, found_a


def ib_error_a(resistor: BaseResistor) -> float:
    """How far off IB may be without a meter, for VBE is not known."""
    return VBE_ERROR_V / resistor.ohm


def pulsed_current(readings: list[float], within: int) -> float:
    """The current in the pulse, of readings through it: the mean of
    `within` in a row, the count that fit in the pulse, that is farthest
    from the median, the current between pulses.  Where the pulse does not
    move the current by as much as the readings vary, any of them serve."""
    if len(readings) < within:
        raise ValueError(f"{len(readings)} readings, not {within} or more")
    usual = statistics.median(readings)
    means = (
        statistics.fmean(readings[at : at + within])
        for at in range(len(readings) - within + 1)
    )
    return max(means, key=lambda mean: abs(mean - usual))


def source_current_a(voltage_v: float) -> float:
    """The most the B2901A sources at a voltage."""
    for most_v, current_a in SMU_ENVELOPE:
        if voltage_v <= most_v:
            return current_a
    raise ValueError(f"{voltage_v:g} V: the B2901A has {SMU_ENVELOPE[-1][0]:g} V")


def range_for(function: Function, value: float) -> float:
    """The least of the B2901A's ranges that has `value`, or its largest."""
    ranges = RANGES[function]
    return next((each for each in ranges if value <= each), ranges[-1])


def ib_steps(test: HfeTest) -> list[float]:
    """The base currents of an hFE sweep, logarithmic."""
    ratio = (test.ib_stop_a / test.ib_start_a) ** (1 / (test.points - 1))
    return [test.ib_start_a * ratio**at for at in range(test.points)]


@dataclass
class _Collector:
    """The collector's source within a test."""

    function: Function
    # The limit of its other quantity: the clamp, A, or a voltage, V.
    limit: float
    # The range its measurement is held in.
    range: float


@dataclass(kw_only=True)
class BjtBench:
    """The instruments, the device in them, and the run's limits."""

    smu: KeysightB2901A
    base: BaseDrive
    device: Device
    limits: RunLimits
    pulse: PulseTiming
    # When the last pulse ended.
    _ended: float = field(default=-math.inf, init=False)

    def __enter__(self) -> Self:
        """The collector's source off, and set up."""
        self.smu.set_output(on=False)
        self.smu.preset()
        self.smu.set_output_settings(
            settings=OutputSettings(
                remote_sense=True, low_terminal=LowTerminal.FLOATING, auto_on=False
            )
        )
        nplc = self.pulse.aperture_s * self.smu.line_frequency()
        self.smu.set_integration(integration=Integration(nplc=nplc))
        self.smu.set_pulse(pulse=Pulse(width_s=self.pulse.width_s))
        self.smu.set_triggering(
            action=Action.ACQUIRE,
            triggering=Triggering(trigger=LayerSettings(delay_s=self.pulse.delay_s)),
        )
        return self

    def __exit__(self, *args: object) -> None:
        try:
            self.smu.set_output(on=False)
        finally:
            self.base.turn_off()

    @contextmanager
    def _on(
        self, function: Function, *, level: float, limit: float, most_ib_a: float
    ) -> Iterator[_Collector]:
        """The base on, then the collector, at 0; at the end the collector
        off, then the base.  `level` is the largest to be pulsed."""
        other = Function.CURRENT if function is Function.VOLTAGE else Function.VOLTAGE
        collector = _Collector(function, limit, range_for(other, limit))
        try:
            self.smu.set_output(on=False)
            source_range = range_for(function, level)
            self.smu.set_source_ranging(
                function=function,
                ranging=Ranging(range=source_range, auto_lower_limit=source_range),
            )
            self.smu.set_measurement_ranging(
                function=function, ranging=_held(source_range)
            )
            self._hold(collector, collector.range)
            self.smu.set_source(source=Source(function=function, level=0, limit=limit))
            self.base.turn_on(most_a=most_ib_a)
            self.smu.set_output(on=True)
            yield collector
        finally:
            try:
                self.smu.set_output(on=False)
            finally:
                self.base.turn_off()

    def _hold(self, collector: _Collector, range_: float) -> None:
        """Hold the range of the quantity the source does not set."""
        other = (
            Function.CURRENT
            if collector.function is Function.VOLTAGE
            else Function.VOLTAGE
        )
        self.smu.set_measurement_ranging(function=other, ranging=_held(range_))
        collector.range = range_

    def _rest(self) -> None:
        """Wait until the duty cycle allows another pulse."""
        rest_s = self.pulse.width_s * (1 / self.limits.duty - 1)
        time.sleep(max(0.0, self._ended + rest_s - time.monotonic()))

    def _pulse_once(self, collector: _Collector, level: float) -> Measurement:
        """One pulse, now: _rest() comes first."""
        try:
            [measurement] = self.smu.sweep(
                sweep=ListSweep(
                    function=collector.function,
                    levels=(level * self.device.polarity.sign,),
                    limit=collector.limit,
                )
            )
        finally:
            self._ended = time.monotonic()
        return measurement

    def _read(self, collector: _Collector, level: float, *, ib_set_a: float) -> Reading:
        """A pulse of the collector and what was read in it; again, a range
        up, while the current is beyond the range held, or in the least
        range that has it."""
        ranges = RANGES[Function.CURRENT]
        rose = False
        while True:
            # Before the meter starts: it reads for less than a rest.
            self._rest()
            measured, ib_a = self.base.read_during(
                lambda: self._pulse_once(collector, level), width_s=self.pulse.width_s
            )
            if collector.function is Function.CURRENT:
                break
            if measured.overflow or measured.limited:
                if collector.range >= range_for(Function.CURRENT, collector.limit):
                    break
                rose = True
                self._hold(collector, ranges[ranges.index(collector.range) + 1])
                continue
            if measured.current_a is None:
                break
            least = range_for(Function.CURRENT, abs(measured.current_a) / RANGE_FILL)
            if rose or least >= collector.range:
                break
            self._hold(collector, max(least, LEAST_RANGE_A))
            if collector.range == LEAST_RANGE_A:
                rose = True
        if (
            measured.overflow
            or measured.voltage_v is None
            or measured.current_a is None
        ):
            raise RuntimeError(f"the B2901A read beyond its range: {measured}")
        sign = self.device.polarity.sign
        pulsing_voltage = collector.function is Function.VOLTAGE
        return Reading(
            time=datetime.now().astimezone(),
            ib_set_a=ib_set_a,
            ib_a=ib_a,
            vce_set_v=level if pulsing_voltage else None,
            ic_set_a=None if pulsing_voltage else level,
            vce_v=sign * measured.voltage_v,
            ic_a=sign * measured.current_a,
            limited=measured.limited,
        )

    def _read_at(
        self, collector: _Collector, level: float, *, ib_a: float, tolerance: float
    ) -> Reading:
        """The reading with IB in the pulse within `tolerance` of `ib_a`, or
        after TRIES the nearest."""
        self.base.set_current(ib_a)
        nearest: Reading | None = None
        for left in reversed(range(TRIES)):
            reading = self._read(collector, level, ib_set_a=ib_a)
            if nearest is None or abs(reading.ib_a - ib_a) < abs(nearest.ib_a - ib_a):
                nearest = reading
            if abs(reading.ib_a - ib_a) <= tolerance * ib_a:
                return reading
            if left:
                self.base.set_current(ib_a)
        assert nearest is not None
        logger.warning("IB %.4g A wanted, %.4g A had", ib_a, nearest.ib_a)
        return nearest

    def check_polarity(self, *, ic_a: float) -> Conduction:
        """Pulse a low VCE each way with the base at the emitter's voltage,
        its current limited to a small part of `ic_a`, the largest of the
        run.  Raises RuntimeError unless the device blocks one way and
        conducts the other as its polarity does."""
        vce_v = min(PREFLIGHT_VCE_V, self.limits.vce_v)
        leakage_a = ic_a * LEAKAGE_FRACTION
        with self._on(
            Function.VOLTAGE,
            level=vce_v,
            limit=leakage_a,
            most_ib_a=vce_v / self.base.resistance_ohm,
        ) as collector:
            self._rest()
            forward = self._pulse_once(collector, vce_v)
            self._rest()
            reverse, base_a = self.base.read_during(
                lambda: self._pulse_once(collector, -vce_v), width_s=self.pulse.width_s
            )
        found = []
        for pulsed in (forward, reverse):
            if pulsed.current_a is None:
                raise RuntimeError(f"the B2901A read no current: {pulsed}")
            found.append(leakage_a if pulsed.limited else abs(pulsed.current_a))
        conduction = Conduction(
            vce_v=vce_v,
            forward_a=found[0],
            reverse_a=found[1],
            base_a=base_a if self.base.reads else None,
            least_a=min(CONDUCTING_V / self.base.resistance_ohm, leakage_a / 2),
        )
        if fault := conduction.fault(self.device.polarity):
            raise RuntimeError(f"{fault} ({conduction})")
        return conduction

    def preflight(self, *, ib_a: float, ic_a: float) -> None:
        """Pulse a low VCE with `ib_a`.  Raises RuntimeError for a device
        with no gain.  `ic_a` is the largest current of the run."""
        vce_v = min(PREFLIGHT_VCE_V, self.limits.vce_v)
        clamp = clamp_a(
            self.limits, vce_v=vce_v, ic_a=ic_a, source_a=source_current_a(vce_v)
        )
        with self._on(
            Function.VOLTAGE, level=vce_v, limit=clamp, most_ib_a=ib_a
        ) as collector:
            reading = self._read_at(
                collector, vce_v, ib_a=ib_a, tolerance=SWEEP_TOLERANCE
            )
        if reading.ib_a < ib_a / 2:
            raise RuntimeError(
                f"IB is {reading.ib_a:.3g} A, not {ib_a:.3g} A: the base's supply,"
                " resistor, meter or polarity"
            )
        if (reading.hfe or 0.0) < LEAST_HFE:
            raise RuntimeError(
                f"IC {reading.ic_a:.3g} A at IB {reading.ib_a:.3g} A: no gain; the"
                " device, its polarity or the wiring"
            )

    def hfe(self, test: HfeTest) -> Iterator[Reading]:
        """hFE against IC, a reading at a time: until IC passes the largest
        point wanted, or the clamp, or IB its last step.  A step that would
        pass the clamp is shortened to just pass that point."""
        largest = test.ic_points_a[-1]
        clamp = clamp_a(
            self.limits,
            vce_v=test.vce_v,
            ic_a=largest,
            source_a=source_current_a(test.vce_v),
        )
        with self._on(
            Function.VOLTAGE,
            level=test.vce_v,
            limit=clamp,
            most_ib_a=test.ib_stop_a,
        ) as collector:
            last: Reading | None = None
            for step in ib_steps(test):
                ib_a = step
                if last is not None and last.hfe is not None:
                    # hFE falls at high IC: the last is the most it will be.
                    enough = largest * (1 + SWEEP_TOLERANCE / 2) / last.hfe
                    if ib_a * last.hfe > clamp:
                        ib_a = min(ib_a, enough)
                last = self._read_at(
                    collector, test.vce_v, ib_a=ib_a, tolerance=SWEEP_TOLERANCE
                )
                yield last
                if last.limited or last.ic_a >= largest:
                    return

    def saturation(self, test: SaturationTest) -> Iterator[Reading]:
        """VCE at each IC, pulsed, with IB = IC / beta: at the voltage limit
        the device is not saturated."""
        largest = test.ic_points_a[-1]
        clamp_a(
            self.limits,
            vce_v=test.vce_limit_v,
            ic_a=largest,
            source_a=source_current_a(test.vce_limit_v),
        )
        with self._on(
            Function.CURRENT,
            level=largest,
            limit=test.vce_limit_v,
            most_ib_a=largest / test.beta,
        ) as collector:
            for ic_a in test.ic_points_a:
                yield self._read_at(
                    collector, ic_a, ib_a=ic_a / test.beta, tolerance=FORCED_TOLERANCE
                )

    def curves(self, test: CurvesTest) -> Iterator[Reading]:
        """IC against VCE for each IB: to the last VCE, or where IC reaches
        what the limits allow at the last."""
        step_v = test.vce_stop_v / test.points
        with self._on(
            Function.VOLTAGE,
            level=test.vce_stop_v,
            limit=curves_clamp_a(self.limits, test),
            most_ib_a=test.ib_a[-1],
        ) as collector:
            for ib_a in test.ib_a:
                for at in range(test.points):
                    vce_v = step_v * (at + 1)
                    if at == 0:
                        reading = self._read_at(
                            collector, vce_v, ib_a=ib_a, tolerance=FORCED_TOLERANCE
                        )
                    else:
                        reading = self._read(collector, vce_v, ib_set_a=ib_a)
                    yield reading
                    if reading.limited:
                        break


def curves_clamp_a(run: RunLimits, test: CurvesTest) -> float:
    """The collector's current limit for `test`: what the limits allow at
    its last VCE, where the power is the most."""
    vce_v = test.vce_stop_v
    if vce_v > run.vce_v:
        raise ValueError(f"VCE {vce_v:g} V above the limit, {run.vce_v:g} V")
    return min(run.ic_a, run.pulse_power_w / vce_v, source_current_a(vce_v))


def check(run: RunLimits, profile: Profile, *, most_v: float) -> None:
    """Raises ValueError if a test of the profile passes a limit of the
    run, or the base's supply, which has `most_v`, does not reach it."""
    if (test := profile.hfe) is not None:
        clamp_a(
            run,
            vce_v=test.vce_v,
            ic_a=test.ic_points_a[-1],
            source_a=source_current_a(test.vce_v),
        )
        check_base(run, profile.base, ib_a=test.ib_stop_a, most_v=most_v)
    if (forced := profile.saturation) is not None:
        largest = forced.ic_points_a[-1]
        clamp_a(
            run,
            vce_v=forced.vce_limit_v,
            ic_a=largest,
            source_a=source_current_a(forced.vce_limit_v),
        )
        check_base(run, profile.base, ib_a=largest / forced.beta, most_v=most_v)
    if (curves := profile.curves) is not None:
        curves_clamp_a(run, curves)
        check_base(run, profile.base, ib_a=curves.ib_a[-1], most_v=most_v)


def _held(range_: float) -> MeasurementRanging:
    return MeasurementRanging(range=range_, auto_lower_limit=range_)
