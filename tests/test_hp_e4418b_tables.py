"""The E4418B's sensor calibration tables, and the verbs on them."""

from dataclasses import replace
from pathlib import Path

import pytest
import pyvisa
from fake_hp_e4418b import FakeE4418B
from fake_scpi import FakeManager

from ee_instruments import hp_e4418b
from ee_instruments.hp_e4418b import (
    HPE4418B,
    MAX_TABLE_POINTS,
    check_sensor_table,
)
from ee_instruments.power_meter import CorrectionOn
from ee_instruments.rf_sensor import RF_SENSORS, load_sensor
from ee_instruments.scpi import ScpiError
from ee_instruments.sensor_table import SavedTable, SensorTable, from_sensor

# The command's instrument is at the example settings' resource.
pytestmark = pytest.mark.usefixtures("site_settings")

RESOURCE = "TCPIP::gateway::gpib0,13::INSTR"
ERRORS = "SYST:ERR?"
SENSOR = RF_SENSORS / "sensors" / "8482A_SN2652A12432.toml"
# What the fake holds.
HELD = SensorTable(
    name="HP8482A",
    reference_cal_factor_percent=98.0,
    points=((1e5, 97.6), (4.2e9, 87.0)),
)
NEW = SensorTable(
    name="CUSTOM_0",
    reference_cal_factor_percent=97.0,
    points=((2e5, 99.5), (6e5, 97.4)),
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
    assert opened(resource).read_sensor_table("HP8482A") == HELD
    assert commands(resource) == ['MEM:TABL:SEL "HP8482A"']


def test_a_table_with_no_cal_factors_is_none() -> None:
    resource = FakeE4418B()
    resource.tables["CUT_SHORT"] = (["1000"], [])
    meter = opened(resource)
    assert meter.read_sensor_table("CUSTOM_0") is None
    assert meter.read_sensor_table("CUT_SHORT") is None


def test_a_table_of_a_reference_cal_factor_alone_has_no_points() -> None:
    table = opened(FakeE4418B()).read_sensor_table("DEFAULT")
    assert table is not None
    assert (table.reference_cal_factor_percent, table.points) == (100.0, ())


def test_a_table_that_is_not_a_sensor_s_or_not_there_is_not_read() -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    with pytest.raises(ValueError, match="OFFSETS is not a sensor table"):
        meter.read_sensor_table("OFFSETS")
    resource.written.clear()
    with pytest.raises(ValueError, match="no table 'NONE'; it has DEFAULT, HP8482A"):
        meter.read_sensor_table("NONE")
    assert commands(resource) == []


def test_a_sensor_table_is_cleared_then_written() -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    meter.write_sensor_table(NEW)
    assert commands(resource) == [
        'MEM:TABL:SEL "CUSTOM_0"',
        "MEM:CLE:TABL",
        "MEM:TABL:FREQ 200000.0,600000.0",
        "MEM:TABL:GAIN 97.0,99.5,97.4",
    ]
    assert meter.read_sensor_table("CUSTOM_0") == NEW


def test_a_write_stops_at_the_first_command_refused() -> None:
    resource = FakeE4418B()
    resource.refused.add("MEM:TABL:FREQ")
    meter = opened(resource)
    with pytest.raises(ScpiError):
        meter.write_sensor_table(NEW)
    assert commands(resource)[-1].startswith("MEM:TABL:FREQ")
    assert meter.read_sensor_table("CUSTOM_0") is None


def test_a_table_not_there_is_not_written() -> None:
    resource = FakeE4418B()
    with pytest.raises(ValueError, match="no table 'NONE'"):
        opened(resource).write_sensor_table(replace(NEW, name="NONE"))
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
        (replace(NEW, name="CUSTOM_A"), "an offset table's name"),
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
    table: SensorTable, said: str
) -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    with pytest.raises(ValueError, match=said):
        meter.write_sensor_table(table)
    assert resource.written == []


def test_the_longest_name_and_most_points_are_taken() -> None:
    check_sensor_table(replace(NEW, name="Abc_56789012", points=ramp(MAX_TABLE_POINTS)))


@pytest.mark.parametrize(
    "path", sorted((RF_SENSORS / "sensors").glob("*.toml")), ids=lambda path: path.stem
)
def test_every_sensor_file_makes_a_table_the_meter_holds(path: Path) -> None:
    sensor = load_sensor(path)
    if sensor.ref_cf_percent is None:
        pytest.skip("no REF CF")
    check_sensor_table(from_sensor(sensor, name="CUSTOM_0"))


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
    with pytest.raises(ScpiError, match="Lists not the same length"):
        meter.select_sensor_table("OFFSETS")
    meter.select_sensor_table("HP8482A")
    assert meter.selected_sensor_table() == "HP8482A"
    meter.check_uncorrected()
    meter.set_sensor_table_on(True)
    with pytest.raises(CorrectionOn, match="a sensor calibration table is on"):
        meter.check_uncorrected()
    meter.set_sensor_table_on(False)
    meter.check_uncorrected()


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


def test_cli_writes_no_table_it_could_not_save_first(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = FakeE4418B()
    before = dict(resource.tables)
    with pytest.raises(FileNotFoundError):
        load(monkeypatch, resource, "HP8482A", "--out-dir", str(tmp_path / "none"))
    with pytest.raises(ValueError, match="not a sensor table"):
        load(monkeypatch, resource, "OFFSETS", "--out-dir", str(tmp_path))
    assert resource.tables == before


def test_cli_refuses_an_offset_table_s_name_before_saving(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = FakeE4418B()
    resource.tables["CUSTOM_A"] = ([], ["100"])
    with pytest.raises(ValueError, match="an offset table's name"):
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
    assert opened(resource).read_sensor_table("CUSTOM_0") == replace(
        HELD, name="CUSTOM_0"
    )
    resource.tables["HP8482A"] = (["1000"], ["90", "91"])
    run(monkeypatch, resource, "table-restore", str(file), *out_dir)
    assert opened(resource).read_sensor_table("HP8482A") == HELD


def test_cli_saves_no_empty_table_and_restores_no_other_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "table.json"
    with pytest.raises(ValueError, match="CUSTOM_0 is empty"):
        run(monkeypatch, FakeE4418B(), "table-save", "CUSTOM_0", str(file))
    assert not file.exists()
    file.write_text("{}")
    with pytest.raises(ValueError, match="not a sensor table's file"):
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
