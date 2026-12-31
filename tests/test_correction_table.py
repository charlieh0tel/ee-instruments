import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ee_instruments.checkout import RF_SENSORS
from ee_instruments.correction_table import (
    CorrectionTable,
    SavedTable,
    from_sensor,
    parse_offsets,
)
from ee_instruments.rf_sensor import load_sensor

TABLE = CorrectionTable(
    name="HP8482A",
    reference_cal_factor_percent=98.0,
    points=((1e5, 97.6), (4.2e9, 87.0)),
)
SAVED = SavedTable(
    table=TABLE,
    model="E4418B",
    firmware="A1.07.00",
    when=datetime(2026, 12, 24, tzinfo=UTC),
)


def test_a_file_reads_back_as_it_was() -> None:
    assert SavedTable.parse(SAVED.json()) == SAVED
    assert "  [100000.0, 97.6],\n  [4200000000.0, 87.0]\n" in SAVED.json()


def test_an_offset_table_s_file_has_no_reference_cal_factor() -> None:
    offsets = replace(TABLE, reference_cal_factor_percent=None)
    saved = replace(SAVED, table=offsets)
    assert '"reference_cal_factor_percent": null' in saved.json()
    assert SavedTable.parse(saved.json()) == saved
    file = json.loads(saved.json())
    del file["reference_cal_factor_percent"]
    with pytest.raises(ValueError, match="reference_cal_factor_percent is missing"):
        SavedTable.parse(json.dumps(file))


def test_offsets_are_read_from_csv() -> None:
    table = parse_offsets("# pad\nfrequency_hz,percent\n1e6,10\n", name="PAD")
    assert (table.name, table.points) == ("PAD", ((1e6, 10.0),))
    assert table.reference_cal_factor_percent is None


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("", "not a table of offsets"),
        ("frequency_hz,ratio_dB\n1e6,-10\n", "not a table of offsets"),
        ("frequency_hz,percent\n1e6,10\n2e6\n", "point 1"),
        ("frequency_hz,percent\n1e6,x\n", "point 0"),
    ],
)
def test_csv_not_of_offsets_is_refused(text: str, said: str) -> None:
    with pytest.raises(ValueError, match=said):
        parse_offsets(text, name="PAD")


@pytest.mark.parametrize(
    ("key", "value", "said"),
    [
        ("version", 2, "version 2"),
        ("name", None, "name is not a string"),
        ("reference_cal_factor_percent", "98", "is not a number"),
        ("points", {}, "points is not a list"),
        ("points", [[1e5]], "point 0 is not a pair"),
        ("points", [[1e5, 98], [2e5, None]], "point 1 is not a number"),
        ("date", "2026-12-24", "no offset from UTC"),
    ],
)
def test_a_field_not_of_the_form_is_refused(key: str, value: object, said: str) -> None:
    file = json.loads(SAVED.json())
    file[key] = value
    with pytest.raises(ValueError, match=said):
        SavedTable.parse(json.dumps(file))


def sensor_file(name: str) -> Path:
    return RF_SENSORS / "sensors" / f"{name}.toml"


def test_a_sensor_file_s_label_is_a_table() -> None:
    table = from_sensor(load_sensor(sensor_file("8482A_SN2652A12432")), name="A12432")
    assert (table.name, table.reference_cal_factor_percent) == ("A12432", 98.0)
    assert len(table.points) == 12
    assert (table.points[0], table.points[-1]) == ((1e5, 97.8), (4.2e9, 86.6))


def test_a_sensor_with_no_ref_cf_has_no_table() -> None:
    sensor = load_sensor(sensor_file("8482A_SN2652A12432"))
    sensor.ref_cf_percent = None
    with pytest.raises(ValueError, match="REF CF is not known"):
        from_sensor(sensor, name="A")
