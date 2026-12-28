"""The bjt command's results: a CSV file a device and test (`write()`,
`load()`), what is reported of them (`hfe_at()`, `Sample`), and how alike
the devices of a part are (`match()`).

A file is comment lines of `# name: value`, every setting of the run among
them, then a row a pulse (`COLUMNS`).  Currents and voltages are
magnitudes.
"""

import csv
import itertools
import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ee_instruments import csv_comments
from ee_instruments.bjt_bench import Reading
from ee_instruments.bjt_profile import Kind, Profile, Tolerances
from ee_instruments.units import PERCENT

COLUMNS = (
    "time",
    "ib_set_a",
    "ib_a",
    "vce_set_v",
    "ic_set_a",
    "vce_v",
    "ic_a",
    "limited",
    "hfe",
)
# The comments a file is known by.
PART, SAMPLE, TEST, STARTED = "part", "sample", "test", "started"
FLAG = {"0": False, "1": True}
NUMBER = "{:.7g}"
# Within a file's name.
STAMP = "%Y%m%dT%H%M%S"


@dataclass(frozen=True, kw_only=True)
class Run:
    """A test of a device."""

    part: str
    sample: str
    test: Kind
    started: datetime
    readings: list[Reading]
    # What else the file says of itself: the settings, the instruments.
    notes: Mapping[str, str] = field(default_factory=dict)

    def file_name(self) -> str:
        stamp = self.started.strftime(STAMP)
        return f"{self.part}_{self.sample}_{self.test}_{stamp}.csv"


def shown(value: float | None) -> str:
    """A cell; empty for None."""
    return "" if value is None else NUMBER.format(value)


def write_rows(
    path: Path,
    notes: Mapping[str, str],
    columns: Sequence[str],
    rows: Iterable[Sequence[object]],
) -> None:
    """Write a file of comments and rows, not over one there."""
    with path.open("x", newline="") as file:
        file.write(csv_comments.revision())
        for name, value in notes.items():
            file.write(csv_comments.line(f"{name}: {value}"))
        table = csv.writer(file, lineterminator="\n")
        table.writerow(columns)
        table.writerows(rows)


def write(run: Run, directory: Path) -> Path:
    """Write a run's file in `directory`, not over one there."""
    path = directory / run.file_name()
    known = {
        PART: run.part,
        SAMPLE: run.sample,
        TEST: run.test.value,
        STARTED: run.started.isoformat(),
    }
    write_rows(
        path,
        {**known, **run.notes},
        COLUMNS,
        (
            (
                each.time.isoformat(timespec="milliseconds"),
                shown(each.ib_set_a),
                shown(each.ib_a),
                shown(each.vce_set_v),
                shown(each.ic_set_a),
                shown(each.vce_v),
                shown(each.ic_a),
                int(each.limited),
                shown(each.hfe),
            )
            for each in run.readings
        ),
    )
    return path


def _optional(text: str) -> float | None:
    return float(text) if text else None


def _notes(lines: Iterable[str]) -> dict[str, str]:
    """What the comment lines say, by name."""
    notes = {}
    for each in lines:
        if each.startswith(csv_comments.COMMENT):
            name, _, value = each.removeprefix(csv_comments.COMMENT).partition(":")
            notes[name.strip()] = value.strip()
    return notes


def named_test(path: Path) -> str | None:
    """The test a file says it is of; None if it says none."""
    return _notes(path.read_text().splitlines()).get(TEST)


def load(path: Path) -> Run:
    """A run from its file.  Raises ValueError for one that is not."""
    lines = path.read_text().splitlines()
    notes = _notes(lines)
    try:
        rows = csv.DictReader(csv_comments.uncommented(lines))
        return Run(
            part=notes.pop(PART),
            sample=notes.pop(SAMPLE),
            test=Kind(notes.pop(TEST)),
            started=datetime.fromisoformat(notes.pop(STARTED)),
            readings=[
                Reading(
                    time=datetime.fromisoformat(row["time"]),
                    ib_set_a=float(row["ib_set_a"]),
                    ib_a=float(row["ib_a"]),
                    vce_set_v=_optional(row["vce_set_v"]),
                    ic_set_a=_optional(row["ic_set_a"]),
                    vce_v=float(row["vce_v"]),
                    ic_a=float(row["ic_a"]),
                    limited=FLAG[row["limited"]],
                )
                for row in rows
            ],
            notes=notes,
        )
    except KeyError as error:
        raise ValueError(f"{path}: not a bjt file: lacks {error}") from error
    except (TypeError, ValueError) as error:
        raise ValueError(f"{path}: not a bjt file: {error}") from error


def hfe_at(readings: Iterable[Reading], ic_a: float) -> float | None:
    """hFE at an IC, between the readings either side, each axis
    logarithmic; None for an IC they do not span.  A reading at the
    clamp is left out: its IC is not the device's."""
    points = sorted(
        (each.ic_a, each.hfe)
        for each in readings
        if each.hfe is not None and not each.limited
    )
    for (low, hfe_low), (high, hfe_high) in itertools.pairwise(points):
        if low <= ic_a <= high:
            if low == high:
                return hfe_low
            part = math.log(ic_a / low) / math.log(high / low)
            return math.exp((1 - part) * math.log(hfe_low) + part * math.log(hfe_high))
    return None


@dataclass(frozen=True, kw_only=True)
class Sample:
    """A device's results at the profile's points; None for hFE at an IC
    not reached, or VCE(sat) of a device not saturated."""

    part: str
    sample: str
    # By IC, A.  A test not run is empty.
    hfe: Mapping[float, float | None]
    vce_sat_v: Mapping[float, float | None]


def latest(runs: Iterable[Run]) -> list[Run]:
    """The latest run of each test of each device, in the order of its
    part, sample and test."""
    found = {}
    for run in sorted(runs, key=lambda run: run.started):
        found[run.part, run.sample, run.test] = run
    return [found[key] for key in sorted(found)]


def samples(runs: Iterable[Run], profile: Profile) -> list[Sample]:
    """Each device's results, by its latest run of each test, in the order
    of its part and sample."""
    devices: dict[tuple[str, str], dict[Kind, Run]] = {}
    for run in latest(runs):
        devices.setdefault((run.part, run.sample), {})[run.test] = run
    found = []
    for (part, sample), tests in devices.items():
        hfe: dict[float, float | None] = {}
        if Kind.HFE in tests and profile.hfe is not None:
            readings = tests[Kind.HFE].readings
            hfe = {ic_a: hfe_at(readings, ic_a) for ic_a in profile.hfe.ic_points_a}
        vce_sat_v: dict[float, float | None] = {}
        if Kind.SATURATION in tests:
            vce_sat_v = {
                each.ic_set_a: None if each.limited else each.vce_v
                for each in tests[Kind.SATURATION].readings
                if each.ic_set_a is not None
            }
        found.append(Sample(part=part, sample=sample, hfe=hfe, vce_sat_v=vce_sat_v))
    return found


@dataclass(frozen=True, kw_only=True)
class Pair:
    """Two devices of a part, and how far apart they are."""

    first: Sample
    second: Sample
    # The largest differences over the points both have: hFE's as a percent
    # of their mean.  None if they share none.
    hfe_percent: float | None
    vce_sat_v: float | None
    # Why they do not match; empty if they do.
    reasons: tuple[str, ...]

    def distance(self, tolerances: Tolerances) -> float:
        """The larger difference, as a part of its tolerance."""
        return max(
            (self.hfe_percent or 0.0) / tolerances.hfe_percent,
            (self.vce_sat_v or 0.0) / tolerances.vce_sat_v,
        )


def _shared(
    first: Mapping[float, float | None], second: Mapping[float, float | None]
) -> tuple[list[tuple[float, float, float]], list[float]]:
    """The points both have, (IC, first's, second's), and the ICs of those
    that only one has."""
    both, one = [], []
    for ic_a in sorted({*first, *second}):
        a, b = first.get(ic_a), second.get(ic_a)
        if a is not None and b is not None:
            both.append((ic_a, a, b))
        elif a is not None or b is not None:
            one.append(ic_a)
    return both, one


def pair(first: Sample, second: Sample, tolerances: Tolerances) -> Pair:
    reasons = []
    gains, gains_missing = _shared(first.hfe, second.hfe)
    drops, drops_missing = _shared(first.vce_sat_v, second.vce_sat_v)
    hfe_percent = max(
        (PERCENT * abs(a - b) / statistics.fmean((a, b)) for _, a, b in gains),
        default=None,
    )
    vce_sat_v = max((abs(a - b) for _, a, b in drops), default=None)
    if hfe_percent is not None and hfe_percent > tolerances.hfe_percent:
        reasons.append(f"hFE {hfe_percent:.1f}% apart")
    if vce_sat_v is not None and vce_sat_v > tolerances.vce_sat_v:
        reasons.append(f"VCE(sat) {vce_sat_v:.3f} V apart")
    reasons += [f"only one has hFE at {ic_a:g} A" for ic_a in gains_missing]
    reasons += [f"only one has VCE(sat) at {ic_a:g} A" for ic_a in drops_missing]
    if hfe_percent is None and vce_sat_v is None:
        reasons.append("no point in common")
    return Pair(
        first=first,
        second=second,
        hfe_percent=hfe_percent,
        vce_sat_v=vce_sat_v,
        reasons=tuple(reasons),
    )


def match(found: Sequence[Sample], tolerances: Tolerances) -> list[Pair]:
    """Every pair of devices of the same part: those that match first,
    the nearest first."""
    pairs = [
        pair(first, second, tolerances)
        for first, second in itertools.combinations(found, 2)
        if first.part == second.part
    ]
    return sorted(
        pairs, key=lambda each: (bool(each.reasons), each.distance(tolerances))
    )


def ranked(found: Iterable[Sample]) -> list[Sample]:
    """By part, then the highest geometric mean hFE over its points first;
    one with no hFE last."""

    def rank(sample: Sample) -> tuple[str, float]:
        gains = [each for each in sample.hfe.values() if each is not None]
        mean = statistics.geometric_mean(gains) if gains else 0.0
        return sample.part, -mean

    return sorted(found, key=rank)
