"""The bjt command's plots, a file a part and kind, its devices overlaid:
IC against IB, hFE against IC with the data sheet's limits, and the output
curves.  matplotlib (the plot extra) is imported only to draw.
"""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from ee_instruments import plots
from ee_instruments.bjt_bench import Reading
from ee_instruments.bjt_data import Run
from ee_instruments.bjt_profile import Device, HfeReference, Kind

if TYPE_CHECKING:
    from matplotlib.axes import Axes

# The devices' colors in order, told apart with a color vision deficiency;
# past the last, again with the next marker.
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
REFERENCE_COLOR = "0.3"
GRID_COLOR = "0.88"
IC_AXIS = "IC (A)"
SUFFIX = ".png"


def _hfe(axes: "Axes", run: Run, style: dict[str, object]) -> None:
    found = [
        (each.ic_a, each.hfe)
        for each in run.readings
        if each.hfe is not None and not each.limited
    ]
    axes.plot(*_columns(found), **style)  # type: ignore[arg-type]


def _transfer(axes: "Axes", run: Run, style: dict[str, object]) -> None:
    found = [
        (each.ib_a, each.ic_a)
        for each in run.readings
        if each.hfe is not None and not each.limited
    ]
    axes.plot(*_columns(found), **style)  # type: ignore[arg-type]


def _curves(axes: "Axes", run: Run, style: dict[str, object]) -> None:
    """A line for each IB set, the first with the legend's label; the
    first device's with their IB."""
    labeled = (style["color"], style["marker"]) == (COLORS[0], MARKERS[0])
    curves: dict[float, list[Reading]] = {}
    for each in run.readings:
        curves.setdefault(each.ib_set_a, []).append(each)
    for ib_a, readings in curves.items():
        found = [(each.vce_v, each.ic_a) for each in readings]
        axes.plot(*_columns(found), **style)  # type: ignore[arg-type]
        if labeled:
            axes.annotate(
                f"IB {ib_a:g} A",
                found[-1],
                xytext=(0, 4),
                textcoords="offset points",
                fontsize="x-small",
                ha="right",
            )
        style = {**style, "label": None}


def _columns(found: Sequence[tuple[float, float]]) -> tuple[list[float], list[float]]:
    return [x for x, _ in found], [y for _, y in found]


def _mark(axes: "Axes", references: Sequence[HfeReference]) -> None:
    """The data sheet's limits: a bar from the least to the most, or an
    arrow up from a least alone, down from a most alone."""
    for at, each in enumerate(references):
        label = "data sheet limits" if at == 0 else None
        if each.least is not None and each.most is not None:
            axes.plot(
                [each.ic_a] * 2,
                [each.least, each.most],
                color=REFERENCE_COLOR,
                marker="_",
                markersize=10,
                linewidth=LINE_WIDTH,
                label=label,
            )
        for value, marker in ((each.least, "^"), (each.most, "v")):
            if value is not None and None in (each.least, each.most):
                axes.plot(
                    [each.ic_a],
                    [value],
                    color=REFERENCE_COLOR,
                    marker=marker,
                    linestyle="none",
                    label=label,
                )
        end = each.most if each.most is not None else each.least
        if end is not None:
            axes.annotate(
                f"VCE {each.vce_v:g} V",
                (each.ic_a, end),
                xytext=(0, 6),
                textcoords="offset points",
                fontsize="x-small",
                ha="center",
            )


def _draw(
    path: Path,
    runs: Sequence[Run],
    draw: Callable[["Axes", Run, dict[str, object]], None],
    *,
    title: str,
    x_label: str,
    y_label: str,
    logarithmic: tuple[bool, bool],
    references: Sequence[HfeReference] = (),
) -> Path:
    from matplotlib.figure import Figure  # noqa: PLC0415

    figure = Figure(figsize=SIZE_INCHES, layout="constrained")
    axes = figure.add_subplot()
    for at, run in enumerate(runs):
        draw(
            axes,
            run,
            {
                "color": COLORS[at % len(COLORS)],
                "marker": MARKERS[at // len(COLORS) % len(MARKERS)],
                "markersize": MARKER_SIZE,
                "linewidth": LINE_WIDTH,
                "label": run.sample,
            },
        )
    _mark(axes, references)
    for scale, is_log in zip(
        (axes.set_xscale, axes.set_yscale), logarithmic, strict=True
    ):
        scale("log" if is_log else "linear")
    if not logarithmic[1]:
        axes.set_ylim(bottom=0)
    axes.set_title(title, loc="left")
    axes.set_xlabel(x_label)
    axes.set_ylabel(y_label)
    axes.grid(color=GRID_COLOR)
    axes.set_axisbelow(True)
    axes.legend(
        loc="upper left", bbox_to_anchor=(1, 1), frameon=False, fontsize="small"
    )
    plots.save(figure, path, dpi=DPI)
    return path


def draw(
    part: str, runs: Sequence[Run], device: Device | None, directory: Path
) -> list[Path]:
    """The plots of a part's runs, one of each test a device, over any
    there; `device` for its data sheet's limits.  Returns the files."""
    swept = [run for run in runs if run.test is Kind.HFE]
    curves = [run for run in runs if run.test is Kind.CURVES]
    written = []
    if swept:
        written.append(
            _draw(
                directory / f"{part}_hfe{SUFFIX}",
                swept,
                _hfe,
                title=f"{part}: hFE against IC",
                x_label=IC_AXIS,
                y_label="hFE",
                logarithmic=(True, False),
                references=device.hfe_references if device else (),
            )
        )
        written.append(
            _draw(
                directory / f"{part}_ic_ib{SUFFIX}",
                swept,
                _transfer,
                title=f"{part}: IC against IB",
                x_label="IB (A)",
                y_label=IC_AXIS,
                logarithmic=(True, True),
            )
        )
    if curves:
        written.append(
            _draw(
                directory / f"{part}_curves{SUFFIX}",
                curves,
                _curves,
                title=f"{part}: output curves",
                x_label="VCE (V)",
                y_label=IC_AXIS,
                logarithmic=(False, False),
            )
        )
    return written
