import errno
import struct
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import usb.core
import usb.util
from fake_peak_dca75 import CALIBRATION, SERIAL, FakeDca75

from ee_instruments import peak_dca75, peak_dca75_flash
from ee_instruments.peak_dca75 import Command as UnitCommand
from ee_instruments.peak_dca75 import NotFound
from ee_instruments.peak_dca75_flash import (
    BOOTLOADER_PRODUCT,
    MEMORY,
    Bootloader,
    Command,
    HexError,
    HidTransport,
    flash,
    main,
    read_image,
)

IMAGE = bytes(at * 7 % 251 for at in range(MEMORY.length))
# What the bootloader of SERIAL answers a query.
QUERIED = bytes.fromhex("513a01010010000000ec0100ff").ljust(64, b"\0")


def record(address: int, kind: int, data: bytes) -> str:
    raw = struct.pack(">BHB", len(data), address, kind) + data
    return f":{(raw + bytes([-sum(raw) % 256])).hex().upper()}"


def records(image: bytes) -> list[str]:
    lines = []
    for at in range(0, len(image), 16):
        address = MEMORY.start + at
        if at == 0 or address % 0x10000 == 0:
            lines.append(record(0, 4, (address >> 16).to_bytes(2, "big")))
        lines.append(record(address % 0x10000, 0, image[at : at + 16]))
    return [*lines, record(0, 1, b"")]


def written(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n")
    return path


class FakeBus:
    """The bus with a DCA75 on it, in its firmware or its bootloader, which
    is the bootloader's transport too."""

    def __init__(self) -> None:
        self.unit: FakeDca75 | None = FakeDca75(firmware=0x0014)
        self.in_bootloader = False
        self.queried = QUERIED
        self.memory = bytearray(MEMORY.length)
        self.commands: list[Command] = []
        # What the packet after this many raises.
        self.fails_after: int | None = None
        self.calibration_after = CALIBRATION
        self.complete = False

    def find(self, *, serial: str | None, product: int = peak_dca75.USB_PRODUCT) -> str:
        if self.unit is not None and self.unit.sent:
            last = self.unit.sent[-1]
            if last[0] == UnitCommand.BOOTLOADER:
                assert self.unit.closed
                self.unit, self.in_bootloader = None, True
        there = self.in_bootloader if product == BOOTLOADER_PRODUCT else self.unit
        if not there or serial not in {None, SERIAL}:
            raise NotFound(f"no {product:x}")
        return SERIAL

    def send(self, packet: bytes, *, timeout_s: float) -> None:
        assert self.in_bootloader and len(packet) == 64
        if self.fails_after is not None:
            self.fails_after -= 1
            if self.fails_after < 0:
                raise KeyboardInterrupt
        command = Command(packet[0])
        self.commands.append(command)
        match command:
            case Command.ERASE:
                self.memory[:] = b"\xff" * MEMORY.length
                self.complete = False
            case Command.PROGRAM:
                address, count = struct.unpack_from("<IB", packet, 1)
                at = address - MEMORY.start
                assert self.memory[at : at + count] == b"\xff" * count
                self.memory[at : at + count] = packet[64 - count :]
            case Command.COMPLETE:
                self.complete = True
            case Command.RESET:
                self.in_bootloader = False
                firmware = 0x0029 if self.complete else 0x0014
                self.unit = FakeDca75(firmware=firmware)
                real = self.unit.reply

                def reply(command: UnitCommand, frame: bytes) -> bytes:
                    if command is UnitCommand.CALIBRATION:
                        return bytes([command, 0]) + self.calibration_after
                    return real(command, frame)

                self.unit.reply = reply  # type: ignore[method-assign]
            case _:
                pass

    def receive(self, *, timeout_s: float) -> bytes:
        assert self.commands[-1] is Command.QUERY
        return self.queried

    def close(self) -> None: ...


@pytest.fixture
def bus(monkeypatch: pytest.MonkeyPatch) -> FakeBus:
    bus = FakeBus()
    for module in (peak_dca75, peak_dca75_flash):
        monkeypatch.setattr(module, "find_device", bus.find)
    monkeypatch.setattr(peak_dca75, "UsbTransport", lambda device: bus.unit)
    monkeypatch.setattr(peak_dca75_flash, "HidTransport", lambda device: bus)
    monkeypatch.setattr(peak_dca75_flash, "usb_serial", lambda device: device)
    monkeypatch.setattr(peak_dca75_flash, "RETURN_SETTLE_S", 0.0)
    monkeypatch.setattr(peak_dca75_flash, "RETURN_POLL_S", 0.0)
    monkeypatch.setattr(peak_dca75_flash, "RETURN_TIMEOUT_S", 0.05)
    return bus


def test_a_whole_file(tmp_path: Path) -> None:
    assert read_image(written(tmp_path / "a.hex", records(IMAGE))) == IMAGE


def _without_end(lines: list[str]) -> list[str]:
    return lines[:-1]


def _with_a_gap(lines: list[str]) -> list[str]:
    return [*lines[:5], *lines[6:]]


def _twice(lines: list[str]) -> list[str]:
    return [*lines[:5], *lines[4:]]


def _outside(lines: list[str]) -> list[str]:
    return [lines[0], record(0x0FF0, 0, b"\0" * 16), *lines[1:]]


def _after_the_end(lines: list[str]) -> list[str]:
    return [*lines, lines[-1]]


def _bad_sum(lines: list[str]) -> list[str]:
    return [lines[0], lines[1][:-2] + "00", *lines[2:]]


def _cut(lines: list[str]) -> list[str]:
    return [lines[0], lines[1][:-4], *lines[2:]]


def _another_type(lines: list[str]) -> list[str]:
    return [lines[0], record(0, 2, b"\0\0"), *lines[1:]]


@pytest.mark.parametrize(
    "change, why",
    [
        (_without_end, "cut short: no end record"),
        (_with_a_gap, "nothing at 0x1040"),
        (_twice, "record 6: address 0x1030 is not in .* or is there twice"),
        (_outside, "record 2: address 0xff0 is not in"),
        (_after_the_end, "after the end"),
        (_bad_sum, "record 2: wrong length or checksum"),
        (_cut, "record 2: wrong length or checksum"),
        (_another_type, "record 2: type 2 is not known"),
        (lambda lines: ["hello"], "record 1: not Intel HEX"),
        (lambda lines: ["00000001FF"], "record 1: not Intel HEX"),
        (lambda lines: [":00"], "record 1: not Intel HEX"),
        (lambda lines: [], "cut short"),
    ],
)
def test_a_file_that_is_not_whole_is_refused(
    change: Callable[[list[str]], list[str]], why: str, tmp_path: Path
) -> None:
    file = written(tmp_path / "a.hex", change(records(IMAGE)))
    with pytest.raises(HexError, match=why):
        read_image(file)


def test_a_binary_file_is_refused(tmp_path: Path) -> None:
    file = tmp_path / "a.hex"
    file.write_bytes(b"\xff\xfe")
    with pytest.raises(HexError, match="not an Intel HEX file"):
        read_image(file)


def test_firmware_is_written(
    bus: FakeBus, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = written(tmp_path / "a.hex", records(IMAGE))
    assert main(["--serial", SERIAL, str(file)]) == 0
    assert bytes(bus.memory) == IMAGE
    assert bus.commands[:4] == [
        Command.QUERY,
        Command.ERASE,
        Command.QUERY,
        Command.PROGRAM,
    ]
    assert bus.commands[-2:] == [Command.COMPLETE, Command.RESET]
    assert bus.commands.count(Command.PROGRAM) == 2172
    out = capsys.readouterr().out
    assert "before: Peak Atlas DCA Pro DCA75, serial 097139, firmware 0014" in out
    assert "after: Peak Atlas DCA Pro DCA75, serial 097139, firmware 0029" in out
    assert out.count(CALIBRATION.hex()) == 2


def test_a_bad_file_is_refused_before_anything_is_sent(
    bus: FakeBus, tmp_path: Path
) -> None:
    file = written(tmp_path / "a.hex", records(IMAGE)[:-1])
    with pytest.raises(HexError):
        main(["--serial", SERIAL, str(file)])
    assert bus.unit is not None
    assert bus.unit.sent == []


@pytest.mark.parametrize("at, value", [(1, 57), (2, 2), (5, 0x20), (10, 0xED)])
def test_another_memory_map_is_refused_with_nothing_erased(
    at: int, value: int, bus: FakeBus
) -> None:
    answer = bytearray(QUERIED)
    answer[at] = value
    bus.queried = bytes(answer)
    with pytest.raises(RuntimeError, match="nothing erased"):
        flash(IMAGE, serial=None)
    assert bus.commands == [Command.QUERY, Command.RESET]


def test_an_answer_that_is_not_a_querys(bus: FakeBus) -> None:
    bus.queried = b"\0" * 64
    with pytest.raises(OSError, match="bootloader: answered '00 00"):
        flash(IMAGE, serial=None)
    assert Command.ERASE not in bus.commands


@pytest.mark.parametrize("packets", [1, 2, 3, 1000, 2175])
def test_a_write_interrupted_begins_again_from_the_bootloader(
    packets: int,
    bus: FakeBus,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    bus.fails_after = packets
    with pytest.raises(KeyboardInterrupt):
        flash(IMAGE, serial=None)
    assert "run the same command again" in caplog.text
    assert bus.in_bootloader
    bus.fails_after = None
    flash(IMAGE, serial=SERIAL)
    assert bytes(bus.memory) == IMAGE
    assert "097139 is in its bootloader already" in capsys.readouterr().out
    assert bus.unit is not None
    assert bus.unit.firmware == 0x0029


def test_no_unit(bus: FakeBus) -> None:
    with pytest.raises(NotFound, match="no f8ca"):
        flash(IMAGE, serial="1")


def test_a_bootloader_that_does_not_come(
    bus: FakeBus, monkeypatch: pytest.MonkeyPatch
) -> None:
    def none(**_: object) -> None:
        raise NotFound("no bootloader")

    monkeypatch.setattr(peak_dca75_flash, "find_device", none)
    with pytest.raises(NotFound, match="no bootloader"):
        flash(IMAGE, serial=None)
    assert bus.commands == []


def test_a_calibration_that_is_not_as_before(bus: FakeBus) -> None:
    bus.calibration_after = bytes(40)
    with pytest.raises(RuntimeError, match="the calibration is not as before"):
        flash(IMAGE, serial=None)


def test_an_image_of_another_length(bus: FakeBus) -> None:
    with pytest.raises(ValueError, match="an image of 3 bytes"):
        Bootloader(bus).program(b"abc")


class FakeEnd:
    def __init__(self, address: int) -> None:
        self.bEndpointAddress = address


class FakeHid:
    """A bootloader as pyusb has it."""

    def __init__(self) -> None:
        self.detached = False
        self.error: usb.core.USBError | None = None
        self.sent = 64

    def is_kernel_driver_active(self, interface: int) -> bool:
        return not self.detached

    def detach_kernel_driver(self, interface: int) -> None:
        self.detached = True

    def get_active_configuration(self) -> dict[tuple[int, int], list[FakeEnd]]:
        return {(0, 0): [FakeEnd(0x81), FakeEnd(0x01)]}

    def write(self, end: int, packet: bytes, timeout_ms: int) -> int:
        assert (end, timeout_ms) == (0x01, 1000)
        if self.error is not None:
            raise self.error
        return self.sent

    def read(self, end: int, size: int, timeout_ms: int) -> bytes:
        assert (end, size, timeout_ms) == (0x81, 64, 1000)
        if self.error is not None:
            raise self.error
        return QUERIED


def test_the_hid_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    for name in ("claim_interface", "dispose_resources"):

        def call(device: Any, *_: int, name: str = name) -> None:
            calls.append(name)

        monkeypatch.setattr(usb.util, name, call)
    device = FakeHid()
    transport = HidTransport(device)
    assert device.detached
    transport.send(bytes(64), timeout_s=1.0)
    assert transport.receive(timeout_s=1.0) == QUERIED
    device.sent = 3
    with pytest.raises(OSError, match="3 bytes sent of 64"):
        transport.send(bytes(64), timeout_s=1.0)
    device.error = usb.core.USBTimeoutError("late")
    with pytest.raises(TimeoutError, match="not sent"):
        transport.send(bytes(64), timeout_s=1.0)
    with pytest.raises(TimeoutError, match="no answer"):
        transport.receive(timeout_s=1.0)
    transport.close()
    assert calls == ["claim_interface", "dispose_resources"]


def test_no_permission_for_the_bootloader(monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(device: Any, interface: int) -> None:
        raise usb.core.USBError("no", errno=errno.EACCES)

    monkeypatch.setattr(usb.util, "claim_interface", refused)
    monkeypatch.setattr(usb.util, "dispose_resources", lambda device: None)
    with pytest.raises(PermissionError, match="udev rule"):
        HidTransport(FakeHid())
