"""Report calibration runs as a PDF: the generator's level against the
sensor, by frequency and level.

    report_sensors RUN... [--out FILE] [--sensors DIR] [--generators DIR]

RUN is a run's .toml or .csv in rf_sensors/runs/, up to `MAX_RUNS` of them:
a sensor on two generators, on two meters or on two days.  With one, the
report is by default beside it, `<run>_report.pdf`; with more, --out names
it.  It is not written over a file.  It needs matplotlib (the plot extra).

An error is the reading, corrected by the sensor file's cal factor as it is
now, less the level set: positive, the sensor reads above the level set.
Runs are lettered in the order given, and each after the first is compared
with it: its error less the first's, at the levels and frequencies both
have.  A spread is the highest less the lowest over the levels.

The pages (`pdf_report`):

1. The runs, each one's figures, and the mean error by frequency with its
   spread.
2. The method, and the uncertainty the files state: the generator's level
   error and VSWR, and the mismatch they and the label's Rho allow.
3. For each run, the error by frequency at each level, within the
   generator's level error.
4. For each run compared, its difference from the first.
5. The tables: the runs' means side by side, each run, each difference.
"""

import argparse
import math
import statistics
import sys
import textwrap
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ee_instruments import checkout, cli, pdf_report
from ee_instruments.checkout import RF_SENSORS
from ee_instruments.rf_sensor import SensorInfo, load_sensor
from ee_instruments.sensor_runs import (
    Generator,
    Run,
    load_generator,
    load_run,
    mismatch_dB,
)
from ee_instruments.units import HZ_PER_MHZ

if TYPE_CHECKING:
    from matplotlib.axes import Axes
    from matplotlib.figure import Figure

TITLE = "RF power sensor against signal generator"
# What a report's name ends with, after its run's.
REPORT_SUFFIX = "_report" + pdf_report.SUFFIX
# The runs' letters, colors (told apart with a color vision deficiency too)
# and markers, in the order given.
LETTERS = "ABCD"
RUN_COLORS = ("#257de0", "#f47230", "#00b894", "#f2a600")
RUN_MARKERS = ("o", "s", "^", "D")
MAX_RUNS = len(LETTERS)
# The levels' colors, one hue, the lowest level the lightest: as many levels
# as a run is drawn with, spread over them.
LEVEL_COLORS = (
    "#84b9f3",
    "#6aabf1",
    "#519ced",
    "#338ced",
    "#257de0",
    "#2370cd",
    "#1b64be",
    "#1757ac",
    "#0f4a96",
    "#0e3d7e",
)
LEVEL_MARKERS = ("o", "s", "^", "D", "v", "P", "X")
LIMIT_COLOR = "0.4"
MARKER_SIZE = 5.0
SPREAD_WIDTH = 1.2
# The runs' points at one frequency are drawn this ratio apart in frequency.
APART = 1.05
# A y axis reaches the largest value and this much more of it, and at least
# MIN_SPAN_DB.
HEADROOM = 1.35
MIN_SPAN_DB = 0.1
# A frequency axis is logarithmic from this ratio of its ends.
LOG_RATIO = 10.0
FREQUENCY_AXIS = "Frequency (MHz)"
MEANS_AXIS = (
    f"{FREQUENCY_AXIS}; each run's mean over its levels, a bar from the lowest"
    " error to the highest"
)
ERROR_AXIS = "Error: corrected reading less level set (dB)"
READS_ABOVE = "above zero: the sensor reads above the level set"
READS_BELOW = "below zero: the sensor reads below the level set"
SIGN_NOTE = (
    "Error: the corrected reading less the level set; positive, the sensor reads"
    " above the level set."
)
SPREAD_NOTE = "Spread: the highest less the lowest over the levels."
NO_VALUE = "-"
# The columns' widths in a table, characters.
FREQUENCY_WIDTH = 9
WIDTH = 10
# The levels a table has, at most: more are on tables of their own.
TABLE_LEVELS = 8
# The characters in a line under a title, for one that may be long.
LINE_LENGTH = 125
# What a cell of a run or a difference is of: Hz and dBm.
Cell = tuple[float, float]
# dB by cell.
Values = Mapping[Cell, float]


@dataclass(frozen=True)
class Reported:
    """A run with what the files say of it."""

    letter: str
    run: Run
    sensor_info: SensorInfo
    # None if there is no file of the generator.
    generator: Generator | None
    # Each reading's error, dB.
    errors: dict[Cell, float]

    def about(self) -> str:
        """The run in a line."""
        record = self.run.record
        day = str(record.get("date", "day not recorded")).partition("T")[0]
        meter = record.get("meter", "meter not recorded")
        return (
            f"{self.letter}: {self.run.sensor} on {self.run.generator}, read by"
            f" {meter}, {day}; from {self.run.name}"
        )

    def level_error_dB(self, hz: float) -> float | None:
        """The generator's level error limit; None if no file gives it."""
        if self.generator is None:
            return None
        try:
            return self.generator.level_error_dB(hz)
        except ValueError:
            return None

    def mismatch_dB(self, hz: float) -> float | None:
        """The mismatch limit; None but at a label point with a Rho, or if
        no file gives the generator's VSWR."""
        for point in self.sensor_info.cal_points:
            if point.hz == hz and self.generator and not math.isnan(point.rho):
                return mismatch_dB(self.generator, point.rho)
        return None


def reported(
    letter: str, run: Run, sensor_info: SensorInfo, generator: Generator | None
) -> Reported:
    """Raises ValueError for a run with no reading, with one that is not a
    number, or with two at a level and frequency."""
    errors: dict[Cell, float] = {}
    for hz, level_dBm, dB in run.errors(sensor_info):
        where = f"{run.name}: {level_dBm:g} dBm at {_mhz(hz)} MHz"
        if not math.isfinite(dB):
            raise ValueError(f"{where}: an error of {dB} dB")
        if (hz, level_dBm) in errors:
            raise ValueError(f"{where}: more than one reading")
        errors[hz, level_dBm] = dB
    if not errors:
        raise ValueError(f"{run.name}: no reading")
    return Reported(letter, run, sensor_info, generator, errors)


def difference(run: Reported, first: Reported) -> dict[Cell, float]:
    """`run`'s errors less `first`'s, where both have a reading."""
    return {
        cell: dB - first.errors[cell]
        for cell, dB in run.errors.items()
        if cell in first.errors
    }


def _mhz(hz: float) -> str:
    return f"{hz / HZ_PER_MHZ:.12g}"


def _frequencies(values: Values) -> list[float]:
    return sorted({hz for hz, _ in values})


def _levels(values: Values) -> list[float]:
    return sorted({level for _, level in values})


def by_frequency(values: Values) -> dict[float, list[float]]:
    """The values at each frequency, by rising frequency."""
    return {
        hz: [dB for (at, _), dB in values.items() if at == hz]
        for hz in _frequencies(values)
    }


def _figures(values: Values) -> str:
    """The mean, the standard deviation and the ends of the values."""
    lowest, highest = (pick(values, key=values.__getitem__) for pick in (min, max))
    deviation = (
        f", standard deviation {statistics.stdev(values.values()):.3f}"
        if len(values) > 1
        else ""
    )
    ends = "from " + " to ".join(
        f"{values[hz, level]:+.3f} ({level:g} dBm, {_mhz(hz)} MHz)"
        for hz, level in (lowest, highest)
    )
    return (
        f"mean {statistics.fmean(values.values()):+.3f} dB{deviation},"
        f" {ends}; {len(values)} readings"
    )


def headlines(runs: Sequence[Reported]) -> list[str]:
    """Each run's figures, and each one's after the first against it."""
    lines = [f"{run.letter}: {_figures(run.errors)}" for run in runs]
    first = runs[0]
    for run in runs[1:]:
        compared = difference(run, first)
        lines.append(
            f"{run.letter} less {first.letter}: "
            + (
                _figures(compared)
                if compared
                else "no level and frequency that both have"
            )
        )
    return lines


def _frequency_axis(axes: "Axes", frequencies_hz: Sequence[float]) -> None:
    """Plain numbers, on a logarithmic axis if the frequencies are wide
    apart."""
    from matplotlib.ticker import (  # noqa: PLC0415
        FuncFormatter,
        NullFormatter,
    )

    if frequencies_hz[-1] / frequencies_hz[0] >= LOG_RATIO:
        axes.set_xscale("log")
        axes.xaxis.set_minor_formatter(NullFormatter())
    axes.xaxis.set_major_formatter(FuncFormatter(lambda mhz, _: f"{mhz:g}"))


def _span(values: Sequence[float]) -> float:
    return max(MIN_SPAN_DB, HEADROOM * max(abs(value) for value in values))


def _legend(axes: "Axes") -> None:
    """In a line above the axes, clear of the data and the halves' marks."""
    axes.legend(
        loc="lower left",
        bbox_to_anchor=(0, 1),
        borderaxespad=0.3,
        frameon=False,
        ncols=len(axes.get_legend_handles_labels()[0]),
        columnspacing=1.2,
        fontsize="small",
    )


def _means_chart(figure: "Figure", runs: Sequence[Reported]) -> None:
    """Each run's mean error by frequency, a bar from the lowest level's
    error to the highest's."""
    axes = pdf_report.add_axes(
        figure, pdf_report.FIRST_CHART, x_label=MEANS_AXIS, y_label=ERROR_AXIS
    )
    middle = (len(runs) - 1) / 2
    for at, run in enumerate(runs):
        found = by_frequency(run.errors)
        means = [statistics.fmean(values) for values in found.values()]
        # From the mean to the lowest and to the highest.
        down = [
            m - min(values) for m, values in zip(means, found.values(), strict=True)
        ]
        up = [max(values) - m for m, values in zip(means, found.values(), strict=True)]
        axes.errorbar(
            [hz / HZ_PER_MHZ * APART ** (at - middle) for hz in found],
            means,
            yerr=[down, up],
            color=RUN_COLORS[at],
            marker=RUN_MARKERS[at],
            markersize=MARKER_SIZE,
            linewidth=pdf_report.SERIES_WIDTH,
            elinewidth=SPREAD_WIDTH,
            label=run.letter,
        )
    _frequency_axis(axes, sorted({hz for run in runs for hz, _ in run.errors}))
    pdf_report.mark_halves(
        axes,
        _span([dB for run in runs for dB in run.errors.values()]),
        above=READS_ABOVE,
        below=READS_BELOW,
    )
    _legend(axes)


def _levels_chart(
    figure: "Figure",
    values: Values,
    *,
    y_label: str,
    above: str,
    below: str,
    limits: Mapping[float, float] | None = None,
) -> None:
    """The values by frequency, a line for each level, and the limits
    either side of zero, dB by Hz, if there are any."""
    axes = pdf_report.add_axes(
        figure, pdf_report.CHART, x_label=FREQUENCY_AXIS, y_label=y_label
    )
    levels = _levels(values)
    steps = max(len(levels) - 1, 1)
    for at, level in enumerate(levels):
        frequencies = [hz for hz in _frequencies(values) if (hz, level) in values]
        axes.plot(
            [hz / HZ_PER_MHZ for hz in frequencies],
            [values[hz, level] for hz in frequencies],
            color=LEVEL_COLORS[at * (len(LEVEL_COLORS) - 1) // steps],
            marker=LEVEL_MARKERS[at % len(LEVEL_MARKERS)],
            markersize=MARKER_SIZE,
            linewidth=pdf_report.SERIES_WIDTH,
            label=f"{level:g} dBm",
        )
    reach = list(values.values())
    if limits:
        reach += limits.values()
        for sign, label in ((1, "generator's level error"), (-1, None)):
            axes.plot(
                [hz / HZ_PER_MHZ for hz in limits],
                [sign * dB for dB in limits.values()],
                color=LIMIT_COLOR,
                linestyle="--",
                linewidth=SPREAD_WIDTH,
                drawstyle="steps-pre",
                label=label,
            )
    _frequency_axis(axes, _frequencies(values))
    pdf_report.mark_halves(axes, _span(reach), above=above, below=below)
    _legend(axes)


def _limits(run: Reported) -> dict[float, float]:
    """The generator's level error at each frequency of the run it is given
    at, and at each it changes at between them, so that it is drawn to step
    there."""
    if run.generator is None:
        return {}
    frequencies = _frequencies(run.errors)
    steps = [
        max_hz
        for max_hz, _ in run.generator.level_error
        if frequencies[0] < max_hz < frequencies[-1]
    ]
    return {
        hz: limit
        for hz in sorted({*frequencies, *steps})
        if (limit := run.level_error_dB(hz)) is not None
    }


def _stated(run: Reported) -> list[str]:
    """What the files state of a run's uncertainty, and its settings."""
    generator, info = run.generator, run.sensor_info
    if generator is None:
        source = f"no file of {run.run.generator}: level error and VSWR not stated"
    else:
        bands = ", ".join(
            f"+/-{dB:g} dB to {_mhz(hz)} MHz" for hz, dB in generator.level_error
        )
        source = f"{generator.name}: level error {bands}; VSWR {generator.vswr:g}"
    unread = ", ".join(
        _mhz(point.hz) for point in info.cal_points if point.cf_confidence != "read"
    )
    no_rho = all(math.isnan(point.rho) for point in info.cal_points)
    label = (
        f"{run.run.sensor}: cal factors with no uncertainty stated"
        + (f", not fully legible at {unread} MHz" if unread else "")
        + ("; no Rho, so no mismatch limit" if no_rho else "")
    )
    record = run.run.record
    if "reference_dBm" not in record:
        reference = "POWER REF: not recorded"
    else:
        reference = f"POWER REF: {record['reference_dBm']:.3f} dBm"
        if "expected_reference_dBm" in record:
            reference += f", {record['expected_reference_dBm']:.3f} expected"
    if "zeros" in record:
        reference += "; zeros, by level: " + ", ".join(
            f"{count} at {level:g} dBm"
            for level, count in zip(record["levels_dBm"], record["zeros"], strict=True)
        )
    notes = [f"Notes: {record['notes']}"] if record.get("notes") else []
    return [f"{run.letter}: {source}", label, reference, *notes]


def _method_page(runs: Sequence[Reported]) -> "Figure":
    paragraphs = [
        SIGN_NOTE,
        (
            "The generator is set to a level and a frequency, the sensor on its output;"
            " the meter reads at a cal factor of 100%, zeroed before each level."
        ),
        (
            "Each reading is corrected by the cal factor of the sensor's label, linear"
            " between its points, as the sensor's file has it now."
        ),
        SPREAD_NOTE,
        "A run is compared at the levels and frequencies both have only.",
        (
            "Generator +/-: its data sheet's level error.  Mismatch +/-: the most the"
            " generator's VSWR and the label's Rho allow."
        ),
    ]
    lines = [
        line
        for paragraph in paragraphs
        for line in textwrap.wrap(paragraph, LINE_LENGTH)
    ]
    for run in runs:
        lines.append("")
        for text in _stated(run):
            indent = "" if text.startswith(f"{run.letter}: ") else "    "
            lines += textwrap.wrap(
                text, LINE_LENGTH, initial_indent=indent, subsequent_indent="    "
            )
    return pdf_report.page(f"{TITLE}: method and stated uncertainty", lines)


def _shown(dB: float | None, form: str = "+.3f") -> str:
    return NO_VALUE if dB is None else format(dB, form)


def _summary(values: Sequence[float]) -> tuple[str, str]:
    """The mean and the spread, as a table has them; none for no value."""
    if not values:
        return NO_VALUE, NO_VALUE
    return _shown(statistics.fmean(values)), f"{max(values) - min(values):.3f}"


def _table(
    title: str, lines: Sequence[str], columns: Sequence[tuple[str, Sequence[str]]]
) -> list["Figure"]:
    """A table's pages, of its columns: each one's heading and values."""
    widths = [FREQUENCY_WIDTH, *[WIDTH] * (len(columns) - 1)]
    return pdf_report.table_pages(
        title,
        lines,
        heading=pdf_report.columns([heading for heading, _ in columns], widths),
        rows=[
            pdf_report.columns(row, widths)
            for row in zip(*(values for _, values in columns), strict=True)
        ],
    )


def _table_levels(values: Values) -> list[list[float]]:
    """The levels of each table of the values."""
    levels = _levels(values)
    return [
        levels[at : at + TABLE_LEVELS] for at in range(0, len(levels), TABLE_LEVELS)
    ]


def _values_columns(
    values: Values, levels: Sequence[float]
) -> list[tuple[str, Sequence[str]]]:
    """Frequency, each of the levels, and the mean and the spread over all
    of the values' levels."""
    found = by_frequency(values)
    summaries = [_summary(at) for at in found.values()]
    return [
        ("MHz", [_mhz(hz) for hz in found]),
        *(
            (f"{level:g} dBm", [_shown(values.get((hz, level))) for hz in found])
            for level in levels
        ),
        ("mean", [mean for mean, _ in summaries]),
        ("spread", [spread for _, spread in summaries]),
    ]


def _tables(runs: Sequence[Reported]) -> list["Figure"]:
    drawn = []
    if len(runs) > 1:
        found = [by_frequency(run.errors) for run in runs]
        frequencies = sorted({hz for each in found for hz in each})
        columns: list[tuple[str, Sequence[str]]] = [
            ("MHz", [_mhz(hz) for hz in frequencies])
        ]
        for run, each in zip(runs, found, strict=True):
            summaries = [_summary(each.get(hz, [])) for hz in frequencies]
            columns += [
                (f"{run.letter} mean", [mean for mean, _ in summaries]),
                (f"{run.letter} spread", [spread for _, spread in summaries]),
            ]
        drawn += _table(
            f"{TITLE}: the mean errors, dB", [SIGN_NOTE, SPREAD_NOTE], columns
        )
    for run in runs:
        frequencies = _frequencies(run.errors)
        limits = [_shown(run.level_error_dB(hz), ".2f") for hz in frequencies]
        mismatches = [_shown(run.mismatch_dB(hz), ".3f") for hz in frequencies]
        factors = [f"{run.sensor_info.cf_at(hz):.2f}" for hz in frequencies]
        for levels in _table_levels(run.errors):
            drawn += _table(
                f"{TITLE}: the errors of {run.letter}, dB",
                [run.about(), SIGN_NOTE],
                [
                    *_values_columns(run.errors, levels),
                    ("CF %", factors),
                    ("gen. +/-", limits),
                    ("mism. +/-", mismatches),
                ],
            )
    first = runs[0]
    for run in runs[1:]:
        compared = difference(run, first)
        for levels in _table_levels(compared):
            drawn += _table(
                f"{run.letter} less {first.letter}, dB: positive,"
                f" {run.letter} reads above {first.letter}",
                [first.about(), run.about()],
                _values_columns(compared, levels),
            )
    return drawn


def pages(runs: Sequence[Reported]) -> list["Figure"]:
    """The report's pages, of one run or more."""
    first = runs[0]
    front = pdf_report.page(TITLE, [*(run.about() for run in runs), *headlines(runs)])
    _means_chart(front, runs)
    drawn = [front, _method_page(runs)]
    for run in runs:
        figure = pdf_report.page(
            f"{TITLE}: {run.letter} by level",
            [run.about(), f"Error: {_figures(run.errors)}"],
        )
        _levels_chart(
            figure,
            run.errors,
            y_label=ERROR_AXIS,
            above=READS_ABOVE,
            below=READS_BELOW,
            limits=_limits(run),
        )
        drawn.append(figure)
    for run in runs[1:]:
        if not (compared := difference(run, first)):
            continue
        figure = pdf_report.page(
            f"{TITLE}: {run.letter} less {first.letter} by level",
            [first.about(), run.about()],
        )
        _levels_chart(
            figure,
            compared,
            y_label=f"Error of {run.letter} less error of {first.letter} (dB)",
            above=f"above zero: {run.letter} reads above {first.letter}",
            below=f"below zero: {run.letter} reads below {first.letter}",
        )
        drawn.append(figure)
    return [*drawn, *_tables(runs)]


def _load(paths: Sequence[Path], sensors: Path, generators: Path) -> list[Reported]:
    """The runs of the files, lettered, each with its sensor's and its
    generator's file.  Raises ValueError for a run named twice, and
    FileNotFoundError for one, or a sensor's file, that is not there."""
    records = [path.with_name(f"{path.stem}.toml") for path in paths]
    if len({record.resolve() for record in records}) < len(records):
        raise ValueError("a run is named twice")
    found = []
    for letter, record in zip(LETTERS, records, strict=False):
        run = load_run(record)
        generator_path = generators / f"{run.generator}.toml"
        found.append(
            reported(
                letter,
                run,
                load_sensor(sensors / f"{run.sensor}.toml"),
                load_generator(generator_path) if generator_path.exists() else None,
            )
        )
    return found


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument(
        "runs", type=Path, nargs="+", metavar="RUN", help="its .toml or .csv"
    )
    p.add_argument(
        "--out",
        type=Path,
        metavar="FILE",
        help="the report, not written over (default, with one run: beside it, its"
        f" name and {REPORT_SUFFIX})",
    )
    p.add_argument("--sensors", type=checkout.path, default=str(RF_SENSORS / "sensors"))
    p.add_argument(
        "--generators", type=checkout.path, default=str(RF_SENSORS / "generators")
    )
    args = p.parse_args(argv)
    if len(args.runs) > MAX_RUNS:
        p.error(f"{len(args.runs)} runs, more than {MAX_RUNS}")
    if args.out is None and len(args.runs) > 1:
        p.error("--out names the report of more than one run")
    run_path: Path = args.runs[0]
    report = args.out or run_path.with_name(run_path.stem + REPORT_SUFFIX)
    try:
        pdf_report.check(report)
    except ImportError as error:
        sys.exit(str(error))
    if report.exists():
        raise FileExistsError(f"{report}: there already, not written over")
    runs = _load(args.runs, args.sensors, args.generators)
    pdf_report.write(pages(runs), report, title=TITLE)
    print(SIGN_NOTE)
    for line in [*(run.about() for run in runs), *headlines(runs)]:
        print(line)
    print(f"written to {report}")
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
