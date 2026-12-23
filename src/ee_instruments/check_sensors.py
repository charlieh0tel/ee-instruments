"""Check each sensor's factory cal factors against the calibration runs.

    check_sensors [--sensors DIR] [--generators DIR] [--runs DIR]

For each run (rf_sensors/runs/*.toml, with its CSV) and frequency, the
residual is the mean over levels of the reading, corrected by the sensor
file's cal factor there, less the level set.  The cal factor comes from the
sensor file as it is now, not the run's CSV, so a corrected label value
reaches the check.
A factory point is:

    suspect    if a run's residual exceeds the generator's level error plus the
               mismatch between generator and sensor, or the sensor sits apart
               from the other sensors run on the same generator at the same
               frequency (a shared offset is the generator's; one sensor's alone
               is the sensor's), each sensor counting once there, by the mean
               of its runs;
    trusted    if every run of it is within both;
    consistent if so, but its CF% was not fully legible: the runs agree with the
               value, but are too coarse to prove it;
    unchecked  if no run measured it.

A residual that is not a number (a reading or a level in the run's CSV that
is not one) makes its point suspect.

A sensor file's suspect_above_mhz marks every point above it suspect, with
its suspect_why, whatever the runs say.

Writes `rf_sensors/sensors/checks/<sensor>.toml`, read by measure_power, and
prints the suspect points.
"""

import argparse
import csv
import math
import statistics
import sys
import tomllib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from ee_instruments import cli, csv_comments
from ee_instruments.rf_sensor import (
    RF_SENSORS,
    SensorInfo,
    corrected_dBm,
    load_sensor,
    toml_text,
    toml_value,
)
from ee_instruments.units import HZ_PER_MHZ

# At least this many sensors, the checked one included, on one generator at
# one frequency, for a consensus.
CONSENSUS_SENSORS = 3
# A point's residual varies about this much from level to level (0.1 dB in
# the 2025-05-13 runs), so sensors are allowed this much apart beyond their
# mismatch.
REPEATABILITY_DB = 0.1
# Assumed where a label gives no Rho: worse than any on these labels (up to
# 0.123).
UNKNOWN_RHO = 0.2
# Where the check files are, in the sensor files' directory.
CHECKS_DIRECTORY = "checks"
SUSPECT, TRUSTED, CONSISTENT, UNCHECKED = (
    "suspect",
    "trusted",
    "consistent",
    "unchecked",
)


@dataclass(frozen=True)
class Generator:
    name: str
    vswr: float
    # (max Hz, level error dB), by rising frequency.
    level_error: list[tuple[float, float]]

    @property
    def rho(self) -> float:
        return (self.vswr - 1) / (self.vswr + 1)

    def level_error_dB(self, hz: float) -> float:
        for max_hz, error_dB in self.level_error:
            if hz <= max_hz:
                return error_dB
        raise ValueError(
            f"{self.name}: no level error given at {hz / HZ_PER_MHZ:g} MHz"
        )


@dataclass(frozen=True)
class Residual:
    """One run's mean residual at one frequency."""

    run: str
    sensor: str
    generator: str
    hz: float
    dB: float


def _load_generator(path: Path) -> Generator:
    with path.open("rb") as file:
        data = tomllib.load(file)
    bands = sorted(
        (band["max_mhz"] * HZ_PER_MHZ, float(band["dB"]))
        for band in data["level_error"]
    )
    return Generator(data["name"], float(data["vswr"]), bands)


def _mismatch_dB(generator: Generator, rho: float) -> float:
    """The mismatch limit between generator and sensor, as a magnitude:
    the larger of its two sides, the reading low by 1 - rho*rho."""
    if math.isnan(rho):
        rho = UNKNOWN_RHO
    return -20 * math.log10(1 - generator.rho * rho)


def _run_residuals(record_path: Path, sensors: dict[str, SensorInfo]) -> list[Residual]:
    with record_path.open("rb") as file:
        record = tomllib.load(file)
    sensor = sensors[record["sensor"]]
    errors: dict[float, list[float]] = defaultdict(list)
    with record_path.with_suffix(".csv").open() as file:
        for row in csv.DictReader(csv_comments.uncommented(file)):
            hz = float(row["hz"])
            reading = corrected_dBm(float(row["measured_dBm"]), sensor.cf_at(hz))
            errors[hz].append(reading - float(row["power_level_dBm"]))
    return [
        Residual(
            record_path.stem,
            record["sensor"],
            record["generator"],
            hz,
            statistics.fmean(values),
        )
        for hz, values in errors.items()
    ]


def check(
    sensors: dict[str, SensorInfo],
    generators: dict[str, Generator],
    residuals: list[Residual],
) -> dict[str, list[dict[str, object]]]:
    """Per sensor, each factory point's verdict and why."""
    rhos = {
        name: {point.hz: point.rho for point in sensor.cal_points}
        for name, sensor in sensors.items()
    }
    by_place = defaultdict(list)
    for residual in residuals:
        by_place[residual.generator, residual.hz].append(residual)
    found = defaultdict(list)
    for residual in residuals:
        generator = generators[residual.generator]
        own = _mismatch_dB(generator, rhos[residual.sensor].get(residual.hz, math.nan))
        limit = generator.level_error_dB(residual.hz) + own
        reasons = []
        if not math.isfinite(residual.dB):
            # Of a reading or a level in the run that is not a number,
            # which no comparison below finds.
            reasons.append(f"residual {residual.dB} dB is not a number")
        if abs(residual.dB) > limit:
            reasons.append(
                f"{residual.dB:+.2f} dB beyond {generator.name}'s {limit:.2f}"
            )
        # The median of all the sensors there, this one included, each
        # sensor counted once however many runs it has (the mean of them):
        # with three, one sensor apart cannot drag it.
        here = by_place[residual.generator, residual.hz]
        by_sensor = defaultdict(list)
        for r in here:
            by_sensor[r.sensor].append(r.dB)
        if len(by_sensor) >= CONSENSUS_SENSORS:
            apart = residual.dB - statistics.median(
                statistics.fmean(values) for values in by_sensor.values()
            )
            theirs = max(
                _mismatch_dB(generator, rhos[r.sensor].get(r.hz, math.nan))
                for r in here
                if r.sensor != residual.sensor
            )
            allowed = own + theirs + REPEATABILITY_DB
            if abs(apart) > allowed:
                reasons.append(
                    f"{apart:+.2f} dB from the sensors' median, beyond {allowed:.2f}"
                )
        found[residual.sensor, residual.hz].append((residual, reasons))
    checks = {}
    for name, sensor in sensors.items():
        points = []
        for point in sensor.cal_points:
            runs = found.get((name, point.hz), [])
            reasons = [reason for _, rs in runs for reason in rs]
            above = sensor.suspect_above_hz
            if above is not None and point.hz > above:
                reasons.append(
                    f"above {above / HZ_PER_MHZ:g} MHz: {sensor.suspect_why}"
                )
            if reasons:
                verdict = SUSPECT
            elif not runs:
                verdict = UNCHECKED
            elif point.cf_confidence != "read":
                verdict = CONSISTENT
            else:
                verdict = TRUSTED
            entry: dict[str, object] = {
                "mhz": point.hz / HZ_PER_MHZ,
                "verdict": verdict,
            }
            if runs:
                entry["residuals_dB"] = [round(r.dB, 3) for r, _ in runs]
                entry["runs"] = [r.run for r, _ in runs]
            if reasons:
                entry["why"] = "; ".join(reasons)
            points.append(entry)
        checks[name] = points
    return checks


def _check_text(sensor: str, points: list[dict[str, object]]) -> str:
    lines = [
        "# Written by check_sensors from the calibration runs; do not edit.",
        toml_text({"sensor": sensor}).rstrip(),
        "points = [",
    ]
    for point in points:
        fields = ", ".join(
            f"{key} = {toml_value(value)}" for key, value in point.items()
        )
        lines.append(f"    {{ {fields} }},")
    return "\n".join(lines) + "\n]\n"


def check_path(sensor_path: Path) -> Path:
    """The check file of the sensor whose file is `sensor_path`."""
    return sensor_path.parent / CHECKS_DIRECTORY / sensor_path.name


def load_checks(path: Path) -> dict[float, str] | None:
    """A sensor's check file (`check_path()`): each factory point's
    verdict, by Hz; None if there is no file, the sensor not checked.
    Raises ValueError for a file that names another sensor than its own
    name does."""
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
    except FileNotFoundError:
        return None
    if data["sensor"] != path.stem:
        raise ValueError(f"{path}: the checks of {data['sensor']}, not {path.stem}")
    return {point["mhz"] * HZ_PER_MHZ: point["verdict"] for point in data["points"]}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--sensors", type=Path, default=RF_SENSORS / "sensors")
    p.add_argument("--generators", type=Path, default=RF_SENSORS / "generators")
    p.add_argument("--runs", type=Path, default=RF_SENSORS / "runs")
    args = p.parse_args(argv)
    sensors = {
        path.stem: load_sensor(path) for path in sorted(args.sensors.glob("*.toml"))
    }
    generators = {
        g.name: g for g in map(_load_generator, sorted(args.generators.glob("*.toml")))
    }
    residuals = [
        r
        for path in sorted(args.runs.glob("*.toml"))
        for r in _run_residuals(path, sensors)
    ]
    checks_dir = args.sensors / CHECKS_DIRECTORY
    checks_dir.mkdir(exist_ok=True)
    for name, points in check(sensors, generators, residuals).items():
        (checks_dir / f"{name}.toml").write_text(_check_text(name, points))
        for point in points:
            if point["verdict"] == SUSPECT:
                print(f"{name} {point['mhz']:g} MHz suspect: {point['why']}")
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
