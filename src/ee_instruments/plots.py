"""Writing a matplotlib figure as a plot, the same way for every command
that draws one, with the revision that drew it (`provenance.revision()`) at
its top right; and the colors, markers and sizes of a plot of curves.
matplotlib (the plot extra) is imported only to write.
"""

from pathlib import Path
from typing import TYPE_CHECKING

from ee_instruments import provenance

if TYPE_CHECKING:
    from matplotlib.figure import Figure

# The colors of a plot's lines, in order, told apart with a color vision
# deficiency; past the last, again with the next marker.
COLORS = (
    "#257de0",
    "#f47230",
    "#00b894",
    "#f2a600",
    "#ee7fac",
    "#008a17",
    "#6a4ce2",
    "#ec4647",
)
MARKERS = ("o", "s", "^", "D", "v")
SIZE_INCHES = (8.0, 5.0)
DPI = 150
LINE_WIDTH = 1.5
MARKER_SIZE = 4.0
GRID_COLOR = "0.88"

# What the plot's corner says: this, then the revision.
REVISION_PREFIX = "ee-instruments "
# Where, in figure coordinates, and how big.
REVISION_X = 0.995
REVISION_Y = 0.995
REVISION_SIZE = "x-small"
REVISION_COLOR = "0.4"


def stamp(figure: "Figure") -> None:
    """Put the revision at a figure's top right."""
    figure.text(
        REVISION_X,
        REVISION_Y,
        REVISION_PREFIX + provenance.revision(),
        horizontalalignment="right",
        verticalalignment="top",
        fontsize=REVISION_SIZE,
        color=REVISION_COLOR,
    )


def save(figure: "Figure", path: Path, *, dpi: int) -> None:
    """Write a figure as a plot, of the kind its file's suffix names, at
    `dpi`: ASCII only, a hyphen for a minus sign, and the revision at its
    top right."""
    from matplotlib import rc_context  # noqa: PLC0415

    stamp(figure)
    with rc_context({"axes.unicode_minus": False}):
        figure.savefig(path, dpi=dpi)
