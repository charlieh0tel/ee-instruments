"""What the HP 8753D has of its own; the rest is test_hp_8753a's."""

import dataclasses
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import pyvisa
from fake_hp_8753a import Fake8753A
from fake_scpi import FakeManager

from ee_instruments import hp_8753, hp_8753d
from ee_instruments.calibration import CalibrationMismatch
from ee_instruments.hp_8753 import (
    CalibrationType,
    CalKit,
    CwTimeSweep,
    ListSegment,
    Memory,
    NotInstalled,
    NotRestorable,
)
from ee_instruments.hp_8753_state import SavedState
from ee_instruments.hp_8753d import (
    EEPROM,
    HP8753D,
    Harmonic,
    PowerRangeState,
    learn_revision,
)
from ee_instruments.idn import parse_idn
from ee_instruments.network_analyzer import Stimulus
from ee_instruments.scpi import InstrumentError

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
    with pytest.raises(RuntimeError, match="not where firmware 6.14 has it"):
        run(monkeypatch, resource, "dump-eeprom", str(file))
    assert not file.exists()
    assert sum(message.startswith("PEEL") for message in resource.written) == 10


def test_dump_eeprom_reads_nothing_without_outpsern(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "eeprom.bin"
    resource = without("OUTPSERN")
    with pytest.raises(RuntimeError, match="no OUTPSERN"):
        run(monkeypatch, resource, "dump-eeprom", str(file))
    assert not file.exists()
    assert not any(message.startswith("PEEL") for message in resource.written)


def test_status_has_the_options_and_the_serial_number(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(hp_8753d, "print_status", lambda vna, args: None)
    run(monkeypatch, fake(), "status")
    assert capsys.readouterr().out == f"options: 010\nserial number: {SERIAL}\n"


def without(command: str) -> Fake8753A:
    """A fake 8753D whose firmware has no such command: 5.48 has no
    OUTPOPTS, and those before 5.34 no OUTPSERN."""
    resource = fake()
    resource.unknown.add(command)
    return resource


def test_status_of_firmware_without_outpopts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(hp_8753d, "print_status", lambda vna, args: None)
    run(monkeypatch, resource := without("OUTPOPTS"), "status")
    assert capsys.readouterr().out == (
        f"options: not known, the firmware has no OUTPOPTS\nserial number: {SERIAL}\n"
    )
    assert not resource.errors


def test_6_ghz_is_refused_if_the_options_are_not_known() -> None:
    with pytest.raises(ValueError, match="3000000000.0|3e\\+09"):
        opened(without("OUTPOPTS")).check_stimulus(SIX_GHZ)


def test_options_not_answered_and_no_syntax_error_is_a_timeout() -> None:
    resource = fake()
    resource.outputs["OUTPOPTS"] = []
    with pytest.raises(TimeoutError, match="OUTPOPTS"):
        opened(resource).options()


def test_status_of_firmware_without_outpsern(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(hp_8753d, "print_status", lambda vna, args: None)
    run(monkeypatch, without("OUTPSERN"), "status")
    assert capsys.readouterr().out.endswith(
        "serial number: not known, the firmware has no OUTPSERN\n"
    )


@pytest.mark.parametrize(
    ("resource", "serial"),
    [
        (fake(), SERIAL),
        (fake(serial=f'"{SERIAL}"'), SERIAL),
        (fake(serial=""), "0"),
        (without("OUTPSERN"), "0"),
    ],
)
def test_the_identity_has_the_serial_number_if_the_firmware_gives_it(
    resource: Fake8753A, serial: str
) -> None:
    identity = opened(resource).identity_with_serial()
    assert identity == f"HEWLETT PACKARD,8753D,{serial},5.48"


# A sweep of three points, and one error coefficient array of it.
CALIBRATED = {
    "CORR": "1",
    "CORI": "0",
    "CALIRESP": "1",
    "LINFREQ": "1",
    "S21": "1",
    "CALK7MM": "1",
    "STAR": "1E6",
    "STOP": "3E6",
    "POIN": "3",
    "POWE": "0",
    "IFBW": "3000",
    "SWET": "0.1",
}


def calibrated(*, serial: str = SERIAL) -> Fake8753A:
    """A fake 8753D with a response calibration of S21."""
    resource = fake(serial=serial)
    resource.answers.update(dict.fromkeys(HP8753D.KITS.values(), "0") | CALIBRATED)
    resource.measurement = "S21"
    resource.outputs["OUTPCALC01"] = ["1,0,1,0,1,0"]
    return resource


def test_a_calibration_is_restored_on_the_analyzer_it_is_of() -> None:
    saved = opened(calibrated()).read_calibration(when=datetime.now(UTC))
    assert saved.identity == f"HEWLETT PACKARD,8753D,{SERIAL},5.48"
    opened(resource := calibrated()).restore_calibration(
        saved, fixture=None, timeout_s=1
    )
    assert "INPUCALC01;" in resource.written


@pytest.mark.parametrize("theirs", ["0000A00001", "0"])
def test_a_calibration_of_another_8753d_is_refused_before_setting(theirs: str) -> None:
    saved = dataclasses.replace(
        opened(calibrated()).read_calibration(when=datetime.now(UTC)),
        identity=f"HEWLETT PACKARD,8753D,{theirs},5.48",
    )
    vna = opened(resource := calibrated())
    since = len(resource.written)
    with pytest.raises(CalibrationMismatch, match=f"'{SERIAL}', the file's 8753D"):
        vna.restore_calibration(saved, fixture=None, timeout_s=1)
    assert resource.written[since:] == ["IDN?;", "OUTPSERN;"]


def learned() -> bytes:
    """A learn string, header and all."""
    return b"#A\x00\x04\x01;\n\xff"


def saved_state(identity: str = IDENTITY) -> SavedState:
    return SavedState(
        identity=identity,
        when=datetime(2026, 12, 30, tzinfo=UTC),
        learn_string=learned(),
    )


def test_a_state_is_read_in_the_analyzers_own_revision_with_what_it_is_of() -> None:
    vna = opened(resource := fake())
    resource.blocks["OUTPLEAS"] = learned()
    when = datetime.now(UTC)
    since = len(resource.written)
    assert vna.read_state(when=when) == SavedState(
        identity=f"HEWLETT PACKARD,8753D,{SERIAL},5.48",
        when=when,
        learn_string=learned(),
    )
    assert resource.written[since] == "SELL0;"


@pytest.mark.parametrize(
    ("mine", "theirs", "code"),
    [
        ("8753D,0,5.48", "8753D,1,5.48", 0),
        # Not in SELL's list, but the analyzer's own.
        ("8753D,0,6.14", "8753D,1,6.14", 0),
        ("8753D,0,6.14", "8753D,1,5.48", 548),
        ("8753D,0,6.14", "8753D,1,6.12", 612),
        ("8753D,0,5.48", "8753C,0,4.13", 413),
    ],
)
def test_the_revision_a_learn_string_is_taken_as(
    mine: str, theirs: str, code: int
) -> None:
    found = learn_revision(
        mine=parse_idn(f"HP,{mine}"), theirs=parse_idn(f"HP,{theirs}")
    )
    assert found == code


@pytest.mark.parametrize(
    ("mine", "theirs"),
    [
        ("8753D,0,5.48", "8753D,0,6.12"),
        ("8753D,0,5.48", "8753D,0,6.14"),
        ("8753D,0,5.48", "8753D,0,5.24"),
        ("8753D,0,5.48", "8753A,0,1.00"),
        ("8753D,0,5.48", "8753C,0,5.48"),
        ("8753D,0,6.14", "8753D,0,"),
    ],
)
def test_a_learn_string_the_analyzer_does_not_take_is_refused(
    mine: str, theirs: str
) -> None:
    with pytest.raises(ValueError, match="takes"):
        learn_revision(mine=parse_idn(f"HP,{mine}"), theirs=parse_idn(f"HP,{theirs}"))


def test_a_firmware_revision_of_another_form_is_not_compared() -> None:
    with pytest.raises(ValueError, match="'A.05.48': not of the form"):
        learn_revision(
            mine=parse_idn("HP,8753D,0,A.05.48"), theirs=parse_idn("HP,8753D,0,5.00")
        )


def test_an_older_state_is_restored_and_the_own_revision_selected_again() -> None:
    vna = opened(resource := fake(identity="HEWLETT PACKARD,8753D,0,6.14"))
    vna.restore_state(saved_state())
    assert resource.received == [learned()]
    learning = [m for m in resource.written if "LEAS" in m or "SELL" in m]
    assert learning == ["SELL548;", "FORM1;INPULEAS;", "SELL0;"]


def test_the_own_revision_is_selected_again_after_a_learn_string_refused() -> None:
    vna = opened(resource := fake(identity="HEWLETT PACKARD,8753D,0,6.14"))
    resource.refused["INPULEAS"] = '33 ,"CAUTION: SYNTAX ERROR"'
    with pytest.raises(InstrumentError, match="learn string refused"):
        vna.restore_state(saved_state())
    assert "SELL0;" in resource.written


def test_a_revision_the_analyzer_refuses_is_sent_no_learn_string() -> None:
    vna = opened(resource := fake(identity="HEWLETT PACKARD,8753D,0,6.14"))
    resource.unknown.add("SELL")
    with pytest.raises(InstrumentError, match="settings refused"):
        vna.restore_state(saved_state())
    assert resource.received == []


def test_a_state_of_another_firmware_is_refused_before_setting() -> None:
    vna = opened(resource := fake())
    since = len(resource.written)
    with pytest.raises(ValueError, match="firmware 6.12: not one"):
        vna.restore_state(saved_state("HEWLETT PACKARD,8753D,0,6.12"))
    assert resource.written[since:] == ["IDN?;"]


def test_cli_a_state_dumped_is_the_one_restored(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "state.json"
    resource = fake()
    resource.blocks["OUTPLEAS"] = learned()
    run(monkeypatch, resource, "dump-state", str(file))
    run(monkeypatch, resource, "restore-state", str(file))
    assert resource.received == [learned()]
    of = f"state of HEWLETT PACKARD,8753D,{SERIAL},5.48"
    written, restored = capsys.readouterr().out.splitlines()
    assert written == f"{of} written to {file}"
    assert restored.startswith(f"{of}, 20")
    with pytest.raises(FileExistsError):
        run(monkeypatch, resource, "dump-state", str(file))


@pytest.mark.parametrize(
    ("harmonic", "command"),
    [
        (Harmonic.OFF, "HARMOFF"),
        (Harmonic.SECOND, "HARMSEC"),
        (Harmonic.THIRD, "HARMTHIR"),
    ],
)
def test_a_harmonic_is_selected_and_no_options_asked_for(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    harmonic: Harmonic,
    command: str,
) -> None:
    resource = without("OUTPOPTS")
    run(monkeypatch, resource, "harmonic", harmonic)
    assert f"{command};" in resource.written
    assert "OUTPOPTS;" not in resource.written
    resource.answers.update({"HARMOFF": "0", "HARMSEC": "0", "HARMTHIR": "0"})
    resource.answers[command] = "1"
    run(monkeypatch, resource, "harmonic")
    assert capsys.readouterr().out == f"{harmonic}\n"


def test_a_harmonic_without_option_002_is_refused_by_name() -> None:
    vna = opened(resource := fake())
    resource.refused["HARMSEC"] = '1 ,"CAUTION: OPTIONAL FUNCTION; NOT INSTALLED"'
    with pytest.raises(NotInstalled, match="Option 002, harmonics"):
        vna.set_harmonic(Harmonic.SECOND)


def test_a_harmonic_beyond_the_receiver_is_the_analyzers_error() -> None:
    vna = opened(resource := fake())
    resource.refused["HARMTHIR"] = '181 ,"BAD FREQ FOR HARMONIC OR FREQ OFFSET"'
    with pytest.raises(InstrumentError, match="BAD FREQ") as raised:
        vna.set_harmonic(Harmonic.THIRD)
    assert not isinstance(raised.value, NotInstalled)


@pytest.mark.parametrize(("register", "digits"), [(1, "01"), (6, "06"), (31, "31")])
def test_a_register_is_of_two_digits(
    monkeypatch: pytest.MonkeyPatch, register: int, digits: str
) -> None:
    run(monkeypatch, resource := fake(), "save-register", str(register))
    assert f"OPC?;SAVEREG{digits};" in resource.written
    run(monkeypatch, resource, "recall-register", str(register))
    assert f"OPC?;RECAREG{digits};" in resource.written


@pytest.mark.parametrize("register", [0, 32])
def test_a_register_there_is_not_is_refused(register: int) -> None:
    with pytest.raises(ValueError, match="not from 1 to 31"):
        opened(fake()).save_register(register)


@pytest.mark.parametrize(
    ("argument", "commands"),
    [
        ("auto", ["PWRRPAUTO;"]),
        ("0", ["PWRRPMAN;", "PRAN0;"]),
        ("7", ["PWRRPMAN;", "PRAN7;"]),
    ],
)
def test_a_power_range_is_held_or_left_to_the_analyzer(
    monkeypatch: pytest.MonkeyPatch, argument: str, commands: list[str]
) -> None:
    run(monkeypatch, resource := fake(), "power-range", argument)
    assert [m for m in resource.written if m.startswith("P")] == commands


@pytest.mark.parametrize("argument", ["8", "-1", "one", ""])
def test_cli_a_power_range_there_is_not_is_refused(argument: str) -> None:
    with pytest.raises(SystemExit):
        hp_8753d.main(["power-range", argument])


@pytest.mark.parametrize("number", [-1, 8])
def test_a_power_range_there_is_not_is_refused_before_sending(number: int) -> None:
    vna = opened(resource := fake())
    since = len(resource.written)
    with pytest.raises(ValueError, match="not from 0 to 7"):
        vna.set_power_range(number)
    assert resource.written[since:] == []


def test_the_power_range_is_read() -> None:
    vna = opened(resource := fake())
    resource.answers.update({f"PRAN{n}": "0" for n in range(8)} | {"PWRR": "1"})
    with pytest.raises(ValueError, match="no power range selected"):
        vna.power_range()
    resource.answers["PRAN3"] = "1"
    assert vna.power_range() == PowerRangeState(manual=True, number=3)


@pytest.mark.parametrize(
    ("state", "command", "answer"),
    [("coupled", "PORTPCPLD;", "1"), ("uncoupled", "PORTPUNCPLD;", "0")],
)
def test_port_power_is_coupled_or_not_and_printed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    state: str,
    command: str,
    answer: str,
) -> None:
    run(monkeypatch, resource := fake(), "port-power", state)
    assert command in resource.written
    resource.answers.update({"PWRR": "0", "PRAN0": "1", "PORTP": answer})
    run(monkeypatch, resource, "source")
    assert capsys.readouterr().out.splitlines() == [
        "PowerRangeState(manual=False, number=0)",
        f"port power {state}",
    ]


@pytest.mark.parametrize("state", ["on", "off"])
def test_interpolation_is_set_and_printed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], state: str
) -> None:
    run(monkeypatch, resource := fake(), "interpolation", state)
    assert f"CORI{state.upper()};" in resource.written
    resource.answers["CORI"] = str(int(state == "on"))
    run(monkeypatch, resource, "interpolation")
    assert capsys.readouterr().out == f"interpolated correction {state}\n"


def test_a_calibration_interpolated_is_not_read() -> None:
    vna = opened(resource := calibrated())
    resource.answers["CORI"] = "1"
    with pytest.raises(NotRestorable, match="interpolated correction is on"):
        vna.read_calibration(when=datetime.now(UTC))
    assert not any("OUTPCALC" in message for message in resource.written)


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
