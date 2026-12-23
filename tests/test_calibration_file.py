import dataclasses
import json
from datetime import UTC, datetime
from typing import Any

import pytest

from ee_instruments import provenance
from ee_instruments.calibration_file import FORMAT, SavedCalibration
from ee_instruments.network_analyzer import Measurement, StimulusState, Sweep

# A one-port calibration of three points.
SAVED = SavedCalibration(
    identity="HEWLETT PACKARD,8753A,0,1.01",
    when=datetime(2026, 12, 3, 9, 30, tzinfo=UTC),
    type="s11-1-port",
    kit="n50",
    stimulus=StimulusState(
        sweep=Sweep.LINEAR,
        start=1e6,
        stop=2e6,
        points=3,
        power_dbm=0.0,
        if_bandwidth_hz=3000.0,
        sweep_time_s=0.1,
    ),
    arrays=(
        (0.5 - 0.25j, 0.25 + 0j, 0.125j),
        (1e-7 + 1j, -1 + 0j, 0j),
        (1 + 0j, 1 + 0j, 1 + 0j),
    ),
    measurement=Measurement.S11,
)


def test_a_file_says_what_it_is_and_holds_each_array_as_pairs() -> None:
    file = json.loads(SAVED.json())
    assert file == {
        "format": FORMAT,
        "version": 3,
        "revision": provenance.revision(),
        "identity": "HEWLETT PACKARD,8753A,0,1.01",
        "date": "2026-12-03T09:30:00+00:00",
        "type": "s11-1-port",
        "kit": "n50",
        "measurement": "S11",
        "standard": None,
        "fixture": None,
        "stimulus": {
            "sweep": "linear",
            "start": 1e6,
            "stop": 2e6,
            "points": 3,
            "power_dbm": 0.0,
            "if_bandwidth_hz": 3000.0,
            "sweep_time_s": 0.1,
        },
        "arrays": {
            "01": [[0.5, -0.25], [0.25, 0.0], [0.0, 0.125]],
            "02": [[1e-7, 1.0], [-1.0, 0.0], [0.0, 0.0]],
            "03": [[1.0, 0.0], [1.0, 0.0], [1.0, 0.0]],
        },
    }


def test_a_file_has_an_array_a_line_and_is_ascii() -> None:
    text = SAVED.json()
    assert text.isascii()
    assert text.endswith("}\n")
    assert sum(line.startswith('  "0') for line in text.splitlines()) == 3


@pytest.mark.parametrize(
    "changed",
    [
        {"arrays": ((complex("nan"), 0j, 0j), *SAVED.arrays[1:])},
        {"arrays": ((complex(0, float("inf")), 0j, 0j), *SAVED.arrays[1:])},
        {"stimulus": dataclasses.replace(SAVED.stimulus, power_dbm=float("nan"))},
    ],
)
def test_a_number_that_is_not_finite_is_not_written(changed: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="not JSON compliant"):
        dataclasses.replace(SAVED, **changed).json()


def test_a_file_reads_back_as_what_was_written() -> None:
    assert SavedCalibration.parse(SAVED.json()) == SAVED


def test_a_calibration_with_no_kit_reads_back() -> None:
    file = json.loads(SAVED.json())
    file["kit"] = None
    assert SavedCalibration.parse(json.dumps(file)).kit is None


def test_a_response_calibrations_standard_reads_back() -> None:
    saved = dataclasses.replace(
        SAVED, type="response", measurement=Measurement.S21, standard="thru"
    )
    assert SavedCalibration.parse(saved.json()) == saved


def test_a_fixture_reads_back() -> None:
    saved = dataclasses.replace(SAVED, fixture="0001")
    assert SavedCalibration.parse(saved.json()) == saved


def changed(path: tuple[str, ...], value: Any) -> str:
    """SAVED's file with one value changed, or removed if `value` is
    None."""
    file = json.loads(SAVED.json())
    table = file
    for key in path[:-1]:
        table = table[key]
    if value is None:
        del table[path[-1]]
    else:
        table[path[-1]] = value
    return json.dumps(file)


@pytest.mark.parametrize(
    ("path", "value", "match"),
    [
        (("format",), "something else", "not a file of the format"),
        (("format",), None, "not a file of the format"),
        (("version",), 2, "version 2: not 3"),
        (("version",), 4, "version 4: not 3"),
        (("version",), True, "version True: not 3"),
        (("measurement",), None, "measurement is not a string"),
        (("measurement",), 21, "measurement is not a string"),
        (("measurement",), "S31", "measurement: 'S31' is not a valid Measurement"),
        (("standard",), None, "standard is missing"),
        (("standard",), 1, "standard is not a string or null"),
        (("fixture",), None, "fixture is missing"),
        (("fixture",), 1, "fixture is not a string or null"),
        (("identity",), 8753, "identity is not a string"),
        (("date",), "yesterday", "date: "),
        (("date",), None, "date is not a string"),
        (("type",), None, "type is not a string"),
        (("kit",), 50, "kit is not a string or null"),
        (("stimulus",), [], "stimulus is not an object"),
        (("stimulus", "sweep"), "sideways", "stimulus: "),
        (("stimulus", "points"), 3.0, "stimulus: points is not a whole number"),
        (("stimulus", "points"), True, "stimulus: points is not a whole number"),
        (("stimulus", "start"), None, "stimulus: start is not a number"),
        (("stimulus", "stop"), "2e6", "stimulus: stop is not a number"),
        (("stimulus", "power_dbm"), float("inf"), "power_dbm is not finite"),
        (("arrays",), [], "arrays is not an object"),
        (("arrays", "02"), None, "not \\['01', '02'\\]"),
        (("arrays", "01"), 1, "array 01 is not a list"),
        (("arrays", "01"), [[1.0]], "array 01, point 0 is not a pair"),
        (("arrays", "01"), [1.0, 2.0], "array 01, point 0 is not a pair"),
        (("arrays", "03"), [[0, 0], [0, "1"]], "array 03, point 1 is not a number"),
        (("arrays", "03"), [[float("nan"), 0]], "array 03, point 0 is not finite"),
    ],
)
def test_a_file_not_of_the_form_raises(
    path: tuple[str, ...], value: Any, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        SavedCalibration.parse(changed(path, value))


@pytest.mark.parametrize(
    ("text", "match"), [("{", "not JSON"), ("[]", "not a file of the format")]
)
def test_text_that_is_not_such_a_file_raises(text: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        SavedCalibration.parse(text)
