"""Digilent Analog Discovery 3, by the WaveForms library (ee_instruments.dwf).

    analog_discovery_3 list
    analog_discovery_3 [--serial SN] identify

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

Nothing is read back after it is set.
"""

import argparse
import sys
from dataclasses import dataclass
from typing import Self

from ee_instruments import cli
from ee_instruments.dwf import DEVICE_ID_DISCOVERY3, Dwf

# What the library's serial numbers begin with.
SERIAL_PREFIX = "SN:"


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


class AnalogDiscovery3:
    """An open Analog Discovery 3."""

    def __init__(self, dwf: Dwf, device: Listed) -> None:
        self.dwf = dwf
        self.device = device
        self._handle: int | None = None

    def open(self) -> Self:
        self._handle = self.dwf.open(self.device.index)
        return self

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


def _on_device(args: argparse.Namespace) -> None:
    """Open the device and do the verb's `act` with it."""
    with connect(serial=args.serial) as device:
        args.act(device, args)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A Digilent Analog Discovery 3, by the WaveForms library."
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
    args = parser.parse_args(argv)
    args.run(args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
