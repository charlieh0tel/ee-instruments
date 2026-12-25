"""Tests of hp_8560e_flatness_report and hp_8560e's report-flatness, of
the tables test_hp_8560e_flatness makes."""

import dataclasses
import re
import sys
from datetime import date
from pathlib import Path

import matplotlib.text
import numpy as np
import pytest
from matplotlib.figure import Figure
from test_hp_8560e_flatness import DUMP, FLAT_SENSOR, SERIAL, readings
from test_phase_noise import unopened

from ee_instruments import hp_8560e, hp_8560e_flatness_report
from ee_instruments.hp_8560e_flatness import (
    REFERENCE_ENTRY,
    Point,
    parse_table,
    readings_csv,
    reduce,
    table_csv,
)
from ee_instruments.hp_8560e_flatness_report import (
    ERROR_AXIS,
    READS_HIGH,
    READS_LOW,
    about,
    headlines,
    pages,
    write,
)
from ee_instruments.pdf_report import TABLE_ROWS

# A table's name as the flatness verbs write it, its report's and its day.
TABLE_NAME = "8560E_SN3517A01898_20261222_flatness_table.csv"
REPORT_NAME = "8560E_SN3517A01898_20261222_flatness_report.pdf"
DAY = date(2026, 12, 22)
ABOUT = f"Serial number {SERIAL}; 2026-12-22; from {TABLE_NAME}"
# A page object of a PDF, as matplotlib writes it.
PDF_PAGE = re.compile(rb"/Type\s*/Page\b")


def points() -> list[Point]:
    """A table: the analyzer 0.1 dB low everywhere but at 300 MHz, and
    0.2 dB high at 2 MHz."""
    reduced = reduce(
        readings(),
        serial_number=SERIAL,
        image=DUMP,
        sensor=FLAT_SENSOR,
        splitter=[(0.0, 0.0)],
    )
    return [
        dataclasses.replace(reduced[0], error_dB=-0.2, relative_error_dB=-0.2),
        *reduced[1:],
    ]


def said(figure: Figure) -> list[str]:
    """Every text a figure draws."""
    return [text.get_text() for text in figure.findobj(matplotlib.text.Text)]


def test_a_table_s_points_read_back() -> None:
    reduced = points()
    text = table_csv(reduced, serial_number=SERIAL)
    serial_number, parsed = parse_table(text)
    assert serial_number == SERIAL
    assert table_csv(parsed, serial_number=SERIAL) == text
    assert parsed[0].relative_error_dB == pytest.approx(-0.2)
    assert parsed[1].cal_factor == reduced[1].cal_factor
    assert [p.old_dac for p in parsed] == [p.old_dac for p in reduced]


def test_parse_table_refuses_what_is_not_a_table() -> None:
    with pytest.raises(ValueError, match="not a table with serial_number"):
        parse_table(readings_csv(readings(), serial_number=SERIAL))
    header = table_csv(points(), serial_number=SERIAL).splitlines()[2]
    with pytest.raises(ValueError, match="not one serial number"):
        parse_table(header + "\n")


def test_the_headlines_say_which_way_in_words() -> None:
    lines = headlines(points())
    assert lines == [
        "Relative to 300 MHz, over 88 points from 2 to 2890 MHz:",
        "  highest reading: 0.20 dB high at 2 MHz",
        "  lowest reading: 0.10 dB low at 6 MHz",
        "At 300 MHz the analyzer reads 0.00 dB off.",
        "Level at the input: -10.00 to -10.00 dBm.",
        "Splitter, the analyzer's arm less the meter's: 0.00 to 0.00 dB.",
        "DAC words: 87 of 88 differ in the new image, by -10 to +0 counts.",
    ]
    # No bare signed error: each is in words.
    assert not any(re.search(r"[+-]0\.\d+ dB", line) for line in lines[:4])


def test_the_headlines_of_points_without_300_mhz_leave_it_out() -> None:
    reduced = points()
    lines = headlines(reduced[:REFERENCE_ENTRY])
    assert not any(line.startswith("At 300 MHz") for line in lines)
    assert lines[0] == "Relative to 300 MHz, over 13 points from 2 to 265 MHz:"


def test_the_first_page_marks_which_way_is_which() -> None:
    first = said(pages(points(), about=ABOUT)[0])
    for text in (
        "HP 8560E flatness",
        ABOUT,
        READS_LOW,
        READS_HIGH,
        ERROR_AXIS,
        "0.20 dB high, 2 MHz",
        "0.10 dB low, 6 MHz",
        "  highest reading: 0.20 dB high at 2 MHz",
    ):
        assert text in first
    assert READS_LOW == "above zero: the analyzer reads low"
    assert READS_HIGH == "below zero: the analyzer reads high"


def test_the_error_axis_is_the_same_either_side_of_zero() -> None:
    (axes,) = pages(points(), about=ABOUT)[0].axes
    low, high = axes.get_ylim()
    assert low == -high
    assert high > 0.2
    drawn = [float(y) for y in np.asarray(axes.get_lines()[0].get_ydata())]
    assert drawn[:2] == [pytest.approx(-0.2), pytest.approx(0.1)]


def test_the_pages_are_the_charts_and_the_table() -> None:
    reduced = points()
    drawn = pages(reduced, about=ABOUT)
    assert len(drawn) == 2 + len(reduced) // TABLE_ROWS
    assert "Analyzer's arm less the meter's arm (dB)" in said(drawn[1])
    rows = [text for page in drawn[2:] for text in said(page)]
    assert any(
        "0.20 dB high" in text and text.lstrip().startswith("2 ") for text in rows
    )
    assert (
        sum("dB low" in text or "dB off" in text for text in rows) == len(reduced) - 1
    )
    for page in drawn:
        assert ABOUT in said(page)
        assert all(text.isascii() for text in said(page))
    assert len(pages(reduced[: TABLE_ROWS + 1], about=ABOUT)) == 4
    assert len(pages(reduced[:1], about=ABOUT)) == 3


def test_pages_refuse_no_point() -> None:
    with pytest.raises(ValueError, match="no point"):
        pages([], about=ABOUT)


def test_about_leaves_out_a_day_not_known() -> None:
    assert about(serial_number=SERIAL, source=TABLE_NAME, day=DAY) == ABOUT
    assert about(serial_number=SERIAL, source="t.csv", day=None) == (
        f"Serial number {SERIAL}; from t.csv"
    )


def test_write_writes_a_pdf_of_the_pages_the_same_each_time(tmp_path: Path) -> None:
    reduced = points()
    report = tmp_path / "report.pdf"
    write(reduced, report, serial_number=SERIAL, source=TABLE_NAME, day=DAY)
    data = report.read_bytes()
    assert data.startswith(b"%PDF-")
    assert len(PDF_PAGE.findall(data)) == 4
    again = tmp_path / "again.pdf"
    write(reduced, again, serial_number=SERIAL, source=TABLE_NAME, day=DAY)
    assert again.read_bytes() == data


def test_write_refuses_a_file_that_is_not_a_pdf(tmp_path: Path) -> None:
    report = tmp_path / "report.png"
    with pytest.raises(ValueError, match="a report is a .pdf file"):
        write(points(), report, serial_number=SERIAL, source=TABLE_NAME)
    assert not report.exists()


def a_table(directory: Path, name: str = TABLE_NAME) -> Path:
    table = directory / name
    table.write_text(table_csv(points(), serial_number=SERIAL), encoding="ascii")
    return table


def test_cli_report_flatness_writes_the_report_beside_the_table(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    unopened(monkeypatch)
    seen: list[str] = []
    drawn = hp_8560e_flatness_report.pages

    def record(reduced: list[Point], *, about: str) -> list[Figure]:
        seen.append(about)
        return drawn(reduced, about=about)

    monkeypatch.setattr(hp_8560e_flatness_report, "pages", record)
    table = a_table(tmp_path)
    assert hp_8560e.main(["report-flatness", str(table)]) == 0
    report = tmp_path / REPORT_NAME
    assert report.read_bytes().startswith(b"%PDF-")
    assert seen == [ABOUT]
    out = capsys.readouterr().out
    assert "  highest reading: 0.20 dB high at 2 MHz" in out
    assert f"written to {report}" in out


@pytest.mark.parametrize(
    ("name", "report", "day"),
    [
        (
            "8560E_SN3517A01898_20261208_flatness_reduced_table.csv",
            "8560E_SN3517A01898_20261208_flatness_reduced_report.pdf",
            "; 2026-12-08",
        ),
        ("mine.csv", "mine_report.pdf", ""),
        ("x_20261340_table.csv", "x_20261340_report.pdf", ""),
    ],
)
def test_cli_report_flatness_names_the_report_and_the_day_by_the_table(
    name: str, report: str, day: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[str] = []
    drawn = hp_8560e_flatness_report.pages

    def record(reduced: list[Point], *, about: str) -> list[Figure]:
        seen.append(about)
        return drawn(reduced, about=about)

    monkeypatch.setattr(hp_8560e_flatness_report, "pages", record)
    table = a_table(tmp_path, name)
    assert hp_8560e.main(["report-flatness", str(table)]) == 0
    assert (tmp_path / report).exists()
    assert seen == [f"Serial number {SERIAL}{day}; from {name}"]


def test_cli_report_flatness_writes_where_told_and_over_no_file(
    tmp_path: Path,
) -> None:
    table = a_table(tmp_path)
    report = tmp_path / "told.pdf"
    assert hp_8560e.main(["report-flatness", str(table), "--out", str(report)]) == 0
    written = report.read_bytes()
    assert not (tmp_path / REPORT_NAME).exists()
    with pytest.raises(FileExistsError, match="there already, not written over"):
        hp_8560e.main(["report-flatness", str(table), "--out", str(report)])
    assert report.read_bytes() == written


def test_cli_report_flatness_refuses_the_table_as_its_report(tmp_path: Path) -> None:
    table = a_table(tmp_path, "table.pdf")
    text = table.read_text(encoding="ascii")
    with pytest.raises(ValueError, match="the same file as"):
        hp_8560e.main(["report-flatness", str(table), "--out", str(table)])
    with pytest.raises(ValueError, match="a report is a .pdf file"):
        hp_8560e.main(["report-flatness", str(table), "--out", str(tmp_path / "r.txt")])
    assert table.read_text(encoding="ascii") == text
    assert not (tmp_path / "r.txt").exists()


def test_cli_report_flatness_names_a_file_that_is_not_a_table(tmp_path: Path) -> None:
    file = tmp_path / "readings.csv"
    file.write_text(readings_csv(readings(), serial_number=SERIAL), encoding="ascii")
    with pytest.raises(ValueError, match=re.escape(f"{file}: not a table with")):
        hp_8560e.main(["report-flatness", str(file)])
    assert not (tmp_path / "readings_report.pdf").exists()


def test_cli_report_flatness_without_matplotlib_names_the_extra(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setitem(sys.modules, "matplotlib.figure", None)
    table = a_table(tmp_path)
    with pytest.raises(SystemExit) as ended:
        hp_8560e.main(["report-flatness", str(table)])
    assert "uv sync --extra plot" in str(ended.value.code)
    assert not (tmp_path / REPORT_NAME).exists()
