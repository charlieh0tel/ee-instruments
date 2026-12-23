"""Digilent Analog Discovery 3, by the WaveForms library (ee_instruments.dwf).

    analog_discovery_3 list
    analog_discovery_3 [--config FILE] [--serial SN] identify
    analog_discovery_3 ... acquire [FILE] [--channel N]...
        [--range V] [--offset V] --rate HZ --samples N
        [--trigger N --level V [--slope SLOPE] [--hysteresis V]
         [--position S] [--auto-timeout S]] [--timeout S]
    analog_discovery_3 ... set|output ... [--channel 1|2]

Sources: the WaveForms SDK Reference Manual, revised March 4, 2026
(third_party/digilent/dwfsdk.pdf), and the Analog Discovery 3 Datasheet
(third_party/digilent/Analog-Discovery-3-Datasheet.pdf).

`list` prints each device the library finds, whatever its kind: its
index, name, serial number, user name and whether a process has it open.

A device is chosen by serial number, the 12 characters after the
library's "SN:" (`SERIAL_PREFIX`), given or, with `from_settings()` and
the command, by default the site's settings' `serial` of the table
`analog_discovery_3` (`CONFIG_SECTION`, ee_instruments.config); without
one, it is the only Analog Discovery 3 connected, and none or more than
one is an error.  One open
by another process (WaveForms, say) is refused before it is opened: the
library allows one process a device.

The scope (`acquire()`) takes one record of each channel given
(`ChannelSetup`): its range, 5 or 50 V peak to peak (`RANGES_V`, the
steps FDwfAnalogInChannelRangeSteps gives; the library sets another range
to the step at or above it), and its offset, within +-25 V.  The sample
rate is the 100 MHz system clock divided by a whole number
(`SYSTEM_HZ`: FDwfAnalogInFrequencySet takes the nearest such rate), so
each sample's time is known without reading the rate back; the record is
16 to 16384 samples (`SAMPLES`).  An `EdgeTrigger` waits for an edge on a
channel (with no `auto_timeout_s`, for ever until `timeout_s`), crossing
the level by at least `hysteresis_v` (by default 50 mV, `HYSTERESIS_V`:
with none, noise at the level triggers on the other slope), and puts
the record's middle `position_s` after it: sample i of n is at
`position_s + (i - n / 2) / rate` from the trigger.  A record taken after
`auto_timeout_s` with no edge is timed the same, from where the device
triggered itself: FDwfAnalogInStatusAutoTriggered says so, and `acquire()`
logs a warning, which the command prints on stderr.  Without a trigger,
the record starts when the acquisition does, sample i at `i / rate`.  These
limits are FDwfAnalogIn*Info's, read from an Analog Discovery 3 (see
docs/testing/analog_discovery_3.md).

The settings are sent before the record starts.  If an input's range or
offset is not what was last sent since the device opened, the record
first waits `SETTLE_S` for the input to settle; the WaveForms samples
wait after an open or a range or offset change.

`acquire` is the oscilloscopes' (ee_instruments.oscilloscope_cli): the
record as CSV, to FILE or standard output.

The wavegen (`wavegen()`, W1 or W2) is a `FunctionGenerator`: sine,
square, triangle, ramp (up), noise and DC, at 1 uHz to 100 MHz
(FDwfAnalogOutNodeFrequencyInfo; the datasheet's bandwidth without the
BNC adapter is 9 MHz at -3 dB).  Each output is 0 ohm, within +-5 V
(`WAVEGEN_PEAK_V`), up to 30 mA (`WAVEGEN_CURRENT_A`): an amplitude is
the level the load sees, peak to peak, whatever the load, and into 50 ohm
a peak is at most 1.5 V; the library is sent half the amplitude, the
peak.  An amplitude in volts RMS or dBm is refused.  A square wave's duty
cycle is its symmetry, 50 percent by default; a ramp is sent 100, a
sawtooth, and every other function 50.  Noise keeps the frequency set
before.  `set_waveform()` applies the waveform, leaving the output
started or stopped, but a channel's first waveform since the device
opened resets the channel first, stopping its output; `set_output()`
starts or stops it, and `output()` is whether that `Wavegen` last
started it (an output a run before left running, and
`start_scan_drive()`'s, are not counted).  A stopped output sits at its
waveform's first value: the offset for a sine, the high level for a
square wave.  `waveform()` reads what the library has, which until the
channel's first waveform since the device opened is not what a run
before left; the load is the one last set (the device has none), or
high impedance.

The supplies, V+ and V- (`Supply`), are set from 0.5 to 5 V and -5 to
-0.5 V (`SUPPLY_RANGES_V`); each is turned on by `set_supply()` and
reaches its pin only while `set_supplies_on()` has them on, the master
enable.  `supply_voltage()` is what the device reads at the pin, from -16
to 16 V (FDwfAnalogIOChannelNodeStatusInfo; the datasheet's readback
resolution is 8 mV).  Their power is the library's automatic limit: on
USB alone, 0.6 W (FDwfAnalogIOChannelNodeStatus, the "Limit" node); the
datasheet's 800 mA or 2.4 W a supply needs the auxiliary supply.

The digital I/O lines, DIO0 to DIO15 (`DIO_LINES`; the pins marked 0 to
15, not T1 and T2, the trigger pins), are LVCMOS 3.3 V, 5 V tolerant,
each with a 1 Mohm pull-down (datasheet).  `set_dio()` drives the lines
it is given high or low and makes every other line an input; `dio()`
reads every line's level, driven or not.

A scan drive (`start_scan_drive()`) starts a sine on W1 and a scan clock
on a DIO line (DIO0 by default, `SCAN_CLOCK_PIN`) together, the sine's
period a whole number of the clock's periods, `scans_per_period`.  The
clock is a square wave, the DigitalOut internal clock
(FDwfDigitalOutInternalClockInfo) divided by a divider and by a low and a
high count, each within FDwfDigitalOutDividerInfo's and
FDwfDigitalOutCounterInfo's; `clock_division()` takes the division
nearest the scan rate asked for, from the smallest divider the counter
allows and the `DIVIDERS_TRIED` after it, the smallest divider among
equals.  The sine is set to the clock's rate over `scans_per_period`,
checked as `wavegen()`'s is; with `antiphase`, W2 makes it as well,
180 degrees from W1 (`ANTIPHASE_DEG`, W1 inverted), at an offset of its
own.  The outputs and the clock are each armed on the PC trigger, the
clock idle low and its counter starting high, and started by one
FDwfDeviceTriggerPC: the clock's first rising edge is the sine's phase
0.  Before the trigger, W1's frequency is read back
(FDwfAnalogOutNodeFrequencyGet); a sine whose period is more than
`MAX_MISMATCH` (a fraction) from `scans_per_period` scans stops the
drive and is refused.  The `ScanDrive` returned is the clock's rate and
the sine's frequency as the device makes them.  `stop_scan_drive()`
stops and resets W1 and W2, each by its own FDwfAnalogOutConfigure,
then the clock.  A line driven by `set_dio()` must not be the clock's.

The device opens and closes with DwfParamOnClose 0 (`ON_CLOSE_RUN`),
set by FDwfParamSet before the open and FDwfDeviceParamSet after: the
open resets nothing, and the wavegen outputs and DIO lines a run leaves
on stay on after it; the close turns the supplies off all the same.
`acquire()` resets the scope; a wavegen channel's first
waveform resets the channel, and `stop_scan_drive()` both channels and
the DigitalOut instrument.

The command's `set` and `output` are the function generators' verbs
(ee_instruments.function_generator_cli), of wavegen W`--channel`, by
default W1; there is no `status`.  `set` sets the waveform and starts
the output, which runs on after the command; `output off` stops it;
`output on` is refused, with nothing sent: the library has no waveform
from a run before to start, and would start the output at 0 V.

The device's AutoConfigure is turned off when it is opened, so a setting
is sent when the instrument is configured, not each on its own.  Nothing
is read back after it is set.
"""

import argparse
import logging
import math
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Self

import numpy as np

from ee_instruments import (
    cli,
    function_generator,
    function_generator_cli,
    oscilloscope_cli,
)
from ee_instruments.config import SERIAL, Config
from ee_instruments.dwf import (
    ACQUISITION_SINGLE,
    ANALOG_IO_NEGATIVE,
    ANALOG_IO_NODE_ENABLE,
    ANALOG_IO_NODE_VOLTAGE,
    ANALOG_IO_POSITIVE,
    CONFIGURE_APPLY,
    CONFIGURE_START,
    CONFIGURE_STOP,
    DEVICE_ID_DISCOVERY3,
    DIGITAL_OUT_IDLE_LOW,
    DIGITAL_OUT_TYPE_PULSE,
    FUNC_DC,
    FUNC_NOISE,
    FUNC_RAMP_UP,
    FUNC_SINE,
    FUNC_SQUARE,
    FUNC_TRIANGLE,
    NODE_CARRIER,
    ON_CLOSE_RUN,
    PARAM_ON_CLOSE,
    SLOPE_EITHER,
    SLOPE_FALL,
    SLOPE_RISE,
    STATE_DONE,
    TRIGGER_SOURCE_ANALOG_IN,
    TRIGGER_SOURCE_NONE,
    TRIGGER_SOURCE_PC,
    TRIGGER_TYPE_EDGE,
    Dwf,
)
from ee_instruments.function_generator import (
    APERIODIC,
    Function,
    FunctionGenerator,
    Load,
    Unit,
    WaveformState,
)
from ee_instruments.sampled import FloatArray, Waveform
from ee_instruments.units import SI_EPILOG, arguments, check_range, si_number

logger = logging.getLogger(__name__)

# What the library's serial numbers begin with.
SERIAL_PREFIX = "SN:"
# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "analog_discovery_3"
# The scope's channels, as the device labels them; the library's index is
# one less.
CHANNELS = (1, 2)
# The system clock the sample rate is divided from (DwfParamFrequency's
# default).
SYSTEM_HZ = 100e6
# The input ranges, volts peak to peak.
RANGES_V = (5.0, 50.0)
# The offset and the trigger level, at most this far from 0 V.
OFFSET_LIMIT_V = 25.0
LEVEL_LIMIT_V = 25.0
# The trigger hysteresis, most and default, V: with none, a 1 V sine at
# 1 kHz on the 5 V range triggered on the wrong slope in 19 records of
# 30; with 50 mV, in none.
HYSTERESIS_LIMIT_V = 25.0
HYSTERESIS_V = 0.05
# A record's samples, fewest and most.
SAMPLES = (16, 16384)
# The trigger position, at most this far from the record's middle, s.
POSITION_LIMIT_S = 20.0
# The longest auto trigger timeout, s; 0 waits for an edge.
AUTO_TIMEOUT_LIMIT_S = 21.3909504
# How far a rate's divider may be from a whole number.
DIVIDER_TOLERANCE = 1e-9
# How long acquire() waits for a record, by default, and between polls.
ACQUIRE_TIMEOUT_S = 10.0
POLL_S = 0.01
# How long an input settles after the device opens or the input's range or
# offset changes, s: three times the 0.1 s it took on an Analog Discovery 3.
# A record taken 30 ms after a change from the 5 V to the 50 V range read
# 11.2 times the level.
SETTLE_S = 0.3
# The wavegen's channels, W1 and W2.
WAVEGEN_CHANNELS = (1, 2)
# The library's function for each FunctionGenerator function.
WAVEGEN_FUNCTIONS = {
    Function.SINE: FUNC_SINE,
    Function.SQUARE: FUNC_SQUARE,
    Function.TRIANGLE: FUNC_TRIANGLE,
    Function.RAMP: FUNC_RAMP_UP,
    Function.NOISE: FUNC_NOISE,
    Function.DC: FUNC_DC,
}
# Frequency, lowest and highest, Hz (FDwfAnalogOutNodeFrequencyInfo).
WAVEGEN_HZ = (1e-6, 100e6)
# An output's peak from 0 V, and the least amplitude the library sets, a
# peak, V (FDwfAnalogOutNodeOffsetInfo, FDwfAnalogOutNodeAmplitudeInfo).
WAVEGEN_PEAK_V = 5.0
WAVEGEN_AMPLITUDE_MIN_V = 0.01
# An output's most current for a waveform without distortion, A
# (datasheet, "Arbitrary Waveform Generator").
WAVEGEN_CURRENT_A = 0.03
# The 50 ohm load's resistance.
FIFTY_OHMS = 50.0
# The symmetry the library takes for each waveform but a square wave with
# a duty cycle, percent: a ramp up at 50 ramps for half the period and
# holds its peak for the rest; at 100 it is a sawtooth.  And a duty
# cycle's range, percent (FDwfAnalogOutNodeSymmetryInfo).
SYMMETRY_PCT = 50.0
RAMP_SYMMETRY_PCT = 100.0
DUTY_CYCLE_RANGE_PCT = (0.0, 100.0)


@dataclass(frozen=True, kw_only=True)
class Listed:
    """A device the library found: its index in the list, name, serial
    number without SERIAL_PREFIX, user name, DEVID, revision, and whether
    it is open."""

    index: int
    name: str
    serial: str
    user_name: str
    device_id: int
    revision: int
    opened: bool

    def __str__(self) -> str:
        state = ", open" if self.opened else ""
        return (
            f"{self.index}: {self.name}, serial {self.serial}, user name"
            f" {self.user_name!r}, revision {self.revision}{state}"
        )


@dataclass(frozen=True, kw_only=True)
class Identity:
    """The device open, and the library's version."""

    device: Listed
    library_version: str

    def __str__(self) -> str:
        return (
            f"{self.device.name}, serial {self.device.serial}, revision"
            f" {self.device.revision}, user name {self.device.user_name!r};"
            f" WaveForms library {self.library_version}"
        )


def listed(dwf: Dwf) -> list[Listed]:
    """Each device connected."""
    found = []
    for index in range(dwf.enumerate()):
        device_id, revision = dwf.device_type(index)
        serial = dwf.serial_number(index)
        found.append(
            Listed(
                index=index,
                name=dwf.device_name(index),
                serial=serial.removeprefix(SERIAL_PREFIX),
                user_name=dwf.user_name(index),
                device_id=device_id,
                revision=revision,
                opened=dwf.is_opened(index),
            )
        )
    return found


def chosen(devices: list[Listed], *, serial: str | None) -> Listed:
    """The Analog Discovery 3 of `serial`, or with None, the only one.
    Raises ValueError for none, more than one, or one already open."""
    discoveries = [d for d in devices if d.device_id == DEVICE_ID_DISCOVERY3]
    if serial is not None:
        discoveries = [d for d in discoveries if d.serial == serial]
    if not discoveries:
        named = "" if serial is None else f" of serial {serial}"
        raise ValueError(f"no Analog Discovery 3{named} connected")
    if len(discoveries) > 1:
        serials = ", ".join(d.serial for d in discoveries)
        raise ValueError(f"Analog Discovery 3s {serials}: give --serial")
    (device,) = discoveries
    if device.opened:
        raise ValueError(
            f"the Analog Discovery 3 of serial {device.serial} is open in another"
            " process"
        )
    return device


def _check_channel(channel: int) -> None:
    if channel not in CHANNELS:
        raise ValueError(f"channel {channel}: not one of {CHANNELS}")


@dataclass(frozen=True, kw_only=True)
class ChannelSetup:
    """A scope channel's settings: its range, volts peak to peak, one of
    RANGES_V, and its offset, V.  Raises ValueError for others."""

    range_v: float = RANGES_V[0]
    offset_v: float = 0.0

    def __post_init__(self) -> None:
        if self.range_v not in RANGES_V:
            raise ValueError(f"range {self.range_v:g} V: not one of {RANGES_V} V")
        if not abs(self.offset_v) <= OFFSET_LIMIT_V:
            raise ValueError(
                f"offset {self.offset_v:g} V: beyond +-{OFFSET_LIMIT_V:g} V"
            )


@dataclass(frozen=True, kw_only=True)
class Acquisition:
    """A record's sample rate, SYSTEM_HZ divided by a whole number, and its
    samples, within SAMPLES.  Raises ValueError for others."""

    rate_hz: float
    samples: int

    def __post_init__(self) -> None:
        if not self.rate_hz > 0:
            raise ValueError(f"rate {self.rate_hz:g} Hz: not above 0")
        divider = SYSTEM_HZ / self.rate_hz
        whole = round(divider)
        if whole < 1 or abs(divider - whole) > DIVIDER_TOLERANCE * divider:
            raise ValueError(
                f"rate {self.rate_hz:g} Hz: not {SYSTEM_HZ:g} Hz divided by a whole"
                " number"
            )
        if not SAMPLES[0] <= self.samples <= SAMPLES[1]:
            raise ValueError(
                f"{self.samples} samples: not {SAMPLES[0]} to {SAMPLES[1]}"
            )


class Supply(Enum):
    """A supply, as its AnalogIO channel."""

    POSITIVE = ANALOG_IO_POSITIVE
    NEGATIVE = ANALOG_IO_NEGATIVE


# Each supply's voltage, least and most, V (FDwfAnalogIOChannelNodeSetInfo).
SUPPLY_RANGES_V = {Supply.POSITIVE: (0.5, 5.0), Supply.NEGATIVE: (-5.0, -0.5)}
# The digital I/O lines, DIO0 to DIO15, each bit n of the library's bit
# fields line n (FDwfDigitalIOOutputEnableInfo, FDwfDigitalIOInputInfo:
# 0xffff).
DIO_LINES = tuple(range(16))
# A scan drive's clock line by default, DIO0.
SCAN_CLOCK_PIN = 0
# The fewest counts in a scan clock's period: one low, one high.
MIN_COUNT = 2
# How many dividers clock_division() tries after the smallest the counter
# allows.
DIVIDERS_TRIED = 1024
# The most a scan drive's sine period may be from its whole number of
# scans, a fraction.
MAX_MISMATCH = 1e-7
# W2's phase from W1's in a scan drive with antiphase, degrees.
ANTIPHASE_DEG = 180.0


class Slope(Enum):
    """An edge, as DwfTriggerSlope."""

    RISING = SLOPE_RISE
    FALLING = SLOPE_FALL
    EITHER = SLOPE_EITHER


@dataclass(frozen=True, kw_only=True)
class EdgeTrigger:
    """An edge on a channel at a level, V; the record's middle
    `position_s` after it; and the time after which, if not 0, the record
    is taken untriggered.  Raises ValueError for a channel, level,
    position or timeout beyond the device's."""

    channel: int
    level_v: float
    slope: Slope = Slope.RISING
    hysteresis_v: float = HYSTERESIS_V
    position_s: float = 0.0
    auto_timeout_s: float = 0.0

    def __post_init__(self) -> None:
        _check_channel(self.channel)
        if not abs(self.level_v) <= LEVEL_LIMIT_V:
            raise ValueError(f"level {self.level_v:g} V: beyond +-{LEVEL_LIMIT_V:g} V")
        if not 0 <= self.hysteresis_v <= HYSTERESIS_LIMIT_V:
            raise ValueError(
                f"hysteresis {self.hysteresis_v:g} V: not 0 to {HYSTERESIS_LIMIT_V:g} V"
            )
        if not abs(self.position_s) <= POSITION_LIMIT_S:
            raise ValueError(
                f"position {self.position_s:g} s: beyond +-{POSITION_LIMIT_S:g} s"
            )
        if not 0 <= self.auto_timeout_s <= AUTO_TIMEOUT_LIMIT_S:
            raise ValueError(
                f"auto timeout {self.auto_timeout_s:g} s: not 0 to"
                f" {AUTO_TIMEOUT_LIMIT_S:g} s"
            )


@dataclass(frozen=True, kw_only=True)
class ClockDivision:
    """A scan clock's division of the internal clock: its divider, and the
    divided ticks it is low and high."""

    divider: int
    low: int
    high: int

    @property
    def ticks(self) -> int:
        """Internal clock ticks in a period of the scan clock."""
        return self.divider * (self.low + self.high)


def clock_division(
    *, ticks: float, counter_max: int, divider_max: int
) -> ClockDivision:
    """The division of the internal clock nearest `ticks` a period, its low
    and high counts at most `counter_max` and its divider at most
    `divider_max`: of the smallest divider the counter allows and the
    DIVIDERS_TRIED after it, the one whose whole count comes nearest, the
    smallest of equals; low is half the count, rounded down.  Raises
    ValueError for fewer than MIN_COUNT ticks, or more than the largest
    divider and counts make."""
    if not ticks >= MIN_COUNT:
        raise ValueError(f"{ticks:g} clock ticks a scan: fewer than {MIN_COUNT}")
    smallest = max(1, math.ceil(ticks / (MIN_COUNT * counter_max)))
    if smallest > divider_max:
        raise ValueError(
            f"{ticks:g} clock ticks a scan: beyond a divider of {divider_max}"
            f" and counts of {counter_max}"
        )
    largest = max(
        smallest, min(smallest + DIVIDERS_TRIED, int(ticks / MIN_COUNT), divider_max)
    )
    divider = min(
        range(smallest, largest + 1),
        key=lambda d: abs(d * round(ticks / d) - ticks),
    )
    count = round(ticks / divider)
    return ClockDivision(divider=divider, low=count // 2, high=count - count // 2)


@dataclass(frozen=True, kw_only=True)
class ScanDrive:
    """A scan drive as the device makes it: the sine's frequency, W1's as
    the library has it, Hz; the scan clock's rate, Hz, and its division;
    and the scans in a sine period asked for."""

    sine_hz: float
    scan_hz: float
    division: ClockDivision
    scans_per_period: int

    @property
    def mismatch(self) -> float:
        """How far the sine's period is from `scans_per_period` scans, a
        fraction: positive for a period short of them."""
        return self.sine_hz * self.scans_per_period / self.scan_hz - 1

    def check(self, *, limit: float = MAX_MISMATCH) -> None:
        """Raises ValueError for a mismatch beyond `limit`, either way."""
        if not abs(self.mismatch) <= limit:
            raise ValueError(
                f"sine {self.sine_hz!r} Hz: {self.mismatch:+.3g} from"
                f" {self.scans_per_period} scans at {self.scan_hz!r} Hz, beyond"
                f" {limit:g}"
            )


def sample_times(acquisition: Acquisition, trigger: EdgeTrigger | None) -> FloatArray:
    """Each sample's time, s: from the trigger, or with none, from the
    record's start."""
    seconds = np.arange(acquisition.samples) / acquisition.rate_hz
    if trigger is None:
        return seconds
    middle = acquisition.samples / 2 / acquisition.rate_hz
    return trigger.position_s + seconds - middle


class AnalogDiscovery3:
    """An open Analog Discovery 3."""

    def __init__(self, dwf: Dwf, device: Listed) -> None:
        self.dwf = dwf
        self.device = device
        self._handle: int | None = None
        # Each input's setup as last sent since the device opened.
        self._inputs: dict[int, ChannelSetup] = {}
        # The wavegen channels reset since the device opened.
        self._wavegens_reset: set[int] = set()

    def open(self) -> Self:
        self.dwf.apply("FDwfParamSet", PARAM_ON_CLOSE, ON_CLOSE_RUN)
        self._handle = self.dwf.open(self.device.index)
        self._inputs = {}
        self._wavegens_reset = set()
        try:
            self.dwf.apply("FDwfDeviceAutoConfigureSet", self._handle, 0)
            self.dwf.apply(
                "FDwfDeviceParamSet", self._handle, PARAM_ON_CLOSE, ON_CLOSE_RUN
            )
        except BaseException:
            self.close()
            raise
        return self

    @property
    def handle(self) -> int:
        """The open device's handle.  Raises ValueError if it is closed."""
        if self._handle is None:
            raise ValueError("the Analog Discovery 3 is not open")
        return self._handle

    def close(self) -> None:
        if self._handle is not None:
            handle, self._handle = self._handle, None
            self.dwf.close(handle)

    def __enter__(self) -> Self:
        return self if self._handle is not None else self.open()

    def __exit__(self, *args: object) -> None:
        self.close()

    def identify(self) -> Identity:
        return Identity(device=self.device, library_version=self.dwf.version())

    def identity(self) -> str:
        return str(self.identify())

    def set_supply(self, *, supply: Supply, voltage_v: float, on: bool) -> None:
        """Set a supply's voltage and turn it on or off; it reaches its
        pin only while the supplies are on (set_supplies_on()).  Raises
        ValueError, before anything is sent, for a voltage beyond the
        supply's."""
        check_range(
            f"{supply.name.lower()} supply",
            voltage_v,
            SUPPLY_RANGES_V[supply],
            unit="V",
        )
        handle, dwf, channel = self.handle, self.dwf, supply.value
        dwf.apply(
            "FDwfAnalogIOChannelNodeSet",
            handle,
            channel,
            ANALOG_IO_NODE_VOLTAGE,
            float(voltage_v),
        )
        dwf.apply(
            "FDwfAnalogIOChannelNodeSet",
            handle,
            channel,
            ANALOG_IO_NODE_ENABLE,
            float(on),
        )
        dwf.apply("FDwfAnalogIOConfigure", handle)

    def set_supplies_on(self, on: bool) -> None:
        """Turn the supplies on or off together: those set on reach
        their pins only while this is on."""
        self.dwf.apply("FDwfAnalogIOEnableSet", self.handle, int(on))
        self.dwf.apply("FDwfAnalogIOConfigure", self.handle)

    def supply_voltage(self, *, supply: Supply) -> float:
        """The voltage the device reads at a supply's pin, V."""
        handle, dwf = self.handle, self.dwf
        dwf.apply("FDwfAnalogIOStatus", handle)
        return dwf.double(
            "FDwfAnalogIOChannelNodeStatus",
            handle,
            supply.value,
            ANALOG_IO_NODE_VOLTAGE,
        )

    def set_dio(self, *, levels: Mapping[int, bool]) -> None:
        """Drive each line of `levels` high or low; every other line is an
        input.  Raises ValueError, before anything is sent, for a line the
        device lacks."""
        for line in levels:
            if line not in DIO_LINES:
                raise ValueError(f"DIO{line}: not DIO0 to DIO{DIO_LINES[-1]}")
        enabled = sum(1 << line for line in levels)
        high = sum(1 << line for line, level in levels.items() if level)
        handle, dwf = self.handle, self.dwf
        dwf.apply("FDwfDigitalIOOutputEnableSet", handle, enabled)
        dwf.apply("FDwfDigitalIOOutputSet", handle, high)
        dwf.apply("FDwfDigitalIOConfigure", handle)

    def dio(self) -> dict[int, bool]:
        """Each line's level as the device reads it, driven or not."""
        handle, dwf = self.handle, self.dwf
        dwf.apply("FDwfDigitalIOStatus", handle)
        read = dwf.integer("FDwfDigitalIOInputStatus", handle)
        return {line: bool(read >> line & 1) for line in DIO_LINES}

    def start_scan_drive(
        self,
        *,
        frequency_hz: float,
        scans_per_period: int,
        amplitude_vpp: float,
        offset_v: float = 0.0,
        antiphase: bool = False,
        antiphase_offset_v: float = 0.0,
        load: Load = Load.HIGH_IMPEDANCE,
        clock_pin: int = SCAN_CLOCK_PIN,
    ) -> ScanDrive:
        """Start a sine on W1 near `frequency_hz` (with `antiphase`, on W2
        as well, inverted), and a scan clock on DIO `clock_pin` at
        `scans_per_period` times its frequency, together.  Raises
        ValueError, before anything is sent, for a line the device lacks,
        no scans or no frequency, a rate the clock cannot make, or a sine
        the wavegen cannot; and, after stopping the drive, for a sine
        period more than MAX_MISMATCH from its scans.  Anything raised
        once an output is armed stops the drive first."""
        if clock_pin not in DIO_LINES:
            raise ValueError(f"DIO{clock_pin}: not DIO0 to DIO{DIO_LINES[-1]}")
        if not scans_per_period >= 1:
            raise ValueError(f"{scans_per_period} scans a period: not 1 or more")
        if not frequency_hz > 0:
            raise ValueError(f"frequency {frequency_hz:g} Hz: not above 0")
        handle, dwf = self.handle, self.dwf
        system_hz = dwf.double("FDwfDigitalOutInternalClockInfo", handle)
        _, counter_max = dwf.unsigneds("FDwfDigitalOutCounterInfo", handle, clock_pin)
        _, divider_max = dwf.unsigneds("FDwfDigitalOutDividerInfo", handle, clock_pin)
        division = clock_division(
            ticks=system_hz / (frequency_hz * scans_per_period),
            counter_max=counter_max,
            divider_max=divider_max,
        )
        scan_hz = system_hz / division.ticks
        # Each output's wavegen, sine and phase, degrees.
        outputs = [(WAVEGEN_CHANNELS[0], offset_v, 0.0)]
        if antiphase:
            outputs.append((WAVEGEN_CHANNELS[1], antiphase_offset_v, ANTIPHASE_DEG))
        sines = [
            (
                self.wavegen(channel=channel),
                function_generator.Waveform(
                    function=Function.SINE,
                    load=load,
                    frequency_hz=scan_hz / scans_per_period,
                    amplitude=amplitude_vpp,
                    offset_v=offset,
                ),
                phase,
            )
            for channel, offset, phase in outputs
        ]
        for wavegen, sine, _ in sines:
            wavegen.check_waveform(sine)
        self.stop_scan_drive()
        try:
            drive = self._arm_scan_drive(
                sines,
                clock_pin=clock_pin,
                division=division,
                scan_hz=scan_hz,
                scans_per_period=scans_per_period,
            )
            drive.check()
            dwf.apply("FDwfDeviceTriggerPC", handle)
        except BaseException:
            # Armed outputs would stay driven, and run on after the close.
            self.stop_scan_drive()
            raise
        return drive

    def _arm_scan_drive(
        self,
        sines: Sequence[tuple["Wavegen", function_generator.Waveform, float]],
        *,
        clock_pin: int,
        division: ClockDivision,
        scan_hz: float,
        scans_per_period: int,
    ) -> ScanDrive:
        """Set W1, W2 and the clock to start on the PC trigger; the drive,
        with the sine's frequency as the device has it."""
        handle, dwf = self.handle, self.dwf
        for wavegen, sine, phase in sines:
            wavegen.set_waveform(sine)
            index = wavegen.channel - 1
            dwf.apply(
                "FDwfAnalogOutNodePhaseSet", handle, index, NODE_CARRIER, float(phase)
            )
            dwf.apply("FDwfAnalogOutTriggerSourceSet", handle, index, TRIGGER_SOURCE_PC)
            dwf.apply("FDwfAnalogOutConfigure", handle, index, CONFIGURE_START)
        dwf.apply("FDwfDigitalOutEnableSet", handle, clock_pin, 1)
        dwf.apply("FDwfDigitalOutTypeSet", handle, clock_pin, DIGITAL_OUT_TYPE_PULSE)
        dwf.apply("FDwfDigitalOutDividerSet", handle, clock_pin, division.divider)
        dwf.apply(
            "FDwfDigitalOutCounterSet", handle, clock_pin, division.low, division.high
        )
        dwf.apply("FDwfDigitalOutIdleSet", handle, clock_pin, DIGITAL_OUT_IDLE_LOW)
        # Low until the trigger, then high: the first rising edge is the
        # trigger's.
        dwf.apply("FDwfDigitalOutCounterInitSet", handle, clock_pin, 1, division.high)
        dwf.apply("FDwfDigitalOutTriggerSourceSet", handle, TRIGGER_SOURCE_PC)
        dwf.apply("FDwfDigitalOutConfigure", handle, 1)
        return ScanDrive(
            sine_hz=dwf.double(
                "FDwfAnalogOutNodeFrequencyGet",
                handle,
                WAVEGEN_CHANNELS[0] - 1,
                NODE_CARRIER,
            ),
            scan_hz=scan_hz,
            division=division,
            scans_per_period=scans_per_period,
        )

    def stop_scan_drive(self) -> None:
        """Stop and reset W1 and W2, each by its own configure, then the
        DigitalOut instrument."""
        handle, dwf = self.handle, self.dwf
        for channel in WAVEGEN_CHANNELS:
            dwf.apply("FDwfAnalogOutConfigure", handle, channel - 1, CONFIGURE_STOP)
            self._reset_wavegen(channel=channel)
        dwf.apply("FDwfDigitalOutReset", handle)
        dwf.apply("FDwfDigitalOutConfigure", handle, 0)

    def _reset_wavegen(self, *, channel: int) -> None:
        """Reset wavegen W`channel`, stopping its output."""
        self.dwf.apply("FDwfAnalogOutReset", self.handle, channel - 1)
        self._wavegens_reset.add(channel)

    def wavegen(self, *, channel: int) -> "Wavegen":
        """Wavegen channel W`channel`.  Raises ValueError for one the
        device lacks."""
        return Wavegen(self, channel=channel)

    def acquire(
        self,
        *,
        channels: Mapping[int, ChannelSetup],
        acquisition: Acquisition,
        trigger: EdgeTrigger | None = None,
        timeout_s: float = ACQUIRE_TIMEOUT_S,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> dict[int, Waveform]:
        """One record of each of `channels`, by channel.  Raises ValueError
        for no channel, one the device lacks, or a trigger on a channel
        not given, before anything is sent; TimeoutError, after stopping
        the scope, if the record is not taken in `timeout_s`.  A record
        the device took untriggered, after the trigger's `auto_timeout_s`,
        is timed as a triggered one, and logged as a warning."""
        if not channels:
            raise ValueError("no channel to acquire")
        for channel in channels:
            _check_channel(channel)
        if trigger is not None and trigger.channel not in channels:
            raise ValueError(f"trigger on channel {trigger.channel}, not acquired")
        handle, dwf = self.handle, self.dwf
        dwf.apply("FDwfAnalogInReset", handle)
        for channel in CHANNELS:
            dwf.apply(
                "FDwfAnalogInChannelEnableSet",
                handle,
                channel - 1,
                int(channel in channels),
            )
        for channel, setup in channels.items():
            # As floats: an int would go as a C int, where each is a double.
            dwf.apply(
                "FDwfAnalogInChannelRangeSet", handle, channel - 1, float(setup.range_v)
            )
            dwf.apply(
                "FDwfAnalogInChannelOffsetSet",
                handle,
                channel - 1,
                float(setup.offset_v),
            )
        dwf.apply("FDwfAnalogInAcquisitionModeSet", handle, ACQUISITION_SINGLE)
        dwf.apply("FDwfAnalogInFrequencySet", handle, float(acquisition.rate_hz))
        dwf.apply("FDwfAnalogInBufferSizeSet", handle, acquisition.samples)
        if trigger is None:
            dwf.apply("FDwfAnalogInTriggerSourceSet", handle, TRIGGER_SOURCE_NONE)
        else:
            dwf.apply("FDwfAnalogInTriggerSourceSet", handle, TRIGGER_SOURCE_ANALOG_IN)
            dwf.apply("FDwfAnalogInTriggerTypeSet", handle, TRIGGER_TYPE_EDGE)
            dwf.apply("FDwfAnalogInTriggerChannelSet", handle, trigger.channel - 1)
            dwf.apply("FDwfAnalogInTriggerLevelSet", handle, float(trigger.level_v))
            dwf.apply("FDwfAnalogInTriggerConditionSet", handle, trigger.slope.value)
            dwf.apply(
                "FDwfAnalogInTriggerHysteresisSet",
                handle,
                float(trigger.hysteresis_v),
            )
            dwf.apply(
                "FDwfAnalogInTriggerPositionSet", handle, float(trigger.position_s)
            )
            dwf.apply(
                "FDwfAnalogInTriggerAutoTimeoutSet",
                handle,
                float(trigger.auto_timeout_s),
            )
        dwf.apply("FDwfAnalogInConfigure", handle, 1, 0)
        if any(self._inputs.get(c) != setup for c, setup in channels.items()):
            sleep(SETTLE_S)
        self._inputs.update(channels)
        dwf.apply("FDwfAnalogInConfigure", handle, 0, 1)
        deadline = clock() + timeout_s
        while dwf.state("FDwfAnalogInStatus", handle, 1) != STATE_DONE:
            if clock() > deadline:
                dwf.apply("FDwfAnalogInConfigure", handle, 0, 0)
                raise TimeoutError(f"no record in {timeout_s:g} s")
            sleep(POLL_S)
        if (
            trigger is not None
            and trigger.auto_timeout_s
            and dwf.integer("FDwfAnalogInStatusAutoTriggered", handle)
        ):
            logger.warning(
                "no edge on channel %d in %g s: the record is untriggered, and"
                " its t = 0 is no edge",
                trigger.channel,
                trigger.auto_timeout_s,
            )
        times = sample_times(acquisition, trigger)
        return {
            channel: Waveform(
                times,
                np.array(
                    dwf.doubles(
                        "FDwfAnalogInStatusData",
                        handle,
                        channel - 1,
                        count=acquisition.samples,
                    )
                ),
            )
            for channel in sorted(channels)
        }


def _check_wavegen_channel(channel: int) -> None:
    if channel not in WAVEGEN_CHANNELS:
        raise ValueError(f"W{channel}: not one of {WAVEGEN_CHANNELS}")


class Wavegen(FunctionGenerator):
    """One of an open Analog Discovery 3's wavegen channels, W1 or W2.
    Opening and closing it are the device's."""

    MAX_FREQUENCY_HZ = dict.fromkeys(
        (f for f in WAVEGEN_FUNCTIONS if f not in APERIODIC), WAVEGEN_HZ[1]
    )
    MIN_FREQUENCY_HZ = WAVEGEN_HZ[0]
    # As FunctionGenerator takes it, into 50 ohm, half what high impedance
    # sees: a 0 ohm output's levels, halved.  check_waveform() holds a 50
    # ohm load to the output's current and least amplitude as well.
    AMPLITUDE_RANGE_VPP = (WAVEGEN_AMPLITUDE_MIN_V, WAVEGEN_PEAK_V)

    def __init__(self, device: AnalogDiscovery3, *, channel: int) -> None:
        _check_wavegen_channel(channel)
        self.device = device
        self.channel = channel
        self._load = Load.HIGH_IMPEDANCE
        self._on = False

    def open(self) -> Self:
        return self

    def close(self) -> None:
        pass

    def _apply(self, function: str, *arguments: int | float) -> None:
        dwf = self.device.dwf
        dwf.apply(function, self.device.handle, self.channel - 1, *arguments)

    def check_waveform(self, waveform: function_generator.Waveform) -> None:
        """FunctionGenerator's checks, and: an amplitude in volts peak to
        peak, at least twice the least peak; a duty cycle of 0 to 100
        percent; into 50 ohm, peaks within the current the output
        drives."""
        super().check_waveform(waveform)
        if waveform.duty_cycle_pct is not None:
            check_range(
                "duty cycle", waveform.duty_cycle_pct, DUTY_CYCLE_RANGE_PCT, unit="%"
            )
        if waveform.unit is not Unit.VPP:
            raise ValueError(f"amplitude in {waveform.unit}: only VPP")
        amplitude = waveform.amplitude or 0.0
        if waveform.amplitude is not None and amplitude < 2 * WAVEGEN_AMPLITUDE_MIN_V:
            raise ValueError(
                f"amplitude {amplitude:g} Vpp below {2 * WAVEGEN_AMPLITUDE_MIN_V:g} Vpp"
            )
        most = WAVEGEN_CURRENT_A * FIFTY_OHMS
        peak = abs(waveform.offset_v) + amplitude / 2
        if waveform.load is Load.FIFTY and peak > most:
            raise ValueError(
                f"peak {peak:g} V into 50 ohm beyond {most:g} V,"
                f" {WAVEGEN_CURRENT_A * 1e3:g} mA"
            )

    def _set_waveform(self, waveform: function_generator.Waveform) -> None:
        if self.channel not in self.device._wavegens_reset:
            self.device._reset_wavegen(channel=self.channel)
            self._on = False
        self._apply("FDwfAnalogOutNodeEnableSet", NODE_CARRIER, 1)
        self._apply(
            "FDwfAnalogOutNodeFunctionSet",
            NODE_CARRIER,
            WAVEGEN_FUNCTIONS[waveform.function],
        )
        if waveform.frequency_hz is not None:
            self._apply(
                "FDwfAnalogOutNodeFrequencySet",
                NODE_CARRIER,
                float(waveform.frequency_hz),
            )
        peak = (waveform.amplitude or 0.0) / 2
        self._apply("FDwfAnalogOutNodeAmplitudeSet", NODE_CARRIER, float(peak))
        self._apply(
            "FDwfAnalogOutNodeOffsetSet", NODE_CARRIER, float(waveform.offset_v)
        )
        symmetry = waveform.duty_cycle_pct
        if symmetry is None:
            ramp = waveform.function is Function.RAMP
            symmetry = RAMP_SYMMETRY_PCT if ramp else SYMMETRY_PCT
        self._apply("FDwfAnalogOutNodeSymmetrySet", NODE_CARRIER, float(symmetry))
        self._apply("FDwfAnalogOutConfigure", CONFIGURE_APPLY)
        self._load = waveform.load

    def waveform(self) -> WaveformState:
        """The waveform as the device has it.  Raises ValueError for a
        function not a FunctionGenerator one, set by another program."""
        dwf, handle, index = self.device.dwf, self.device.handle, self.channel - 1
        code = dwf.integer("FDwfAnalogOutNodeFunctionGet", handle, index, NODE_CARRIER)
        functions = {c: f for f, c in WAVEGEN_FUNCTIONS.items()}
        if code not in functions:
            raise ValueError(f"W{self.channel}: function {code}, not one of these")

        def get(name: str) -> float:
            return dwf.double(
                f"FDwfAnalogOutNode{name}Get", handle, index, NODE_CARRIER
            )

        return WaveformState(
            function=functions[code],
            load=self._load,
            frequency_hz=get("Frequency"),
            amplitude=2 * get("Amplitude"),
            unit=Unit.VPP,
            offset_v=get("Offset"),
            duty_cycle_pct=get("Symmetry"),
        )

    def set_output(self, on: bool) -> None:
        self._apply("FDwfAnalogOutConfigure", CONFIGURE_START if on else CONFIGURE_STOP)
        self._on = on

    def output(self) -> bool:
        """Whether set_output() last started the output, as the module's
        docstring says; nothing is read from the device."""
        return self._on


def connect(*, serial: str | None, dwf: Dwf | None = None) -> AnalogDiscovery3:
    """The Analog Discovery 3 of `serial`, or the only one, opened.  Raises
    as chosen() does."""
    library = Dwf.load() if dwf is None else dwf
    return AnalogDiscovery3(library, chosen(listed(library), serial=serial)).open()


def from_settings(
    *,
    settings: Config | None = None,
    serial: str | None = None,
    dwf: Dwf | None = None,
) -> AnalogDiscovery3:
    """The Analog Discovery 3 connect() opens of `serial`, or if that is
    None, of the `serial` of the table CONFIG_SECTION in `settings`, by
    default the file at config.default_path(), or without one, the only
    one.  Raises ConfigError for a setting not a string, and as connect()
    does."""
    if serial is None:
        if settings is None:
            settings = Config.load()
        serial = settings.optional_string(CONFIG_SECTION, SERIAL)
    return connect(serial=serial, dwf=dwf)


def _list(args: argparse.Namespace) -> None:
    devices = listed(Dwf.load())
    if not devices:
        print("no device found")
    for device in devices:
        print(device)


# A trigger's slope by its name on the command line.
SLOPE_CHOICES = cli.choices(Slope)


def _acquire(device: AnalogDiscovery3, args: argparse.Namespace) -> None:
    setup = ChannelSetup(range_v=args.range, offset_v=args.offset)
    trigger = None
    if args.trigger is not None:
        if args.level is None:
            raise ValueError("--trigger needs --level")
        trigger = EdgeTrigger(
            channel=args.trigger,
            level_v=args.level,
            slope=SLOPE_CHOICES[args.slope],
            hysteresis_v=args.hysteresis,
            position_s=args.position,
            auto_timeout_s=args.auto_timeout,
        )
    channels = dict.fromkeys(oscilloscope_cli.selected_channels(args), setup)
    acquisition = Acquisition(rate_hz=args.rate, samples=args.samples)
    with oscilloscope_cli.output(args) as out:
        records = device.acquire(
            channels=channels,
            acquisition=acquisition,
            trigger=trigger,
            timeout_s=args.timeout,
        )
        oscilloscope_cli.write_csv(out, records)


class _CommandWavegen(Wavegen):
    """A wavegen channel as the command drives it, as the module's
    docstring says: setting a waveform starts the output; turning it on
    is refused."""

    def _set_waveform(self, waveform: function_generator.Waveform) -> None:
        super()._set_waveform(waveform)
        super().set_output(True)

    def set_output(self, on: bool) -> None:
        """Raises ValueError, with nothing sent, for on."""
        if on:
            raise ValueError(
                f"W{self.channel}: the library has no waveform from a run"
                " before; set starts the output"
            )
        super().set_output(False)


@contextmanager
def _wavegen(args: argparse.Namespace) -> Iterator[Wavegen]:
    """The wavegen channel `--channel` of the device opened, as the command
    drives it."""
    with from_settings(settings=Config.load(args.config), serial=args.serial) as device:
        yield _CommandWavegen(device, channel=args.channel)


def _on_device(args: argparse.Namespace) -> None:
    """Open the device and do the verb's `act` with it."""
    with from_settings(settings=Config.load(args.config), serial=args.serial) as device:
        args.act(device, args)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A Digilent Analog Discovery 3, by the WaveForms library.",
        epilog=SI_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_config_argument(parser)
    parser.add_argument(
        "--serial",
        metavar="SN",
        help="the device's serial number, without SN: (default:"
        f" [{CONFIG_SECTION}] {SERIAL} in --config, or the only one)",
    )
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("list", help="the devices the library finds")
    verb.set_defaults(run=_list)
    verb = verbs.add_parser("identify", help="name, serial number and revision")
    verb.set_defaults(run=_on_device, act=cli.print_identity)
    verb = oscilloscope_cli.add_acquire(
        verbs,
        channels=CHANNELS,
        samples_help=f"{SAMPLES[0]} to {SAMPLES[1]}",
        epilog=SI_EPILOG,
    )
    verb.add_argument(
        "--range",
        type=float,
        choices=RANGES_V,
        default=RANGES_V[0],
        help="V peak to peak, each channel's",
    )
    verb.add_argument("--offset", type=si_number, default=0.0, metavar="V")
    verb.add_argument("--rate", type=si_number, required=True, metavar="HZ")
    verb.add_argument("--trigger", type=int, choices=CHANNELS, metavar="N")
    verb.add_argument("--level", type=si_number, metavar="V")
    verb.add_argument(
        "--slope", choices=SLOPE_CHOICES, default=Slope.RISING.name.lower()
    )
    verb.add_argument("--hysteresis", type=si_number, default=HYSTERESIS_V, metavar="V")
    verb.add_argument("--position", type=si_number, default=0.0, metavar="S")
    verb.add_argument(
        "--auto-timeout",
        type=si_number,
        default=0.0,
        metavar="S",
        help="take the record untriggered after S (default 0: wait)",
    )
    verb.add_argument(
        "--timeout", type=si_number, default=ACQUIRE_TIMEOUT_S, metavar="S"
    )
    verb.set_defaults(run=_on_device, act=_acquire)
    function_generator_cli.add_verbs(
        verbs,
        _wavegen,
        channels=WAVEGEN_CHANNELS,
        status=False,
        set_starts=True,
    )
    args = parser.parse_args(arguments(argv))
    args.run(args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
