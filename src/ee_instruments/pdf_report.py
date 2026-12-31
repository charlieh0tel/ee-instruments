"""The pages of a report as a PDF, the same for every report: US letter on
its side, a title and lines under it, charts, tables in columns, and the
revision at each page's top right (`plots.stamp()`), ASCII only.  matplotlib
(the plot extra) is imported only to draw.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from ee_instruments import phase_noise, plots

if TYPE_CHECKING:
    from matplotlib.axes import Axes
    from matplotlib.figure import Figure

# What a report's file ends with.
SUFFIX = ".pdf"
# A page, inches.
PAGE_SIZE_IN = (11.0, 8.5)
# Where a page's title and the lines under it go, in figure coordinates, and
# the lines' spacing.
MARGIN_X = 0.07
TITLE_Y = 0.94
TITLE_SIZE = 16
LINES_Y = 0.895
LINE_STEP = 0.027
LINE_SIZE = 10
# A chart's place on a page: left, bottom, width, height.
Place = tuple[float, float, float, float]
# A chart's axes on the first page, under the lines, and on a page of its
# own.
FIRST_CHART: Place = (0.1, 0.09, 0.84, 0.5)
CHART: Place = (0.1, 0.1, 0.84, 0.72)
# A series' line and its points.
SERIES_WIDTH = 2.0
POINT_SIZE = 3.0
GRID_COLOR = "0.85"
GRID_WIDTH = 0.5
ZERO_COLOR = "0.2"
ZERO_WIDTH = 0.8
# The marks of the halves of a chart above and below zero: where in each, in
# axes coordinates.
HALF_X = 0.99
HALF_INSET_Y = 0.03
HALF_COLOR = "0.3"
# A table's pages: the rows on one, where the first line goes, the lines'
# spacing and size.
TABLE_ROWS = 44
TABLE_Y = 0.835
TABLE_STEP = 0.0172
TABLE_SIZE = 8


def check(path: Path) -> None:
    """Raises ValueError for a file `write()` could not write, RuntimeError
    without matplotlib."""
    if path.suffix.lower() != SUFFIX:
        raise ValueError(f"{path}: a report is a {SUFFIX} file")
    phase_noise.require_matplotlib()


def page(title: str, lines: Sequence[str]) -> "Figure":
    """A page with its title and the lines under it."""
    from matplotlib.figure import Figure  # noqa: PLC0415

    figure = Figure(figsize=PAGE_SIZE_IN)
    figure.text(MARGIN_X, TITLE_Y, title, fontsize=TITLE_SIZE, fontweight="bold")
    for at, line in enumerate(lines):
        figure.text(MARGIN_X, LINES_Y - at * LINE_STEP, line, fontsize=LINE_SIZE)
    return figure


def add_axes(figure: "Figure", place: Place, *, x_label: str, y_label: str) -> "Axes":
    """A chart's axes, with a faint grid."""
    axes = figure.add_axes(place)
    axes.set_xlabel(x_label)
    axes.set_ylabel(y_label)
    axes.grid(visible=True, color=GRID_COLOR, linewidth=GRID_WIDTH)
    axes.set_axisbelow(True)
    return axes


def mark_halves(axes: "Axes", span: float, *, above: str, below: str) -> None:
    """The y axis `span` either side of zero, a line at zero, and what each
    half means, in words."""
    axes.set_ylim(-span, span)
    axes.axhline(0.0, color=ZERO_COLOR, linewidth=ZERO_WIDTH)
    for text, y, alignment in (
        (above, 1 - HALF_INSET_Y, "top"),
        (below, HALF_INSET_Y, "bottom"),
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


def columns(values: Sequence[str], widths: Sequence[int]) -> str:
    """A line of a table, each value at the right of its column."""
    return "".join(
        value.rjust(width) for value, width in zip(values, widths, strict=True)
    )


def table_pages(
    title: str, lines: Sequence[str], *, heading: str, rows: Sequence[str]
) -> list["Figure"]:
    """A table's pages, `TABLE_ROWS` rows on each under the heading."""
    drawn = []
    for start in range(0, len(rows), TABLE_ROWS):
        figure = page(title, lines)
        for at, line in enumerate([heading, *rows[start : start + TABLE_ROWS]]):
            figure.text(
                MARGIN_X,
                TABLE_Y - at * TABLE_STEP,
                line,
                fontsize=TABLE_SIZE,
                fontfamily="monospace",
            )
        drawn.append(figure)
    return drawn


def write(pages: Sequence["Figure"], path: Path, *, title: str) -> None:
    """Write the pages, each with the revision and its number, as a PDF of a
    title.  Raises as `check()` does."""
    check(path)
    from matplotlib import rc_context  # noqa: PLC0415
    from matplotlib.backends.backend_pdf import PdfPages  # noqa: PLC0415

    # No creation date: the same data and revision make the same file.
    with (
        rc_context({"axes.unicode_minus": False}),
        PdfPages(path, metadata={"Title": title, "CreationDate": None}) as pdf,
    ):
        for number, figure in enumerate(pages, start=1):
            plots.stamp(figure)
            figure.text(
                1 - MARGIN_X,
                HALF_INSET_Y,
                f"page {number} of {len(pages)}",
                horizontalalignment="right",
                fontsize=TABLE_SIZE,
            )
            pdf.savefig(figure)
