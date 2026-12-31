"""An RF power sensor: its file in rf_sensors/sensors/, and correcting a power
meter's reading.

A sensor file holds the sensor's identity, range, the levels a calibration
run measures at, and its label's data: REF CF, the pad between POWER REF and
the sensor, and the cal factor at each frequency, with how legible it was.
"""

import dataclasses
import json
import math
import tomllib
from pathlib import Path
from typing import Any, NamedTuple

from ee_instruments import json_fields
from ee_instruments.units import HZ_PER_MHZ, PERCENT

# The meters' POWER REF output: 1 mW at 50 MHz.
POWER_REF_DBM = 0.0
# A POWER REF reading further than this from the expected one is warned about.
REFERENCE_TOLERANCE_DB = 0.05
# An 11708A's attenuation is 30 +/- 0.05 dB at 50 MHz, whichever sensor it
# came with (8480 Series Operating and Service Manual, table 1-2).
PAD_TOLERANCE_DB = 0.05
# At a level this much or less above a sensor's minimum the meter's zero has
# to be fresh.  Zeroed once, an 8481H at -5 dBm, 5 dB above its minimum,
# drifted by about 0.2 dB against 0 dBm over 18 points
# (docs/testing/hp_e4418b.md).
NEAR_MINIMUM_DB = 10.0
# How sure a factory value is: legible on the label; partly legible
# (cf_legible holds the digits read); or estimated.
CONFIDENCES = ("read", "partial", "inferred")
# The keys a sensor file may hold, at the top, in [factory] and in a point.
SENSOR_KEYS = {
    "model",
    "serial",
    "label_photo",
    "min_dBm",
    "max_dBm",
    "levels_dBm",
    "suspect_above_mhz",
    "suspect_why",
    "factory",
}
FACTORY_KEYS = {"ref_cf_percent", "reference_pad_dB", "points"}
POINT_KEYS = {"mhz", "cf_percent", "rho", "cf_confidence", "cf_legible"}


class CalPoint(NamedTuple):
    """One point of the label: Hz, CF%, Rho (NaN if not given) and how
    legible the CF% was."""

    hz: float
    cf_percent: float
    rho: float
    cf_confidence: str = "read"


@dataclasses.dataclass
class SensorInfo:
    model: str
    serial: str
    min_dBm: float
    max_dBm: float
    cal_points: list[CalPoint]
    # The label's REF CF, the cal factor at 50 MHz; None if not known.
    ref_cf_percent: float | None = None
    # Attenuation between POWER REF and the sensor (an 11708A is 30 dB).
    reference_pad_dB: float = 0.0
    # The levels a run measures at.
    levels_dBm: list[float] = dataclasses.field(default_factory=list)
    # Above this the sensor is judged unreliable, whatever its runs say, and
    # why; None if it is not.
    suspect_above_hz: float | None = None
    suspect_why: str = ""

    def bracket(self, hz: float) -> tuple[CalPoint, CalPoint]:
        """The label points either side of `hz`, or the one at it twice;
        raises ValueError outside the label's frequencies."""
        points = sorted(self.cal_points)
        if not points[0].hz <= hz <= points[-1].hz:
            raise ValueError(
                f"{hz / HZ_PER_MHZ:g} MHz is outside the label's"
                f" {points[0].hz / HZ_PER_MHZ:g} to {points[-1].hz / HZ_PER_MHZ:g} MHz"
            )
        for point in points:
            if point.hz == hz:
                return point, point
        for low, high in zip(points, points[1:], strict=False):
            if low.hz < hz < high.hz:
                return low, high
        raise AssertionError("unreachable: hz is within the points")

    def cf_at(self, hz: float) -> float:
        """The cal factor at `hz`, % : linear between the label's points."""
        low, high = self.bracket(hz)
        if low == high:
            return low.cf_percent
        fraction = (hz - low.hz) / (high.hz - low.hz)
        return low.cf_percent + fraction * (high.cf_percent - low.cf_percent)


def _unknown_keys(where: str, table: dict[str, Any], allowed: set[str]) -> None:
    if unknown := set(table) - allowed:
        raise ValueError(f"{where}: unknown keys {sorted(unknown)}")


def _point(where: str, point: dict[str, Any]) -> CalPoint:
    _unknown_keys(where, point, POINT_KEYS)
    confidence = point.get("cf_confidence", "read")
    if confidence not in CONFIDENCES:
        raise ValueError(f"{where}: cf_confidence {confidence!r} not in {CONFIDENCES}")
    if confidence == "partial" and "cf_legible" not in point:
        raise ValueError(f"{where}: a partial cf_percent needs cf_legible")
    # A cal factor that is not a number above 0 corrects no reading:
    # corrected_dBm() of NaN is NaN, which no comparison finds.
    cf_percent = json_fields.number(point, "cf_percent", where)
    if cf_percent <= 0:
        raise ValueError(f"{where}: cf_percent is not above 0: {cf_percent!r}")
    return CalPoint(
        float(point["mhz"]) * HZ_PER_MHZ,
        cf_percent,
        float(point.get("rho", math.nan)),
        confidence,
    )


def load_sensor(path: Path) -> SensorInfo:
    """A sensor file: identity, range, run levels and the label's data.
    Raises ValueError for a key unknown or missing, or a point's
    cf_percent that is not a finite number above 0."""
    with path.open("rb") as file:
        data = tomllib.load(file)
    try:
        _unknown_keys(str(path), data, SENSOR_KEYS)
        factory = data["factory"]
        _unknown_keys(f"{path} [factory]", factory, FACTORY_KEYS)
        points = [
            _point(f"{path} point {i}", point)
            for i, point in enumerate(factory["points"], 1)
        ]
        return SensorInfo(
            model=data["model"],
            serial=data["serial"],
            min_dBm=float(data["min_dBm"]),
            max_dBm=float(data["max_dBm"]),
            cal_points=points,
            ref_cf_percent=factory.get("ref_cf_percent"),
            reference_pad_dB=float(factory.get("reference_pad_dB", 0.0)),
            levels_dBm=[float(level) for level in data["levels_dBm"]],
            suspect_above_hz=(
                float(data["suspect_above_mhz"]) * HZ_PER_MHZ
                if "suspect_above_mhz" in data
                else None
            ),
            suspect_why=data.get("suspect_why", ""),
        )
    except KeyError as error:
        raise ValueError(f"{path}: missing {error}") from error


def is_near_minimum(level_dBm: float, *, min_dBm: float) -> bool:
    """Whether a level is NEAR_MINIMUM_DB or less above a sensor's minimum,
    or below it."""
    return level_dBm <= min_dBm + NEAR_MINIMUM_DB


def corrected_dBm(measured_dBm: float, cf_percent: float) -> float:
    """A reading taken at a 100% cal factor, corrected for a sensor that
    delivers `cf_percent` of the incident power: a ratio of powers, so an
    offset in dB."""
    return measured_dBm - 10 * math.log10(cf_percent / PERCENT)


def check_power(sensor_info: SensorInfo, power_dBm: float, what: str) -> None:
    """Raises ValueError for a power above the sensor's maximum, or NaN;
    `what` names it."""
    if not power_dBm <= sensor_info.max_dBm:
        raise ValueError(
            f"{what}, {power_dBm:g} dBm, is above the sensor's maximum,"
            f" {sensor_info.max_dBm:g} dBm"
        )


def expected_reference_dBm(sensor_info: SensorInfo) -> float | None:
    """What the meter reads on POWER REF, with its cal factor at 100%, after
    a 436A's CAL ADJ was set with the dial at the label's REF CF, or an
    E4418B was calibrated with that reference cal factor; None if the REF
    CF is not known."""
    if sensor_info.ref_cf_percent is None:
        return None
    return (
        POWER_REF_DBM
        - sensor_info.reference_pad_dB
        + 10 * math.log10(sensor_info.ref_cf_percent / PERCENT)
    )


def reference_tolerance_dB(sensor_info: SensorInfo) -> float:
    """How far the POWER REF reading may be from the expected one."""
    if sensor_info.reference_pad_dB:
        return REFERENCE_TOLERANCE_DB + PAD_TOLERANCE_DB
    return REFERENCE_TOLERANCE_DB


def reference_warning(
    reading_dBm: float,
    expected_dBm: float | None,
    tolerance_dB: float,
    *,
    adjustment: str,
) -> str | None:
    """Why the POWER REF reading suggests that `adjustment`, the meter's
    PowerMeter.REFERENCE_ADJUSTMENT, is off, or None."""
    if expected_dBm is None:
        return "REF CF not known; POWER REF reading recorded but not checked"
    if abs(reading_dBm - expected_dBm) > tolerance_dB:
        return (
            f"POWER REF read {reading_dBm:.2f} dBm, expected {expected_dBm:.2f} dBm:"
            f" check {adjustment}"
        )
    return None


def toml_text(record: dict[str, object]) -> str:
    """A flat table of strings, numbers, booleans and lists of them, as TOML."""
    return "".join(f"{key} = {toml_value(value)}\n" for key, value in record.items())


def toml_value(value: object) -> str:
    """A string, number, boolean or list of them, as a TOML value."""
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    if isinstance(value, str):
        # A JSON string of ASCII is a TOML basic string.
        return json.dumps(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    return repr(value)
