"""report_sensors, on runs as cal_rf_sensor writes them."""

import math
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import matplotlib.text
import pytest
from matplotlib.figure import Figure

from ee_instruments import csv_comments, report_sensors
from ee_instruments.report_sensors import (
    MAX_RUNS,
    READS_ABOVE,
    READS_BELOW,
    SIGN_NOTE,
    TABLE_LEVELS,
    Reported,
    difference,
    headlines,
    pages,
)
from ee_instruments.rf_sensor import RF_SENSORS

# A sensor whose label needs no correction at 50 MHz, and 3 dB at 1 GHz.
SENSOR = """\
model = "8482A"
serial = "1"
min_dBm = -30
max_dBm = 20
levels_dBm = [-20, 0]
[factory]
points = [
    { mhz = 50, cf_percent = 100, rho = 0.1 },
    { mhz = 1000, cf_percent = 50 },
]
"""
GENERATOR = """\
name = "source"
vswr = 1.5
level_error = [{ max_mhz = 500, dB = 0.5 }]
"""
HALF_DB = 10 * math.log10(2)
RUNS = RF_SENSORS / "runs"
# Readings: dB of error, by Hz and dBm.
GRID = {(50e6, -20.0): -0.2, (50e6, 0.0): 0.1, (1e9, -20.0): 0.3, (1e9, 0.0): 0.4}
PDF_PAGE = re.compile(rb"/Type\s*/Page\b")


def said(figure: Figure) -> list[str]:
    """Every text a figure draws."""
    return [text.get_text() for text in figure.findobj(matplotlib.text.Text)]


@pytest.fixture
def files(tmp_path: Path) -> Path:
    """A directory with the sensor's and the generator's files."""
    for name, stem, text in (
        ("sensors", "8482A_SN1", SENSOR),
        ("generators", "source", GENERATOR),
    ):
        (tmp_path / name).mkdir()
        (tmp_path / name / f"{stem}.toml").write_text(text)
    return tmp_path


def a_run(
    files: Path,
    name: str,
    errors: Mapping[tuple[float, float], float],
    *,
    generator: str = "source",
    more: str = "",
) -> Path:
    """A run whose readings have these errors; its .toml."""
    record = files / f"{name}.toml"
    record.write_text(
        f'date = "2026-12-24T16:05:00-08:00"\nsensor = "8482A_SN1"\n'
        f'generator = "{generator}"\nmeter = "hpe4418b"\n{more}'
    )
    rows = "".join(
        f"{hz},50.0,{level},{level + dB - (HALF_DB if hz == 1e9 else 0)},99\n"
        for (hz, level), dB in errors.items()
    )
    record.with_suffix(".csv").write_text(
        csv_comments.revision()
        + "hz,cf,power_level_dBm,measured_dBm,corrected_measured_dBm\n"
        + rows
    )
    return record


def loaded(files: Path, *paths: Path) -> list[Reported]:
    return report_sensors._load(paths, files / "sensors", files / "generators")


def report(files: Path, *argv: str | Path) -> int:
    return report_sensors.main(
        [
            *map(str, argv),
            *("--sensors", str(files / "sensors")),
            *("--generators", str(files / "generators")),
        ]
    )


def rows(figure: Figure) -> list[list[str]]:
    """A table page's lines, each split into its values."""
    drawn = figure.findobj(
        lambda each: (
            isinstance(each, matplotlib.text.Text)
            and "monospace" in each.get_fontfamily()
        )
    )
    return [text.get_text().split() for text in drawn]  # type: ignore[attr-defined]


def test_an_error_is_the_corrected_reading_less_the_level_set(files: Path) -> None:
    (run,) = loaded(files, a_run(files, "run", GRID))
    assert run.errors == pytest.approx(GRID)
    assert headlines([run]) == [
        (
            "A: mean +0.150 dB, standard deviation 0.265, from -0.200 (-20 dBm, 50 MHz)"
            " to +0.400 (0 dBm, 1000 MHz); 4 readings"
        )
    ]


def test_runs_are_compared_where_both_have_a_reading(files: Path) -> None:
    other = {(50e6, 0.0): 0.15, (1e9, 0.0): 0.3, (1e9, 10.0): 5.0}
    first, second = loaded(files, a_run(files, "one", GRID), a_run(files, "two", other))
    assert difference(second, first) == pytest.approx(
        {(50e6, 0.0): 0.05, (1e9, 0.0): -0.1}
    )
    assert headlines([first, second])[2].startswith("B less A: mean -0.025 dB")


def test_runs_with_nothing_in_common_are_said_to_have_none(files: Path) -> None:
    runs = loaded(
        files,
        a_run(files, "one", GRID),
        a_run(files, "two", {(50e6, 10.0): 0.1}),
    )
    assert headlines(runs)[-1] == "B less A: no level and frequency that both have"
    # The front, the method, two by level; the means and two tables.
    assert len(pages(runs)) == 7


def test_the_pages_say_which_way_is_which_and_are_ascii(files: Path) -> None:
    runs = loaded(files, a_run(files, "one", GRID), a_run(files, "two", GRID))
    drawn = pages(runs)
    assert len(drawn) == 9
    for figure in (drawn[0], drawn[2], drawn[3]):
        assert READS_ABOVE in said(figure)
        assert READS_BELOW in said(figure)
    assert SIGN_NOTE in said(drawn[1])
    assert "above zero: B reads above A" in said(drawn[4])
    assert all(text.isascii() for figure in drawn for text in said(figure))


def test_a_runs_table_has_its_errors_and_what_the_files_state(files: Path) -> None:
    grid = {cell: dB for cell, dB in GRID.items() if cell != (1e9, 0.0)}
    runs = loaded(files, a_run(files, "run", grid))
    heading, *lines = rows(pages(runs)[-1])
    assert " ".join(heading) == (
        "MHz -20 dBm 0 dBm mean spread CF % gen. +/- mism. +/-"
    )
    assert lines == [
        ["50", "-0.200", "+0.100", "-0.050", "0.300", "100.00", "0.50", "0.175"],
        # No reading at 0 dBm, no level error above 500 MHz, no Rho there.
        ["1000", "+0.300", "-", "+0.300", "0.000", "50.00", "-", "-"],
    ]


def test_the_method_page_has_the_stated_uncertainty(files: Path) -> None:
    more = (
        "levels_dBm = [-20.0, 0.0]\nzeros = [3, 1]\nreference_dBm = -0.088\n"
        'expected_reference_dBm = -0.0877\nnotes = "direct"\n'
    )
    runs = loaded(
        files,
        a_run(files, "one", GRID, more=more),
        a_run(files, "two", GRID, generator="other"),
    )
    text = said(pages(runs)[1])
    assert "A: source: level error +/-0.5 dB to 500 MHz; VSWR 1.5" in text
    assert (
        "    POWER REF: -0.088 dBm, -0.088 expected;"
        " zeros, by level: 3 at -20 dBm, 1 at 0 dBm"
    ) in text
    assert "    Notes: direct" in text
    assert "B: no file of other: level error and VSWR not stated" in text
    # Taken without the POWER REF step.
    assert "    POWER REF: not recorded" in text


def test_the_level_error_steps_where_it_changes_not_at_the_runs_points(
    files: Path,
) -> None:
    bands = "[{ max_mhz = 500, dB = 0.5 }, { max_mhz = 2000, dB = 0.9 }]"
    (files / "generators" / "source.toml").write_text(
        f'name = "source"\nvswr = 1.5\nlevel_error = {bands}\n'
    )
    (run,) = loaded(files, a_run(files, "run", GRID))
    assert report_sensors._limits(run) == {50e6: 0.5, 500e6: 0.5, 1e9: 0.9}


def test_a_generator_with_no_file_has_no_limits(files: Path) -> None:
    (run,) = loaded(files, a_run(files, "run", GRID, generator="other"))
    assert run.level_error_dB(50e6) is None
    assert run.mismatch_dB(50e6) is None
    assert "generator's level error" not in said(pages([run])[2])


def test_more_levels_than_a_table_holds_are_on_another(files: Path) -> None:
    grid = {(50e6, float(level)): 0.0 for level in range(TABLE_LEVELS + 1)}
    drawn = pages(loaded(files, a_run(files, "run", grid)))
    first, second = (rows(figure)[0] for figure in drawn[-2:])
    assert f"{TABLE_LEVELS - 1} dBm" in " ".join(first)
    assert " ".join(second).startswith(f"MHz {TABLE_LEVELS} dBm mean")


@pytest.mark.parametrize(
    ("errors", "message"),
    [
        ({}, "run: no reading"),
        ({(50e6, 0.0): math.nan}, "0 dBm at 50 MHz: an error of nan dB"),
    ],
)
def test_a_run_with_nothing_to_report_is_refused(
    files: Path, errors: dict[tuple[float, float], float], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        loaded(files, a_run(files, "run", errors))


def test_two_readings_at_a_level_and_frequency_are_refused(files: Path) -> None:
    run = a_run(files, "run", GRID)
    with run.with_suffix(".csv").open("a") as file:
        file.write("50000000.0,100,0.0,0.0,0.0\n")
    with pytest.raises(ValueError, match="0 dBm at 50 MHz: more than one reading"):
        loaded(files, run)


def test_one_runs_report_is_beside_it_and_over_no_file(
    files: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = a_run(files, "run", GRID)
    # Named by its CSV as well.
    assert report(files, run.with_suffix(".csv")) == 0
    written = files / "run_report.pdf"
    data = written.read_bytes()
    assert data.startswith(b"%PDF-")
    assert len(PDF_PAGE.findall(data)) == 4
    out = capsys.readouterr().out
    assert SIGN_NOTE in out
    assert "A: 8482A_SN1 on source, read by hpe4418b, 2026-12-24; from run" in out
    with pytest.raises(FileExistsError, match="there already, not written over"):
        report(files, run)
    assert written.read_bytes() == data


@pytest.mark.parametrize(
    ("runs", "message"),
    [(2, "--out names the report"), (MAX_RUNS + 1, "more than 4")],
)
def test_the_command_line_is_refused(
    files: Path, runs: int, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    named: Sequence[Path] = [files / f"{at}.toml" for at in range(runs)]
    with pytest.raises(SystemExit):
        report(files, *named)
    assert message in capsys.readouterr().err


def test_a_run_named_twice_is_refused(files: Path) -> None:
    run = a_run(files, "run", GRID)
    out = files / "report.pdf"
    with pytest.raises(ValueError, match="named twice"):
        report(files, run, run.with_suffix(".csv"), "--out", out)
    assert not out.exists()


def test_without_matplotlib_the_extra_is_named(
    files: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "matplotlib.figure", None)
    with pytest.raises(SystemExit) as ended:
        report(files, a_run(files, "run", GRID))
    assert "uv sync --extra plot" in str(ended.value.code)


@pytest.mark.parametrize("record", sorted(RUNS.glob("*.toml")), ids=lambda p: p.stem)
def test_every_run_is_reported(record: Path, tmp_path: Path) -> None:
    out = tmp_path / "report.pdf"
    assert report_sensors.main([str(record), "--out", str(out)]) == 0
    assert out.stat().st_size > 0


def test_the_8482a_by_two_meters() -> None:
    stem = "sensor_8482A_SN2652A12432_rssmb100a"
    before, after = report_sensors._load(
        [RUNS / f"{stem}_20250513.toml", RUNS / f"{stem}_20261224.toml"],
        RF_SENSORS / "sensors",
        RF_SENSORS / "generators",
    )
    assert headlines([before, after])[-1] == (
        "B less A: mean +0.020 dB, standard deviation 0.033, from -0.026 (-10 dBm,"
        " 100 MHz) to +0.122 (-20 dBm, 4200 MHz); 36 readings"
    )
