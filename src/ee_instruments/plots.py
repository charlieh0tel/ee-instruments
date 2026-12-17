"""Writing a matplotlib figure as a plot, the same way for every command
that draws one.  matplotlib (the plot extra) is imported only to write.
"""

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from matplotlib.figure import Figure


def save(figure: "Figure", path: Path, *, dpi: int) -> None:
    """Write a figure as a plot, of the kind its file's suffix names, at
    `dpi`: ASCII only, a hyphen for a minus sign."""
    from matplotlib import rc_context  # noqa: PLC0415

    with rc_context({"axes.unicode_minus": False}):
        figure.savefig(path, dpi=dpi)
