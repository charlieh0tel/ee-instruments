"""What the HP 8753D has of its own; the rest is test_hp_8753a's."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import pyvisa
from fake_hp_8753a import Fake8753A
from fake_scpi import FakeManager

from ee_instruments import hp_8753, hp_8753d
from ee_instruments.hp_8753 import (
    CalibrationType,
    CalKit,
    CwTimeSweep,
    ListSegment,
    Memory,
)
from ee_instruments.hp_8753d import EEPROM, HP8753D
from ee_instruments.network_analyzer import Stimulus

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

RESOURCE = "TCPIP::gateway::gpib0,18::INSTR"
IDENTITY = "HEWLETT PACKARD,8753D,0,5.48"
# Made up.
SERIAL = "0000A00000"
# Where the EEPROM starts, and what a word there has above its byte.
EEPROM_START = 0x500000
ABOVE_THE_BYTE = 0xAB00
# The preset sweep, but for its span.
SWEEP: dict[str, Any] = {"points": 201, "power_dbm": 0.0, "if_bandwidth_hz": 3000}
SIX_GHZ = Stimulus(start_hz=30e3, stop_hz=6e9, **SWEEP)


def fake(
    *, identity: str = IDENTITY, options: str = "010", serial: str = SERIAL
) -> Fake8753A:
    """A fake 8753D, the EEPROM's serial number SERIAL."""
    resource = Fake8753A()
    resource.answers["IDN"] = identity
    resource.outputs["OUTPOPTS"] = [options]
    resource.outputs["OUTPSERN"] = [serial]
    for index, byte in enumerate(image()):
        resource.memory[EEPROM_START + 2 * index] = ABOVE_THE_BYTE | byte
    return resource


def image() -> bytes:
    """An EEPROM's 8192 bytes, SERIAL at bytes 3 to 12."""
    data = bytearray((7 * n + 3) % 256 for n in range(8192))
    data[3:13] = SERIAL.encode("ascii")
    return bytes(data)


def opened(resource: Fake8753A) -> HP8753D:
    return HP8753D(FakeManager(resource), RESOURCE).open()


def run(monkeypatch: pytest.MonkeyPatch, resource: Fake8753A, *argv: str) -> None:
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_8753d.main(list(argv)) == 0


def test_open_asks_the_model_and_no_options() -> None:
    opened(resource := fake())
    assert resource.written == ["OUTPERRO;", "ESR?;", "CLES;", "IDN?;"]


@pytest.mark.parametrize(
    "identity", ["HEWLETT PACKARD,8753A,0,1.00", "HEWLETT PACKARD,8753C,0,4.13"]
)
def test_open_refuses_another_model_and_closes(identity: str) -> None:
    resource = fake(identity=identity)
    with pytest.raises(ValueError, match="not an 8753D"):
        opened(resource)
    assert resource.closed


@pytest.mark.parametrize("answer", ["006 010", '"006,010"', "OPT 002 006 1D5"])
def test_6_ghz_is_taken_with_option_006(answer: str) -> None:
    vna = opened(resource := fake(options=answer))
    vna.check_stimulus(SIX_GHZ)
    assert resource.written[-1] == "OUTPOPTS;"


@pytest.mark.parametrize("answer", ["", "010", "002 010", "1006"])
def test_6_ghz_is_refused_without_option_006(answer: str) -> None:
    vna = opened(resource := fake(options=answer))
    since = len(resource.written)
    refused: list[Callable[[], None]] = [
        lambda: vna.set_stimulus(SIX_GHZ),
        lambda: vna.set_frequency_list([ListSegment.cw(5e9)]),
        lambda: vna.set_cw_time_sweep(CwTimeSweep(cw_hz=5e9, **SWEEP)),
    ]
    for check in refused:
        with pytest.raises(ValueError, match="3000000000.0|3e\\+09"):
            check()
    assert set(resource.written[since:]) == {"OUTPOPTS;"}


def test_to_3_ghz_the_options_are_not_asked_for() -> None:
    vna = opened(resource := fake())
    since = len(resource.written)
    vna.check_stimulus(
        Stimulus(start_hz=30e3, stop_hz=3e9, **(SWEEP | {"if_bandwidth_hz": 3700}))
    )
    assert resource.written[since:] == []


@pytest.mark.parametrize("power_dbm", [-85.1, 10.1])
def test_a_power_beyond_the_test_ports_is_refused(power_dbm: float) -> None:
    with pytest.raises(ValueError, match="power"):
        opened(fake()).check_stimulus(
            Stimulus(start_hz=1e6, stop_hz=2e6, **(SWEEP | {"power_dbm": power_dbm}))
        )


def test_the_3_5_mm_kits_are_told_apart() -> None:
    vna = opened(resource := fake())
    resource.answers["CALK35MC"] = "1"
    vna.select_kit(CalKit.MM_3_5)
    assert "CALK35MC;" in resource.written


def test_a_one_port_calibration_is_refused_before_it_begins() -> None:
    vna = opened(resource := fake())
    resource.answers.update(dict.fromkeys(HP8753D.KITS.values(), "0"))
    resource.answers["CALK7MM"] = "1"
    with pytest.raises(ValueError, match="7mm kit: no sequence"):
        vna.calibrate(
            CalibrationType.S11_ONE_PORT, prompt=lambda message: None, timeout_s=1
        )
    assert "CALIS111;" not in resource.written


def test_dump_eeprom_writes_the_low_bytes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "eeprom.bin"
    run(monkeypatch, resource := fake(serial=f'"{SERIAL}"'), "dump-eeprom", str(file))
    assert file.read_bytes() == image()
    assert capsys.readouterr().out.endswith(f"serial number: {SERIAL}\n")
    asked = {
        int(message.split(";")[0].split()[1])
        for message in resource.written
        if message.startswith("PEEL")
    }
    assert asked == set(EEPROM.addresses)


@pytest.mark.parametrize("serial", ["0000A00001", ""])
def test_dump_eeprom_stops_if_the_serial_number_is_not_there(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, serial: str
) -> None:
    file = tmp_path / "eeprom.bin"
    resource = fake(serial=serial)
    with pytest.raises(SystemExit, match="not where firmware 6.14 has it"):
        run(monkeypatch, resource, "dump-eeprom", str(file))
    assert not file.exists()
    assert sum(message.startswith("PEEL") for message in resource.written) == 10


def test_status_has_the_options_and_the_serial_number(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(hp_8753d, "print_status", lambda vna, args: None)
    run(monkeypatch, fake(), "status")
    assert capsys.readouterr().out == f"options: 010\nserial number: {SERIAL}\n"


def without_options() -> Fake8753A:
    """A fake 8753D whose firmware has no OUTPOPTS, as 5.48."""
    resource = fake()
    resource.unknown.add("OUTPOPTS")
    return resource


def test_status_of_firmware_without_outpopts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(hp_8753d, "print_status", lambda vna, args: None)
    run(monkeypatch, resource := without_options(), "status")
    assert capsys.readouterr().out == (
        f"options: not known, the firmware has no OUTPOPTS\nserial number: {SERIAL}\n"
    )
    assert not resource.errors


def test_6_ghz_is_refused_if_the_options_are_not_known() -> None:
    with pytest.raises(ValueError, match="3000000000.0|3e\\+09"):
        opened(without_options()).check_stimulus(SIX_GHZ)


def test_options_not_answered_and_no_syntax_error_is_a_timeout() -> None:
    resource = fake()
    resource.outputs["OUTPOPTS"] = []
    with pytest.raises(TimeoutError, match="OUTPOPTS"):
        opened(resource).options()


def test_dump_rom_goes_on_from_a_file_that_is_there(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rom = Memory(name="ROM", addresses=range(0, 0x20, 2), word_bytes=2)
    monkeypatch.setattr(hp_8753d, "ROM", rom)
    monkeypatch.setattr(HP8753D, "MEMORIES", (rom,))
    resource = fake()
    resource.memory.update({address: 0xFF00 | address for address in rom.addresses})
    file = tmp_path / "rom.bin"
    file.write_bytes(b"\xff\x00\xff\x02")
    run(monkeypatch, resource, "dump-rom", str(file))
    assert file.read_bytes() == bytes(
        byte for address in rom.addresses for byte in (0xFF, address)
    )
    assert "PEEL 2;PEEK;OUTPACTI;" not in resource.written
    assert "PEEL 4;PEEK;OUTPACTI;" in resource.written


def test_dump_ram_holds_the_sweep_across_chunks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ram = Memory(name="RAM", addresses=range(0x200000, 0x200008, 2), word_bytes=2)
    monkeypatch.setattr(hp_8753d, "CMOS_RAM", ram)
    monkeypatch.setattr(HP8753D, "MEMORIES", (ram,))
    monkeypatch.setattr(hp_8753, "DUMP_CHUNK_WORDS", 2)
    resource = fake()
    resource.answers["CONT"] = "1"
    resource.effects = {"HOLD": {"CONT": "0"}, "CONT": {"CONT": "1"}}
    resource.memory.update({address: address & 0xFF for address in ram.addresses})
    file = tmp_path / "ram.bin"
    run(monkeypatch, resource, "dump-ram", str(file))
    assert file.read_bytes() == bytes([0, 0, 0, 2, 0, 4, 0, 6])
    peeks = [n for n, sent in enumerate(resource.written) if sent.startswith("PEEL")]
    resumed = [n for n, sent in enumerate(resource.written) if "CONT;" in sent]
    assert len(resumed) == 1
    assert resumed[0] > peeks[-1]
