"""A report of an 8560E's flatness as a PDF, from the table
`hp_8560e_flatness.table_csv()` writes and `parse_table()` reads; nothing
else goes into it.  It needs matplotlib (the plot extra), imported only to
draw.

`write()` writes the pages `pages()` draws, each with the revision at its
top right (`plots.stamp()`), ASCII only:

1. The serial number, the day if given, the file the table came from, the
   figures of `headlines()` and the chart of the relative error by
   frequency.
2. The splitter ratio by frequency.
3. On, `TABLE_ROWS` points a page: the table.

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

from ee_instruments import phase_noise, plots
from ee_instruments.hp_8560e_flatness import REFERENCE_HZ, Point, off
from ee_instruments.units import HZ_PER_MHZ

if TYPE_CHECKING:
    from matplotlib.axes import Axes
    from matplotlib.figure import Figure

# What a report's file ends with.
SUFFIX = ".pdf"
# A page: US letter on its side, inches.
PAGE_SIZE_IN = (11.0, 8.5)
# The page's title, and where it and the lines under it go, in figure
# coordinates; the lines' spacing.
TITLE = "HP 8560E flatness"
MARGIN_X = 0.07
TITLE_Y = 0.94
TITLE_SIZE = 16
LINES_Y = 0.895
LINE_STEP = 0.027
LINE_SIZE = 10
# A chart's axes on the first page, under the lines, and on a page of its
# own: left, bottom, width, height.
FIRST_CHART = (0.1, 0.09, 0.84, 0.5)
CHART = (0.1, 0.1, 0.84, 0.72)
# The one series: its color, which prints as a dark gray, its line and its
# points.
SERIES_COLOR = "#1f4e8c"
SERIES_WIDTH = 2.0
POINT_SIZE = 3.0
GRID_COLOR = "0.85"
GRID_WIDTH = 0.5
ZERO_COLOR = "0.2"
ZERO_WIDTH = 0.8
# The marks of the chart's halves, and where in each, in axes coordinates.
READS_LOW = "above zero: the analyzer reads low"
READS_HIGH = "below zero: the analyzer reads high"
HALF_X = 0.99
HALF_INSET_Y = 0.03
HALF_COLOR = "0.3"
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
# The table's pages: the points on one, where its first line goes, the
# lines' spacing and size, and each column's heading and width.
TABLE_ROWS = 44
TABLE_Y = 0.835
TABLE_STEP = 0.0172
TABLE_SIZE = 8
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


def check(path: Path) -> None:
    """Raises ValueError for a file `write()` could not write, ImportError
    without matplotlib."""
    if path.suffix.lower() != SUFFIX:
        raise ValueError(f"{path}: a report is a {SUFFIX} file")
    phase_noise.require_matplotlib()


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
    changes = [p.new_dac - p.old_dac for p in points]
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


def _page() -> "Figure":
    from matplotlib.figure import Figure  # noqa: PLC0415

    return Figure(figsize=PAGE_SIZE_IN)


def _head(figure: "Figure", title: str, lines: Sequence[str]) -> None:
    """A page's title and the lines under it."""
    figure.text(MARGIN_X, TITLE_Y, title, fontsize=TITLE_SIZE, fontweight="bold")
    for at, line in enumerate(lines):
        figure.text(
            MARGIN_X,
            LINES_Y - at * LINE_STEP,
            line,
            fontsize=LINE_SIZE,
        )


def _chart(
    figure: "Figure",
    place: tuple[float, float, float, float],
    points: Sequence[Point],
    values: Sequence[float],
    label: str,
) -> "Axes":
    """One series by frequency, with a faint grid."""
    axes = figure.add_axes(place)
    axes.plot(
        [_mhz(p) for p in points],
        values,
        color=SERIES_COLOR,
        linewidth=SERIES_WIDTH,
        marker="o",
        markersize=POINT_SIZE,
    )
    axes.set_xlabel(FREQUENCY_AXIS)
    axes.set_ylabel(label)
    axes.grid(visible=True, color=GRID_COLOR, linewidth=GRID_WIDTH)
    axes.set_axisbelow(True)
    return axes


def _error_chart(
    figure: "Figure", place: tuple[float, float, float, float], points: Sequence[Point]
) -> None:
    """The relative error by frequency, its halves marked and its lowest
    and highest reading labeled."""
    errors = [p.relative_error_dB for p in points]
    axes = _chart(figure, place, points, errors, ERROR_AXIS)
    span_dB = max(MIN_SPAN_DB, HEADROOM * max(abs(error) for error in errors))
    axes.set_ylim(-span_dB, span_dB)
    axes.axhline(0.0, color=ZERO_COLOR, linewidth=ZERO_WIDTH)
    for text, y, alignment in (
        (READS_LOW, 1 - HALF_INSET_Y, "top"),
        (READS_HIGH, HALF_INSET_Y, "bottom"),
    ):
        axes.text(
            HALF_X,
            y,
            text,
            transform=axes.transAxes,
            horizontalalignment="right",
            verticalalignment=alignment,
            color=HALF_COLOR,
            fontweight="bold",
        )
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
            fontsize=LINE_SIZE,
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
        str(point.old_dac),
        str(point.new_dac),
    )
    return "".join(
        value.rjust(width)
        for value, (_, width) in zip(values, TABLE_HEADINGS, strict=True)
    )


def pages(points: Sequence[Point], *, about: str) -> list["Figure"]:
    """The report's pages, `about` under each title: what the table is
    of.  Raises ValueError for no point."""
    if not points:
        raise ValueError("no point")
    first = _page()
    _head(first, TITLE, [about, *headlines(points)])
    _error_chart(first, FIRST_CHART, points)
    second = _page()
    _head(second, f"{TITLE}: the splitter ratio", [about])
    _chart(second, CHART, points, [p.splitter_dB for p in points], RATIO_AXIS)
    drawn = [first, second]
    heading = "".join(name.rjust(width) for name, width in TABLE_HEADINGS)
    for start in range(0, len(points), TABLE_ROWS):
        page = _page()
        _head(page, f"{TITLE}: the table", [about, TABLE_NOTE])
        for at, line in enumerate(
            [heading, *(_row(p) for p in points[start : start + TABLE_ROWS])]
        ):
            page.text(
                MARGIN_X,
                TABLE_Y - at * TABLE_STEP,
                line,
                fontsize=TABLE_SIZE,
                fontfamily="monospace",
            )
        drawn.append(page)
    return drawn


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
    Raises as `check()` and `pages()` do."""
    check(path)
    drawn = pages(
        points, about=about(serial_number=serial_number, source=source, day=day)
    )
    from matplotlib import rc_context  # noqa: PLC0415
    from matplotlib.backends.backend_pdf import PdfPages  # noqa: PLC0415

    # No creation date: the same table and revision make the same file.
    with (
        rc_context({"axes.unicode_minus": False}),
        PdfPages(path, metadata={"Title": TITLE, "CreationDate": None}) as pdf,
    ):
        for number, figure in enumerate(drawn, start=1):
            plots.stamp(figure)
            figure.text(
                1 - MARGIN_X,
                HALF_INSET_Y,
                f"page {number} of {len(drawn)}",
                horizontalalignment="right",
                fontsize=TABLE_SIZE,
            )
            pdf.savefig(figure)
