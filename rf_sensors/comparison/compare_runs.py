"""Compare the calibration runs of the sensors across generators and meters.

Writes index.html, a page that stands alone, from template.html and the runs
in `rf_sensors/runs/`:

    uv run python rf_sensors/comparison/compare_runs.py

An error is the corrected reading less the level set, in dB.  Each reading is
corrected by the cal factor in the sensor's file as it is now, not by the one
in the run.  The template holds the prose; `{{name}}` in it is a number or a
table from here.
"""

import csv
import json
import math
import re
import statistics
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from ee_instruments.cal_backups import CAL_BACKUPS
from ee_instruments.cal_rf_sensor import NEAR_MINIMUM_DB
from ee_instruments.correction_table import SavedTable
from ee_instruments.rf_sensor import load_sensor

HERE = Path(__file__).parent
RUNS = HERE.parent / "runs"
SENSOR_FILES = HERE.parent / "sensors"

MINUS = "\u2212"
APOSTROPHE = "\u2019"

# The setups, by the names the page's script uses.
HP8663A_436A = "8663A/436A"
SMB_436A = "SMB/436A"
SMB_E4418B = "SMB/E4418B"
SETUPS = (HP8663A_436A, SMB_436A, SMB_E4418B)
# The E4418B's earlier runs, zeroed once a level: not one of the setups.
ZEROED_ONCE = "SMB/E4418B once"

S8482A = "8482A_SN2652A12432"
S8484A = "8484A_SN2237A11252"
S8481H_09730 = "8481H_SN2703A09730"
S8481H_13236 = "8481H_SN2703A13236"

# The E4418B's runs of each sensor: zeroed once a level, then before each
# point near the sensor's minimum.
E4418B_RUNS = {
    S8482A: ("20261224", "20261224T192348"),
    S8484A: ("20261224", "20261224T194513"),
    S8481H_09730: ("20261224T165023", "20261224T173421"),
    S8481H_13236: ("20261224", "20261224T183420"),
}

# The E4418B's standard table for the 8482A, an average over many sensors, as
# read from the meter.  It has none for the 8481H or the 8484A.
AVERAGE_8482A = "E4418B_SNGB40206828_20261225_table_HP8482A.json"

# 8481H SN2703A13236 does not repeat between connections above this.
SUSPECT_ABOVE_HZ = 13e9
# The meters' difference is averaged below and above this, the 8482A's top.
METERS_SPLIT_HZ = 4.2e9
DIP_HZ = (12e9, 12.4e9)
# What the page's title says of the meters and of the generators.
AGREEMENT_DB = 0.2

# An error in dB, by the level set in dBm and the frequency in Hz.
Errors: TypeAlias = dict[tuple[float, float], float]
# A level in dBm, a frequency in Hz and a difference in dB.
Difference: TypeAlias = tuple[float, float, float]


@dataclass(frozen=True, kw_only=True)
class Sensor:
    """A sensor and its runs."""

    serial: str
    name: str
    min_dBm: float
    # By setup, and ZEROED_ONCE.
    errors: dict[str, Errors]
    # The label's cal factors, %, by frequency in Hz.
    label: dict[float, float]

    def is_near_minimum(self, level_dBm: float) -> bool:
        return level_dBm <= self.min_dBm + NEAR_MINIMUM_DB

    def lowest_dBm(self) -> float:
        return min(level for level, _ in self.errors[SMB_E4418B])


def _read_run(path: Path, cal_factor: Callable[[float], float]) -> Errors:
    with path.open() as f:
        rows = list(csv.DictReader(line for line in f if not line.startswith("#")))
    errors = {}
    for row in rows:
        level, hz = float(row["power_level_dBm"]), float(row["hz"])
        correction = 10 * math.log10(cal_factor(hz) / 100)
        errors[level, hz] = float(row["measured_dBm"]) - correction - level
    return errors


def load(stem: str) -> Sensor:
    """The sensor of a file in `rf_sensors/sensors/`, with its runs."""
    info = load_sensor(SENSOR_FILES / f"{stem}.toml")
    once, zeroed = E4418B_RUNS[stem]
    runs = {
        HP8663A_436A: "hp8663a_20250513",
        SMB_436A: "rssmb100a_20250513",
        ZEROED_ONCE: f"rssmb100a_{once}",
        SMB_E4418B: f"rssmb100a_{zeroed}",
    }
    model, serial = stem.split("_SN")
    return Sensor(
        serial=serial[-5:],
        name=f"{model} {APOSTROPHE}{serial[-5:]}",
        min_dBm=info.min_dBm,
        errors={
            setup: _read_run(RUNS / f"sensor_{stem}_{run}.csv", info.cf_at)
            for setup, run in runs.items()
        },
        label={point.hz: point.cf_percent for point in sorted(info.cal_points)},
    )


def average_8482a_table() -> dict[float, float]:
    """The average 8482A's cal factors, %, by frequency in Hz."""
    path = CAL_BACKUPS / AVERAGE_8482A
    return dict(SavedTable.parse(path.read_text(encoding="ascii")).table.points)


def differences(sensor: Sensor, setup: str, less: str) -> list[Difference]:
    """One setup's errors less another's, at the levels free of zero drift."""
    a, b = sensor.errors[setup], sensor.errors[less]
    return [
        (level, hz, a[level, hz] - b[level, hz])
        for level, hz in sorted(a.keys() & b.keys())
        if not sensor.is_near_minimum(level)
    ]


def _gap(errors: Errors) -> dict[float, float]:
    """The lowest level's error less the next level's, by frequency."""
    lowest, following = sorted({level for level, _ in errors})[:2]
    return {
        hz: error - errors[following, hz]
        for (level, hz), error in errors.items()
        if level == lowest and (following, hz) in errors
    }


def drift(sensor: Sensor) -> tuple[float, float]:
    """The largest gap of the lowest level, zeroed once and before each point."""
    once = _gap(sensor.errors[ZEROED_ONCE])
    zeroed = _gap(sensor.errors[SMB_E4418B])
    common = once.keys() & zeroed.keys()
    return max(abs(once[hz]) for hz in common), max(abs(zeroed[hz]) for hz in common)


def _signed(value: float) -> str:
    rounded = round(value, 2)
    sign = MINUS if rounded < 0 else "+" if rounded > 0 else ""
    return f"{sign}{abs(value):.2f}"


def _range(values: Iterable[float]) -> str:
    ordered = sorted(values)
    return f"{_signed(ordered[0])} to {_signed(ordered[-1])}"


def _whole(level_dBm: float) -> str:
    return f"{level_dBm:.0f}".replace("-", MINUS)


def _ghz(hz: float) -> float:
    return float(f"{hz / 1e9:.6g}")


def _points(values: Iterable[Difference]) -> list[list[float]]:
    return [[level, _ghz(hz), round(value, 3)] for level, hz, value in values]


def _at_0_dBm(sensor: Sensor, setup: str) -> dict[float, float]:
    errors = sensor.errors[setup].items()
    return {hz: error for (level, hz), error in sorted(errors) if level == 0}


def _cal_factors(points: dict[float, float]) -> list[list[float]]:
    return [[_ghz(hz), percent] for hz, percent in points.items()]


def _label(sensor: Sensor) -> dict[str, object]:
    return {"n": f"{sensor.name}, label", "p": _cal_factors(sensor.label)}


def _coverage(sensors: list[Sensor]) -> str:
    """The rows of the table of what was measured."""
    rows = []
    for sensor in sensors:
        cells = []
        for setup in SETUPS:
            errors = sensor.errors[setup]
            frequencies = [hz for _, hz in errors]
            levels = ", ".join(
                _whole(level) for level in sorted({q[0] for q in errors})
            )
            cells.append(
                f"<td>{len(errors)} readings<br><span class='off'>"
                f"{min(frequencies) / 1e6:g} MHz to {_ghz(max(frequencies)):g} GHz"
                f"<br>{levels} dBm</span></td>"
            )
        rows.append(
            f"<tr><td>{sensor.name}</td>{''.join(cells)}"
            "<td class='off'>Not measured</td></tr>"
        )
    return "".join(rows)


def values(sensors: dict[str, Sensor]) -> dict[str, str]:
    """What the template's `{{name}}`s stand for."""
    ordered = list(sensors.values())
    suspect = sensors[S8481H_13236]
    meters = {s.name: differences(s, SMB_E4418B, SMB_436A) for s in ordered}
    suspect_meters = meters.pop(suspect.name)
    meters[f"{APOSTROPHE}13236 to 13 GHz"] = [
        d for d in suspect_meters if d[1] <= SUSPECT_ABOVE_HZ
    ]
    good = [d for group in meters.values() for d in group]
    above = [d for d in suspect_meters if d[1] > SUSPECT_ABOVE_HZ]
    meters[f"{APOSTROPHE}13236 above 13 GHz"] = above
    generators = [d for s in ordered for d in differences(s, HP8663A_436A, SMB_436A)]
    for difference in (*good, *generators):
        if round(abs(difference[2]), 3) > AGREEMENT_DB:
            raise ValueError(f"the page's title does not hold: {difference}")
    dip = [
        error
        for s in ordered
        for setup in (SMB_436A, SMB_E4418B)
        for (level, hz), error in s.errors[setup].items()
        if hz in DIP_HZ and not s.is_near_minimum(level)
    ]
    dip_text = f"{_signed(max(dip))} to {_signed(min(dip))} dB"
    drifts = {s.name: drift(s) for s in ordered}
    connections = [
        _at_0_dBm(suspect, SMB_436A),
        _at_0_dBm(suspect, ZEROED_ONCE),
        _at_0_dBm(suspect, SMB_E4418B),
        _at_0_dBm(sensors[S8481H_09730], SMB_E4418B),
    ]
    data = {
        "sensors": [
            {
                "id": s.serial,
                "n": s.name,
                "min": s.min_dBm,
                "low": s.lowest_dBm(),
                "p": {
                    setup: _points((*q, e) for q, e in sorted(s.errors[setup].items()))
                    for setup in SETUPS
                },
            }
            for s in ordered
        ],
        "strip": [
            {
                "n": name,
                "mean": round(statistics.mean(d[2] for d in group), 4),
                "p": _points(group),
            }
            for name, group in meters.items()
        ],
        "drift": [
            {
                "n": f"{s.name}, {_whole(s.lowest_dBm())} dBm",
                "a": round(drifts[s.name][0], 3),
                "b": round(drifts[s.name][1], 3),
            }
            for s in ordered
        ],
        "con": [[[_ghz(hz), round(e, 3)] for hz, e in c.items()] for c in connections],
        "dip": dip_text,
        # The charts of cal factors: the 8482A and the average one, then both
        # 8481H.
        "cal": [
            [
                {"n": "Average 8482A", "p": _cal_factors(average_8482a_table())},
                _label(sensors[S8482A]),
            ],
            [_label(sensors[S8481H_09730]), _label(sensors[S8481H_13236])],
        ],
    }

    def mean_error(sensor: Sensor, setup: str, hz: float) -> str:
        return _signed(
            statistics.mean(
                error
                for (level, at), error in sensor.errors[setup].items()
                if at == hz and not sensor.is_near_minimum(level)
            )
        )

    largest = max(generators, key=lambda d: abs(d[2]))
    result = {
        "meters_mean": _signed(statistics.mean(d[2] for d in good)),
        "meters_range": _range(d[2] for d in good),
        "generators_mean": _signed(statistics.mean(d[2] for d in generators)),
        "generators_range": _range(d[2] for d in generators),
        "generators_count": str(len(generators)),
        "generators_largest": _signed(largest[2]),
        "generators_largest_mhz": f"{largest[1] / 1e6:.0f}",
        "dip": dip_text,
        "meters_low": _signed(
            statistics.mean(d[2] for d in good if d[1] <= METERS_SPLIT_HZ)
        ),
        "meters_high": _signed(
            statistics.mean(d[2] for d in good if d[1] > METERS_SPLIT_HZ)
        ),
        "meters_8482a": _signed(
            statistics.mean(d[2] for d in meters[sensors[S8482A].name])
        ),
        "suspect_range": _range(d[2] for d in above),
        "repeat": "{:.2f}".format(
            max(
                abs(d[2]) for d in differences(sensors[S8484A], SMB_E4418B, ZEROED_ONCE)
            )
        ),
        "low_8663a": mean_error(sensors[S8482A], HP8663A_436A, 1e5),
        "low_smb": mean_error(sensors[S8482A], SMB_436A, 1e5),
        "coverage": _coverage(ordered),
        "data": json.dumps(data, separators=(",", ":")),
    }
    for stem, key in ((S8481H_09730, "09730"), (S8481H_13236, "13236")):
        once, zeroed = drifts[sensors[stem].name]
        result[f"once_{key}"], result[f"zeroed_{key}"] = f"{once:.2f}", f"{zeroed:.2f}"
    average_8482a, label_8482a = average_8482a_table(), sensors[S8482A].label
    if average_8482a.keys() != label_8482a.keys():
        raise ValueError("the average 8482A's frequencies are not the label's")
    # What a reading corrected by the average table is over one by the label.
    shift = {
        hz: 10 * math.log10(label_8482a[hz] / percent)
        for hz, percent in average_8482a.items()
    }
    largest_low = max(
        abs(label_8482a[hz] - average_8482a[hz]) for hz in shift if hz <= 1e9
    )
    result["average_low_points"] = f"{largest_low:.1f}"
    # The other sensors have no point at 4.2 GHz.
    for whole_ghz in (3, 4):
        result[f"others_{whole_ghz}"] = _range(
            float(mean_error(s, SMB_E4418B, whole_ghz * 1e9).replace(MINUS, "-"))
            for s in ordered
            if s is not sensors[S8482A]
        )
    for ghz, key in ((3, "3"), (4.2, "4")):
        hz = ghz * 1e9
        result[f"average_{key}"] = f"{average_8482a[hz]:g}"
        result[f"label_{key}"] = f"{label_8482a[hz]:g}"
        result[f"shift_{key}"] = _signed(shift[hz])
        error = mean_error(sensors[S8482A], SMB_E4418B, hz)
        result[f"label_error_{key}"] = error
        result[f"average_error_{key}"] = _signed(
            float(error.replace(MINUS, "-")) + shift[hz]
        )
    first, second = sensors[S8481H_09730].label, sensors[S8481H_13236].label
    if first.keys() != second.keys():
        raise ValueError("the two 8481H labels' frequencies differ")
    apart = max(abs(first[hz] - second[hz]) for hz in first if hz <= 15e9)
    result["labels_apart"] = f"{apart:.1f}"
    for ghz in (16, 17):
        result[f"first_{ghz}"] = f"{first[ghz * 1e9]:.1f}"
        result[f"second_{ghz}"] = f"{second[ghz * 1e9]:.1f}"
    for ghz in (15, 17, 18):
        for i, connection in enumerate(connections[:3], start=1):
            result[f"con{i}_{ghz}"] = _signed(connection[ghz * 1e9])
    return result


def fill(template: str, text: dict[str, str]) -> bytes:
    """The page: the template with each `{{name}}` replaced, in ASCII."""
    page = re.sub(r"\{\{(\w+)\}\}", lambda match: text[match[1]], template)
    return page.encode("ascii", "xmlcharrefreplace")


def main() -> None:
    text = values({stem: load(stem) for stem in E4418B_RUNS})
    template = (HERE / "template.html").read_text(encoding="ascii")
    out = HERE / "index.html"
    out.write_bytes(fill(template, text))
    print(f"written: {out}")


if __name__ == "__main__":
    main()
