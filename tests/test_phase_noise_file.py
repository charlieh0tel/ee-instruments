import dataclasses
import json
import math
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from ee_instruments import phase_noise, phase_noise_file, provenance
from ee_instruments.phase_noise import (
    Carrier,
    CrossCheck,
    Decade,
    Flag,
    MeasuredNoise,
    PhaseNoise,
    Point,
    Run,
    Settings,
    Spur,
)
from ee_instruments.spectrum_analyzer import AmplitudeUnit, Detector, Trace

CARRIER = Carrier(frequency_hz=299999998.0, level_dBm=-11.2)


def run(
    *, cross_check: bool = True, integrate: bool = True, label: str | None = None
) -> Run:
    """A run of two decades, with numbers that have no short decimal."""
    points = tuple(
        Point(
            offset_hz=offset,
            noise_dBc_Hz=-60.0 - 20.0 * math.log10(offset / 1e3),
            resolution_bandwidth_hz=10.0 if offset < 1e3 else 100.0,
            trace_points=9 + at,
            analyzer_dBc_Hz=-88.0 - at / 3,
            flags=frozenset(flags),
        )
        for at, (offset, flags) in enumerate(
            [
                (105.92918519887931, ()),
                (316.2, (Flag.SPUR, Flag.ANALYZER_NOISE)),
                (945.4716, ()),
                (1059.29, (Flag.BOTTOM,)),
                (9454.72, (Flag.CARRIER_MOVED, Flag.CARRIER_SKIRT, Flag.TOP)),
            ]
        )
    )
    decades = (
        Decade(
            offset_hz=100.0,
            carrier=CARRIER,
            resolution_bandwidth_hz=10.0,
            video_bandwidth_hz=1.0,
            reference_level_dBm=-31.2,
            detector=Detector.SAMPLE,
            sweep_time_s=3.33,
            flags=frozenset(),
            traces=(
                Trace(
                    start_hz=300000098.0,
                    stop_hz=300000998.0,
                    amplitudes=(-95.17, -101.33, -1.0 / 3, -98.5),
                    unit=AmplitudeUnit.DBM,
                ),
                Trace(
                    start_hz=300000098.0,
                    stop_hz=300000998.0,
                    amplitudes=(-99.02, -97.5, -100.11, -96.0),
                    unit=AmplitudeUnit.DBM,
                ),
            ),
        ),
        Decade(
            offset_hz=1e3,
            carrier=Carrier(frequency_hz=299999999.7, level_dBm=-11.17),
            resolution_bandwidth_hz=100.0,
            video_bandwidth_hz=10.0,
            reference_level_dBm=-31.2,
            detector=Detector.SAMPLE,
            sweep_time_s=0.1 + 0.2,
            flags=frozenset({Flag.CARRIER_MOVED}),
            traces=(
                Trace(
                    start_hz=300000999.7,
                    stop_hz=300009999.7,
                    amplitudes=(-120.0, -119.67),
                    unit=AmplitudeUnit.DBM,
                ),
            ),
        ),
    )
    checks = (
        CrossCheck(
            offset_hz=316.0,
            resolution_bandwidth_hz=10.0,
            noise_dBc_Hz=-98.21,
            marker_dBc_Hz=-98.3,
        ),
        CrossCheck(
            offset_hz=3160.0,
            resolution_bandwidth_hz=100.0,
            noise_dBc_Hz=-113.4,
            marker_dBc_Hz=-113.33,
        ),
    )
    spurs = (
        Spur(offset_hz=316.2, level_dBc=-60.3, resolution_bandwidth_hz=10.0),
        Spur(offset_hz=9985.0, level_dBc=-70.0 / 3, resolution_bandwidth_hz=100.0),
    )
    measurement = PhaseNoise(
        carrier=CARRIER,
        attenuation_dB=10,
        points=points,
        cross_checks=checks if cross_check else (),
        decades=decades,
        spurs=spurs,
    )
    return Run(
        when=datetime(2026, 12, 8, 9, 30, 15, tzinfo=timezone(timedelta(hours=-8))),
        identity="HP8560E,002,007",
        serial_number="3517A01898",
        firmware="971024",
        settings=Settings(
            carrier_hz=300e6,
            min_offset_hz=100.0,
            max_offset_hz=10e3,
            points_per_decade=20,
            carrier_offscreen_dB=20.0,
            attenuation_dB=None,
            cross_check=cross_check,
        ),
        measurement=measurement,
        integrals=(
            phase_noise.integrals(points, low_hz=200.0, high_hz=5e3, spurs=spurs)
            if integrate
            else None
        ),
        label=label,
    )


@pytest.mark.parametrize(
    "saved",
    [
        run(),
        run(cross_check=False, integrate=False),
        Run(
            when=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
            identity="HP8560E",
            serial_number="",
            firmware="",
            settings=Settings(
                carrier_hz=1e9,
                min_offset_hz=1e3,
                max_offset_hz=1e4,
                points_per_decade=1,
                carrier_offscreen_dB=0.0,
                attenuation_dB=70,
                cross_check=False,
            ),
            measurement=PhaseNoise(carrier=CARRIER, attenuation_dB=70, points=()),
            measured_noise=MeasuredNoise(
                file="danl.json",
                when=datetime(2026, 12, 14, 20, 0, 0, tzinfo=UTC),
                sha256="0123456789abcdef" * 4,
            ),
        ),
    ],
)
def test_a_run_reads_back_the_same_and_writes_the_same_again(saved: Run) -> None:
    text = phase_noise_file.as_json(saved)
    assert phase_noise_file.parse(text) == saved
    assert phase_noise_file.as_json(phase_noise_file.parse(text)) == text
    assert text.isascii()
    assert text.endswith("}\n")


def test_the_file_is_json_of_the_documented_keys_with_their_units() -> None:
    saved = run()
    file = json.loads(phase_noise_file.as_json(saved))
    assert list(file) == [
        "format",
        "version",
        "revision",
        "label",
        "measured_noise",
        "date",
        "analyzer",
        "settings",
        "carrier",
        "attenuation_dB",
        "decades",
        "points",
        "spurs",
        "cross_checks",
        "integrals",
    ]
    assert file["measured_noise"] is None
    assert file["spurs"] == [
        {"offset_hz": 316.2, "level_dBc": -60.3, "resolution_bandwidth_hz": 10.0},
        {
            "offset_hz": 9985.0,
            "level_dBc": -70.0 / 3,
            "resolution_bandwidth_hz": 100.0,
        },
    ]
    assert (file["format"], file["version"]) == ("ee-instruments phase noise", 1)
    assert file["revision"] == provenance.revision()
    assert file["label"] is None
    assert file["date"] == "2026-12-08T09:30:15-08:00"
    assert file["analyzer"] == {
        "identity": "HP8560E,002,007",
        "serial_number": "3517A01898",
        "firmware": "971024",
    }
    assert file["settings"] == {
        "carrier_hz": 300e6,
        "min_offset_hz": 100.0,
        "max_offset_hz": 10e3,
        "points_per_decade": 20,
        "carrier_offscreen_dB": 20.0,
        "attenuation_dB": None,
        "cross_check": True,
    }
    assert file["carrier"] == {"frequency_hz": 299999998.0, "level_dBm": -11.2}
    assert file["attenuation_dB"] == 10
    assert file["decades"][1] == {
        "offset_hz": 1e3,
        "carrier": {"frequency_hz": 299999999.7, "level_dBm": -11.17},
        "resolution_bandwidth_hz": 100.0,
        "video_bandwidth_hz": 10.0,
        "reference_level_dBm": -31.2,
        "detector": "sample",
        "sweep_time_s": 0.1 + 0.2,
        "flags": ["carrier-moved"],
        "traces": [
            {
                "start_hz": 300000999.7,
                "stop_hz": 300009999.7,
                "unit": "dBm",
                "amplitudes": [-120.0, -119.67],
            }
        ],
    }
    assert [trace["amplitudes"] for trace in file["decades"][0]["traces"]] == [
        [-95.17, -101.33, -1.0 / 3, -98.5],
        [-99.02, -97.5, -100.11, -96.0],
    ]
    assert file["points"][1] == {
        "offset_hz": 316.2,
        "noise_dBc_Hz": saved.measurement.points[1].noise_dBc_Hz,
        "resolution_bandwidth_hz": 10.0,
        "trace_points": 10,
        "analyzer_dBc_Hz": -88.0 - 1 / 3,
        "flags": ["analyzer-noise", "spur"],
    }
    assert file["points"][4]["flags"] == ["carrier-moved", "carrier-skirt", "top"]
    assert file["cross_checks"][0] == {
        "offset_hz": 316.0,
        "resolution_bandwidth_hz": 10.0,
        "noise_dBc_Hz": -98.21,
        "marker_dBc_Hz": -98.3,
        "difference_dB": -98.21 - -98.3,
    }
    assert saved.integrals is not None
    assert file["integrals"] == {
        "low_hz": 200.0,
        "high_hz": 5e3,
        "noise_to_carrier_dB": saved.integrals.noise_to_carrier_dB,
        "phase_jitter_rad": saved.integrals.phase_jitter_rad,
        "time_jitter_s": saved.integrals.phase_jitter_rad / (2 * math.pi * 299999998.0),
        "residual_fm_hz": saved.integrals.residual_fm_hz,
        "spurs": 1,
        "noise_to_carrier_without_spurs_dB": (
            saved.integrals.noise_to_carrier_without_spurs_dB
        ),
        "phase_jitter_without_spurs_rad": (
            saved.integrals.phase_jitter_without_spurs_rad
        ),
        "time_jitter_without_spurs_s": saved.integrals.phase_jitter_without_spurs_rad
        / (2 * math.pi * 299999998.0),
        "residual_fm_without_spurs_hz": saved.integrals.residual_fm_without_spurs_hz,
    }
    assert (
        saved.integrals.phase_jitter_without_spurs_rad
        < saved.integrals.phase_jitter_rad
    )


def test_a_point_a_line_and_nothing_of_where_it_was_measured() -> None:
    text = phase_noise_file.as_json(run())
    lines = text.splitlines()
    assert sum(line.startswith('  {"offset_hz"') for line in lines) == 2 + 5 + 2 + 2
    # A decade a line, and each of its sweeps' traces a line after it.
    assert sum(line.endswith('"traces": [') for line in lines) == 2
    assert sum(line.startswith('   {"start_hz"') for line in lines) == 3
    assert sum('"amplitudes": [' in line for line in lines) == 3
    for told in ("TCPIP", "gpib", "INSTR", "e5810a"):
        assert told not in text
    empty = phase_noise_file.as_json(run(cross_check=False, integrate=False))
    assert ' "cross_checks": [],' in empty.splitlines()
    assert ' "integrals": null' in empty.splitlines()


def test_a_number_that_is_not_finite_is_not_written() -> None:
    saved = run()
    broken = Run(
        when=saved.when,
        identity=saved.identity,
        serial_number=saved.serial_number,
        firmware=saved.firmware,
        settings=saved.settings,
        measurement=PhaseNoise(
            carrier=Carrier(frequency_hz=math.nan, level_dBm=-10.0),
            attenuation_dB=10,
            points=(),
        ),
    )
    with pytest.raises(ValueError, match="Out of range float"):
        phase_noise_file.as_json(broken)


def changed(change: Callable[[dict[str, Any]], object]) -> str:
    """A run's file with one thing changed."""
    file = json.loads(phase_noise_file.as_json(run()))
    change(file)
    return json.dumps(file)


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("", "not JSON"),
        ("{", "not JSON"),
        ("[]", "not a file of the format"),
        ("{}", "not a file of the format"),
        ('{"format": "ee-instruments network analyzer calibration"}', "not a file of"),
        (changed(lambda f: f.update(version=2)), "version 2: not 1"),
        (changed(lambda f: f.update(version=0)), "version 0: not 1"),
        (changed(lambda f: f.update(version="1")), "version '1': not 1"),
        (changed(lambda f: f.update(version=True)), "version True: not 1"),
        (changed(lambda f: f.pop("version")), "version None: not 1"),
        (changed(lambda f: f.pop("label")), "the file lacks label"),
        (changed(lambda f: f.update(label=3)), "^label is not a string"),
        (changed(lambda f: f.update(label="")), "a label is not empty or blank"),
        (changed(lambda f: f.update(label="a\nb")), "a label has no '\\\\n'"),
        (changed(lambda f: f.pop("points")), "the file lacks points"),
        (changed(lambda f: f.pop("integrals")), "the file lacks integrals"),
        (changed(lambda f: f.update(host="bench")), "the file has 'host'"),
        (changed(lambda f: f.update(date="yesterday")), "date: "),
        (changed(lambda f: f.update(date=20261208)), "date is not a string"),
        (changed(lambda f: f.update(analyzer="HP8560E")), "analyzer is not an object"),
        (changed(lambda f: f["analyzer"].pop("firmware")), "analyzer lacks firmware"),
        (
            changed(lambda f: f["analyzer"].update(serial_number=3517)),
            "analyzer: serial_number is not a string",
        ),
        (
            changed(lambda f: f["analyzer"].update(resource="TCPIP::x::INSTR")),
            "analyzer has 'resource'",
        ),
        (
            changed(lambda f: f["settings"].update(points_per_decade=20.5)),
            "settings: points_per_decade is not a whole number",
        ),
        (
            changed(lambda f: f["settings"].update(attenuation_dB="auto")),
            "settings: attenuation_dB is not a whole number",
        ),
        (
            changed(lambda f: f["settings"].update(cross_check=1)),
            "settings: cross_check is not true or false",
        ),
        (
            changed(lambda f: f["settings"].update(carrier_hz="300M")),
            "settings: carrier_hz is not a number",
        ),
        (
            changed(lambda f: f["carrier"].update(level_dBm=None)),
            "carrier: level_dBm is not a number",
        ),
        (changed(lambda f: f["carrier"].pop("frequency_hz")), "carrier lacks"),
        (
            changed(lambda f: f.update(attenuation_dB=True)),
            "^attenuation_dB is not a whole number",
        ),
        (changed(lambda f: f.update(points={})), "points is not a list"),
        (changed(lambda f: f["decades"][0].pop("traces")), "decade 1 lacks traces"),
        (
            changed(lambda f: f["decades"][1].update(traces={})),
            "decade 2: traces is not a list",
        ),
        (
            changed(lambda f: f["decades"][1]["traces"][0].pop("unit")),
            "decade 2 trace 1 lacks unit",
        ),
        (
            changed(lambda f: f["decades"][1]["traces"][0].update(unit="dBx")),
            "decade 2 trace 1: unit: 'dBx' is not a valid AmplitudeUnit",
        ),
        (
            changed(lambda f: f["decades"][1]["traces"][0].update(amplitudes="-120")),
            "decade 2 trace 1: amplitudes is not a list",
        ),
        (
            changed(
                lambda f: f["decades"][0]["traces"][1]["amplitudes"].__setitem__(
                    2, None
                )
            ),
            "decade 1 trace 2: amplitude 3 is not a number",
        ),
        (
            changed(lambda f: f["decades"][0]["traces"][0].update(points=601)),
            "decade 1 trace 1 has 'points'",
        ),
        (changed(lambda f: f.pop("spurs")), "the file lacks spurs"),
        (changed(lambda f: f.update(spurs=None)), "spurs is not a list"),
        (
            changed(lambda f: f["spurs"][1].pop("level_dBc")),
            "spur 2 lacks level_dBc",
        ),
        (
            changed(lambda f: f["spurs"][0].update(level_dBc="-60 dBc")),
            "spur 1: level_dBc is not a number",
        ),
        (
            changed(lambda f: f["spurs"][0].update(noise_dBc_Hz=-90.0)),
            "spur 1 has 'noise_dBc_Hz'",
        ),
        (changed(lambda f: f.update(decades=None)), "decades is not a list"),
        (
            changed(lambda f: f["points"].__setitem__(2, [1, 2])),
            "point 3 is not an object",
        ),
        (
            changed(lambda f: f["points"][0].pop("noise_dBc_Hz")),
            "point 1 lacks noise_dBc_Hz",
        ),
        (
            changed(lambda f: f["points"][0].update(noise_dbc_hz=-90.0)),
            "point 1 has 'noise_dbc_hz'",
        ),
        (
            changed(lambda f: f["points"][4].update(trace_points=73.0)),
            "point 5: trace_points is not a whole number",
        ),
        (
            changed(lambda f: f["points"][1].update(flags=["spur", "wobbly"])),
            "point 2: flags: 'wobbly' is not a valid Flag",
        ),
        (
            changed(lambda f: f["points"][1].update(flags="spur")),
            "point 2: flags is not a list",
        ),
        (
            changed(lambda f: f["decades"][1]["carrier"].update(level_dBm="low")),
            "decade 2 carrier: level_dBm is not a number",
        ),
        (
            changed(lambda f: f["decades"][0].pop("sweep_time_s")),
            "decade 1 lacks sweep_time_s",
        ),
        (
            changed(lambda f: f["decades"][1].update(detector="rms")),
            "decade 2: detector: 'rms' is not a valid Detector",
        ),
        (
            changed(lambda f: f["cross_checks"][1].pop("difference_dB")),
            "cross-check 2 lacks difference_dB",
        ),
        (
            changed(lambda f: f["cross_checks"][0].update(marker_dBc_Hz=[])),
            "cross-check 1: marker_dBc_Hz is not a number",
        ),
        (changed(lambda f: f.update(integrals=[])), "integrals is not an object"),
        (changed(lambda f: f["integrals"].pop("spurs")), "integrals lacks spurs"),
        (
            changed(lambda f: f["integrals"].update(spurs=1.5)),
            "integrals: spurs is not a whole number",
        ),
        (
            changed(lambda f: f["integrals"].pop("time_jitter_without_spurs_s")),
            "integrals lacks time_jitter_without_spurs_s",
        ),
        (
            changed(
                lambda f: f["integrals"].update(phase_jitter_without_spurs_rad="x")
            ),
            "integrals: phase_jitter_without_spurs_rad is not a number",
        ),
        (
            changed(lambda f: f["integrals"].pop("time_jitter_s")),
            "integrals lacks time_jitter_s",
        ),
        (
            changed(lambda f: f["integrals"].update(time_jitter_s="360 fs")),
            "integrals: time_jitter_s is not a number",
        ),
        (changed(lambda f: f.pop("measured_noise")), "the file lacks measured_noise"),
        (
            changed(lambda f: f.update(measured_noise={"file": "danl.json"})),
            "measured_noise lacks date",
        ),
        (
            changed(
                lambda f: f.update(
                    measured_noise={"file": "d.json", "date": "now", "sha256": "0" * 64}
                )
            ),
            "measured_noise: date: ",
        ),
        (
            changed(
                lambda f: f.update(
                    measured_noise={
                        "file": "d.json",
                        "date": "2026-12-14T20:00:00+00:00",
                        "sha256": "G" * 64,
                    }
                )
            ),
            "measured_noise: sha256: 'G+' is not a SHA-256 in hex",
        ),
    ],
)
def test_a_file_not_of_the_form_is_refused(text: str, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        phase_noise_file.parse(text)


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity"])
def test_a_number_that_is_not_finite_is_refused(number: str) -> None:
    text = phase_noise_file.as_json(run()).replace("-98.21", number, 1)
    with pytest.raises(ValueError, match="cross-check 1: noise_dBc_Hz is not finite"):
        phase_noise_file.parse(text)


def test_a_whole_number_reads_as_a_number() -> None:
    """As another writer of JSON might put 100.0."""
    text = changed(lambda f: f["settings"].update(min_offset_hz=100))
    assert phase_noise_file.parse(text) == run()


@pytest.mark.parametrize(
    "label",
    [
        "VCO board 3",
        "  10 MHz OCXO, after 2 h  ",
        'the "quiet" one \\ 5 V',
        "Z\u00e4hler 3, 10 \u00b5F \u2014 \u6e2c\u5b9a \U0001f4e1",
    ],
)
def test_a_label_reads_back_as_it_was_given(label: str) -> None:
    saved = run(label=label)
    text = phase_noise_file.as_json(saved)
    # Whatever the label, the file is ASCII.
    assert text.isascii()
    assert json.loads(text)["label"] == label
    assert phase_noise_file.parse(text) == saved
    assert phase_noise_file.parse(text).label == label
    assert phase_noise_file.as_json(phase_noise_file.parse(text)) == text


@pytest.mark.parametrize(
    ("label", "why"),
    [
        ("", "not empty or blank"),
        (" \u00a0 ", "not empty or blank"),
        ("two\nlines", r"no '\\n'"),
        ("a\tb", r"no '\\t'"),
        ("bell\x07", r"no '\\x07'"),
        ("del\x7f", r"no '\\x7f'"),
        ("next\x85line", r"no '\\x85'"),
        ("line\u2028separator", r"no '\\u2028'"),
    ],
)
def test_a_label_that_is_not_a_line_of_text_is_refused(label: str, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        phase_noise.check_label(label)
    with pytest.raises(ValueError, match=why):
        run(label=label)


def test_a_point_without_a_noise_value_is_null_and_reads_back() -> None:
    saved = run(integrate=False)
    points = list(saved.measurement.points)
    points[2] = Point(
        offset_hz=945.4716,
        noise_dBc_Hz=None,
        resolution_bandwidth_hz=10.0,
        trace_points=0,
        analyzer_dBc_Hz=-96.0,
        flags=frozenset({Flag.SPUR}),
    )
    gapped = dataclasses.replace(
        saved, measurement=dataclasses.replace(saved.measurement, points=tuple(points))
    )
    text = phase_noise_file.as_json(gapped)
    assert json.loads(text)["points"][2]["noise_dBc_Hz"] is None
    assert phase_noise_file.parse(text) == gapped
    assert phase_noise_file.as_json(phase_noise_file.parse(text)) == text
    # The key is still required, and of a number or null.
    file = json.loads(text)
    file["points"][2].pop("noise_dBc_Hz")
    with pytest.raises(ValueError, match="point 3 lacks noise_dBc_Hz"):
        phase_noise_file.parse(json.dumps(file))
    file["points"][2]["noise_dBc_Hz"] = "none"
    with pytest.raises(ValueError, match="point 3: noise_dBc_Hz is not a number"):
        phase_noise_file.parse(json.dumps(file))
