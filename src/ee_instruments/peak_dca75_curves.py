"""A part's curves on a Peak Atlas DCA Pro (DCA75), as CSV and a plot.

    peak_dca75_curves [--config FILE] [--serial SN] CURVE [CSV]
        [--steps FIRST,LAST] [--traces N] [--sweep FIRST,LAST] [--points N]
        [--plot FILE]

    CURVE       part        steps, a trace each      sweep
    ic-vce      transistor  IB, A                    collector supply, V
    hfe-vce     transistor  IB, A                    collector supply, V
    hfe-ic      transistor  VCE, V                   IB, A
    ic-ib       transistor  VCE, V                   IB, A
    ic-vbe      transistor  VCE, V                   VBE, V
    diode       diode       none                     supply, V
    zener       Zener diode none                     supply, V
    id-vds      MOSFET,     VGS, V                   drain supply, V
                JFET
    id-vgs      MOSFET,     VDS, V                   VGS, V
                JFET
    igbt-ic-vce IGBT        VGE, V                   collector supply, V
    igbt-ic-vge IGBT        VCE, V                   VGE, V
    vout-vin    regulator   none                     input supply, V
    iq-vin      regulator   none                     input supply, V

Each tests the part first, for its leads and polarity, and refuses another
class of part.  Left out, `--steps` and `--sweep` are chosen from the test:
IB up to what gives 10 mA at the hFE measured, VBE up to the one measured at
5 mA of IB, and a gate's voltage between the ones it is off and on at, or up
to what gives 10 or 12 mA at the transconductance measured.  CSV is by
default standard output; neither file is written over.
A regulator's input is swept to 12.5 V unless `--sweep` says less: some are
rated for 6 V.
`hfe-ic` and `ic-ib` measure the same, and differ in their plot and in how
closely VCE is held; `vout-vin` and `iq-vin` in their plot alone.

The unit drives the collector, drain or anode, and a regulator's ground,
through a resistor of about 560 ohm, so VCE is less than the supply's voltage
by 0.56 V a mA, and IC is at most about 20 mA at any setting.  A trace ends
before a point above 12 mA, or where the gate or base, or VCE, cannot be had
as set; why is logged to standard error.  The CSV has
what was measured of every point, with the values set: a P part's voltages
and currents are given with their signs reversed, so that they read as an N
part's, and a negative regulator's as a positive one's.  IC near 0 is left as
read, with the ADC's step of about 2 uA.

With a gate at VG below its source, the drain's supply is at most 12.5 V + VG.
A regulator's load is about 1 kohm.

hFE is (IC - IC with the base held to the emitter through 470 kohm) / IB.

The sequences, limits and default ranges are those of Peak's PC software
V1.1.25.147 (the classes named Graph_*), but that it has no `zener`; VDS, and
an IGBT's VCE, is held as a transistor's VCE is; and a regulator's points are
at equal steps of the supply.  They are on PeakDca75.analog(), which makes
the leads safe however a curve ends, Ctrl-C and SIGTERM included.

# Testing

.. include:: ../../docs/testing/peak_dca75_curves.md
   :start-line: 2
"""

import argparse
import contextlib
import csv
import dataclasses
import io
import logging
import signal
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from ee_instruments import cli, csv_comments, output_files, plots
from ee_instruments.config import Config as Settings
from ee_instruments.peak_dca75 import (
    SUPPLY_TIMEOUT_S,
    Adc,
    Channel,
    Drive,
    GateMode,
    GateReading,
    GateResistor,
    GateStatus,
    PeakDca75,
    Voltages,
    add_serial_argument,
    from_settings,
)
from ee_instruments.peak_dca75_results import (
    Bjt,
    Config,
    DigitalBjt,
    Diodes,
    DiodeType,
    Igbt,
    Jfet,
    Leads,
    Mosfet,
    Regulator,
    Result,
)
from ee_instruments.units import check_range, si_numbers

logger = logging.getLogger(__name__)

MA_PER_A = 1000.0
# Peak's MAX_CURRENT at main terminal 2: the most a point is kept at.
MAX_MA = 12.0
# Peak's TRN_VOFFSET: the low terminal is held this far above the unit's
# ground, and the supply this far above the high one.
OFFSET_V = 0.5
# The span of the DACs, and IC against VBE's.
SPAN_V = 12.0
VBE_SPAN_V = 12.5
# The decimals of a DAC's setting, V: its steps are 3.3 mV.
DAC_DIGITS = 6
TRACES_RANGE = (1, 100)
POINTS_RANGE = (1, 10000)
DEFAULT_TRACES = 5
DEFAULT_POINTS = 51

# What a part is given and reads at.
SUPPLY_LIMITS_V = (0.0, 12.0)
IB_LIMITS_MA = (0.0, 10.0)
# The least IB hFE is taken at: IB is read to about 0.004 uA.
HFE_IB_LIMITS_MA = (0.0001, 10.0)
HELD_VCE_LIMITS_V = (0.0, 10.0)
VBE_LIMITS_V = (0.0, 12.0)
GATE_LIMITS_V = (-10.0, 10.0)
INPUT_LIMITS_V = (0.0, 12.5)
# The IC the default IBs reach at the hFE measured.
DEFAULT_IC_MA = 10.0
DEFAULT_HELD_VCE_V = (2.0, 10.0)
# The least IB of hFE against IC: Peak's, or a fraction of the most if less.
DEFAULT_LEAST_IB_MA = 0.004
DEFAULT_LEAST_IB_FRACTION = 0.1
# The same, for a channel's current against its own voltage and the gate's,
# by the transconductance measured; and the least VDS or VCE held, the most
# being DEFAULT_HELD_VCE_V's.
DEFAULT_CHANNEL_MA = 10.0
DEFAULT_TRANSFER_MA = 12.0
DEFAULT_LEAST_HELD_V = 2.4
# What a gate's voltages are rounded to, and the least between two.
GATE_STEP_V = 0.1

# The gate resistor is the largest with no more than this across it at the
# IB set, V: at a set supply, and with VCE held.
RESISTOR_DROP_V = 10.2
HELD_RESISTOR_DROP_V = 8.2
# How long after the gate is first set, and after it is let go, the part is
# left to settle.
SETTLE_S = 0.024
RELEASE_S = 0.020
POWER_S = 0.050
# How long a gate drive may take to hold a point, and how often it is asked.
# A base current of 0.1 to 0.45 uA takes up to 430 ms; Peak's 200 and 500 ms
# are for more.
SHOT_TIMEOUT_MS = 2000
SHOT_POLL_S = 0.003
SHOT_MARGIN_S = 0.010
# The servo of VCE: its tries and gain, and what of VCE it ends within, the
# larger of a fraction and an absolute error, V.
HELD_TRIES = 20
HELD_GAIN = 0.9
HELD_FRACTION = 0.001
HFE_HELD_WITHIN_V = 0.003
IC_HELD_WITHIN_V = 0.007
CHANNEL_HELD_WITHIN_V = 0.003
# IC against VBE's, whose gain is 1, and 1/2, 1/3, ... after each change of
# the error's sign: VCE of a saturated part says little of how far it is.
VBE_TRIES = 20
# An IC below this at a VBE ends the trace, as Peak's does: the collector
# junction conducts, VCE being too low.
LEAST_IC_MA = -0.0163

CURRENT = Adc.SET_MT2 | Adc.MT2
GATE = Adc.SET_GATE | Adc.GATE
LEADS = Adc.RED | Adc.GREEN | Adc.BLUE


class Axis(NamedTuple):
    """A column of a curve: its name in the CSV, and its label and unit in
    a plot."""

    column: str
    label: str
    unit: str


@dataclass(frozen=True)
class Point:
    """What was measured at a point, by terminal: 1 the emitter or cathode,
    2 the collector or anode, and the base.  Signs as the module's
    docstring."""

    # The trace's value and the sweep's, as set.
    step: float
    sweep: float
    v21: float
    i2_ma: float
    vg1: float | None = None
    ig_ma: float | None = None
    hfe: float | None = None

    @property
    def v2g(self) -> float:
        """Main terminal 2 from the gate."""
        if self.vg1 is None:
            raise ValueError("the gate is not read")
        return self.v21 - self.vg1


class _Stage:
    """A three-terminal part on the unit, main terminal 1 common: voltages
    are from it, a P part's with their signs reversed."""

    def __init__(self, unit: PeakDca75, config: Config, *, span_v: float) -> None:
        self.unit = unit
        self.config = config
        self.span_v = span_v
        self._sign = -1.0 if config.is_p else 1.0
        self._leads = config.leads(one="1", two="2", gate="G")
        self._mt2_ohm = unit.state().mt2_ohm
        self._gate_ohm = 0.0

    def _dac(self, volts: float) -> float:
        """A DAC's setting for a voltage from the low end of the span, where
        main terminal 1 is but for a gate below it."""
        setting = OFFSET_V + (self.span_v - volts if self.config.is_p else volts)
        return round(setting, DAC_DIGITS)

    def _signed(self, value: float) -> float:
        return self._sign * value

    def power(self) -> None:
        """Supply on, every terminal at main terminal 1's voltage but 2, at
        the span, and the part connected."""
        self.unit.set_supply(self.span_v + OFFSET_V)
        self.unit.set_all_volts(
            mt1=self._dac(0), mt2=self._dac(self.span_v), gate=self._dac(0)
        )
        self.unit.connect_terminals(self.config.as_n)

    def set_supply(self, volts: float) -> None:
        """Main terminal 2's voltage, before its resistor."""
        self.unit.set_volts(Channel.MT2, self._dac(volts))
        self.unit.wait_supply(timeout_s=SUPPLY_TIMEOUT_S)

    def set_gate_resistor(self, resistor: GateResistor) -> None:
        self._gate_ohm = self.unit.set_gate_resistor(resistor)

    def set_gate_resistor_for(self, ma: float, *, drop_v: float) -> GateResistor:
        """The largest resistor with at most `drop_v` at a current, or the
        smallest there is."""
        for resistor in reversed(GateResistor):
            self.set_gate_resistor(resistor)
            if self._gate_ohm * ma < drop_v * MA_PER_A:
                break
        return resistor

    def set_gate_current(self, ma: float) -> None:
        self.unit.set_gate_current(self._signed(ma))

    def set_gate_voltage(self, volts: float, *, mode: GateMode) -> None:
        self.unit.set_gate_voltage(self._signed(volts), config=self.config, mode=mode)

    def _shot(
        self,
        start: Callable[..., None],
        ask: Callable[[], GateReading],
        stop: Callable[[], None],
        *,
        timeout_ms: int,
    ) -> Voltages:
        """The voltages once the gate is as set, averaged.  Raises _Ended,
        the gate off, if it is not in time."""
        start(timeout_ms=timeout_ms, burst=True)
        deadline = time.monotonic() + timeout_ms / 1000 + SHOT_MARGIN_S
        ended = GateStatus.ACQUIRED | GateStatus.FAILED | GateStatus.TIMED_OUT
        while True:
            time.sleep(SHOT_POLL_S)
            status = ask().status
            if status & ended or time.monotonic() > deadline:
                break
        if status & ended != GateStatus.ACQUIRED:
            stop()
            raise _Ended(f"the gate or base is not as set in {timeout_ms} ms")
        return self.unit.read_voltages()

    def at_current(self, *, step: float, sweep: float, timeout_ms: int) -> Point:
        """The point once the gate's current is as set.  Raises _Ended."""
        found = self._shot(
            self.unit.start_gate_current_shot,
            self.unit.gate_current,
            self.unit.gate_current_off,
            timeout_ms=timeout_ms,
        )
        return self._point(found, step=step, sweep=sweep)

    def at_voltage(self, *, step: float, sweep: float, timeout_ms: int) -> Point:
        """The point once the gate's voltage is as set.  Raises _Ended."""
        found = self._shot(
            self.unit.start_gate_voltage_shot,
            self.unit.gate_voltage,
            self.unit.gate_voltage_off,
            timeout_ms=timeout_ms,
        )
        return self._point(found, step=step, sweep=sweep)

    def _at(self, volts: Voltages, terminal: str) -> float:
        """A terminal's voltage, read at its lead."""
        value: float = getattr(volts, Leads._fields[self._leads.index(terminal)])
        return value

    def _i2_ma(self, volts: Voltages) -> float:
        return self._signed(volts.set_mt2 - volts.mt2) * MA_PER_A / self._mt2_ohm

    def released_ma(self) -> float:
        """Main terminal 2's current with the gate held to main terminal 1
        through the largest resistor."""
        self.set_gate_resistor(GateResistor.R_470K)
        self.unit.set_volts(Channel.GATE, self._dac(0))
        time.sleep(RELEASE_S)
        return self._i2_ma(self.unit.read_voltages(burst=CURRENT))

    def as_regulator(self) -> Point:
        """The point of a regulator with the span at its input."""
        self.unit.set_supply(INPUT_LIMITS_V[1] + OFFSET_V)
        self.unit.wait_supply(timeout_s=SUPPLY_TIMEOUT_S)
        ground = self._dac(self.span_v)
        self.unit.set_all_volts(mt1=self._dac(0), mt2=ground, gate=ground)
        self.unit.connect_terminals(self.config)
        time.sleep(RELEASE_S)
        found = self.unit.read_voltages(burst=CURRENT | GATE | LEADS)
        return self._point(found, step=0.0, sweep=self.span_v)

    def _point(self, volts: Voltages, *, step: float, sweep: float) -> Point:
        return _limited(
            Point(
                step=step,
                sweep=sweep,
                v21=self._signed(self._at(volts, "2") - self._at(volts, "1")),
                i2_ma=self._i2_ma(volts),
                vg1=self._signed(self._at(volts, "G") - self._at(volts, "1")),
                ig_ma=self._signed(volts.set_gate - volts.gate)
                * MA_PER_A
                / self._gate_ohm,
            )
        )


class _SourceStage(_Stage):
    """A MOSFET, JFET or IGBT: its gate is driven to either side of main
    terminal 1, its source or emitter, which is raised with the drain at the
    span for a gate below it."""

    def __init__(self, unit: PeakDca75, config: Config) -> None:
        super().__init__(unit, config, span_v=SPAN_V)
        self.set_gate_resistor(GateResistor.R_8K2)

    def start(self, gate_v: float, supply_v: float) -> None:
        """Power the part, its gate held by its DAC."""
        self.unit.set_supply(self.span_v + OFFSET_V)
        self.unit.wait_supply(timeout_s=SUPPLY_TIMEOUT_S)
        self.unit.set_all_volts(
            mt1=self._dac(max(-gate_v, 0.0)),
            mt2=self._dac(self.span_v),
            gate=self._dac(max(gate_v, 0.0)),
        )
        self.unit.connect_terminals(self.config)
        common = self._common(gate_v, supply_v)
        self.unit.set_all_volts(
            mt1=self._dac(common),
            mt2=self._dac(common + supply_v),
            gate=self._dac(common + gate_v),
        )
        time.sleep(POWER_S)

    def _common(self, gate_v: float, supply_v: float) -> float:
        """Main terminal 1's voltage.  Raises _Ended where the gate would be
        below its DAC's."""
        if supply_v > _most_supply(gate_v):
            raise _Ended(f"the gate cannot be {gate_v:g} V below {supply_v:g} V")
        return 0.0 if gate_v >= 0 else self.span_v - supply_v

    def set_channel(self, gate_v: float, supply_v: float) -> None:
        """Main terminal 2's voltage from 1, before its resistor, for a
        gate's.  Raises _Ended."""
        common = self._common(gate_v, supply_v)
        self.unit.set_volts(Channel.MT1, self._dac(common))
        self.unit.set_volts(Channel.MT2, self._dac(common + supply_v))
        self.unit.wait_supply(timeout_s=SUPPLY_TIMEOUT_S)


def _most_supply(gate_v: float) -> float:
    """The most main terminal 2 is driven to at a gate voltage."""
    return min(SPAN_V, SPAN_V + OFFSET_V + gate_v)


def _limited(point: Point) -> Point:
    """The point.  Raises _Ended for one above MAX_MA."""
    if point.i2_ma > MAX_MA:
        raise _Ended(f"above {MAX_MA:g} mA")
    return point


class _Ended(Exception):
    """Why a trace ends before its last point."""


def _trace(
    measure: Callable[[float], Point], *, step: float, sweep: Sequence[float]
) -> Iterator[Point]:
    """A trace's points, by `measure` of each of the sweep's values, until
    one that cannot be had; why is logged."""
    for value in sweep:
        try:
            yield measure(value)
        except _Ended as error:
            logger.warning("the trace at %.4g ends at %.4g: %s", step, value, error)
            return


def _hold(
    drive: Callable[[float], Point],
    *,
    v21: float,
    supply_v: float,
    most_v: float,
    within_v: float,
) -> tuple[Point, float]:
    """The point with v21 held, and the supply of main terminal 2 it took;
    `drive` measures at a supply, first at `supply_v`.  Raises _Ended."""
    within = max(within_v, HELD_FRACTION * v21)
    for _ in range(HELD_TRIES):
        point = drive(supply_v)
        error = v21 - point.v21
        if abs(error) < within:
            return point, supply_v
        supply_v = max(supply_v + HELD_GAIN * error, 0.0)
        if supply_v > most_v:
            raise _Ended(f"it needs a supply above {most_v:g} V")
    raise _Ended(f"{v21:g} V does not settle")


def _gain(point: Point, *, ib_ma: float, released_ma: float) -> Point:
    """The point with its hFE, unless it was given no base current."""
    if not ib_ma or not point.ig_ma:
        return point
    return dataclasses.replace(point, hfe=(point.i2_ma - released_ma) / point.ig_ma)


def _check(
    what: str, values: Sequence[float], limits: tuple[float, float], unit: str
) -> None:
    for value in values:
        check_range(what, value, limits, unit=unit)


def _base_trace(
    unit: PeakDca75,
    config: Config,
    *,
    ib_ma: float,
    supply_v: Sequence[float],
    gain: bool,
) -> Iterator[Point]:
    """A trace at a base current against the collector's supply; with each
    point's hFE for `gain`."""
    stage = _Stage(unit, config, span_v=SPAN_V)
    resistor = stage.set_gate_resistor_for(ib_ma, drop_v=RESISTOR_DROP_V)
    stage.power()
    stage.set_supply(supply_v[0])
    stage.set_gate_current(ib_ma)
    time.sleep(SETTLE_S)

    def measure(volts: float) -> Point:
        stage.set_supply(volts)
        if gain:
            stage.set_gate_current(ib_ma)
        point = stage.at_current(step=ib_ma, sweep=volts, timeout_ms=SHOT_TIMEOUT_MS)
        if gain:
            point = _gain(point, ib_ma=ib_ma, released_ma=stage.released_ma())
            stage.set_gate_resistor(resistor)
        return point

    yield from _trace(measure, step=ib_ma, sweep=supply_v)


def ic_vce(
    unit: PeakDca75,
    config: Config,
    *,
    ib_ma: Sequence[float],
    supply_v: Sequence[float],
) -> list[Point]:
    """IC against VCE, a trace for each IB."""
    _check("IB", ib_ma, IB_LIMITS_MA, "mA")
    _check("collector supply", supply_v, SUPPLY_LIMITS_V, "V")
    return _base_traces(unit, config, ib_ma=ib_ma, supply_v=supply_v, gain=False)


def hfe_vce(
    unit: PeakDca75,
    config: Config,
    *,
    ib_ma: Sequence[float],
    supply_v: Sequence[float],
) -> list[Point]:
    """hFE against VCE, a trace for each IB."""
    _check("IB", ib_ma, HFE_IB_LIMITS_MA, "mA")
    _check("collector supply", supply_v, SUPPLY_LIMITS_V, "V")
    return _base_traces(unit, config, ib_ma=ib_ma, supply_v=supply_v, gain=True)


def _base_traces(
    unit: PeakDca75,
    config: Config,
    *,
    ib_ma: Sequence[float],
    supply_v: Sequence[float],
    gain: bool,
) -> list[Point]:
    points: list[Point] = []
    with unit.analog():
        for current in ib_ma:
            points += _base_trace(
                unit, config, ib_ma=current, supply_v=supply_v, gain=gain
            )
            unit.leads_safe()
    return points


def _held_trace(
    unit: PeakDca75,
    config: Config,
    *,
    vce_v: float,
    ib_ma: Sequence[float],
    within_v: float,
) -> Iterator[Point]:
    """A trace at a VCE, held, against IB."""
    stage = _Stage(unit, config, span_v=SPAN_V)
    # The last point's supply is where the next one's is looked for.
    supply_v = vce_v

    def measure(current: float) -> Point:
        nonlocal supply_v
        resistor = stage.set_gate_resistor_for(current, drop_v=HELD_RESISTOR_DROP_V)
        stage.power()

        def drive(volts: float) -> Point:
            stage.set_supply(volts)
            stage.set_gate_current(current)
            return stage.at_current(
                step=vce_v, sweep=current, timeout_ms=SHOT_TIMEOUT_MS
            )

        point, supply_v = _hold(
            drive, v21=vce_v, supply_v=supply_v, most_v=SPAN_V, within_v=within_v
        )
        point = _gain(point, ib_ma=current, released_ma=stage.released_ma())
        stage.set_gate_resistor(resistor)
        return point

    yield from _trace(measure, step=vce_v, sweep=ib_ma)


def _held_traces(
    unit: PeakDca75,
    config: Config,
    *,
    vce_v: Sequence[float],
    ib_ma: Sequence[float],
    within_v: float,
) -> list[Point]:
    _check("VCE", vce_v, HELD_VCE_LIMITS_V, "V")
    points: list[Point] = []
    with unit.analog():
        for volts in vce_v:
            points += _held_trace(
                unit, config, vce_v=volts, ib_ma=ib_ma, within_v=within_v
            )
            unit.leads_safe()
    return points


def hfe_ic(
    unit: PeakDca75,
    config: Config,
    *,
    vce_v: Sequence[float],
    ib_ma: Sequence[float],
) -> list[Point]:
    """hFE against IC, a trace for each VCE, by the IBs."""
    _check("IB", ib_ma, HFE_IB_LIMITS_MA, "mA")
    return _held_traces(
        unit, config, vce_v=vce_v, ib_ma=ib_ma, within_v=HFE_HELD_WITHIN_V
    )


def ic_ib(
    unit: PeakDca75,
    config: Config,
    *,
    vce_v: Sequence[float],
    ib_ma: Sequence[float],
) -> list[Point]:
    """IC against IB, a trace for each VCE."""
    _check("IB", ib_ma, IB_LIMITS_MA, "mA")
    return _held_traces(
        unit, config, vce_v=vce_v, ib_ma=ib_ma, within_v=IC_HELD_WITHIN_V
    )


def _vbe_trace(
    unit: PeakDca75, config: Config, *, vce_v: float, vbe_v: Sequence[float]
) -> Iterator[Point]:
    """IC at a VCE, held, against VBE; the current read with the leads safe
    is taken off it."""
    stage = _Stage(unit, config, span_v=VBE_SPAN_V)
    offset_ma = stage.released_ma()
    supply_v = vce_v
    within = max(HFE_HELD_WITHIN_V, HELD_FRACTION * vce_v)
    mode = GateMode.ON_TARGET

    def measure(volts: float) -> Point:
        nonlocal supply_v, mode
        stage.power()
        stage.set_gate_resistor(GateResistor.R_1K)
        turns, last_error = 0, 0.0
        for _ in range(VBE_TRIES):
            stage.set_supply(supply_v)
            stage.set_gate_voltage(volts, mode=mode)
            mode = GateMode.ON_STEP
            read = stage.at_voltage(step=vce_v, sweep=volts, timeout_ms=SHOT_TIMEOUT_MS)
            point = dataclasses.replace(read, i2_ma=read.i2_ma - offset_ma)
            if point.i2_ma <= LEAST_IC_MA:
                raise _Ended("IC is reversed")
            error = vce_v - point.v21
            if abs(error) < within:
                break
            turns += error * last_error < 0
            last_error = error
            supply_v = max(supply_v + error / (turns + 1), 0.0)
            if supply_v > VBE_SPAN_V:
                raise _Ended(f"it needs a supply above {VBE_SPAN_V:g} V")
        return point

    yield from _trace(measure, step=vce_v, sweep=vbe_v)


def ic_vbe(
    unit: PeakDca75,
    config: Config,
    *,
    vce_v: Sequence[float],
    vbe_v: Sequence[float],
) -> list[Point]:
    """IC against VBE, a trace for each VCE.  VCE is held as well as
    VBE_TRIES allow: each point has the one measured."""
    _check("VCE", vce_v, SUPPLY_LIMITS_V, "V")
    _check("VBE", vbe_v, VBE_LIMITS_V, "V")
    points: list[Point] = []
    with unit.analog():
        for volts in vce_v:
            points += _vbe_trace(unit, config, vce_v=volts, vbe_v=vbe_v)
            unit.leads_safe()
    return points


def diode(
    unit: PeakDca75,
    config: Config,
    *,
    supply_v: Sequence[float],
    reverse: bool = False,
) -> list[Point]:
    """A diode's forward current against its voltage, or for `reverse` its
    reverse current against its reverse voltage; `config` as Diode's:
    terminal 1 the cathode, the gate the anode, 2 open."""
    _check("supply", supply_v, SUPPLY_LIMITS_V, "V")
    low, high = ("A", "K") if reverse else ("K", "A")
    drives = {low: Drive.MT1, high: Drive.MT2, "open": Drive.NONE}
    leads = config.leads(one="K", two="open", gate="A")
    high_lead, low_lead = (Leads._fields[leads.index(name)] for name in (high, low))
    mt2_ohm = unit.state().mt2_ohm
    with unit.analog():
        unit.set_supply(OFFSET_V + max(supply_v))
        unit.set_all_volts(mt1=OFFSET_V, mt2=OFFSET_V, gate=OFFSET_V)
        unit.set_gate_resistor(GateResistor.R_470K)
        unit.connect_leads(
            red=drives[leads.red], green=drives[leads.green], blue=drives[leads.blue]
        )

        def measure(volts: float) -> Point:
            unit.set_volts(Channel.MT2, OFFSET_V + volts)
            time.sleep(RELEASE_S)
            unit.wait_supply()
            found = unit.read_voltages(burst=CURRENT | LEADS)
            return _limited(
                Point(
                    step=0.0,
                    sweep=volts,
                    v21=getattr(found, high_lead) - getattr(found, low_lead),
                    i2_ma=(found.set_mt2 - found.mt2) * MA_PER_A / mt2_ohm,
                )
            )

        return list(_trace(measure, step=0.0, sweep=supply_v))


def _output_trace(
    unit: PeakDca75,
    config: Config,
    *,
    gate_v: float,
    supply_v: Sequence[float],
    gate_once: bool,
) -> Iterator[Point]:
    """A trace at a gate voltage against main terminal 2's supply.  The gate
    is set with every point, or for `gate_once` with the first alone."""
    stage = _SourceStage(unit, config)
    started = False

    def measure(volts: float) -> Point:
        nonlocal started
        if not started:
            stage.start(gate_v, volts)
            mode = GateMode.ON_TARGET if gate_once else GateMode.ON
            stage.set_gate_voltage(gate_v, mode=mode)
            time.sleep(SETTLE_S)
            started = True
        stage.set_channel(gate_v, volts)
        if not gate_once:
            stage.set_gate_voltage(gate_v, mode=GateMode.ON)
        return stage.at_voltage(step=gate_v, sweep=volts, timeout_ms=SHOT_TIMEOUT_MS)

    yield from _trace(measure, step=gate_v, sweep=supply_v)


def _output(
    unit: PeakDca75,
    config: Config,
    *,
    gate_v: Sequence[float],
    supply_v: Sequence[float],
    gate_once: bool,
) -> list[Point]:
    _check("gate voltage", gate_v, GATE_LIMITS_V, "V")
    _check("supply", supply_v, SUPPLY_LIMITS_V, "V")
    points: list[Point] = []
    with unit.analog():
        for volts in gate_v:
            points += _output_trace(
                unit, config, gate_v=volts, supply_v=supply_v, gate_once=gate_once
            )
            unit.leads_safe()
    return points


def id_vds(
    unit: PeakDca75,
    config: Config,
    *,
    vgs_v: Sequence[float],
    supply_v: Sequence[float],
) -> list[Point]:
    """A MOSFET's or JFET's ID against VDS, a trace for each VGS."""
    return _output(unit, config, gate_v=vgs_v, supply_v=supply_v, gate_once=False)


def igbt_ic_vce(
    unit: PeakDca75,
    config: Config,
    *,
    vge_v: Sequence[float],
    supply_v: Sequence[float],
) -> list[Point]:
    """An IGBT's IC against VCE, a trace for each VGE."""
    return _output(unit, config, gate_v=vge_v, supply_v=supply_v, gate_once=True)


def _transfer_trace(
    unit: PeakDca75, config: Config, *, v21: float, gate_v: Sequence[float]
) -> Iterator[Point]:
    """A trace at a main terminal 2 voltage, held, against the gate's."""
    stage = _SourceStage(unit, config)
    started = False
    # The last point's supply is where the next one's is looked for.
    supply_v = v21

    def measure(gate: float) -> Point:
        nonlocal started, supply_v
        if not started:
            stage.start(gate, supply_v)
            started = True

        def drive(volts: float) -> Point:
            stage.set_channel(gate, volts)
            stage.set_gate_voltage(gate, mode=GateMode.ON)
            return stage.at_voltage(step=v21, sweep=gate, timeout_ms=SHOT_TIMEOUT_MS)

        point, supply_v = _hold(
            drive,
            v21=v21,
            supply_v=supply_v,
            most_v=_most_supply(gate),
            within_v=CHANNEL_HELD_WITHIN_V,
        )
        return point

    yield from _trace(measure, step=v21, sweep=gate_v)


def id_vgs(
    unit: PeakDca75,
    config: Config,
    *,
    vds_v: Sequence[float],
    vgs_v: Sequence[float],
) -> list[Point]:
    """A MOSFET's or JFET's ID against VGS, a trace for each VDS, or an
    IGBT's IC against VGE, for each VCE."""
    _check("VDS or VCE", vds_v, SUPPLY_LIMITS_V, "V")
    _check("gate voltage", vgs_v, GATE_LIMITS_V, "V")
    points: list[Point] = []
    with unit.analog():
        for volts in vds_v:
            points += _transfer_trace(unit, config, v21=volts, gate_v=vgs_v)
            unit.leads_safe()
    return points


def regulator(
    unit: PeakDca75, config: Config, *, vin_v: Sequence[float]
) -> list[Point]:
    """A voltage regulator's output and its ground's current against its
    input; `config` as Regulator's: terminal 1 the input, 2 the ground, the
    gate the output, which has R_1K to the ground as its load.  A negative
    one's voltages and currents have their signs reversed."""
    _check("input", vin_v, INPUT_LIMITS_V, "V")
    with unit.analog():

        def measure(volts: float) -> Point:
            stage = _Stage(unit, config, span_v=volts)
            stage.set_gate_resistor(GateResistor.R_1K)
            return stage.as_regulator()

        return list(_trace(measure, step=0.0, sweep=vin_v))


# The columns of a transistor's points, by Point's fields.
VCE = Axis("vce_v", "VCE", "V")
IC = Axis("ic_ma", "IC", "mA")
VBE = Axis("vbe_v", "VBE", "V")
IB = Axis("ib_ma", "IB", "mA")
HFE = Axis("hfe", "hFE", "")
TRANSISTOR_COLUMNS = {"v21": VCE, "i2_ma": IC, "vg1": VBE, "ig_ma": IB}
GAIN_COLUMNS = {**TRANSISTOR_COLUMNS, "hfe": HFE}
DIODE_COLUMNS = {
    "v21": Axis("vf_v", "VF", "V"),
    "i2_ma": Axis("if_ma", "IF", "mA"),
}
ZENER_COLUMNS = {
    "v21": Axis("vr_v", "VR", "V"),
    "i2_ma": Axis("ir_ma", "IR", "mA"),
}
CHANNEL_COLUMNS = {
    "v21": Axis("vds_v", "VDS", "V"),
    "i2_ma": Axis("id_ma", "ID", "mA"),
    "vg1": Axis("vgs_v", "VGS", "V"),
    "ig_ma": Axis("ig_ma", "IG", "mA"),
}
IGBT_COLUMNS = {
    "v21": VCE,
    "i2_ma": IC,
    "vg1": Axis("vge_v", "VGE", "V"),
    "ig_ma": Axis("ig_ma", "IG", "mA"),
}
REGULATOR_COLUMNS = {
    "v21": Axis("vin_v", "VIN", "V"),
    "v2g": Axis("vout_v", "VOUT", "V"),
    "ig_ma": Axis("iout_ma", "IOUT", "mA"),
    "i2_ma": Axis("iq_ma", "IQ", "mA"),
}

Range = tuple[float, float]


@dataclass(frozen=True)
class Curve:
    """One of the command's curves."""

    # Its verb, and the plot's title.
    name: str
    title: str
    # The classes of part it takes.
    parts: tuple[type, ...]
    # The value set for each trace, None for a single one, and for each
    # point.
    step: Axis | None
    sweep: Axis
    # A point's fields that are measured, each with its column.
    columns: dict[str, Axis]
    # The fields plotted.
    x: str
    y: str
    # The steps' and the sweep's range for a part, and the curve.
    ranges: Callable[[Result], tuple[Range, Range]]
    measure: Callable[[PeakDca75, Config, list[float], list[float]], list[Point]]
    # A trace's points, by default.
    points: int = DEFAULT_POINTS
    # Of Diodes, the types it takes.
    diodes: frozenset[DiodeType] = frozenset(DiodeType) - {DiodeType.NONE}


def _transistor(result: Result) -> Bjt | DigitalBjt:
    if not isinstance(result, Bjt | DigitalBjt):
        raise TypeError(f"not a transistor: {result.description()}")
    return result


def _base_currents(result: Result, limits: Range) -> Range:
    """The least IB and that of DEFAULT_IC_MA at the hFE measured."""
    hfe = _transistor(result).hfe
    most = DEFAULT_IC_MA / hfe if hfe > 0 else limits[0]
    return limits[0], min(max(most, limits[0]), limits[1])


def _gain_currents(result: Result) -> Range:
    """_base_currents() for hFE against IC, from DEFAULT_LEAST_IB_MA or
    DEFAULT_LEAST_IB_FRACTION of the most."""
    allowed, most = _base_currents(result, HFE_IB_LIMITS_MA)
    least = min(DEFAULT_LEAST_IB_MA, DEFAULT_LEAST_IB_FRACTION * most)
    return max(least, allowed), most


def _stepped_base(result: Result, limits: Range) -> tuple[Range, Range]:
    """Equal steps of IB from one step to the most, each at least the least
    allowed."""
    least, most = _base_currents(result, limits)
    return (max(most / DEFAULT_TRACES, least), most), SUPPLY_LIMITS_V


def _vbe_range(result: Result) -> tuple[Range, Range]:
    part = _transistor(result)
    most = part.vi_on_v if isinstance(part, DigitalBjt) else part.vbe_5_v
    return DEFAULT_HELD_VCE_V, (0.0, min(max(most, 0.0), VBE_LIMITS_V[1]))


class _GateFigures(NamedTuple):
    """What the test has of a part's gate: the voltage it is on at, the
    current there and at the other end of its transconductance, mA, that,
    mA/V, and the voltage it is off at."""

    on_v: float
    on_ma: float
    on_2_ma: float
    gain_ms: float
    off_v: float

    def gate_at(self, ma: float) -> float:
        """The gate voltage of a current, by the transconductance."""
        if self.gain_ms <= 0:
            return self.on_v
        return self.on_v + (ma - self.on_ma) / self.gain_ms


def _gate_figures(result: Result) -> _GateFigures:
    match result:
        case Mosfet():
            return _GateFigures(
                result.vgs_on_v,
                result.id_on_ma,
                result.id_on_2_ma,
                result.gm_ms,
                result.vgs_off_v,
            )
        case Jfet():
            return _GateFigures(
                result.vgs_on_v,
                result.id_on_ma,
                result.id_on_2_ma,
                result.gfs_ms,
                result.vgs_off_v,
            )
        case Igbt():
            return _GateFigures(
                result.vge_on_v,
                result.ic_on_ma,
                result.ic_on_2_ma,
                result.gfe_ms,
                result.vge_off_v,
            )
        case _:
            raise TypeError(f"no gate: {result.description()}")


def _gate_range(least: float, most: float) -> Range:
    """Both rounded to GATE_STEP_V, at least that apart and within
    GATE_LIMITS_V."""
    low, high = GATE_LIMITS_V
    least = min(max(round(least, 1), low), high - GATE_STEP_V)
    return least, max(min(round(most, 1), high), least + GATE_STEP_V)


def _enhanced(figures: _GateFigures, *, ma: float) -> Range:
    """From a trace's step above off to the gate voltage of a current."""
    most = figures.gate_at(ma)
    return _gate_range(figures.off_v + (most - figures.off_v) / DEFAULT_TRACES, most)


def _output_ranges(result: Result) -> tuple[Range, Range]:
    figures = _gate_figures(result)
    if isinstance(result, Mosfet):
        gate = _enhanced(figures, ma=DEFAULT_CHANNEL_MA)
    elif isinstance(result, Jfet):
        gate = _enhanced(figures, ma=figures.on_ma)
    else:
        gate = _gate_range(figures.gate_at(figures.on_2_ma), figures.on_v)
    return gate, (0.0, _most_supply(gate[0]))


def _transfer_ranges(result: Result) -> tuple[Range, Range]:
    figures = _gate_figures(result)
    if isinstance(result, Jfet):
        gate = _gate_range(figures.off_v, figures.on_v)
    else:
        gate = _enhanced(figures, ma=DEFAULT_TRANSFER_MA)
    most = min(_most_supply(gate[0]), DEFAULT_HELD_VCE_V[1])
    return (min(DEFAULT_LEAST_HELD_V, most), most), gate


IB_SET = Axis("ib_set_ma", "IB", "mA")
VCE_SET = Axis("vce_set_v", "VCE", "V")
SUPPLY_SET = Axis("supply_set_v", "collector supply", "V")
VGS_SET = Axis("vgs_set_v", "VGS", "V")
VDS_SET = Axis("vds_set_v", "VDS", "V")
VGE_SET = Axis("vge_set_v", "VGE", "V")
TRANSISTORS = (Bjt, DigitalBjt)
CHANNELS = (Mosfet, Jfet)

VOUT_VIN = Curve(
    name="vout-vin",
    title="VOUT against VIN",
    parts=(Regulator,),
    step=None,
    sweep=Axis("vin_set_v", "input supply", "V"),
    columns=REGULATOR_COLUMNS,
    x="v21",
    y="v2g",
    ranges=lambda result: ((0.0, 0.0), INPUT_LIMITS_V),
    measure=lambda unit, config, steps, sweep: regulator(unit, config, vin_v=sweep),
)

CURVES = (
    Curve(
        name="ic-vce",
        title="IC against VCE",
        parts=TRANSISTORS,
        step=IB_SET,
        sweep=SUPPLY_SET,
        columns=TRANSISTOR_COLUMNS,
        x="v21",
        y="i2_ma",
        ranges=lambda result: _stepped_base(result, IB_LIMITS_MA),
        measure=lambda unit, config, steps, sweep: ic_vce(
            unit, config, ib_ma=steps, supply_v=sweep
        ),
    ),
    Curve(
        name="hfe-vce",
        title="hFE against VCE",
        parts=TRANSISTORS,
        step=IB_SET,
        sweep=SUPPLY_SET,
        columns=GAIN_COLUMNS,
        x="v21",
        y="hfe",
        ranges=lambda result: _stepped_base(result, HFE_IB_LIMITS_MA),
        measure=lambda unit, config, steps, sweep: hfe_vce(
            unit, config, ib_ma=steps, supply_v=sweep
        ),
    ),
    Curve(
        name="hfe-ic",
        title="hFE against IC",
        parts=TRANSISTORS,
        step=VCE_SET,
        sweep=IB_SET,
        columns=GAIN_COLUMNS,
        x="i2_ma",
        y="hfe",
        ranges=lambda result: (
            DEFAULT_HELD_VCE_V,
            _gain_currents(result),
        ),
        measure=lambda unit, config, steps, sweep: hfe_ic(
            unit, config, vce_v=steps, ib_ma=sweep
        ),
        points=21,
    ),
    Curve(
        name="ic-ib",
        title="IC against IB",
        parts=TRANSISTORS,
        step=VCE_SET,
        sweep=IB_SET,
        columns=GAIN_COLUMNS,
        x="ig_ma",
        y="i2_ma",
        ranges=lambda result: (
            DEFAULT_HELD_VCE_V,
            _base_currents(result, IB_LIMITS_MA),
        ),
        measure=lambda unit, config, steps, sweep: ic_ib(
            unit, config, vce_v=steps, ib_ma=sweep
        ),
        points=21,
    ),
    Curve(
        name="ic-vbe",
        title="IC against VBE",
        parts=TRANSISTORS,
        step=VCE_SET,
        sweep=Axis("vbe_set_v", "VBE", "V"),
        columns=TRANSISTOR_COLUMNS,
        x="vg1",
        y="i2_ma",
        ranges=_vbe_range,
        measure=lambda unit, config, steps, sweep: ic_vbe(
            unit, config, vce_v=steps, vbe_v=sweep
        ),
    ),
    Curve(
        name="diode",
        title="IF against VF",
        parts=(Diodes,),
        step=None,
        sweep=Axis("supply_set_v", "supply", "V"),
        columns=DIODE_COLUMNS,
        x="v21",
        y="i2_ma",
        ranges=lambda result: ((0.0, 0.0), SUPPLY_LIMITS_V),
        measure=lambda unit, config, steps, sweep: diode(unit, config, supply_v=sweep),
    ),
    Curve(
        name="zener",
        title="IR against VR",
        parts=(Diodes,),
        step=None,
        sweep=Axis("supply_set_v", "supply", "V"),
        columns=ZENER_COLUMNS,
        x="v21",
        y="i2_ma",
        ranges=lambda result: ((0.0, 0.0), SUPPLY_LIMITS_V),
        measure=lambda unit, config, steps, sweep: diode(
            unit, config, supply_v=sweep, reverse=True
        ),
        diodes=frozenset({DiodeType.ZENER}),
    ),
    Curve(
        name="id-vds",
        title="ID against VDS",
        parts=CHANNELS,
        step=VGS_SET,
        sweep=Axis("supply_set_v", "drain supply", "V"),
        columns=CHANNEL_COLUMNS,
        x="v21",
        y="i2_ma",
        ranges=_output_ranges,
        measure=lambda unit, config, steps, sweep: id_vds(
            unit, config, vgs_v=steps, supply_v=sweep
        ),
    ),
    Curve(
        name="id-vgs",
        title="ID against VGS",
        parts=CHANNELS,
        step=VDS_SET,
        sweep=VGS_SET,
        columns=CHANNEL_COLUMNS,
        x="vg1",
        y="i2_ma",
        ranges=_transfer_ranges,
        measure=lambda unit, config, steps, sweep: id_vgs(
            unit, config, vds_v=steps, vgs_v=sweep
        ),
    ),
    Curve(
        name="igbt-ic-vce",
        title="IC against VCE",
        parts=(Igbt,),
        step=VGE_SET,
        sweep=SUPPLY_SET,
        columns=IGBT_COLUMNS,
        x="v21",
        y="i2_ma",
        ranges=_output_ranges,
        measure=lambda unit, config, steps, sweep: igbt_ic_vce(
            unit, config, vge_v=steps, supply_v=sweep
        ),
    ),
    Curve(
        name="igbt-ic-vge",
        title="IC against VGE",
        parts=(Igbt,),
        step=VCE_SET,
        sweep=VGE_SET,
        columns=IGBT_COLUMNS,
        x="vg1",
        y="i2_ma",
        ranges=_transfer_ranges,
        measure=lambda unit, config, steps, sweep: id_vgs(
            unit, config, vds_v=steps, vgs_v=sweep
        ),
    ),
    VOUT_VIN,
    dataclasses.replace(VOUT_VIN, name="iq-vin", title="IQ against VIN", y="i2_ma"),
)


def spread(between: Range, count: int) -> list[float]:
    """`count` values from the first to the last, equally spaced; one, if
    they are the same."""
    first, last = between
    if first == last or count == 1:
        return [first]
    return [first + (last - first) * at / (count - 1) for at in range(count)]


def config_of(result: Result, curve: Curve) -> Config:
    """The part's leads and polarity.  Raises ValueError for a part that
    the curve is not for."""
    if not isinstance(result, curve.parts):
        raise ValueError(f"{curve.name}: not for this part: {result.description()}")
    if isinstance(result, Diodes):
        if len(result.diodes) != 1 or result.diodes[0].type is DiodeType.NONE:
            raise ValueError(
                f"{curve.name}: for a single diode: {result.description()}"
            )
        if result.diodes[0].type not in curve.diodes:
            raise ValueError(f"{curve.name}: not for this part: {result.description()}")
        return result.diodes[0].config
    config: Config = getattr(result, "config")  # noqa: B009
    return config


def write_csv(
    curve: Curve, points: Sequence[Point], *, identity: str, part: str
) -> str:
    """The points as CSV, after comment lines of what was measured by
    what."""
    text = io.StringIO()
    text.write(csv_comments.revision())
    text.write(csv_comments.line(f"curve: {curve.title}"))
    text.write(csv_comments.line(f"instrument: {identity}"))
    text.write(csv_comments.line(f"part: {part}"))
    out = csv.writer(text, lineterminator="\n")
    steps = [] if curve.step is None else [curve.step]
    axes = [*steps, curve.sweep, *curve.columns.values()]
    out.writerow(axis.column for axis in axes)
    for point in points:
        values = [point.step][: len(steps)] + [point.sweep]
        values += [getattr(point, field) for field in curve.columns]
        out.writerow("" if value is None else f"{value:z.6g}" for value in values)
    return text.getvalue()


def _axis_label(axis: Axis, *, reversed_sign: bool) -> str:
    sign = "-" if reversed_sign and axis.unit else ""
    return f"{sign}{axis.label} ({axis.unit})" if axis.unit else axis.label


def plot(
    curve: Curve, points: Sequence[Point], path: Path, *, part: str, reversed_sign: bool
) -> None:
    """Draw the traces, each labeled with its step."""
    from matplotlib.figure import Figure  # noqa: PLC0415

    figure = Figure(figsize=plots.SIZE_INCHES, layout="constrained")
    axes = figure.add_subplot()
    traces: dict[float, list[Point]] = {}
    for point in points:
        if getattr(point, curve.x) is not None and getattr(point, curve.y) is not None:
            traces.setdefault(point.step, []).append(point)
    for at, (step, trace) in enumerate(traces.items()):
        label = None
        if curve.step is not None:
            sign = "-" if reversed_sign else ""
            label = f"{sign}{curve.step.label} {step:.3g} {curve.step.unit}"
        axes.plot(
            [getattr(point, curve.x) for point in trace],
            [getattr(point, curve.y) for point in trace],
            color=plots.COLORS[at % len(plots.COLORS)],
            marker=plots.MARKERS[at // len(plots.COLORS) % len(plots.MARKERS)],
            markersize=plots.MARKER_SIZE,
            linewidth=plots.LINE_WIDTH,
            label=label,
        )
    axes.set_title(f"{curve.title}\n{part}", loc="left", fontsize="medium")
    axes.set_xlabel(_axis_label(curve.columns[curve.x], reversed_sign=reversed_sign))
    axes.set_ylabel(_axis_label(curve.columns[curve.y], reversed_sign=reversed_sign))
    axes.set_ylim(bottom=0)
    axes.grid(color=plots.GRID_COLOR)
    axes.set_axisbelow(True)
    if curve.step is not None and traces:
        axes.legend(
            loc="upper left", bbox_to_anchor=(1, 1), frameon=False, fontsize="small"
        )
    plots.save(figure, path, dpi=plots.DPI)


def _given(text: str) -> Range:
    """`--steps` and `--sweep`: two numbers."""
    try:
        first, last = si_numbers(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            f"{text!r}: want FIRST,LAST, two numbers"
        ) from error
    return first, last


def _scaled(given: Range, axis: Axis) -> Range:
    """A range as typed, in A or V, in the axis's unit."""
    scale = MA_PER_A if axis.unit == "mA" else 1.0
    return given[0] * scale, given[1] * scale


def _measure(unit: PeakDca75, args: argparse.Namespace) -> None:
    curve: Curve = args.curve
    result = unit.test()
    config = config_of(result, curve)
    steps, sweep = curve.ranges(result)
    if curve.step is not None and args.steps is not None:
        steps = _scaled(args.steps, curve.step)
    if args.sweep is not None:
        sweep = _scaled(args.sweep, curve.sweep)
    points = curve.measure(
        unit, config, spread(steps, args.traces), spread(sweep, args.points)
    )
    if not points:
        raise RuntimeError(f"{curve.name}: no point was measured")
    longest = max(Counter(point.step for point in points).values())
    if longest < min(args.points, 2):
        raise RuntimeError(f"{curve.name}: no trace has more than one point")
    part = result.description()
    written = write_csv(curve, points, identity=unit.identity(), part=part)
    if args.csv is None:
        print(written, end="")
    else:
        output_files.write_new(args.csv, written.encode("ascii"))
    if args.plot is not None:
        # A positive regulator has a P part's config.
        reversed_sign = config.is_p != isinstance(result, Regulator)
        plot(curve, points, args.plot, part=part, reversed_sign=reversed_sign)


@contextlib.contextmanager
def _terminated_as_interrupted() -> Iterator[None]:
    """SIGTERM as Ctrl-C, so that it too leaves the leads safe."""
    previous = signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _check_arguments(args: argparse.Namespace) -> None:
    """What is refused before the unit is opened."""
    check_range("--traces", args.traces, TRACES_RANGE)
    check_range("--points", args.points, POINTS_RANGE)
    output_files.check_apart([args.csv, args.plot], [])
    for path in filter(None, (args.csv, args.plot)):
        if path.exists():
            raise FileExistsError(f"{path}: there already, not written over")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A part's curves on a Peak Atlas DCA Pro (DCA75)."
    )
    cli.add_config_argument(parser)
    add_serial_argument(parser)
    verbs = parser.add_subparsers(metavar="CURVE", required=True)
    for curve in CURVES:
        verb = verbs.add_parser(curve.name, help=curve.title)
        verb.add_argument(
            "csv",
            nargs="?",
            type=Path,
            metavar="CSV",
            help="the file written (default: standard output)",
        )
        if curve.step is not None:
            verb.add_argument(
                "--steps",
                type=_given,
                metavar="FIRST,LAST",
                help=f"{curve.step.label} of the first trace and the last,"
                f" {curve.step.unit[-1]} (default: by the test)",
            )
            verb.add_argument(
                "--traces",
                type=int,
                default=DEFAULT_TRACES,
                metavar="N",
                help="default %(default)d",
            )
        verb.add_argument(
            "--sweep",
            type=_given,
            metavar="FIRST,LAST",
            help=f"{curve.sweep.label} of the first point and the last,"
            f" {curve.sweep.unit[-1]} (default: by the test)",
        )
        verb.add_argument(
            "--points",
            type=int,
            default=curve.points,
            metavar="N",
            help="of each trace, default %(default)d",
        )
        verb.add_argument(
            "--plot",
            type=Path,
            metavar="FILE",
            help="draw it too, a .png or .svg (needs the plot extra)",
        )
        verb.set_defaults(curve=curve, traces=DEFAULT_TRACES)
    args = parser.parse_args(argv)
    _check_arguments(args)
    with (
        _terminated_as_interrupted(),
        from_settings(settings=Settings.load(args.config), serial=args.serial) as unit,
    ):
        _measure(unit, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
