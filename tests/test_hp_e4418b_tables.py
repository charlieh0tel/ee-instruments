"""The E4418B's sensor and offset tables, the channel offset, and the verbs
on them."""

from dataclasses import replace
from pathlib import Path

import pytest
import pyvisa
from fake_hp_e4418b import FakeE4418B
from fake_scpi import FakeManager

from ee_instruments import hp_e4418b
from ee_instruments.checkout import RF_SENSORS
from ee_instruments.correction_table import CorrectionTable, SavedTable, from_sensor
from ee_instruments.hp_e4418b import (
    HPE4418B,
    MAX_TABLE_POINTS,
    check_table,
    sensor_table_name,
)
from ee_instruments.rf_sensor import load_sensor
from ee_instruments.scpi import ScpiError

# The command's instrument is at the example settings' resource.
pytestmark = pytest.mark.usefixtures("site_settings")

RESOURCE = "TCPIP::gateway::gpib0,13::INSTR"
ERRORS = "SYST:ERR?"
SENSOR = RF_SENSORS / "sensors" / "8482A_SN2652A12432.toml"
# What the fake holds.
HELD = CorrectionTable(
    name="HP8482A",
    reference_cal_factor_percent=98.0,
    points=((1e5, 97.6), (4.2e9, 87.0)),
)
NEW = CorrectionTable(
    name="CUSTOM_0",
    reference_cal_factor_percent=97.0,
    points=((2e5, 99.5), (6e5, 97.4)),
)


OFFSETS = CorrectionTable(
    name="CUSTOM_A",
    reference_cal_factor_percent=None,
    points=((1e6, 10.0), (1e8, 11.5)),
)


def opened(resource: FakeE4418B) -> HPE4418B:
    meter = HPE4418B(FakeManager(resource), RESOURCE).open()
    resource.written.clear()
    return meter


def commands(resource: FakeE4418B) -> list[str]:
    """What was written that is not a query."""
    return [m for m in resource.written if not m.endswith("?") and m != "*CLS"]


def test_the_catalog_is_each_table_s_name_and_size() -> None:
    meter = opened(FakeE4418B())
    assert [(entry.name, entry.size_bytes) for entry in meter.tables()] == [
        ("DEFAULT", 8),
        ("HP8482A", 20),
        ("CUSTOM_0", 8),
        ("CUSTOM_A", 8),
        ("OFFSETS", 14),
    ]


@pytest.mark.parametrize("answer", ["", "1178", '1,2,"A,TABL"', '1,2,"A,TABL,x"'])
def test_a_catalog_not_of_the_form_raises(
    monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    resource = FakeE4418B()
    monkeypatch.setattr(resource, "_table_answer", lambda query: answer)
    with pytest.raises(ValueError, match="answered"):
        opened(resource).tables()


def test_a_sensor_table_is_read() -> None:
    resource = FakeE4418B()
    assert opened(resource).read_table("HP8482A") == HELD
    assert commands(resource) == ['MEM:TABL:SEL "HP8482A"']


def test_a_table_with_no_cal_factors_is_none() -> None:
    resource = FakeE4418B()
    resource.tables["CUT_SHORT"] = (["1000"], [])
    meter = opened(resource)
    assert meter.read_table("CUSTOM_0") is None
    assert meter.read_table("CUT_SHORT") is None


def test_a_table_of_a_reference_cal_factor_alone_has_no_points() -> None:
    table = opened(FakeE4418B()).read_table("DEFAULT")
    assert table is not None
    assert (table.reference_cal_factor_percent, table.points) == (100.0, ())


def test_a_table_of_neither_kind_or_not_there_is_not_read() -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    resource.tables["MIXED"] = (["1000"], ["98", "97", "96"])
    with pytest.raises(ValueError, match="1 frequencies and 3 factors: neither"):
        meter.read_table("MIXED")
    resource.written.clear()
    with pytest.raises(ValueError, match="no table 'NONE'; it has DEFAULT, HP8482A"):
        meter.read_table("NONE")
    assert commands(resource) == []


def test_a_sensor_table_is_cleared_then_written() -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    meter.write_table(NEW)
    assert commands(resource) == [
        'MEM:TABL:SEL "CUSTOM_0"',
        "MEM:CLE:TABL",
        "MEM:TABL:FREQ 200000.0,600000.0",
        "MEM:TABL:GAIN 97.0,99.5,97.4",
    ]
    assert meter.read_table("CUSTOM_0") == NEW


def test_a_write_stops_at_the_first_command_refused() -> None:
    resource = FakeE4418B()
    resource.refused.add("MEM:TABL:FREQ")
    meter = opened(resource)
    with pytest.raises(ScpiError):
        meter.write_table(NEW)
    assert commands(resource)[-1].startswith("MEM:TABL:FREQ")
    assert meter.read_table("CUSTOM_0") is None


def test_a_table_not_there_is_not_written() -> None:
    resource = FakeE4418B()
    with pytest.raises(ValueError, match="no table 'NONE'"):
        opened(resource).write_table(replace(NEW, name="NONE"))
    assert commands(resource) == []


def ramp(count: int) -> tuple[tuple[float, float], ...]:
    return tuple((1e3 * (i + 1), 100.0) for i in range(count))


@pytest.mark.parametrize(
    ("table", "said"),
    [
        (replace(NEW, name=""), "table name"),
        (replace(NEW, name="A234567890123"), "table name"),
        (replace(NEW, name="A-1"), "table name"),
        (replace(NEW, name="A\n"), "table name"),
        (replace(NEW, name="CUSTOM_A"), "CUSTOM_A is not a sensor table's name"),
        (replace(OFFSETS, name="HP8482A"), "HP8482A is not an offset table's name"),
        (replace(OFFSETS, points=((1e6, 0.5),)), "offset 0.5 %"),
        (replace(NEW, points=()), "0 points"),
        (replace(NEW, points=ramp(MAX_TABLE_POINTS + 1)), "81 points"),
        (replace(NEW, reference_cal_factor_percent=0.9), "reference cal factor 0.9 %"),
        (replace(NEW, points=((1e6, 150.1),)), "cal factor 150.1 %"),
        (replace(NEW, points=((1e6, float("nan")),)), "cal factor nan %"),
        (replace(NEW, points=((999.0, 98.0),)), "frequency 999.0 Hz"),
        (replace(NEW, points=((1e12, 98.0),)), "frequency 1000000000000.0 Hz"),
        (replace(NEW, points=((1500.0, 98.0),)), "1500 Hz: not a whole kHz"),
        (replace(NEW, points=((2e6, 98.0), (1e6, 98.0))), "not ascending"),
        (replace(NEW, points=((1e6, 98.0), (1e6, 97.0))), "not ascending"),
    ],
)
def test_a_table_the_meter_would_not_hold_is_refused_before_sending(
    table: CorrectionTable, said: str
) -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    with pytest.raises(ValueError, match=said):
        meter.write_table(table)
    assert resource.written == []


def test_the_longest_name_and_most_points_are_taken() -> None:
    check_table(replace(NEW, name="Abc_56789012", points=ramp(MAX_TABLE_POINTS)))


@pytest.mark.parametrize(
    "path", sorted((RF_SENSORS / "sensors").glob("*.toml")), ids=lambda path: path.stem
)
def test_every_sensor_file_makes_a_table_the_meter_holds(path: Path) -> None:
    sensor = load_sensor(path)
    if sensor.ref_cf_percent is None:
        pytest.skip("no REF CF")
    check_table(from_sensor(sensor, name="CUSTOM_0"))


def test_a_table_is_renamed() -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    meter.rename_table("CUSTOM_0", "A12432")
    assert resource.written == ['MEM:TABL:MOVE "CUSTOM_0","A12432"', ERRORS]
    with pytest.raises(ScpiError, match="File name error"):
        meter.rename_table("A12432", "DEFAULT")
    with pytest.raises(ValueError, match="table name"):
        meter.rename_table("A12432", "A 12432")


def test_a_table_is_selected_and_turned_on_and_off() -> None:
    meter = opened(FakeE4418B())
    assert (meter.selected_sensor_table(), meter.sensor_table_on()) == (None, False)
    with pytest.raises(ScpiError, match="Settings conflict"):
        meter.set_sensor_table_on(True)
    with pytest.raises(ScpiError, match="Lists not same length"):
        meter.select_sensor_table("CUSTOM_0")
    with pytest.raises(ScpiError, match="File name not found"):
        meter.select_sensor_table("OFFSETS")
    meter.select_sensor_table("HP8482A")
    assert meter.selected_sensor_table() == "HP8482A"
    assert meter.corrections().described() == []
    meter.set_sensor_table_on(True)
    assert meter.corrections().described() == [
        "the sensor calibration table HP8482A is on",
        "the cal factor is 97.5%, not 100%",
    ]
    assert (meter.reference_cal_factor(), meter.cal_factor()) == (98.0, 97.5)
    meter.set_sensor_table_on(False)
    assert (meter.reference_cal_factor(), meter.cal_factor()) == (100.0, 97.5)
    assert meter.corrections().described() == ["the cal factor is 97.5%, not 100%"]
    meter.set_cal_factor(100)
    assert meter.corrections().described() == []


def run(monkeypatch: pytest.MonkeyPatch, resource: FakeE4418B, *argv: str) -> None:
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_e4418b.main(list(argv)) == 0


def load(monkeypatch: pytest.MonkeyPatch, resource: FakeE4418B, *argv: str) -> None:
    run(monkeypatch, resource, "table-load", str(SENSOR), *argv)


def test_cli_loads_a_sensor_s_label_after_saving_what_the_table_held(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = FakeE4418B()
    load(monkeypatch, resource, "HP8482A", "--out-dir", str(tmp_path))
    (path,) = tmp_path.iterdir()
    assert path.match("E4418B_*T*_table_HP8482A.json")
    text = path.read_text()
    saved = SavedTable.parse(text)
    assert (saved.table, saved.model, saved.firmware) == (HELD, "E4418B", "A1.07.00")
    assert "serial" not in text
    assert resource.tables["HP8482A"][1][0] == "98.0"
    assert len(resource.tables["HP8482A"][0]) == 12
    assert capsys.readouterr().out.splitlines() == [
        f"HP8482A held reference cal factor 98%, 2 points; saved to {path}",
        "HP8482A written: reference cal factor 98%, 12 points",
    ]


def test_cli_loads_an_empty_table_with_nothing_to_save(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    load(monkeypatch, FakeE4418B(), "CUSTOM_0", "--out-dir", str(tmp_path))
    assert list(tmp_path.iterdir()) == []
    assert capsys.readouterr().out.startswith("CUSTOM_0 was empty\n")


def test_cli_leaves_alone_a_table_that_holds_the_same(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = FakeE4418B()
    load(monkeypatch, resource, "CUSTOM_0", "--out-dir", str(tmp_path))
    capsys.readouterr()
    resource.written.clear()
    load(monkeypatch, resource, "CUSTOM_0", "--out-dir", str(tmp_path))
    assert capsys.readouterr().out == "CUSTOM_0: the same; left alone\n"
    assert set(commands(resource)) == {'MEM:TABL:SEL "CUSTOM_0"'}
    assert list(tmp_path.iterdir()) == []


def test_cli_loads_a_sensor_to_its_own_table(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = FakeE4418B()
    out_dir = ["--out-dir", str(tmp_path)]
    load(monkeypatch, resource, *out_dir)
    assert "CUSTOM_0" not in resource.tables
    assert len(resource.tables["8482A_12432"][0]) == 12
    assert capsys.readouterr().out.startswith("CUSTOM_0 renamed 8482A_12432\n")
    # Once there it is updated, what it held saved.
    resource.tables["8482A_12432"] = (["1000"], ["90", "91"])
    load(monkeypatch, resource, *out_dir)
    assert len(resource.tables["8482A_12432"][0]) == 12
    assert len(list(tmp_path.iterdir())) == 1


def test_cli_loads_no_sensor_with_no_empty_custom_table(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = FakeE4418B()
    resource.tables["CUSTOM_0"] = (["1000"], ["90", "91"])
    # Empty, but a standard table's name is not taken.
    resource.tables["HP8482A"] = ([], [])
    before = dict(resource.tables)
    with pytest.raises(ValueError, match="standard ones it has CUSTOM_0, CUSTOM_A"):
        load(monkeypatch, resource, "--out-dir", str(tmp_path))
    assert resource.tables == before


def test_a_sensor_s_table_name_has_to_fit() -> None:
    sensor = load_sensor(SENSOR)
    assert sensor_table_name(sensor) == "8482A_12432"
    with pytest.raises(ValueError, match="not 1 to 12"):
        sensor_table_name(replace(sensor, model="N8481AH"))


def test_cli_writes_no_table_it_could_not_save_first(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = FakeE4418B()
    before = dict(resource.tables)
    with pytest.raises(FileNotFoundError):
        load(monkeypatch, resource, "HP8482A", "--out-dir", str(tmp_path / "none"))
    with pytest.raises(ValueError, match="OFFSETS is an offset table, not a sensor"):
        load(monkeypatch, resource, "OFFSETS", "--out-dir", str(tmp_path))
    assert resource.tables == before


def test_cli_refuses_an_offset_table_s_name_before_saving(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = FakeE4418B()
    resource.tables["CUSTOM_A"] = ([], ["100"])
    with pytest.raises(ValueError, match="not a sensor table's name"):
        load(monkeypatch, resource, "CUSTOM_A", "--out-dir", str(tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_cli_saves_a_table_and_restores_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource, file = FakeE4418B(), tmp_path / "table.json"
    out_dir = ["--out-dir", str(tmp_path)]
    run(monkeypatch, resource, "table-save", "HP8482A", str(file))
    with pytest.raises(FileExistsError):
        run(monkeypatch, resource, "table-save", "HP8482A", str(file))
    to_another = [*out_dir, "--name", "CUSTOM_0"]
    run(monkeypatch, resource, "table-restore", str(file), *to_another)
    assert opened(resource).read_table("CUSTOM_0") == replace(HELD, name="CUSTOM_0")
    resource.tables["HP8482A"] = (["1000"], ["90", "91"])
    run(monkeypatch, resource, "table-restore", str(file), *out_dir)
    assert opened(resource).read_table("HP8482A") == HELD


def test_cli_saves_no_empty_table_and_restores_no_other_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "table.json"
    with pytest.raises(ValueError, match="CUSTOM_0 is empty"):
        run(monkeypatch, FakeE4418B(), "table-save", "CUSTOM_0", str(file))
    assert not file.exists()
    file.write_text("{}")
    with pytest.raises(ValueError, match="not a table's file"):
        run(monkeypatch, FakeE4418B(), "table-restore", str(file))


def test_cli_warns_of_a_label_not_fully_legible(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(
        'model = "8482A"\nserial = "1"\nmin_dBm = -30\nmax_dBm = 20\n'
        "levels_dBm = []\n[factory]\nref_cf_percent = 98\n"
        'points = [{ mhz = 50, cf_percent = 98, cf_confidence = "inferred" }]\n'
    )
    run(monkeypatch, FakeE4418B(), "table-load", str(sensor), "CUSTOM_0")
    assert "the CF% at 50 MHz is not fully legible" in capsys.readouterr().err


def test_cli_prints_and_uses_tables(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeE4418B()
    run(monkeypatch, resource, "tables")
    run(monkeypatch, resource, "table-print", "HP8482A")
    run(monkeypatch, resource, "table-print", "CUSTOM_0")
    assert capsys.readouterr().out.splitlines() == [
        "DEFAULT: 8 bytes",
        "HP8482A: 20 bytes",
        "CUSTOM_0: 8 bytes",
        "CUSTOM_A: 8 bytes",
        "OFFSETS: 14 bytes",
        "HP8482A: reference cal factor 98%, 2 points",
        "0.1 MHz: 97.6%",
        "4200 MHz: 87%",
        "CUSTOM_0: empty",
    ]
    run(monkeypatch, resource, "table-rename", "HP8482A", "A12432")
    run(monkeypatch, resource, "table-select", "A12432")
    run(monkeypatch, resource, "table-use", "on")
    run(monkeypatch, resource, "status")
    assert "sensor table: A12432, on\n" in capsys.readouterr().out
    run(monkeypatch, resource, "table-use", "off")
    assert resource.answers["SENS1:CORR:CSET1:STAT?"] == "0"


def test_an_offset_table_is_written_with_no_reference_factor_and_read() -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    meter.write_table(OFFSETS)
    assert commands(resource)[2:] == [
        "MEM:TABL:FREQ 1000000.0,100000000.0",
        "MEM:TABL:GAIN 10.0,11.5",
    ]
    assert meter.read_table("CUSTOM_A") == OFFSETS


def test_an_offset_table_is_selected_and_turned_on_and_off() -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    assert (meter.selected_offset_table(), meter.offset_table_on()) == (None, False)
    with pytest.raises(ScpiError, match="Settings conflict"):
        meter.set_offset_table_on(True)
    with pytest.raises(ScpiError, match="File name not found"):
        meter.select_offset_table("HP8482A")
    meter.select_offset_table("CUSTOM_A")
    meter.select_offset_table("OFFSETS")
    assert meter.selected_offset_table() == "OFFSETS"
    assert meter.corrections().described() == []
    meter.set_offset_table_on(True)
    resource.answers["SENS1:CORR:GAIN4?"] = "+9.90000000E+001"
    assert meter.table_offset_percent() == 99.0
    assert meter.corrections().described() == [
        "the frequency dependent offset table OFFSETS is on"
    ]
    meter.set_offset_table_on(False)
    assert meter.corrections().described() == []


def test_setting_the_channel_gain_turns_it_on() -> None:
    meter = opened(FakeE4418B())
    assert (meter.channel_gain_dB(), meter.channel_gain_on()) == (0.0, False)
    meter.set_channel_gain_dB(-10.0)
    assert (meter.channel_gain_dB(), meter.channel_gain_on()) == (-10.0, True)
    assert meter.corrections().described() == ["a channel offset of -10 dB is on"]
    meter.set_channel_gain_on(False)
    assert meter.corrections().described() == []


def test_a_table_is_cleared_but_not_a_saved_state() -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    meter.clear_table("HP8482A")
    assert commands(resource) == ['MEM:CLE "HP8482A"']
    assert meter.read_table("HP8482A") is None
    resource.written.clear()
    with pytest.raises(ValueError, match="no table 'State1'"):
        meter.clear_table("State1")
    assert commands(resource) == []


def test_cli_loads_offsets_after_saving_what_the_table_held(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource, file = FakeE4418B(), tmp_path / "offsets.csv"
    file.write_text("# a pad\nfrequency_hz,percent\n1e6,10\n1e8,11.5\n")
    out_dir = tmp_path / "saved"
    out_dir.mkdir()
    verb = ["offset-table-load", str(file)]
    run(monkeypatch, resource, *verb, "OFFSETS", "--out-dir", str(out_dir))
    assert opened(resource).read_table("OFFSETS") == replace(OFFSETS, name="OFFSETS")
    (path,) = out_dir.iterdir()
    held = SavedTable.parse(path.read_text()).table
    assert (held.reference_cal_factor_percent, held.points) == (None, ((1e6, 99.0),))
    assert "OFFSETS written: offsets, 2 points\n" in capsys.readouterr().out
    run(monkeypatch, resource, "table-restore", str(path), "--out-dir", str(tmp_path))
    assert opened(resource).read_table("OFFSETS") == held

    resource.tables["RENAMED"] = (["1000"], ["90", "91"])
    with pytest.raises(ValueError, match="RENAMED is a sensor table, not an offset"):
        run(monkeypatch, resource, *verb, "RENAMED", "--out-dir", str(out_dir))
    assert list(out_dir.iterdir()) == [path]


def test_cli_clears_a_table_only_once_it_is_saved(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = FakeE4418B()
    clear = ["table-clear", "HP8482A", "--out-dir"]
    with pytest.raises(FileNotFoundError):
        run(monkeypatch, resource, *clear, str(tmp_path / "none"))
    assert opened(resource).read_table("HP8482A") == HELD
    run(monkeypatch, resource, *clear, str(tmp_path))
    (path,) = tmp_path.iterdir()
    assert SavedTable.parse(path.read_text()).table == HELD
    assert opened(resource).read_table("HP8482A") is None


def test_cli_uses_an_offset_table(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeE4418B()
    run(monkeypatch, resource, "offset-table-select", "OFFSETS")
    run(monkeypatch, resource, "offset-table-use", "on")
    resource.answers["SENS1:CORR:GAIN4?"] = "+9.90000000E+001"
    run(monkeypatch, resource, "status")
    out = capsys.readouterr().out
    assert "offset table: OFFSETS, on\noffset by the table: 99%\n" in out
    run(monkeypatch, resource, "offset-table-use", "off")
    assert resource.answers["SENS1:CORR:CSET2:STAT?"] == "0"


def dumped(
    monkeypatch: pytest.MonkeyPatch, resource: FakeE4418B, directory: Path
) -> list[str]:
    """The table files of a dump."""
    run(monkeypatch, resource, "dump-cal", str(directory))
    return [str(path) for path in sorted(directory.glob("*_table_*.json"))]


def test_cli_dumps_every_table_that_holds_factors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = FakeE4418B()
    files = [Path(file) for file in dumped(monkeypatch, resource, tmp_path)]
    assert [file.name.split("_table_")[1] for file in files] == [
        "DEFAULT.json",
        "HP8482A.json",
        "OFFSETS.json",
    ]
    assert SavedTable.parse(files[1].read_text()).table == HELD
    (summary,) = tmp_path.glob("E4418B_SN0_*_calibration.txt")
    text = summary.read_text()
    assert "options: none (SERV:OPT?)" in text
    assert "processor board version: C (SERV:VERS:PROC?)" in text
    assert f"HP8482A: reference cal factor 98%, 2 points; {files[1].name}" in text
    assert {command.split(" ")[0] for command in commands(resource)} == {"MEM:TABL:SEL"}


def test_cli_dumps_nothing_over_a_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    files = dumped(monkeypatch, FakeE4418B(), tmp_path)
    Path(files[0]).unlink()
    before = sorted(tmp_path.iterdir())
    with pytest.raises(FileExistsError, match="nothing written"):
        run(monkeypatch, FakeE4418B(), "dump-cal", str(tmp_path))
    assert sorted(tmp_path.iterdir()) == before


def restore(
    monkeypatch: pytest.MonkeyPatch,
    resource: FakeE4418B,
    files: list[str],
    out_dir: Path,
) -> None:
    out_dir.mkdir()
    run(monkeypatch, resource, "restore-tables", *files, "--out-dir", str(out_dir))


def test_cli_restores_only_the_tables_that_differ(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = FakeE4418B()
    files = dumped(monkeypatch, resource, tmp_path)
    resource.tables["HP8482A"] = (["1000"], ["90", "91"])
    capsys.readouterr()
    restore(monkeypatch, resource, files, tmp_path / "held")
    assert opened(resource).read_table("HP8482A") == HELD
    (saved,) = (tmp_path / "held").iterdir()
    assert SavedTable.parse(saved.read_text()).table.points == ((1000.0, 91.0),)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "DEFAULT: the same; left alone"
    assert lines[-1] == "OFFSETS: the same; left alone"


def test_cli_restores_renamed_tables_to_empty_ones_of_their_kind(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = FakeE4418B()
    resource.tables["8482A_12432"] = (["100000"], ["98", "97.5"])
    files = dumped(monkeypatch, resource, tmp_path)
    # As with the battery failed: the names as shipped, the tables empty.
    del resource.tables["8482A_12432"], resource.tables["OFFSETS"]
    restore(monkeypatch, resource, files, tmp_path / "held")
    meter = opened(resource)
    table = meter.read_table("8482A_12432")
    assert table is not None
    assert (table.reference_cal_factor_percent, table.points) == (98.0, ((1e5, 97.5),))
    offsets = meter.read_table("OFFSETS")
    assert offsets is not None
    assert offsets.reference_cal_factor_percent is None
    assert not {"CUSTOM_0", "CUSTOM_A"} & set(resource.tables)


def test_cli_restores_nothing_if_not_all_can_be(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = FakeE4418B()
    files = dumped(monkeypatch, resource, tmp_path)
    resource.tables["HP8482A"] = (["1000"], ["90", "91"])
    del resource.tables["OFFSETS"]
    resource.tables["CUSTOM_A"] = (["1000"], ["50"])
    before = dict(resource.tables)
    with pytest.raises(ValueError, match="OFFSETS is not in the meter"):
        restore(monkeypatch, resource, files, tmp_path / "held")
    with pytest.raises(ValueError, match="more than one of HP8482A"):
        restore(monkeypatch, resource, [files[1], files[1]], tmp_path / "again")
    assert resource.tables == before
    assert list((tmp_path / "held").iterdir()) == []
