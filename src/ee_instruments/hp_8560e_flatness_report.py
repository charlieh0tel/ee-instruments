"""A report of an 8560E's flatness as a PDF, from the table
`hp_8560e_flatness.table_csv()` writes and `parse_table()` reads; nothing
else goes into it.  Its pages are `pdf_report`'s.

`write()` writes the pages `pages()` draws:

1. The serial number, the day if given, the file the table came from, the
   figures of `headlines()` and the chart of the relative error by
   frequency.
2. The splitter ratio by frequency.
3. On, `pdf_report.TABLE_ROWS` points a page: the table.

Which way an error is, is on every page.  An error is the level at the
input less the analyzer's reading (`hp_8560e_flatness.ERROR_SIGN`): the
chart's axis says so, its half above zero is marked `READS_LOW` and its
half below `READS_HIGH`, the lowest and the highest reading are labeled
in words (`hp_8560e_flatness.off()`), and the table has a column of them.
"""

from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from ee_instruments import pdf_report
from ee_instruments.hp_8560e_flatness import REFERENCE_HZ, Point, off
from ee_instruments.units import HZ_PER_MHZ

if TYPE_CHECKING:
    from matplotlib.axes import Axes
    from matplotlib.figure import Figure

# The page's title.
TITLE = "HP 8560E flatness"
# The one series: its color, which prints as a dark gray.
SERIES_COLOR = "#1f4e8c"
# The marks of the chart's halves.
READS_LOW = "above zero: the analyzer reads low"
READS_HIGH = "below zero: the analyzer reads high"
# The error axis reaches the largest error and this much more of it, which
# keeps a half's mark clear of the label of the reading nearest it, and at
# least MIN_SPAN_DB either way.
HEADROOM = 1.6
MIN_SPAN_DB = 0.1
# How far, in points, a label stands off the point it names.
LABEL_OFFSET_PT = 10
ERROR_AXIS = (
    "Level at the input less the analyzer's reading,\nless the same at 300 MHz (dB)"
)
RATIO_AXIS = "Analyzer's arm less the meter's arm (dB)"
FREQUENCY_AXIS = "Frequency (MHz)"
# The table's columns: each one's heading and width.
TABLE_HEADINGS = (
    ("MHz", 6),
    ("meter dBm", 11),
    ("cal factor %", 14),
    ("splitter dB", 13),
    ("input dBm", 11),
    ("analyzer dBm", 14),
    ("error dB", 10),
    ("relative dB", 13),
    ("the analyzer reads", 20),
    ("DAC", 7),
    ("new DAC", 9),
)
TABLE_NOTE = (
    "error: the level at the input less the analyzer's reading;"
    " relative: that less the same at 300 MHz"
)


def _mhz(point: Point) -> float:
    return point.reading.frequency_hz / HZ_PER_MHZ


def headlines(points: Sequence[Point]) -> list[str]:
    """The figures of a table, in words: where the analyzer reads highest
    and lowest of its reading at 300 MHz, how it reads there, the levels,
    the splitter ratios and the DAC words that differ."""
    highest = min(points, key=lambda p: p.relative_error_dB)
    lowest = max(points, key=lambda p: p.relative_error_dB)
    lines = [
        (
            f"Relative to 300 MHz, over {len(points)} points from"
            f" {_mhz(points[0]):g} to {_mhz(points[-1]):g} MHz:"
        ),
        f"  highest reading: {off(highest.relative_error_dB)} at {_mhz(highest):g} MHz",
        f"  lowest reading: {off(lowest.relative_error_dB)} at {_mhz(lowest):g} MHz",
    ]
    lines += [
        f"At 300 MHz the analyzer reads {off(p.error_dB)}."
        for p in points
        if p.reading.frequency_hz == REFERENCE_HZ
    ]
    levels = [p.input_dBm for p in points]
    ratios = [p.splitter_dB for p in points]
    changes = [p.new_dac - p.reading.old_dac for p in points]
    changed = sum(change != 0 for change in changes)
    return [
        *lines,
        f"Level at the input: {min(levels):.2f} to {max(levels):.2f} dBm.",
        (
            "Splitter, the analyzer's arm less the meter's:"
            f" {min(ratios):.2f} to {max(ratios):.2f} dB."
        ),
        (
            f"DAC words: {changed} of {len(points)} differ in the new image, by"
            f" {min(changes):+d} to {max(changes):+d} counts."
        ),
    ]


def _chart(
    figure: "Figure",
    place: pdf_report.Place,
    points: Sequence[Point],
    values: Sequence[float],
    label: str,
) -> "Axes":
    """One series by frequency, with a faint grid."""
    axes = pdf_report.add_axes(figure, place, x_label=FREQUENCY_AXIS, y_label=label)
    axes.plot(
        [_mhz(p) for p in points],
        values,
        color=SERIES_COLOR,
        linewidth=pdf_report.SERIES_WIDTH,
        marker="o",
        markersize=pdf_report.POINT_SIZE,
    )
    return axes


def _error_chart(
    figure: "Figure", place: pdf_report.Place, points: Sequence[Point]
) -> None:
    """The relative error by frequency, its halves marked and its lowest
    and highest reading labeled."""
    errors = [p.relative_error_dB for p in points]
    axes = _chart(figure, place, points, errors, ERROR_AXIS)
    span_dB = max(MIN_SPAN_DB, HEADROOM * max(abs(error) for error in errors))
    pdf_report.mark_halves(axes, span_dB, above=READS_LOW, below=READS_HIGH)
    # The lowest reading is the largest error, the highest the least: a
    # label above the one and below the other.
    for point, offset_pt, alignment in (
        (max(points, key=lambda p: p.relative_error_dB), LABEL_OFFSET_PT, "bottom"),
        (min(points, key=lambda p: p.relative_error_dB), -LABEL_OFFSET_PT, "top"),
    ):
        axes.annotate(
            f"{off(point.relative_error_dB)}, {_mhz(point):g} MHz",
            (_mhz(point), point.relative_error_dB),
            xytext=(0, offset_pt),
            textcoords="offset points",
            horizontalalignment="center",
            verticalalignment=alignment,
            fontsize=pdf_report.LINE_SIZE,
        )


def _row(point: Point) -> str:
    """A point as a line of the table, each value in its column."""
    values = (
        f"{_mhz(point):g}",
        f"{point.reading.meter_dBm:.2f}",
        f"{point.cal_factor.percent:.2f}",
        f"{point.splitter_dB:.3f}",
        f"{point.input_dBm:.3f}",
        f"{point.reading.analyzer_dBm:.2f}",
        f"{point.error_dB:+.3f}",
        f"{point.relative_error_dB:+.3f}",
        off(point.relative_error_dB),
        str(point.reading.old_dac),
        str(point.new_dac),
    )
    return pdf_report.columns(values, [width for _, width in TABLE_HEADINGS])


def pages(points: Sequence[Point], *, about: str) -> list["Figure"]:
    """The report's pages, `about` under each title: what the table is
    of.  Raises ValueError for no point."""
    if not points:
        raise ValueError("no point")
    first = pdf_report.page(TITLE, [about, *headlines(points)])
    _error_chart(first, pdf_report.FIRST_CHART, points)
    second = pdf_report.page(f"{TITLE}: the splitter ratio", [about])
    _chart(
        second, pdf_report.CHART, points, [p.splitter_dB for p in points], RATIO_AXIS
    )
    names, widths = zip(*TABLE_HEADINGS, strict=True)
    table = pdf_report.table_pages(
        f"{TITLE}: the table",
        [about, TABLE_NOTE],
        heading=pdf_report.columns(names, widths),
        rows=[_row(p) for p in points],
    )
    return [first, second, *table]


def about(*, serial_number: str, source: str, day: date | None) -> str:
    """What a table is of, in a line: the analyzer, the day if known and
    the file."""
    when = "" if day is None else f"; {day.isoformat()}"
    return f"Serial number {serial_number}{when}; from {source}"


def write(
    points: Sequence[Point],
    path: Path,
    *,
    serial_number: str,
    source: str,
    day: date | None = None,
) -> None:
    """Write the report of a table's points, of the analyzer of a serial
    number, read from a file named `source`, measured on `day` if known.
    Raises as `pdf_report.check()` and `pages()` do."""
    pdf_report.check(path)
    drawn = pages(
        points, about=about(serial_number=serial_number, source=source, day=day)
    )
    pdf_report.write(drawn, path, title=TITLE)
