import tomllib
from pathlib import Path

import pytest

from ee_instruments import cal_rf_sensor
from ee_instruments.cal_rf_sensor import run_record
from ee_instruments.rf_sensor import load_sensor, toml_text

SENSORS = Path(__file__).parent.parent / "rf_sensors" / "sensors"


MEASUREMENTS = Path(__file__).parent.parent / "rf_sensors" / "runs"


def test_a_run_record_is_toml():
    sensor = load_sensor(SENSORS / "8484A_SN2237A11252.toml")
    record = run_record(sensor, "8484A_SN2237A11252", "rssmb100a", -30.15, 'a "note"')
    parsed = tomllib.loads(toml_text(record))
    assert parsed == record
    assert parsed["expected_reference_dBm"] == pytest.approx(-30.132, abs=1e-3)
    assert parsed["reference_pad_dB"] == 30


def test_main_runs_the_sensor_file(monkeypatch):
    calls = []
    monkeypatch.setattr(cal_rf_sensor, "run", lambda *args: calls.append(args) or 0)
    path = SENSORS / "8482A_SN2652A12432.toml"
    argv = ["--sensor", str(path), "--siggen", "rssmb100a", "--notes", "direct"]
    assert cal_rf_sensor.main(argv) == 0
    sensor, name, siggen, notes, out_dir = calls[0]
    assert out_dir.parts[-2:] == ("rf_sensors", "runs")
    assert (sensor.model, name, siggen, notes) == (
        "8482A",
        "8482A_SN2652A12432",
        "rssmb100a",
        "direct",
    )


@pytest.mark.parametrize(
    "path", sorted(MEASUREMENTS.glob("*.toml")), ids=lambda p: p.stem
)
def test_every_run_record_names_a_sensor_file(path):
    with path.open("rb") as file:
        record = tomllib.load(file)
    assert (SENSORS / f"{record['sensor']}.toml").exists()
    assert path.with_suffix(".csv").exists()
