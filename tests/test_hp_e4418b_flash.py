import json
import logging
import struct
import time
from collections.abc import Callable
from pathlib import Path

import pytest
import pyvisa
from fake_hp_e4418b import FakeE4418B
from fake_scpi import FakeManager
from pyvisa.constants import StatusCode

from ee_instruments import hp_e4418b_flash, scpi
from ee_instruments.hp_e4418b_flash import (
    BLOCK_TIMEOUT_S,
    FLASH_START,
    FLASH_STOP,
    HANDOVER_S,
    OLD_BOOT_ROM_OPTION,
    START_DOWNLOAD,
    DownloadError,
    Release,
    main,
    parse_dload,
    send_firmware,
)

RESOURCE = "TCPIP::127.0.0.1::gpib0,13::INSTR"
SPLIT = 0x80


def image_of(size: int = 0x200) -> bytes:
    """An image whose length and sums are right."""
    lanes = []
    for chip in range(2):
        lane = bytearray((index * 5 + chip) % 256 for index in range(size // 2))
        lane[0x22:0x26] = (size // 2).to_bytes(4, "big")
        # The sum counts its own two bytes, H and L: 256 H + L is the rest's
        # sum + H + L where the rest's is 255 H.
        lane[0x2A:0x2C] = bytes(2)
        lane[-1] = 0
        lane[-1] = -sum(lane) % 255
        lane[0x2A] = sum(lane) // 255
        lanes.append(lane)
    image = bytearray(size)
    image[0::2], image[1::2] = lanes
    return bytes(image)


def record(first: int, content: bytes) -> bytes:
    return b"WL" + struct.pack(">II", first, first + len(content) - 1) + content


IMAGE = image_of()
DLOAD = (
    record(FLASH_START, IMAGE[:SPLIT])
    + record(FLASH_START + SPLIT, IMAGE[SPLIT:])
    + b"H0"
)


NEW_IDN = "Agilent Technologies,E4418B,0,A1.09.01"
RELEASE = Release(firmware="A1.09.01", built="May 12 2009 10:15:44")


class Meter(FakeE4418B):
    """What is done to it, in order."""

    def __init__(self) -> None:
        super().__init__()
        self.done: list[str] = []
        self.fails_with: BaseException | None = None
        self.download_timeout = 0.0
        # What the firmware's first start does besides emptying the tables.
        self.on_restart: Callable[[Meter], None] = lambda meter: None

    def write(self, message: str) -> int:
        self.done.append("write")
        return super().write(message)

    def clear(self) -> None:
        self.done.append("clear")
        super().clear()

    def write_raw(self, message: bytes) -> int:
        if message == DLOAD and self.fails_with is not None:
            raise self.fails_with
        self.done.append("raw")
        if message == DLOAD:
            self.download_timeout = self.timeout
            self.idn = NEW_IDN
            self.tables = {
                "DEFAULT": ([], ["100"]),
                **{name: ([], []) for name in ("HP8482A", "CUSTOM_0", "CUSTOM_A")},
            }
            self.on_restart(self)
        return super().write_raw(message)

    def close(self) -> None:
        self.done.append("close")
        super().close()


def test_a_file_s_records_and_image() -> None:
    firmware = parse_dload(DLOAD)
    assert firmware.image == IMAGE
    assert firmware.records == (
        (0x020000, 0x02007F),
        (0x020080, 0x0201FF),
    )


def changed(at: int) -> bytes:
    """The file with one byte of the image's changed."""
    data = bytearray(DLOAD)
    data[10 + at] ^= 1
    return bytes(data)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "not a .dload file"),
        (DLOAD[:-2], "not a .dload file"),
        (DLOAD[:-3], "not a whole"),
        (DLOAD[:6], "ends in a record's addresses"),
        (DLOAD + b"\n", "more after its end"),
        (b"H0", "not an image"),
        (b"GU" + DLOAD, "not a .dload file"),
        (record(0, IMAGE) + b"H0", "not next in the flash"),
        (record(FLASH_START + 2, IMAGE) + b"H0", "not next in the flash"),
        (
            record(FLASH_START, bytes(FLASH_STOP - FLASH_START + 1)) + b"H0",
            "not next in the flash",
        ),
        (b"WL" + struct.pack(">II", FLASH_START, FLASH_START - 1) + b"H0", "whole"),
        (changed(0), "chip 0: the image's sum"),
        (changed(1), "chip 1: the image's sum"),
        (changed(0x4B), "chip 1: the image holds"),
    ],
)
def test_a_file_that_is_not_whole_is_refused(data: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_dload(data)


@pytest.fixture
def meter(monkeypatch: pytest.MonkeyPatch, site_settings: object) -> Meter:
    """The meter behind every resource opened."""
    fake = Meter()
    manager = FakeManager(fake)
    monkeypatch.setattr(scpi, "resource_manager", lambda _: manager)
    monkeypatch.setattr(hp_e4418b_flash, "resource_manager", lambda _: manager)
    monkeypatch.setattr(time, "sleep", lambda s: fake.done.append(f"sleep {s}"))
    monkeypatch.setattr("ee_instruments.cli.ask", lambda _: fake.done.append("ask"))
    monkeypatch.setattr(
        hp_e4418b_flash, "RELEASES", {parse_dload(DLOAD).sha256: RELEASE}
    )
    return fake


@pytest.fixture
def file(tmp_path: Path) -> Path:
    path = tmp_path / "new.dload"
    path.write_bytes(DLOAD)
    return path


def flash(file: Path, *options: str, resource: str = RESOURCE) -> int:
    backup = str(file.parent / "backup")
    argv = ["--resource", resource, "flash", str(file), "--backup", backup]
    return main([*argv, *options])


def restore(file: Path) -> int:
    backup = str(file.parent / "backup")
    return main(["--resource", RESOURCE, "restore", str(file), "--backup", backup])


def test_flash_saves_then_sends_and_nothing_else(meter: Meter, file: Path) -> None:
    assert flash(file) == 0
    assert meter.written_raw == [START_DOWNLOAD, DLOAD]
    # From the command on: no clear, no query, only the wait and the file,
    # until the operator has turned the meter off and on.
    start = meter.done.index("raw")
    assert meter.done[start : start + 6] == [
        "raw",
        "close",
        f"sleep {HANDOVER_S}",
        "raw",
        "close",
        "ask",
    ]
    assert meter.download_timeout == BLOCK_TIMEOUT_S * 1000
    names = sorted(path.name for path in (file.parent / "backup").iterdir())
    assert names[-2:] == ["replaced", "service_data.json"]
    assert not any(line.startswith("DIAG:PEEK") for line in meter.written)
    assert sum("_table_" in name for name in names) == 3


def test_recover_sends_the_file_alone(meter: Meter, file: Path) -> None:
    assert main(["--resource", RESOURCE, "recover", str(file)]) == 0
    assert meter.done == ["raw", "close"]
    assert meter.written_raw == [DLOAD]


def test_check_opens_nothing(
    meter: Meter, file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["check", str(file)]) == 0
    assert meter.done == []
    assert "0x020080 to 0x0201FF" in capsys.readouterr().out


@pytest.mark.parametrize("verb", ["flash", "recover"])
@pytest.mark.parametrize(
    "resource",
    [
        "TCPIP::127.0.0.1::inst0::INSTR",
        "GPIB0::13::INSTR",
    ],
)
def test_another_address_is_refused_unopened(
    meter: Meter, file: Path, verb: str, resource: str
) -> None:
    backup = ["--backup", str(file.parent / "backup")] if verb == "flash" else []
    with pytest.raises(ValueError, match="not a GPIB device behind"):
        main(["--resource", resource, verb, str(file), *backup])
    assert meter.done == []


def test_nothing_is_sent_without_a_backup(meter: Meter, file: Path) -> None:
    (file.parent / "backup").mkdir()
    with pytest.raises(FileExistsError):
        flash(file)
    assert meter.written_raw == []


def test_a_bad_file_or_another_model_is_not_flashed(meter: Meter, file: Path) -> None:
    file.write_bytes(changed(0))
    with pytest.raises(ValueError, match="sum"):
        flash(file)
    assert meter.done == []
    file.write_bytes(DLOAD)
    meter.idn = "Agilent Technologies,E4419B,0,A2.07.00"
    with pytest.raises(ValueError, match="E4419B, not an E4418B"):
        flash(file)
    assert meter.written_raw == []
    assert not (file.parent / "backup").exists()


def test_a_download_that_stops_says_how_to_recover(meter: Meter) -> None:
    meter.fails_with = pyvisa.errors.VisaIOError(StatusCode.error_timeout)
    with pytest.raises(DownloadError, match="top softkey"):
        send_firmware(FakeManager(meter), RESOURCE, parse_dload(DLOAD))
    assert meter.done == ["close"]


def test_an_interrupted_download_says_how_to_recover(
    meter: Meter, caplog: pytest.LogCaptureFixture
) -> None:
    meter.fails_with = KeyboardInterrupt()
    with caplog.at_level(logging.ERROR), pytest.raises(KeyboardInterrupt):
        send_firmware(FakeManager(meter), RESOURCE, parse_dload(DLOAD))
    assert "top softkey" in caplog.text
    assert meter.done == ["close"]


def test_recover_is_at_address_13_only(meter: Meter, file: Path) -> None:
    resource = "TCPIP::127.0.0.1::gpib0,14::INSTR"
    with pytest.raises(ValueError, match="not at GPIB address 13"):
        main(["--resource", resource, "recover", str(file)])
    assert meter.done == []


def test_flash_takes_the_meter_s_own_address_with_the_boot_rom_known(
    meter: Meter, file: Path
) -> None:
    assert flash(file, resource="TCPIP::127.0.0.1::gpib0,14::INSTR") == 0
    assert DLOAD in meter.written_raw


@pytest.mark.parametrize("known", [True, False])
def test_another_boot_rom_is_refused_unless_forced(
    meter: Meter, file: Path, known: bool
) -> None:
    if known:
        meter.answers["DIAG:VERS:BOOT?"] = '"A.01.00"'
    else:
        meter.unsupported.add("DIAG:VERS:BOOT?")
    with pytest.raises(ValueError, match="not A.02.00; nothing sent"):
        flash(file)
    with pytest.raises(ValueError, match="not at GPIB address 13"):
        flash(file, OLD_BOOT_ROM_OPTION, resource="TCPIP::127.0.0.1::gpib0,14::INSTR")
    assert meter.written_raw == []
    assert not (file.parent / "backup").exists()
    assert flash(file, OLD_BOOT_ROM_OPTION) == 0
    assert DLOAD in meter.written_raw


def service_writes(meter: Meter) -> list[str]:
    return [m for m in meter.written if m.startswith("SERV:") and "?" not in m]


def test_flash_restores_the_tables_and_no_more(
    meter: Meter, file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = dict(meter.tables)
    assert flash(file) == 0
    held = {name: table for name, table in meter.tables.items() if table[1]}
    assert held.keys() == {name for name, table in before.items() if table[1]}
    assert service_writes(meter) == []
    out = capsys.readouterr().out
    assert "tables: 4 of 4 as in the backup" in out
    assert "off and on once more" in out


def test_service_data_that_was_lost_is_written_as_it_was_answered(
    meter: Meter, file: Path
) -> None:
    meter.answers["SERV:OPT?"] = '"002"'
    meter.on_restart = lambda m: m.answers.update({"SERV:OPT?": '""'})
    assert flash(file) == 0
    assert service_writes(meter) == ['SERV:OPT "002"']
    # A serial number is not asked about: it is the same.
    assert meter.done.count("ask") == 1


def test_another_serial_number_is_asked_about_before_it_is_written(
    meter: Meter, file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert flash(file) == 0
    meter.answers["SERV:SNUM?"] = "1"

    def nobody(message: str) -> None:
        raise EOFError("no operator")

    monkeypatch.setattr("ee_instruments.cli.ask", nobody)
    with pytest.raises(EOFError):
        restore(file)
    assert service_writes(meter) == []


def test_the_wrong_firmware_after_stops_before_anything_is_written(
    meter: Meter, file: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def old(meter: Meter) -> None:
        meter.idn = "Agilent Technologies,E4418B,0,A1.07.00"
        meter.written.clear()

    meter.on_restart = old
    with pytest.raises(ValueError, match="with A1.07.00, not an E4418B with A1.09.01"):
        flash(file)
    assert "done: nothing; not done: firmware checked" in caplog.text
    assert not any(line.startswith("MEM:TABL:GAIN ") for line in meter.written)
    # The rest by itself, once the meter is right.
    meter.idn = NEW_IDN
    assert restore(file) == 0
    assert meter.tables["HP8482A"][1]


def test_a_table_that_was_empty_and_is_not_is_reported(
    meter: Meter, file: Path, caplog: pytest.LogCaptureFixture
) -> None:
    meter.on_restart = lambda m: m.tables.update({"EXTRA": ([], ["99"])})
    assert flash(file) == 0
    assert "table EXTRA: holds factors, and was empty" in caplog.text


def test_nobody_to_turn_the_meter_off_is_told_how_to_restore(
    meter: Meter,
    file: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def nobody(message: str) -> None:
        raise EOFError("no operator")

    monkeypatch.setattr("ee_instruments.cli.ask", nobody)
    with pytest.raises(EOFError):
        flash(file)
    assert "nothing restored yet" in caplog.text
    assert restore(file) == 0


def test_a_backup_that_is_not_whole_is_refused_unopened(
    meter: Meter, file: Path
) -> None:
    assert flash(file) == 0
    meter.done.clear()
    service = file.parent / "backup" / "service_data.json"
    saved = json.loads(service.read_text())
    del saved["answers"]["options"]
    service.write_text(json.dumps(saved))
    with pytest.raises(ValueError, match="lacks options"):
        restore(file)
    assert meter.done == []
