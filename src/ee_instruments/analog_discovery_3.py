"""Digilent Analog Discovery 3, by the WaveForms library (ee_instruments.dwf).

    analog_discovery_3 list
    analog_discovery_3 [--serial SN] identify
    analog_discovery_3 [--serial SN] acquire [FILE] [--channel N]...
        [--range V] [--offset V] --rate HZ --samples N
        [--trigger N --level V [--slope SLOPE] [--hysteresis V]
         [--position S] [--auto-timeout S]] [--timeout S]

Sources: the WaveForms SDK Reference Manual, revised March 4, 2026
(third_party/digilent/dwfsdk.pdf), and the Analog Discovery 3 Datasheet
(third_party/digilent/Analog-Discovery-3-Datasheet.pdf).

`list` prints each device the library finds, whatever its kind: its
index, name, serial number, user name and whether a process has it open.

A device is chosen by serial number, the 12 characters after the
library's "SN:" (`SERIAL_PREFIX`); without one, it is the only Analog
Discovery 3 connected, and none or more than one is an error.  One open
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
`position_s + (i - n / 2) / rate` from the trigger.  Without one, the
record starts when the acquisition does, sample i at `i / rate`.  These
limits are FDwfAnalogIn*Info's, read from an Analog Discovery 3 (see
docs/testing/analog_discovery_3.md).

The settings are sent before the record starts.  If an input's range or
offset is not what was last sent since the device opened, the record
first waits `SETTLE_S` for the input to settle; the WaveForms samples
wait after an open or a range or offset change.

`acquire` writes the record as CSV, to FILE or standard output: after
the revision comment (csv_comments), the time in seconds and each
channel's volts.

The device's AutoConfigure is turned off when it is opened, so a setting
is sent when the instrument is configured, not each on its own.  Nothing
is read back after it is set.
"""

import argparse
import csv
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Self, TextIO

import numpy as np

from ee_instruments import cli, csv_comments
from ee_instruments.dwf import (
    ACQUISITION_SINGLE,
    DEVICE_ID_DISCOVERY3,
    SLOPE_EITHER,
    SLOPE_FALL,
    SLOPE_RISE,
    STATE_DONE,
    TRIGGER_SOURCE_ANALOG_IN,
    TRIGGER_SOURCE_NONE,
    TRIGGER_TYPE_EDGE,
    Dwf,
)
from ee_instruments.sampled import FloatArray, Waveform
from ee_instruments.units import SI_EPILOG, arguments, si_number

# What the library's serial numbers begin with.
SERIAL_PREFIX = "SN:"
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

    def open(self) -> Self:
        self._handle = self.dwf.open(self.device.index)
        self._inputs = {}
        self.dwf.apply("FDwfDeviceAutoConfigureSet", self._handle, 0)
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
        the scope, if the record is not taken in `timeout_s`."""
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
            dwf.apply("FDwfAnalogInChannelRangeSet", handle, channel - 1, setup.range_v)
            dwf.apply(
                "FDwfAnalogInChannelOffsetSet", handle, channel - 1, setup.offset_v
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


def connect(*, serial: str | None, dwf: Dwf | None = None) -> AnalogDiscovery3:
    """The Analog Discovery 3 of `serial`, or the only one, opened.  Raises
    as chosen() does."""
    library = Dwf.load() if dwf is None else dwf
    return AnalogDiscovery3(library, chosen(listed(library), serial=serial)).open()


def _list(args: argparse.Namespace) -> None:
    devices = listed(Dwf.load())
    if not devices:
        print("no device found")
    for device in devices:
        print(device)


def write_csv(out: TextIO, records: Mapping[int, Waveform]) -> None:
    """The records as CSV: the revision comment, then a row a sample, its
    time, s, and each channel's volts."""
    out.write(csv_comments.revision())
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["time_s", *(f"channel{channel}_v" for channel in records)])
    first = next(iter(records.values()))
    columns = [record.volts for record in records.values()]
    for at, moment in enumerate(first.times):
        writer.writerow([repr(float(moment)), *(repr(float(c[at])) for c in columns)])


def _acquire(device: AnalogDiscovery3, args: argparse.Namespace) -> None:
    setup = ChannelSetup(range_v=args.range, offset_v=args.offset)
    trigger = None
    if args.trigger is not None:
        if args.level is None:
            raise ValueError("--trigger needs --level")
        trigger = EdgeTrigger(
            channel=args.trigger,
            level_v=args.level,
            slope=Slope[args.slope.upper()],
            hysteresis_v=args.hysteresis,
            position_s=args.position,
            auto_timeout_s=args.auto_timeout,
        )
    records = device.acquire(
        channels=dict.fromkeys(args.channel or [CHANNELS[0]], setup),
        acquisition=Acquisition(rate_hz=args.rate, samples=args.samples),
        trigger=trigger,
        timeout_s=args.timeout,
    )
    if args.file is None:
        write_csv(sys.stdout, records)
    else:
        with args.file.open("x", newline="") as out:
            write_csv(out, records)


def _on_device(args: argparse.Namespace) -> None:
    """Open the device and do the verb's `act` with it."""
    with connect(serial=args.serial) as device:
        args.act(device, args)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A Digilent Analog Discovery 3, by the WaveForms library.",
        epilog=SI_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--serial",
        metavar="SN",
        help="the device's serial number, without SN: (default: the only one)",
    )
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("list", help="the devices the library finds")
    verb.set_defaults(run=_list)
    verb = verbs.add_parser("identify", help="name, serial number and revision")
    verb.set_defaults(run=_on_device, act=cli.print_identity)
    verb = verbs.add_parser(
        "acquire", help="one record of the scope's channels, as CSV", epilog=SI_EPILOG
    )
    verb.add_argument("file", nargs="?", type=Path, help="default: standard output")
    verb.add_argument(
        "--channel", type=int, action="append", choices=CHANNELS, help="default 1"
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
    verb.add_argument("--samples", type=int, required=True, metavar="N")
    verb.add_argument("--trigger", type=int, choices=CHANNELS, metavar="N")
    verb.add_argument("--level", type=si_number, metavar="V")
    verb.add_argument(
        "--slope", choices=[s.name.lower() for s in Slope], default="rising"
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
    args = parser.parse_args(arguments(argv))
    args.run(args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
