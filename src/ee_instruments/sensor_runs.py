"""The calibration runs in rf_sensors/runs/ as cal_rf_sensor writes them, a
.toml of settings and a .csv of readings, and the generator files in
rf_sensors/generators/: what check_sensors and report_sensors read.
"""

import csv
import math
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from ee_instruments import csv_comments
from ee_instruments.rf_sensor import SensorInfo, corrected_dBm
from ee_instruments.units import HZ_PER_MHZ


@dataclass(frozen=True)
class Generator:
    """A generator's data sheet: its output VSWR and its level error."""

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


class LevelError(NamedTuple):
    """One reading of a run: the reading, corrected, less the level set."""

    hz: float
    level_dBm: float
    dB: float


@dataclass(frozen=True)
class Run:
    # The files' name, without a suffix.
    name: str
    # The settings, the .toml whole.
    record: dict[str, Any]
    # Each reading: Hz, the level set and the reading at a 100% cal factor.
    readings: list[tuple[float, float, float]]

    @property
    def sensor(self) -> str:
        """The sensor file's name, without its suffix."""
        return str(self.record["sensor"])

    @property
    def generator(self) -> str:
        return str(self.record["generator"])

    def errors(self, sensor_info: SensorInfo) -> list[LevelError]:
        """Each reading's error, corrected by the sensor file's cal factor
        as it is now, not the one in the run's CSV."""
        return [
            LevelError(
                hz,
                level_dBm,
                corrected_dBm(measured_dBm, sensor_info.cf_at(hz)) - level_dBm,
            )
            for hz, level_dBm, measured_dBm in self.readings
        ]


def load_generator(path: Path) -> Generator:
    with path.open("rb") as file:
        data = tomllib.load(file)
    bands = sorted(
        (band["max_mhz"] * HZ_PER_MHZ, float(band["dB"]))
        for band in data["level_error"]
    )
    return Generator(data["name"], float(data["vswr"]), bands)


def load_run(record_path: Path) -> Run:
    """The run whose settings are in `record_path`, its CSV beside it."""
    with record_path.open("rb") as file:
        record = tomllib.load(file)
    with record_path.with_suffix(".csv").open() as file:
        readings = [
            (
                float(row["hz"]),
                float(row["power_level_dBm"]),
                float(row["measured_dBm"]),
            )
            for row in csv.DictReader(csv_comments.uncommented(file))
        ]
    return Run(record_path.stem, record, readings)


def mismatch_dB(generator: Generator, rho: float) -> float:
    """The mismatch limit between generator and a sensor of a reflection
    coefficient, as a magnitude: the larger of its two sides, the reading
    low by 1 - rho*rho."""
    return -20 * math.log10(1 - generator.rho * rho)
