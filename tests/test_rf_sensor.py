import math
import tomllib
from pathlib import Path

import pytest

from ee_instruments.rf_sensor import (
    PAD_TOLERANCE_DB,
    REFERENCE_TOLERANCE_DB,
    CalPoint,
    SensorInfo,
    corrected_dBm,
    expected_reference_dBm,
    load_sensor,
    reference_tolerance_dB,
    reference_warning,
)


def test_a_100_percent_cal_factor_changes_nothing() -> None:
    assert corrected_dBm(-5.0, 100.0) == -5.0


@pytest.mark.parametrize("measured_dBm", [-30.0, -5.0, 0.0, 15.0, 30.0])
def test_the_correction_is_the_same_offset_at_every_level(measured_dBm: float) -> None:
    offset = corrected_dBm(measured_dBm, 97.3) - measured_dBm
    assert offset == pytest.approx(-10 * math.log10(0.973))


def test_a_low_cal_factor_reads_higher() -> None:
    # 2 GHz, 8481H 2703A13236: the meter read 14.99 dBm at +15 dBm set.
    assert corrected_dBm(14.99, 97.3) == pytest.approx(15.109, abs=0.001)


def sensor(
    ref_cf_percent: float | None = None, reference_pad_dB: float = 0.0
) -> SensorInfo:
    return SensorInfo("8481H", "0", -10.0, 35.0, [], ref_cf_percent, reference_pad_dB)


def test_a_100_percent_ref_cf_reads_0_dbm() -> None:
    assert expected_reference_dBm(sensor(100.0)) == 0.0


def test_a_99_percent_ref_cf_reads_low() -> None:
    assert expected_reference_dBm(sensor(99.0)) == pytest.approx(-0.0436, abs=1e-4)


def test_a_pad_lowers_the_reading() -> None:
    assert expected_reference_dBm(sensor(100.0, 30.0)) == -30.0


def test_an_unknown_ref_cf_has_no_expected_reading() -> None:
    assert expected_reference_dBm(sensor()) is None
    warning = reference_warning(
        -0.04, None, REFERENCE_TOLERANCE_DB, adjustment="CAL ADJ"
    )
    assert warning is not None
    assert "not known" in warning


def test_a_reading_within_tolerance_passes() -> None:
    tolerance = REFERENCE_TOLERANCE_DB
    warning = reference_warning(
        -0.04 + tolerance / 2, -0.04, tolerance, adjustment="CAL ADJ"
    )
    assert warning is None


def test_a_reading_outside_tolerance_warns() -> None:
    warning = reference_warning(
        0.10, -0.04, REFERENCE_TOLERANCE_DB, adjustment="CAL ADJ"
    )
    assert warning is not None
    assert "check CAL ADJ" in warning


def test_a_pad_widens_the_tolerance_by_its_own() -> None:
    assert reference_tolerance_dB(sensor(100.0)) == REFERENCE_TOLERANCE_DB
    assert reference_tolerance_dB(sensor(97.0, 30.0)) == pytest.approx(
        REFERENCE_TOLERANCE_DB + PAD_TOLERANCE_DB
    )


SENSORS = Path(__file__).parent.parent / "rf_sensors" / "sensors"


POINT = "{ mhz = 100, cf_percent = 99.3, rho = 0.012 }"


def sensor_file(
    tmp_path: Path, point: str = POINT, top: str = "", factory: str = ""
) -> Path:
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
def test_every_sensor_file_loads(path: Path) -> None:
    sensor = load_sensor(path)
    assert path.stem == f"{sensor.model}_SN{sensor.serial}"
    assert sensor.cal_points and sensor.levels_dBm


def test_a_sensor_file() -> None:
    sensor = load_sensor(SENSORS / "8484A_SN2237A11252.toml")
    assert sensor.ref_cf_percent == 97
    assert sensor.reference_pad_dB == 30
    point = sensor.cal_points[0]
    assert (point.hz, point.cf_percent) == (50e6, 97.0)
    # The label gives no Rho.
    assert math.isnan(point.rho)


def test_a_point_in_mhz(tmp_path: Path) -> None:
    assert load_sensor(sensor_file(tmp_path)).cal_points == [
        CalPoint(100e6, 99.3, 0.012, "read")
    ]


def test_a_partial_value_needs_the_digits_read(tmp_path: Path) -> None:
    point = '{ mhz = 100, cf_percent = 94.9, cf_confidence = "partial" }'
    with pytest.raises(ValueError, match="cf_legible"):
        load_sensor(sensor_file(tmp_path, point))
    point = point.replace(" }", ', cf_legible = "?4.9" }')
    loaded = load_sensor(sensor_file(tmp_path, point)).cal_points[0]
    assert (loaded.cf_percent, loaded.cf_confidence) == (94.9, "partial")


@pytest.mark.parametrize(
    ("value", "match"),
    [
        ("nan", "cf_percent is not finite"),
        ("inf", "cf_percent is not finite"),
        ("0", "cf_percent is not above 0"),
        ("-97.0", "cf_percent is not above 0"),
        ('"97"', "cf_percent is not a number"),
        ("true", "cf_percent is not a number"),
    ],
)
def test_a_cal_factor_that_corrects_nothing_is_refused(
    tmp_path: Path, value: str, match: str
) -> None:
    point = f"{{ mhz = 100, cf_percent = {value} }}"
    with pytest.raises(ValueError, match=f"point 1: {match}"):
        load_sensor(sensor_file(tmp_path, point))


def test_a_whole_cal_factor_is_taken(tmp_path: Path) -> None:
    [point] = load_sensor(
        sensor_file(tmp_path, "{ mhz = 100, cf_percent = 97 }")
    ).cal_points
    assert point.cf_percent == 97.0


def test_an_unknown_confidence_is_refused(tmp_path: Path) -> None:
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
def test_a_misspelled_key_is_refused(tmp_path: Path, where: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="unknown keys|missing"):
        load_sensor(sensor_file(tmp_path, **where))


LABEL = SensorInfo(
    "8482A",
    "0",
    -30.0,
    20.0,
    [CalPoint(1000e6, 97.1, math.nan), CalPoint(2000e6, 96.0, math.nan, "partial")],
)


def test_the_cf_at_a_label_point_is_the_labels() -> None:
    assert LABEL.cf_at(1000e6) == 97.1
    assert LABEL.bracket(1000e6) == (LABEL.cal_points[0], LABEL.cal_points[0])


def test_the_cf_between_points_is_linear() -> None:
    assert LABEL.cf_at(1500e6) == pytest.approx(96.55)
    assert LABEL.bracket(1250e6) == tuple(LABEL.cal_points)


@pytest.mark.parametrize("hz", [999e6, 2001e6])
def test_no_cf_outside_the_label(hz: float) -> None:
    with pytest.raises(ValueError, match="outside the label"):
        LABEL.cf_at(hz)


@pytest.mark.parametrize("path", sorted(SENSORS.glob("*.toml")), ids=lambda p: p.stem)
def test_every_sensor_file_has_its_label_photo(path: Path) -> None:
    with path.open("rb") as file:
        photo = tomllib.load(file)["label_photo"]
    assert (path.parent / photo).is_file()
