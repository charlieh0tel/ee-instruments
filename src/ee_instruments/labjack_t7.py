"""LabJack T7 and T7-Pro data acquisition device, by its registers.

    labjack_t7 [--config FILE] [--host HOST] [--serial N] identify
    labjack_t7 ... status
    labjack_t7 ... read-register NAME...
    labjack_t7 ... write-register NAME VALUE
    labjack_t7 ... configure-ain CHANNEL [--range V] [--resolution N]
                   [--negative N] [--settling US]
    labjack_t7 ... write-dac DAC VOLTS
    labjack_t7 ... write-fio LINE {high,low}
    labjack_t7 ... read-ain CHANNEL...
    labjack_t7 ... calibration
    labjack_t7 ... dump-calibration FILE
    labjack_t7 ... stream CHANNEL... --rate HZ [--resolution N]
                   [--settling US] [--scans N] [--external-clock DIVISOR]
                   [--read-timeout S]
    labjack_t7 ... stream-stop

Sources: https://support.labjack.com/docs/14-3-0-analog-inputs-t7-t-series-datasheet
(ranges, differential pairs, AIN14 the temperature sensor and AIN15
ground), the register descriptions of
https://support.labjack.com/docs/3-1-modbus-map-t-series-datasheet
(resolution index 0 to 8 on a T7, 0 to 12 on a T7-Pro, 0 the default;
settling 0, automatic, to 50000 us) and
https://support.labjack.com/docs/a-3-2-2-t7-noise-and-resolution-t-series-datasheet
(index 12 takes 159 ms a sample).

The driver reaches the device through a `Backend`, which reads and writes
registers by `Register`; `ModbusBackend` (labjack_t7_modbus) is the one
there is.  It has no threads, and nothing is read back after it is set.

A device is addressed by host, by serial number, or both.  By serial
number alone it is found by a UDP broadcast; given both, the serial number
read from the host must be the one given.  `from_settings()`, and the
command without `--host` or `--serial`, take the address from the site's
settings (ee_instruments.config): `host` and `serial`, either or both, of
the table `labjack_t7` (`CONFIG_SECTION`).  An address given, host or
serial number, is the whole address: the file's is not used.  Neither
given nor in the file is refused (`ConfigError`).

`read-register` prints an integer register in decimal and in hex, padded
to the register's width, `1122867 (0x00112233)`; a float to its
precision.  `read-ain` prints the volts the device converts with its own
calibration.
`configure-ain` writes the negative channel, range, resolution index and
settling of a channel that its options give; one left out is not
written, and with none nothing is.

`write-dac` sets DAC0 or DAC1, 0 to 5 V, by `DAC#` in volts: "Each DAC
will set its output voltage according to the provided value", nominally
0 to 5 V, and a write to DAC1 stops the 10 Hz square wave it gives from
the factory (https://support.labjack.com/docs/15-0-dac-t-series-datasheet).
The DAC Slope and Offset in the calibration are not applied by the
driver.  A DAC may be set while a stream runs: command-response works
then, analog inputs aside.

`write-fio` makes FIO0 to FIO7 an output, high (3.3 V) or low, by
`FIO#`, which "Also configures the direction to input or output"; a read
of `FIO#` makes the line an input, so read-register is no way to check
one (https://github.com/labjack/ljm_constants, ljm_constants.json).

`calibration` prints the device's calibration constants, and
`dump-calibration` writes their 164 bytes to a file
(memory_dump.dump()).  Source:
https://support.labjack.com/docs/20-0-1-t7-calibration-constants-t-series-datasheet
(the block at flash 0x3C4000, 41 floats: high speed AIN x1 to x1000 then
high resolution AIN x1 to x1000, each PSlope, NSlope, Center, Offset;
DAC0 and DAC1, each Slope, Offset; Temp_Slope, Temp_Offset, ISource_10u,
ISource_200u, I_Bias) and
https://support.labjack.com/docs/20-0-internal-flash-t-series-datasheet
(a read sets `INTERNAL_FLASH_READ_POINTER`, then reads an even number of
registers, no more than about 25, from `INTERNAL_FLASH_READ`).  A raw
reading below Center is (Center - raw) * NSlope volts, else
(raw - Center) * PSlope.  Writing the pointer is the only write; flash is
never written.

`start_stream()` streams the channels of a `StreamConfig` on the internal
clock, or on an external clock on CIO3 (STREAM_CLOCK_SOURCE 2, with
STREAM_EXTERNAL_CLOCK_DIVISOR its pulses a scan), and returns a
`Stream`, whose `read()` gives `Scan`s, numbered from 0, in volts from
the high speed ADC's calibration for each channel's range
(labjack_t7_stream has the packets).  Sources:
https://support.labjack.com/docs/3-2-4-low-level-stream-t-series-datasheet
(STREAM_DATATYPE 0, STREAM_ENABLE written last),
https://support.labjack.com/docs/3-2-stream-mode-t-series-datasheet
(resolution index 0 to 8, 0 being 1; the high resolution ADC does not
stream; analog inputs cannot be read by command while a stream runs,
other registers can).  `LabJackT7.scan_rate_limit_hz()` gives LabJack's
Table A.1.7 rate for a scan list, as data.  It:

- stops a stream left running, and logs it;
- reads each channel's range (AIN#_RANGE) and negative channel
  (AIN#_NEGATIVE_CH), and the calibration;
- leaves the scan rate to the device: one too fast for the scan list
  is reported in the stream's first packet as ScanOverlap (status
  2942); LabJack's Table A.1.7 is lower than what a T7-Pro ran (see
  docs/testing/labjack_t7.md);
- writes the stream's settings, data to Ethernet (STREAM_AUTO_TARGET 1)
  and auto-recovery on, with the data connection on port 702 open, and
  STREAM_ENABLE last.

A stream stalled until the device's buffer fills goes on in auto-recovery:
`read()` raises `SkippedScans` where scans were lost, with their count,
and the scans after are numbered past them, so a caller that catches it
reads on in step.  `stream-stop` stops a stream left running.

Several devices on one external clock scan together only if the clock is
gated: start every device's stream, then start the clock.  A device whose
stream starts after the clock does misses its first pulses, and its scan
numbers are offset from the others' (source:
https://support.labjack.com/docs/3-2-2-special-stream-modes-t-series-datasheet).
Until the clock starts, `read()` waits without limit, unless the config
has a read timeout: then no packet within it raises TimeoutError, the
stream already stopped.

`Stream.sample_offsets_us()` gives each channel's offset in the scan by
Table A.1.8's interchannel delay; measured, the device settles every
channel for the scan list's highest gain (docs/testing/labjack_t7.md).

`aligned()` joins several devices' streams by scan number: a scan whose
number one stream skipped is dropped from the others.

`stream` writes a stream to standard output as CSV: `#` lines with the
device, the settings and each channel's range, negative channel and high
speed calibration, then a row of column names, then a row a scan, its
number and each channel's volts.  On the internal clock the scan rate in
them is the device's, STREAM_SCANRATE_HZ read once the stream runs
(`stream_scan_rate_hz()`), followed by the rate asked for where the device
runs at another.  It stops the stream however it ends: after
`--scans`, at Ctrl-C, or at an error.  SkippedScans is logged and the
stream read on, so the scan numbers in the rows jump.

# Testing

.. include:: ../../docs/testing/labjack_t7.md
   :start-line: 2
"""

import argparse
import contextlib
import csv
import enum
import logging
import math
import struct
import sys
from collections import deque
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, fields
from pathlib import Path
from types import TracebackType
from typing import ClassVar, Protocol, Self

from ee_instruments import cli, memory_dump, units
from ee_instruments.config import HOST, SERIAL, Config
from ee_instruments.labjack_t7_modbus import ModbusBackend, discover
from ee_instruments.labjack_t7_registers import (
    DataType,
    DeviceError,
    Register,
    formatted,
    member,
    register,
)
from ee_instruments.labjack_t7_stream import (
    MAX_SAMPLES_PER_PACKET,
    Packet,
    ScanDecoder,
    SkippedScans,
)
from ee_instruments.scpi import InstrumentError


class Backend(Protocol):
    """How the driver reaches a device: registers read and written in
    order, each value an int, or a float for FLOAT32."""

    def read(self, registers: Sequence[Register]) -> list[float]: ...

    def write(self, writes: Sequence[tuple[Register, float]]) -> None: ...

    def read_buffer(self, buffer: Register, size: int) -> bytes:
        """`size` bytes, an even number, from a buffer register, each word
        of which reads the buffer's next."""
        ...

    def start_stream(self, writes: Sequence[tuple[Register, float]]) -> None:
        """Opens the stream's data connection, then makes `writes`, the
        last of which starts the stream."""
        ...

    def read_packet(self, *, timeout_s: float | None) -> Packet:
        """The stream's next packet, waited for `timeout_s`, or without
        limit for None."""
        ...

    def stop_stream(self) -> None:
        """Closes the stream's data connection, if open."""
        ...

    def close(self) -> None: ...


logger = logging.getLogger(__name__)

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "labjack_t7"
# PRODUCT_ID of a T7.
T7_PRODUCT_ID = 7
# HARDWARE_INSTALLED's bit for the high-resolution ADC, which makes a
# T7-Pro.
HIGH_RESOLUTION_ADC = 1 << 0
# AIN#_NEGATIVE_CH for a single-ended input.
SINGLE_ENDED = 199
# The inputs that pair differentially: an even channel to this side of the
# limit, with the next one.
DIFFERENTIAL_LIMIT = 13
# Resolution indexes: all, and from which on only a T7-Pro's.
RESOLUTION_INDEXES = (0, 12)
PRO_RESOLUTION_INDEX = 9
# AIN#_SETTLING_US's limits, us.
SETTLING_LIMITS_US = (0.0, 50000.0)
# How long a sample at the highest resolution index takes, s; and the
# slowest reading, that sample after the longest settling.
HIGHEST_RESOLUTION_SAMPLE_S = 0.159
SLOWEST_AIN_S = HIGHEST_RESOLUTION_SAMPLE_S + SETTLING_LIMITS_US[1] / units.US_PER_S
# What a request may take beyond its reading, s.
REQUEST_MARGIN_S = 1.0
TIMEOUT_S = REQUEST_MARGIN_S + SLOWEST_AIN_S
# Internal flash: its pointer and buffer, and the size of the values it
# holds, bytes.
FLASH_READ_POINTER = register("INTERNAL_FLASH_READ_POINTER")
FLASH_READ = register("INTERNAL_FLASH_READ")
FLASH_VALUE_BYTES = 4
# The most bytes read at a time: 26 registers.
FLASH_CHUNK_BYTES = 52
# The calibration constants' flash address and size, bytes, and their
# format: 41 big-endian floats.
CALIBRATION_ADDRESS = 0x3C4000
CALIBRATION = struct.Struct(">41f")
# The ADCs (high speed, high resolution) and DACs the block has constants
# for.
ADCS = 2
DACS = 2
# The volts a DAC is set to: its nominal span.
DAC_VOLTS_LIMITS = (0.0, 5.0)
# The FIO lines, FIO0 to FIO7.
FIO_LINES = 8
# How near a FLOAT32 holds a value, relatively.
FLOAT32_RELATIVE_PRECISION = 1e-7
# Stream registers.
STREAM_ENABLE = register("STREAM_ENABLE")
STREAM_SCANLIST = "STREAM_SCANLIST_ADDRESS#"
# STREAM_AUTO_TARGET for Ethernet, STREAM_CLOCK_SOURCE for the internal
# clock, STREAM_DATATYPE as the low-level stream page has it, and
# STREAM_NUM_SCANS for a stream that runs until stopped.
ETHERNET_TARGET = 1
INTERNAL_CLOCK = 0
# STREAM_CLOCK_SOURCE for an external clock, on CIO3.
EXTERNAL_CLOCK = 2
# STREAM_EXTERNAL_CLOCK_DIVISOR's limits: a UINT32 from 1.
CLOCK_DIVISOR_LIMITS = (1, 0xFFFFFFFF)
STREAM_DATATYPE = 0
CONTINUOUS = 0
# The most channels a scan list holds, the stream's resolution indexes, the
# one index 0 stands for, and STREAM_SETTLING_US's limits, us (LabJack's
# forum: https://files.labjack.com/utilities/archive/forum_html_backup/forums/t7/streamsettlinginvalid-when-configuring-stream-arm-system.html).
MAX_SCAN_LIST = 128
STREAM_RESOLUTION_INDEXES = (0, 8)
DEFAULT_STREAM_RESOLUTION_INDEX = 1
STREAM_SETTLING_LIMITS_US = (0.0, 4400.0)
# How often packets come unless told, s, by the samples each holds.
PACKET_PERIOD_S = 0.1
# The device error a stop of a stream not running gets.
STREAM_NOT_RUNNING = 2620
# Table A.1.8, T7 interchannel delay: the time between samples in a scan,
# us, by resolution index and range (the scan list's highest gain, whose
# settling the device gives every channel); None is not supported.  At
# index 1 and +-10 V it is 15 us up to FAST_SAMPLE_RATE_HZ samples a
# second, FAST_INTERCHANNEL_DELAY_US above.
# https://support.labjack.com/docs/a-1-1-stream-data-rates-t-series-datasheet
INTERCHANNEL_DELAYS_US: dict[tuple[int, float], float | None] = {
    (1, 10.0): 15,
    (1, 1.0): 210,
    (1, 0.1): 1040,
    (2, 10.0): 25,
    (2, 1.0): 220,
    (2, 0.1): 2105,
    (3, 10.0): 45,
    (3, 1.0): 545,
    (4, 10.0): 90,
    (4, 1.0): 585,
    (5, 10.0): 170,
    (5, 1.0): 1200,
    (6, 10.0): 335,
    (6, 1.0): 2415,
    (7, 10.0): 670,
    (7, 1.0): 2750,
    (8, 10.0): 1335,
    (8, 1.0): 3415,
}
FAST_SAMPLE_RATE_HZ = 60e3
FAST_INTERCHANNEL_DELAY_US = 8.0
# The registers identify() reads.
IDENTITY_REGISTERS = tuple(
    register(name)
    for name in (
        "PRODUCT_ID",
        "SERIAL_NUMBER",
        "FIRMWARE_VERSION",
        "HARDWARE_VERSION",
        "HARDWARE_INSTALLED",
    )
)


class AinRange(enum.Enum):
    """An input's range, +-volts; the value is AIN#_RANGE's."""

    @classmethod
    def read(cls, value: float, *, channel: int) -> "AinRange":
        """The range AIN#_RANGE `value`, a FLOAT32's nearest to it, reads
        as.  Raises ValueError for another value."""
        for each in cls:
            if math.isclose(each.value, value, rel_tol=FLOAT32_RELATIVE_PRECISION):
                return each
        raise ValueError(f"AIN{channel}_RANGE {value}: not a range")

    V10 = 10.0
    V1 = 1.0
    V0_1 = 0.1
    V0_01 = 0.01


@dataclass(frozen=True, kw_only=True)
class AinConfig:
    """Settings of a channel; one left None is not written."""

    channel: int
    range: AinRange | None = None
    # 0 is the device's default index.
    resolution_index: int | None = None
    # SINGLE_ENDED, or the channel after an even `channel` below
    # DIFFERENTIAL_LIMIT.
    negative_channel: int | None = None
    # 0 is automatic.
    settling_us: float | None = None


@dataclass(frozen=True)
class Identity:
    """What identify() reads: PRODUCT_ID, SERIAL_NUMBER, the firmware and
    hardware versions, and whether it is a T7-Pro."""

    product_id: float
    serial: int
    firmware: float
    hardware: float
    pro: bool

    def __str__(self) -> str:
        model = "T7-Pro" if self.pro else "T7"
        if self.product_id != T7_PRODUCT_ID:
            model = f"product {formatted(DataType.FLOAT32, self.product_id)}"
        return (
            f"LabJack {model}, serial {self.serial}, firmware"
            f" {formatted(DataType.FLOAT32, self.firmware)}, hardware"
            f" {formatted(DataType.FLOAT32, self.hardware)}"
        )


@dataclass(frozen=True)
class AinCalibration:
    """An input range's constants: volts per count above and below
    Center, the count at 0 V, and the volts at count 0."""

    p_slope: float
    n_slope: float
    center: float
    offset: float

    def volts(self, raw: float) -> float:
        """A raw reading in volts."""
        if raw < self.center:
            return (self.center - raw) * self.n_slope
        return (raw - self.center) * self.p_slope


@dataclass(frozen=True)
class DacCalibration:
    """A DAC's constants: counts per volt and the count at 0 V."""

    slope: float
    offset: float


@dataclass(frozen=True)
class Calibration:
    """The calibration constants: by AinRange, in its order, the high
    speed ADC's and the high resolution ADC's; DAC0's and DAC1's; and the
    temperature sensor's, the current sources' and the input bias
    current."""

    high_speed: tuple[AinCalibration, ...]
    high_resolution: tuple[AinCalibration, ...]
    dac: tuple[DacCalibration, ...]
    temp_slope: float
    temp_offset: float
    isource_10u: float
    isource_200u: float
    i_bias: float

    @classmethod
    def from_bytes(cls, data: bytes) -> Self:
        """The constants from the block's bytes.  Raises ValueError for
        another size."""
        if len(data) != CALIBRATION.size:
            raise ValueError(f"{len(data)} bytes, not {CALIBRATION.size}")
        values = iter(CALIBRATION.unpack(data))

        def taken(count: int) -> list[float]:
            return [next(values) for _ in range(count)]

        ain_floats, dac_floats = (
            len(fields(AinCalibration)),
            len(fields(DacCalibration)),
        )
        high_speed, high_resolution = (
            tuple(AinCalibration(*taken(ain_floats)) for _ in AinRange)
            for _ in range(ADCS)
        )
        dac = tuple(DacCalibration(*taken(dac_floats)) for _ in range(DACS))
        temp_slope, temp_offset, isource_10u, isource_200u, i_bias = values
        return cls(
            high_speed,
            high_resolution,
            dac,
            temp_slope,
            temp_offset,
            isource_10u,
            isource_200u,
            i_bias,
        )

    def lines(self) -> list[str]:
        """The constants as printed, a line each set."""

        def shown(value: float) -> str:
            return formatted(DataType.FLOAT32, value)

        printed = []
        for adc, sets in (
            ("high speed", self.high_speed),
            ("high resolution", self.high_resolution),
        ):
            for span, each in zip(AinRange, sets, strict=True):
                printed.append(
                    f"{adc} +-{shown(span.value)} V: PSlope {shown(each.p_slope)}"
                    f" NSlope {shown(each.n_slope)} Center {shown(each.center)}"
                    f" Offset {shown(each.offset)}"
                )
        for number, dac in enumerate(self.dac):
            printed.append(
                f"DAC{number}: Slope {shown(dac.slope)} Offset {shown(dac.offset)}"
            )
        printed += [
            f"Temp_Slope {shown(self.temp_slope)}",
            f"Temp_Offset {shown(self.temp_offset)}",
            f"ISource_10u {shown(self.isource_10u)}",
            f"ISource_200u {shown(self.isource_200u)}",
            f"I_Bias {shown(self.i_bias)}",
        ]
        return printed


@dataclass(frozen=True, kw_only=True)
class StreamConfig:
    """A stream's settings: its channels, in scan order, each with the
    range and negative channel configure_ain() gave it (not its
    resolution index or settling, which the stream's replace); its scans
    a second; its resolution index (0 is the default, 1); its settling
    before each channel after the first, us, one for every channel (0:
    the device's, for the scan list's highest gain); the samples in a
    packet (None: a packet each PACKET_PERIOD_S); for a stream on an
    external clock on CIO3, the clock's pulses a scan (None: the internal
    clock); and the longest read() waits for a packet, s (None: a
    packet's time plus REQUEST_MARGIN_S on the internal clock, no limit
    on an external one).  On an external clock, `scan_rate_hz` is the fastest rate the
    clock will give: it sizes packets
    and it is written to STREAM_SCANRATE_HZ, which LJM's guide says has
    no effect on the hardware then."""

    channels: tuple[int, ...]
    scan_rate_hz: float
    resolution_index: int = 0
    settling_us: float = 0.0
    samples_per_packet: int | None = None
    clock_divisor: int | None = None
    read_timeout_s: float | None = None

    @property
    def packet_samples(self) -> int:
        """The samples in a packet."""
        if self.samples_per_packet is not None:
            return self.samples_per_packet
        wanted = round(self.scan_rate_hz * len(self.channels) * PACKET_PERIOD_S)
        return max(1, min(MAX_SAMPLES_PER_PACKET, wanted))


def sample_offsets_us(
    *, ranges: Sequence[AinRange], resolution_index: int, scan_rate_hz: float
) -> tuple[float, ...]:
    """Each channel's sample's offset from the scan's first, us, by Table
    A.1.8's interchannel delay for the highest gain of `ranges`, the scan
    list's in order, with the device's settling (STREAM_SETTLING_US 0).
    The table's 1040 us at +-0.1 V was 980 to 1010 us on a T7-Pro, so
    the offsets are good to a few percent; the delay from the clock to
    the first sample is not documented.  Raises ValueError for a gain
    and index the table has as not supported."""
    index = resolution_index or DEFAULT_STREAM_RESOLUTION_INDEX
    highest = min(ranges, key=lambda each: each.value)
    delay = INTERCHANNEL_DELAYS_US.get((index, highest.value))
    if delay is None:
        raise ValueError(
            f"+-{formatted(DataType.FLOAT32, highest.value)} V, resolution index"
            f" {index}: no interchannel delay in stream"
        )
    if (index, highest) == (DEFAULT_STREAM_RESOLUTION_INDEX, AinRange.V10) and (
        scan_rate_hz * len(ranges) > FAST_SAMPLE_RATE_HZ
    ):
        delay = FAST_INTERCHANNEL_DELAY_US
    return tuple(at * delay for at in range(len(ranges)))


@dataclass(frozen=True)
class Scan:
    """A scan's number, from 0 at the stream's start, and its volts, one
    per channel in scan order."""

    number: int
    volts: tuple[float, ...]


class Stream:
    """A stream started by LabJackT7.start_stream().  Use as a context
    manager, which stops it."""

    def __init__(
        self,
        device: "LabJackT7",
        config: StreamConfig,
        *,
        ranges: tuple[AinRange, ...],
        negative_channels: tuple[int, ...],
        calibrations: tuple[AinCalibration, ...],
    ) -> None:
        self.device = device
        self.config = config
        # Each channel's range, its negative channel (SINGLE_ENDED, or
        # the channel a differential input is taken against) and the
        # calibration its samples convert by, in scan order.
        self.ranges = ranges
        self.negative_channels = negative_channels
        self.calibrations = calibrations
        self._decoder = ScanDecoder(len(config.channels))
        # An external clock may not have started: unless told, its packets
        # are waited for without limit.
        if config.read_timeout_s is not None:
            self._timeout_s: float | None = config.read_timeout_s
        elif config.clock_divisor is not None:
            self._timeout_s = None
        else:
            self._timeout_s = REQUEST_MARGIN_S + config.packet_samples / (
                config.scan_rate_hz * len(config.channels)
            )
        self.running = True

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.stop()

    def read(self) -> list[Scan]:
        """The next scans, at least one, or none once the stream has ended.
        Raises what labjack_t7_stream raises, in its place: after
        SkippedScans, read on.  Raises TimeoutError, the stream stopped,
        for no packet in the config's read timeout."""
        while True:
            scans = self._decoder.take()
            if scans or self._decoder.done:
                return [
                    Scan(
                        scan.number,
                        tuple(
                            calibration.volts(raw)
                            for calibration, raw in zip(
                                self.calibrations, scan.samples, strict=True
                            )
                        ),
                    )
                    for scan in scans
                ]
            try:
                packet = self.device.backend.read_packet(timeout_s=self._timeout_s)
            except TimeoutError:
                self.stop()
                raise
            self._decoder.feed(packet)

    def sample_offsets_us(self) -> tuple[float, ...]:
        """Each channel's sample's offset from the scan's first, us, as
        sample_offsets_us() gives them.  Raises ValueError for a stream
        with its settling set."""
        if self.config.settling_us:
            raise ValueError(
                f"settling {self.config.settling_us} us: Table A.1.8 is for the"
                " device's"
            )
        return sample_offsets_us(
            ranges=self.ranges,
            resolution_index=self.config.resolution_index,
            scan_rate_hz=self.config.scan_rate_hz,
        )

    def stop(self) -> None:
        """Stops the stream, once."""
        if self.running:
            self.running = False
            try:
                self.device.stop_stream()
            finally:
                self.device.backend.stop_stream()


class ScanSource(Protocol):
    """What aligned() reads: a Stream, or anything that reads scans as
    one does."""

    def read(self) -> list[Scan]: ...


@dataclass(frozen=True)
class AlignedScan:
    """A scan number every stream had, and each stream's volts for it, in
    the order of the streams."""

    number: int
    volts: tuple[tuple[float, ...], ...]


def aligned(streams: Sequence[ScanSource]) -> Iterator[AlignedScan]:
    """The scans of several streams joined by scan number, until one of
    them ends.  A scan number that is not in every stream, skipped by one,
    is dropped from the others and logged; SkippedScans is logged and
    read past.  Anything else a stream raises is raised."""
    pending: list[deque[Scan]] = [deque() for _ in streams]
    while True:
        for at, (stream, scans) in enumerate(zip(streams, pending, strict=True)):
            while not scans:
                try:
                    read = stream.read()
                except SkippedScans as skipped:
                    logger.warning("stream %d: %s", at, skipped)
                    continue
                if not read:
                    return
                scans.extend(read)
        number = max(scans[0].number for scans in pending)
        for at, scans in enumerate(pending):
            dropped = 0
            while scans and scans[0].number < number:
                scans.popleft()
                dropped += 1
            if dropped:
                logger.warning(
                    "stream %d: %d scans before scan %d dropped, not in every stream",
                    at,
                    dropped,
                    number,
                )
        if all(scans for scans in pending):
            yield AlignedScan(number, tuple(scans.popleft().volts for scans in pending))


class WrongDevice(InstrumentError):
    """The device at a host has another serial number than the one
    given."""


class LabJackT7:
    """A T7 through `backend`.  Use as a context manager, which closes
    the backend."""

    # Table A.1.7, T7 Stream: the most scans a second, by resolution index
    # (0 is 1) and range, for 1, 2, 4 and 8 channels in the scan list; None
    # is not supported.  A scan list of other sizes takes the next column
    # up; above 8 channels, the 8-channel column's sample rate is shared.
    # Data only, not enforced: a T7-Pro ran faster, and the device reports
    # a rate too fast for its scan list as ScanOverlap.
    # https://support.labjack.com/docs/a-1-1-stream-data-rates-t-series-datasheet
    STREAM_RATE_CHANNELS: ClassVar[tuple[int, ...]] = (1, 2, 4, 8)
    STREAM_SCAN_RATE_LIMITS_HZ: ClassVar[
        dict[tuple[int, float], tuple[float | None, ...]]
    ] = {
        (1, 10.0): (100e3, 50e3, 25e3, 12.5e3),
        (1, 1.0): (100e3, 4.1e3, 1.4e3, 585),
        (1, 0.1): (100e3, 850, 315, 120),
        (1, 0.01): (100e3, None, None, None),
        (2, 10.0): (48e3, 19.8e3, 9.0e3, 4.0e3),
        (2, 1.0): (48e3, 3.6e3, 1.3e3, 550),
        (2, 0.1): (48e3, 400, None, None),
        (2, 0.01): (48e3, None, None, None),
        (3, 10.0): (22e3, 9.9e3, 4.5e3, 2.4e3),
        (3, 1.0): (22e3, 1.4e3, 500, 225),
        (3, 0.1): (22e3, None, None, None),
        (3, 0.01): (22e3, None, None, None),
        (4, 10.0): (11e3, 4.9e3, 2.2e3, 1.3e3),
        (4, 1.0): (11e3, 1.3e3, 45, None),
        (4, 0.1): (11e3, None, None, None),
        (4, 0.01): (11e3, None, None, None),
        (5, 10.0): (5500, 2.2e3, 990, 630),
        (5, 1.0): (5500, 630, 23, None),
        (5, 0.1): (5500, None, None, None),
        (5, 0.01): (5500, None, None, None),
        (6, 10.0): (2500, 1.3e3, 630, 315),
        (6, 1.0): (2500, 320, None, None),
        (6, 0.1): (2500, None, None, None),
        (6, 0.01): (2500, None, None, None),
        (7, 10.0): (1200, 650, 315, None),
        (7, 1.0): (1200, 220, None, None),
        (7, 0.1): (1200, None, None, None),
        (7, 0.01): (1200, None, None, None),
        (8, 10.0): (600, 315, None, None),
        (8, 1.0): (600, 200, None, None),
        (8, 0.1): (600, None, None, None),
        (8, 0.01): (600, None, None, None),
    }

    @classmethod
    def scan_rate_limit_hz(
        cls, *, channels: int, resolution_index: int, range: AinRange
    ) -> float:
        """Table A.1.7's most scans a second for a scan list of `channels`
        channels whose highest gain is `range`'s, at the device's own
        settling (`StreamConfig.settling_us` 0): the table has no other.
        Raises ValueError for one the table has as not supported."""
        index = resolution_index or DEFAULT_STREAM_RESOLUTION_INDEX
        row = cls.STREAM_SCAN_RATE_LIMITS_HZ[(index, range.value)]
        column = next(
            (
                at
                for at, most in enumerate(cls.STREAM_RATE_CHANNELS)
                if channels <= most
            ),
            len(cls.STREAM_RATE_CHANNELS) - 1,
        )
        limit = row[column]
        if limit is None:
            span = formatted(DataType.FLOAT32, range.value)
            raise ValueError(
                f"{channels} channels at +-{span} V,"
                f" resolution index {index}: not supported in stream"
            )
        return limit * min(1.0, cls.STREAM_RATE_CHANNELS[-1] / channels)

    def __init__(self, backend: Backend) -> None:
        self.backend = backend
        self._identity: Identity | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.backend.close()

    def identify(self) -> Identity:
        """The device's identity, read once."""
        if self._identity is None:
            product_id, serial, firmware, hardware, installed = self.backend.read(
                IDENTITY_REGISTERS
            )
            self._identity = Identity(
                product_id,
                int(serial),
                firmware,
                hardware,
                bool(int(installed) & HIGH_RESOLUTION_ADC),
            )
        return self._identity

    def identity(self) -> str:
        return str(self.identify())

    def read_register(self, name: str) -> float:
        """The value of register `name`."""
        (value,) = self.backend.read([register(name)])
        return value

    def write_register(self, name: str, value: float) -> None:
        """Writes `value` to register `name`.  Raises ValueError for a
        register the table has as read-only."""
        target = register(name)
        if not target.writable:
            raise ValueError(f"{name}: read-only")
        self.backend.write([(target, value)])

    def configure_ain(self, config: AinConfig) -> None:
        """Writes the settings of a channel that `config` gives, in the
        order negative channel, range, resolution index, settling; with
        none given, nothing.  Raises ValueError, before anything is
        written, for a setting the device would refuse."""
        channel = config.channel
        member("AIN#", channel)
        negative = config.negative_channel
        if negative not in (None, SINGLE_ENDED) and not (
            channel < DIFFERENTIAL_LIMIT
            and channel % 2 == 0
            and negative == channel + 1
        ):
            raise ValueError(
                f"AIN{channel}: negative channel {negative}; want {SINGLE_ENDED}"
                " (single-ended), or for an even channel from 0 to"
                f" {DIFFERENTIAL_LIMIT - 1}, the next one"
            )
        index = config.resolution_index
        if index is not None:
            units.check_range("resolution index", index, RESOLUTION_INDEXES)
            if index >= PRO_RESOLUTION_INDEX and not self.identify().pro:
                raise ValueError(f"resolution index {index}: a T7-Pro's only")
        if config.settling_us is not None:
            units.check_range(
                "settling", config.settling_us, SETTLING_LIMITS_US, unit="us"
            )
        writes = [
            (member(family, channel), value)
            for family, value in (
                ("AIN#_NEGATIVE_CH", negative),
                ("AIN#_RANGE", None if config.range is None else config.range.value),
                ("AIN#_RESOLUTION_INDEX", index),
                ("AIN#_SETTLING_US", config.settling_us),
            )
            if value is not None
        ]
        if writes:
            self.backend.write(writes)

    def write_dac(self, *, dac: int, volts: float) -> None:
        """Sets DAC `dac` to `volts`, which the device converts by its
        own calibration.  Raises ValueError, before anything is written,
        for a DAC other than 0 or 1 or volts outside DAC_VOLTS_LIMITS."""
        units.check_range("DAC", dac, (0, DACS - 1))
        units.check_range("DAC volts", volts, DAC_VOLTS_LIMITS, unit="V")
        self.backend.write([(member("DAC#", dac), volts)])

    def write_fio(self, *, line: int, high: bool) -> None:
        """Makes FIO`line` an output, high or low.  Raises ValueError,
        before anything is written, for a line other than 0 to 7."""
        units.check_range("FIO", line, (0, FIO_LINES - 1))
        self.backend.write([(member("FIO#", line), int(high))])

    def read_ain(self, channel: int) -> float:
        """Channel `channel`'s reading, V, as the device calibrates it."""
        (volts,) = self.backend.read([member("AIN#", channel)])
        return volts

    def read_flash(self, *, address: int, size: int) -> bytes:
        """`size` bytes of internal flash from `address`, both whole
        values, FLASH_CHUNK_BYTES a read; each read sets the pointer
        first."""
        if address % FLASH_VALUE_BYTES or size % FLASH_VALUE_BYTES:
            raise ValueError(
                f"flash {address:#x}, {size} bytes: not whole"
                f" {FLASH_VALUE_BYTES}-byte values"
            )
        data = b""
        for at in range(address, address + size, FLASH_CHUNK_BYTES):
            self.backend.write([(FLASH_READ_POINTER, at)])
            data += self.backend.read_buffer(
                FLASH_READ, min(FLASH_CHUNK_BYTES, address + size - at)
            )
        return data

    def calibration(self) -> Calibration:
        """The calibration constants."""
        return Calibration.from_bytes(
            self.read_flash(address=CALIBRATION_ADDRESS, size=CALIBRATION.size)
        )

    def stop_stream(self) -> bool:
        """Stops the stream; False if none was running."""
        try:
            self.backend.write([(STREAM_ENABLE, 0)])
        except DeviceError as error:
            if error.code != STREAM_NOT_RUNNING:
                raise
            return False
        return True

    def start_stream(self, config: StreamConfig) -> Stream:
        """Starts the stream `config` gives: on the internal clock, or with
        `config.clock_divisor`, on the external clock on CIO3, a scan every
        `clock_divisor` pulses.  Raises ValueError, before the stream is set
        up, for settings the device would refuse."""
        channels = config.channels
        units.check_range(
            "scan list", len(channels), (1, MAX_SCAN_LIST), unit="channels"
        )
        for channel in channels:
            member("AIN#", channel)
        units.check_range(
            "stream resolution index",
            config.resolution_index,
            STREAM_RESOLUTION_INDEXES,
        )
        units.check_range(
            "stream settling", config.settling_us, STREAM_SETTLING_LIMITS_US, unit="us"
        )
        units.check_range(
            "samples per packet", config.packet_samples, (1, MAX_SAMPLES_PER_PACKET)
        )
        if config.clock_divisor is not None:
            units.check_range(
                "external clock divisor", config.clock_divisor, CLOCK_DIVISOR_LIMITS
            )
        if not config.scan_rate_hz > 0:
            raise ValueError(f"scan rate {config.scan_rate_hz} Hz: not above 0")
        if config.read_timeout_s is not None and not config.read_timeout_s > 0:
            raise ValueError(f"read timeout {config.read_timeout_s} s: not above 0")
        (running,) = self.backend.read([STREAM_ENABLE])
        if running:
            logger.warning("stream: one was running; stopped")
            self.stop_stream()
        ranges = []
        for channel, value in zip(
            channels,
            self.backend.read([member("AIN#_RANGE", channel) for channel in channels]),
            strict=True,
        ):
            ranges.append(AinRange.read(value, channel=channel))
        negatives = self.backend.read(
            [member("AIN#_NEGATIVE_CH", channel) for channel in channels]
        )
        calibration = self.calibration()
        by_range = dict(zip(AinRange, calibration.high_speed, strict=True))
        writes: list[tuple[Register, float]] = [
            (register("STREAM_SCANRATE_HZ"), config.scan_rate_hz),
            (register("STREAM_NUM_ADDRESSES"), len(channels)),
            (register("STREAM_SAMPLES_PER_PACKET"), config.packet_samples),
            (register("STREAM_SETTLING_US"), config.settling_us),
            (register("STREAM_RESOLUTION_INDEX"), config.resolution_index),
            *(
                [(register("STREAM_CLOCK_SOURCE"), INTERNAL_CLOCK)]
                if config.clock_divisor is None
                else [
                    (register("STREAM_CLOCK_SOURCE"), EXTERNAL_CLOCK),
                    (
                        register("STREAM_EXTERNAL_CLOCK_DIVISOR"),
                        config.clock_divisor,
                    ),
                ]
            ),
            (register("STREAM_AUTO_TARGET"), ETHERNET_TARGET),
            (register("STREAM_DATATYPE"), STREAM_DATATYPE),
            (register("STREAM_NUM_SCANS"), CONTINUOUS),
            (register("STREAM_AUTORECOVER_DISABLE"), 0),
            *(
                (member(STREAM_SCANLIST, at), member("AIN#", channel).address)
                for at, channel in enumerate(channels)
            ),
            (STREAM_ENABLE, 1),
        ]
        with contextlib.ExitStack() as closing:
            closing.callback(self.backend.stop_stream)
            self.backend.start_stream(writes)
            closing.pop_all()
        return Stream(
            self,
            config,
            ranges=tuple(ranges),
            negative_channels=tuple(int(each) for each in negatives),
            calibrations=tuple(by_range[each] for each in ranges),
        )

    def stream_scan_rate_hz(self) -> float:
        """STREAM_SCANRATE_HZ as the device has it: once a stream on the
        internal clock runs, the rate the device scans at, which is not
        always the one written (50251 for 50001, docs/testing/labjack_t7.md)."""
        (rate,) = self.backend.read([register("STREAM_SCANRATE_HZ")])
        return rate


def connect(
    *, host: str | None, serial: int | None, timeout_s: float = TIMEOUT_S
) -> LabJackT7:
    """The T7 at `host`, or with serial number `serial`, found on the LAN;
    given both, the one at `host`, which must have that serial number.
    Raises ValueError for neither, and WrongDevice for a serial number
    other than the one given."""
    if host is None:
        if serial is None:
            raise ValueError("a host or a serial number is needed")
        host = discover(serial)
    with contextlib.ExitStack() as closing:
        device = closing.enter_context(
            LabJackT7(ModbusBackend(host, timeout_s=timeout_s))
        )
        if serial is not None and (found := device.identify().serial) != serial:
            raise WrongDevice(host, [f"serial {found}, not {serial}"])
        closing.pop_all()
    return device


def from_settings(
    *,
    settings: Config | None = None,
    host: str | None = None,
    serial: int | None = None,
    timeout_s: float = TIMEOUT_S,
) -> LabJackT7:
    """The T7 connect() opens at `host`, `serial` or both, or if both are
    None, at the `host` and `serial` of the table CONFIG_SECTION in
    `settings`, by default the file at config.default_path().  Raises
    ConfigError if neither gives an address, and as connect() does."""
    if host is None and serial is None:
        if settings is None:
            settings = Config.load()
        host = settings.optional_string(CONFIG_SECTION, HOST)
        serial = settings.optional_whole(CONFIG_SECTION, SERIAL)
        if host is None and serial is None:
            raise settings.missing(f"[{CONFIG_SECTION}] {HOST} or {SERIAL}")
    return connect(host=host, serial=serial, timeout_s=timeout_s)


def _parsed_value(target: Register, text: str) -> float:
    """`text` as a value of `target`'s type: a float, or an integer in
    any base Python's literals take."""
    if target.type is DataType.FLOAT32:
        return float(text)
    return int(text, 0)


def _status(device: LabJackT7, args: argparse.Namespace) -> None:
    running = device.read_register(STREAM_ENABLE.name)
    print(f"stream: {'running' if running else 'stopped'}")
    for dac in range(DACS):
        print(f"DAC{dac}: {device.read_register(member('DAC#', dac).name):g} V")


def _read_register(device: LabJackT7, args: argparse.Namespace) -> None:
    for name in args.names:
        target = register(name)
        print(f"{name} {formatted(target.type, device.read_register(name))}")


def _write_register(device: LabJackT7, args: argparse.Namespace) -> None:
    device.write_register(args.name, _parsed_value(register(args.name), args.value))


def _configure_ain(device: LabJackT7, args: argparse.Namespace) -> None:
    device.configure_ain(
        AinConfig(
            channel=args.channel,
            range=None if args.range is None else AinRange(args.range),
            resolution_index=args.resolution,
            negative_channel=args.negative,
            settling_us=args.settling,
        )
    )


def _write_dac(device: LabJackT7, args: argparse.Namespace) -> None:
    device.write_dac(dac=args.dac, volts=args.volts)


def _write_fio(device: LabJackT7, args: argparse.Namespace) -> None:
    device.write_fio(line=args.line, high=args.level == "high")


def _read_ain(device: LabJackT7, args: argparse.Namespace) -> None:
    for channel in args.channels:
        print(f"AIN{channel} {formatted(DataType.FLOAT32, device.read_ain(channel))}")


def _calibration(device: LabJackT7, args: argparse.Namespace) -> None:
    print("\n".join(device.calibration().lines()))


def _dump_calibration(device: LabJackT7, args: argparse.Namespace) -> None:
    memory_dump.dump(
        args.file,
        lambda span: device.read_flash(
            address=CALIBRATION_ADDRESS + span.start, size=len(span)
        ),
        name="calibration",
        units=CALIBRATION.size,
        chunk=FLASH_CHUNK_BYTES,
    )


def _stream_header(stream: Stream) -> list[str]:
    """The comment lines a `stream` CSV starts with: the device, the
    stream's settings and each channel's range, negative channel and
    calibration.  On the internal clock the scan rate is the device's,
    read from it now, with the rate asked for where that is another; on
    an external clock it is the config's, which sets no rate."""
    config = stream.config

    def shown(value: float) -> str:
        return formatted(DataType.FLOAT32, value)

    rate = asked = shown(config.scan_rate_hz)
    if config.clock_divisor is None:
        clock = "internal"
        rate = shown(stream.device.stream_scan_rate_hz())
    else:
        clock = f"external on CIO3, divisor {config.clock_divisor}"
    if rate != asked:
        rate += f" Hz ({asked} asked)"
    else:
        rate += " Hz"
    lines = [
        f"device: {stream.device.identity()}",
        f"scan rate: {rate}",
        f"clock: {clock}",
        f"resolution index: {config.resolution_index}",
        f"settling: {shown(config.settling_us)} us",
        f"samples per packet: {config.packet_samples}",
    ]
    for channel, span, negative, calibration in zip(
        config.channels,
        stream.ranges,
        stream.negative_channels,
        stream.calibrations,
        strict=True,
    ):
        against = (
            "single-ended"
            if negative == SINGLE_ENDED
            else f"differential to AIN{negative}"
        )
        lines.append(
            f"AIN{channel}: +-{span.value:g} V, {against}, high speed calibration"
            f" PSlope {shown(calibration.p_slope)}"
            f" NSlope {shown(calibration.n_slope)}"
            f" Center {shown(calibration.center)}"
            f" Offset {shown(calibration.offset)}"
        )
    return [f"# {line}" for line in lines]


def _stream(device: LabJackT7, args: argparse.Namespace) -> None:
    config = StreamConfig(
        channels=tuple(args.channels),
        scan_rate_hz=args.rate,
        resolution_index=args.resolution,
        settling_us=args.settling,
        clock_divisor=args.external_clock,
        read_timeout_s=args.read_timeout,
    )
    written = 0
    with device.start_stream(config) as stream:
        print("\n".join(_stream_header(stream)))
        out = csv.writer(sys.stdout, lineterminator="\n")
        out.writerow(["scan", *(f"AIN{channel}" for channel in config.channels)])
        while args.scans is None or written < args.scans:
            try:
                scans = stream.read()
            except SkippedScans as skipped:
                logger.warning("%s", skipped)
                continue
            if not scans:
                break
            if args.scans is not None:
                scans = scans[: args.scans - written]
            out.writerows([scan.number, *scan.volts] for scan in scans)
            sys.stdout.flush()
            written += len(scans)


def _stream_stop(device: LabJackT7, args: argparse.Namespace) -> None:
    print("stopped" if device.stop_stream() else "no stream was running")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A LabJack T7 or T7-Pro, by Modbus TCP."
    )
    cli.add_config_argument(parser)
    cli.add_host_argument(parser, section=CONFIG_SECTION, whose="the T7")
    parser.add_argument(
        "--serial",
        type=int,
        metavar="N",
        help="the T7's serial number: found by broadcast without --host,"
        f" checked with it (default: [{CONFIG_SECTION}] {SERIAL} in --config)",
    )
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("identify", help="model, serial number and firmware")
    verb.set_defaults(act=cli.print_identity)
    verb = verbs.add_parser(
        "status", help="whether a stream runs, and each DAC's volts as set"
    )
    verb.set_defaults(act=_status)
    verb = verbs.add_parser("read-register", help="registers by name")
    verb.add_argument("names", nargs="+", metavar="NAME")
    verb.set_defaults(act=_read_register)
    verb = verbs.add_parser(
        "write-register", help="a writable register by name, as the table has it"
    )
    verb.add_argument("name", metavar="NAME")
    verb.add_argument("value", metavar="VALUE")
    verb.set_defaults(act=_write_register)
    verb = verbs.add_parser(
        "configure-ain",
        help="a channel's settings; one left out is not written",
    )
    verb.add_argument("channel", type=int, metavar="CHANNEL")
    verb.add_argument(
        "--range",
        type=float,
        choices=[each.value for each in AinRange],
        metavar="V",
        help="+-V: 10, 1, 0.1 or 0.01",
    )
    verb.add_argument(
        "--resolution",
        type=int,
        metavar="N",
        help="resolution index, 0 (the device's default index) to 12; 9 and up"
        " a T7-Pro's",
    )
    verb.add_argument(
        "--negative",
        type=int,
        metavar="N",
        help=f"negative channel: {SINGLE_ENDED}, single-ended, or"
        " CHANNEL + 1 for an even CHANNEL below 13",
    )
    verb.add_argument(
        "--settling",
        type=float,
        metavar="US",
        help="settling, us, 0 (automatic) to 50000",
    )
    verb.set_defaults(act=_configure_ain)
    verb = verbs.add_parser("write-dac", help="set DAC0 or DAC1, V")
    verb.add_argument("dac", type=int, metavar="DAC", help="0 or 1")
    verb.add_argument("volts", type=float, metavar="VOLTS", help="0 to 5")
    verb.set_defaults(act=_write_dac)
    verb = verbs.add_parser("write-fio", help="make an FIO line an output, set")
    verb.add_argument("line", type=int, metavar="LINE", help="0 to 7")
    verb.add_argument("level", choices=["high", "low"])
    verb.set_defaults(act=_write_fio)
    verb = verbs.add_parser("read-ain", help="channels' readings, V")
    verb.add_argument("channels", nargs="+", type=int, metavar="CHANNEL")
    verb.set_defaults(act=_read_ain)
    verb = verbs.add_parser("calibration", help="the calibration constants")
    verb.set_defaults(act=_calibration)
    verb = verbs.add_parser(
        "dump-calibration", help="the calibration constants' bytes to a new file"
    )
    verb.add_argument("file", type=Path, metavar="FILE")
    verb.set_defaults(act=_dump_calibration)
    verb = verbs.add_parser(
        "stream", help="stream channels to standard output as CSV, V"
    )
    verb.add_argument("channels", nargs="+", type=int, metavar="CHANNEL")
    verb.add_argument(
        "--rate",
        type=float,
        required=True,
        metavar="HZ",
        help="scans a second; on an external clock, the rate it gives",
    )
    verb.add_argument(
        "--resolution",
        type=int,
        default=0,
        metavar="N",
        help="stream resolution index, 0 (the default, 1) to 8",
    )
    verb.add_argument(
        "--settling",
        type=float,
        default=0.0,
        metavar="US",
        help="settling, us, 0 (automatic) to 4400",
    )
    verb.add_argument(
        "--scans",
        type=int,
        metavar="N",
        help="stop after N scans; without it, at Ctrl-C",
    )
    verb.add_argument(
        "--external-clock",
        type=int,
        metavar="DIVISOR",
        help="scan on the clock on CIO3, a scan every DIVISOR pulses",
    )
    verb.add_argument(
        "--read-timeout",
        type=float,
        metavar="S",
        help="stop with an error after S s without a packet; without it, a"
        " packet's time plus 1 s on the internal clock, no limit on an"
        " external one",
    )
    verb.set_defaults(act=_stream)
    verb = verbs.add_parser("stream-stop", help="stop a stream left running")
    verb.set_defaults(act=_stream_stop)
    args = parser.parse_args(argv)
    with from_settings(
        settings=Config.load(args.config), host=args.host, serial=args.serial
    ) as device:
        args.act(device, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
