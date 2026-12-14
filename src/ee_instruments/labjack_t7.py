"""LabJack T7 and T7-Pro data acquisition device, by its registers.

    labjack_t7 (--host HOST | --serial N | both) identify
    labjack_t7 ... read-register NAME...
    labjack_t7 ... write-register NAME VALUE
    labjack_t7 ... configure-ain CHANNEL [--range V] [--resolution N]
                   [--negative N] [--settling US]
    labjack_t7 ... read-ain CHANNEL...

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

`read-ain` prints the volts the device converts with its own calibration.
`configure-ain` writes the negative channel, range, resolution index and
settling of a channel; an option left out writes the device's default.

# Testing

.. include:: ../../docs/testing/labjack_t7.md
   :start-line: 2
"""

import argparse
import contextlib
import enum
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Protocol, Self

from ee_instruments import cli, units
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
    """A channel's settings; the defaults are the device's."""

    channel: int
    range: AinRange = AinRange.V10
    resolution_index: int = 0
    # SINGLE_ENDED, or the channel after an even `channel` below
    # DIFFERENTIAL_LIMIT.
    negative_channel: int = SINGLE_ENDED
    # 0 is automatic.
    settling_us: float = 0.0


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
        """Writes a channel's negative channel, range, resolution index and
        settling.  Raises ValueError, before anything is written, for a
        setting the device would refuse."""
        channel = config.channel
        negative = config.negative_channel
        if negative != SINGLE_ENDED and not (
            channel < DIFFERENTIAL_LIMIT
            and channel % 2 == 0
            and negative == channel + 1
        ):
            raise ValueError(
                f"AIN{channel}: negative channel {negative}; want {SINGLE_ENDED}"
                " (single-ended), or for an even channel from 0 to"
                f" {DIFFERENTIAL_LIMIT - 1}, the next one"
            )
        units.check_range(
            "resolution index", config.resolution_index, RESOLUTION_INDEXES
        )
        if config.resolution_index >= PRO_RESOLUTION_INDEX and not self.identify().pro:
            raise ValueError(
                f"resolution index {config.resolution_index}: a T7-Pro's only"
            )
        units.check_range("settling", config.settling_us, SETTLING_LIMITS_US, unit="us")
        self.backend.write(
            [
                (member("AIN#_NEGATIVE_CH", channel), negative),
                (member("AIN#_RANGE", channel), config.range.value),
                (member("AIN#_RESOLUTION_INDEX", channel), config.resolution_index),
                (member("AIN#_SETTLING_US", channel), config.settling_us),
            ]
        )

    def read_ain(self, channel: int) -> float:
        """Channel `channel`'s reading, V, as the device calibrates it."""
        (volts,) = self.backend.read([member("AIN#", channel)])
        return volts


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
            range=AinRange(args.range),
            resolution_index=args.resolution,
            negative_channel=args.negative,
            settling_us=args.settling,
        )
    )


def _read_ain(device: LabJackT7, args: argparse.Namespace) -> None:
    for channel in args.channels:
        print(f"AIN{channel} {formatted(DataType.FLOAT32, device.read_ain(channel))}")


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
        help="a channel's settings; one left out is the device's default",
    )
    verb.add_argument("channel", type=int, metavar="CHANNEL")
    verb.add_argument(
        "--range",
        type=float,
        choices=[each.value for each in AinRange],
        default=AinRange.V10.value,
        metavar="V",
        help="+-V: 10, 1, 0.1 or 0.01 (default 10)",
    )
    verb.add_argument(
        "--resolution",
        type=int,
        default=0,
        metavar="N",
        help="resolution index, 0 (the default index) to 12; 9 and up a T7-Pro's",
    )
    verb.add_argument(
        "--negative",
        type=int,
        default=SINGLE_ENDED,
        metavar="N",
        help=f"negative channel: {SINGLE_ENDED}, single-ended (the default), or"
        " CHANNEL + 1 for an even CHANNEL below 13",
    )
    verb.add_argument(
        "--settling",
        type=float,
        default=0.0,
        metavar="US",
        help="settling, us, 0 (automatic, the default) to 50000",
    )
    verb.set_defaults(act=_configure_ain)
    verb = verbs.add_parser("read-ain", help="channels' readings, V")
    verb.add_argument("channels", nargs="+", type=int, metavar="CHANNEL")
    verb.set_defaults(act=_read_ain)
    args = parser.parse_args(argv)
    if args.host is None and args.serial is None:
        parser.error("give --host, --serial or both")
    with connect(host=args.host, serial=args.serial) as device:
        args.act(device, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
