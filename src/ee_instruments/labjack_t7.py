"""LabJack T7 and T7-Pro data acquisition device, by its registers.

    labjack_t7 (--host HOST | --serial N | both) identify
    labjack_t7 ... read-register NAME...
    labjack_t7 ... write-register NAME VALUE
    labjack_t7 ... configure-ain CHANNEL [--range V] [--resolution N]
                   [--negative N] [--settling US]
    labjack_t7 ... read-ain CHANNEL...
    labjack_t7 ... calibration
    labjack_t7 ... dump-calibration FILE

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
read from the host must be the one given.  There is no default.

`read-register` prints an integer register in decimal and in hex, padded
to the register's width, `1122867 (0x00112233)`; a float to its
precision.  `read-ain` prints the volts the device converts with its own
calibration.
`configure-ain` writes the negative channel, range, resolution index and
settling of a channel that its options give; one left out is not
written, and with none nothing is.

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

# Testing

.. include:: ../../docs/testing/labjack_t7.md
   :start-line: 2
"""

import argparse
import contextlib
import enum
import struct
import sys
from collections.abc import Sequence
from dataclasses import dataclass, fields
from pathlib import Path
from types import TracebackType
from typing import Protocol, Self

from ee_instruments import cli, memory_dump, units
from ee_instruments.labjack_t7_modbus import ModbusBackend, discover
from ee_instruments.labjack_t7_registers import (
    DataType,
    Register,
    formatted,
    member,
    register,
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

    def close(self) -> None: ...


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


class WrongDevice(InstrumentError):
    """The device at a host has another serial number than the one
    given."""


class LabJackT7:
    """A T7 through `backend`.  Use as a context manager, which closes
    the backend."""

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


def _parsed_value(target: Register, text: str) -> float:
    """`text` as a value of `target`'s type: a float, or an integer in
    any base Python's literals take."""
    if target.type is DataType.FLOAT32:
        return float(text)
    return int(text, 0)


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A LabJack T7 or T7-Pro, by Modbus TCP."
    )
    cli.add_host_argument(parser, whose="the T7")
    parser.add_argument(
        "--serial",
        type=int,
        metavar="N",
        help="the T7's serial number: found by broadcast without --host,"
        " checked with it",
    )
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("identify", help="model, serial number and firmware")
    verb.set_defaults(act=cli.print_identity)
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
    args = parser.parse_args(argv)
    if args.host is None and args.serial is None:
        parser.error("give --host, --serial or both")
    with connect(host=args.host, serial=args.serial) as device:
        args.act(device, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
