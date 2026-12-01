import math
import tomllib
from pathlib import Path

import pytest

from ee_instruments import cal_rf_sensor
from ee_instruments.cal_rf_sensor import (
    PAD_TOLERANCE_DB,
    REFERENCE_TOLERANCE_DB,
    SensorInfo,
    corrected_dBm,
    expected_reference_dBm,
    load_sensor,
    reference_tolerance_dB,
    reference_warning,
    run_record,
    toml_text,
)


def test_a_100_percent_cal_factor_changes_nothing():
    assert corrected_dBm(-5.0, 100.0) == -5.0


@pytest.mark.parametrize("measured_dBm", [-30.0, -5.0, 0.0, 15.0, 30.0])
def test_the_correction_is_the_same_offset_at_every_level(measured_dBm):
    offset = corrected_dBm(measured_dBm, 97.3) - measured_dBm
    assert offset == pytest.approx(-10 * math.log10(0.973))


def test_a_low_cal_factor_reads_higher():
    # 2 GHz, 8481H 2703A13236: the meter read 14.99 dBm at +15 dBm set.
    assert corrected_dBm(14.99, 97.3) == pytest.approx(15.109, abs=0.001)


def sensor(ref_cf_percent=None, reference_pad_dB=0.0):
    return SensorInfo("8481H", "0", -10.0, 35.0, [], ref_cf_percent, reference_pad_dB)


def test_a_100_percent_ref_cf_reads_0_dbm():
    assert expected_reference_dBm(sensor(100.0)) == 0.0


def test_a_99_percent_ref_cf_reads_low():
    assert expected_reference_dBm(sensor(99.0)) == pytest.approx(-0.0436, abs=1e-4)


def test_a_pad_lowers_the_reading():
    assert expected_reference_dBm(sensor(100.0, 30.0)) == -30.0


def test_an_unknown_ref_cf_has_no_expected_reading():
    assert expected_reference_dBm(sensor()) is None
    assert "not known" in reference_warning(-0.04, None, REFERENCE_TOLERANCE_DB)


def test_a_reading_within_tolerance_passes():
    tolerance = REFERENCE_TOLERANCE_DB
    assert reference_warning(-0.04 + tolerance / 2, -0.04, tolerance) is None


def test_a_reading_outside_tolerance_warns():
    assert "CAL ADJ" in reference_warning(0.10, -0.04, REFERENCE_TOLERANCE_DB)


def test_a_pad_widens_the_tolerance_by_its_own():
    assert reference_tolerance_dB(sensor(100.0)) == REFERENCE_TOLERANCE_DB
    assert reference_tolerance_dB(sensor(97.0, 30.0)) == pytest.approx(
        REFERENCE_TOLERANCE_DB + PAD_TOLERANCE_DB
    )


SENSORS = Path(__file__).parent.parent / "sensors"
MEASUREMENTS = Path(__file__).parent.parent / "rf_sensor_measurements"
POINT = "{ mhz = 100, cf_percent = 99.3, rho = 0.012 }"


def sensor_file(tmp_path, point=POINT, top="", factory=""):
    path = tmp_path / "sensor.toml"
    path.write_text(
        f"""model = "8481H"
serial = "0"
min_dBm = -10
max_dBm = 35
levels_dBm = [0, 10]
{top}
[factory]
ref_cf_percent = 99
{factory}
points = [ {point} ]
"""
    )
    return path


@pytest.mark.parametrize("path", sorted(SENSORS.glob("*.toml")), ids=lambda p: p.stem)
def test_every_sensor_file_loads(path):
    sensor = load_sensor(path)
    assert path.stem == f"{sensor.model}_SN{sensor.serial}"
    assert sensor.cal_points and sensor.levels_dBm


def test_a_sensor_file():
    sensor = load_sensor(SENSORS / "8484A_SN2237A11252.toml")
    assert sensor.ref_cf_percent == 97
    assert sensor.reference_pad_dB == 30
    hz, cf, rho = sensor.cal_points[0]
    assert (hz, cf) == (50e6, 97.0)
    # The label gives no Rho.
    assert math.isnan(rho)


def test_a_point_in_mhz(tmp_path):
    assert load_sensor(sensor_file(tmp_path)).cal_points == [(100e6, 99.3, 0.012)]


def test_a_partial_value_needs_the_digits_read(tmp_path):
    point = '{ mhz = 100, cf_percent = 94.9, cf_confidence = "partial" }'
    with pytest.raises(ValueError, match="cf_legible"):
        load_sensor(sensor_file(tmp_path, point))
    point = point.replace(" }", ', cf_legible = "?4.9" }')
    assert load_sensor(sensor_file(tmp_path, point)).cal_points[0][1] == 94.9


def test_an_unknown_confidence_is_refused(tmp_path):
    point = '{ mhz = 100, cf_percent = 94.9, cf_confidence = "guess" }'
    with pytest.raises(ValueError, match="cf_confidence"):
        load_sensor(sensor_file(tmp_path, point))


@pytest.mark.parametrize(
    "where",
    [
        {"top": "modle = 1"},
        {"factory": "ref_cf = 99"},
        {"point": "{ mhz = 100, cf = 99.3 }"},
    ],
)
def test_a_misspelled_key_is_refused(tmp_path, where):
    with pytest.raises(ValueError, match="unknown keys|missing"):
        load_sensor(sensor_file(tmp_path, **where))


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
    sensor, name, siggen, notes = calls[0]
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
