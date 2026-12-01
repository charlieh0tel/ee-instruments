"""An RF power sensor: its file in sensors/, and correcting a 436A reading.

A sensor file holds the sensor's identity, range, the levels a calibration
run measures at, and its label's data: REF CF, the pad between POWER REF and
the sensor, and the cal factor at each frequency, with how legible it was.
"""

import dataclasses
import math
import tomllib
from pathlib import Path

DEFAULT_POWER_METER_RESOURCE = "TCPIP::e5810a::gpib0,13::INSTR"
PERCENT = 100.0
# The 436A's POWER REF output: 1 mW at 50 MHz.
POWER_REF_DBM = 0.0
# A POWER REF reading further than this from the expected one is warned about.
REFERENCE_TOLERANCE_DB = 0.05
# An 11708A's attenuation is 30 +/- 0.05 dB at 50 MHz, whichever sensor it
# came with (8480 Series Operating and Service Manual, table 1-2).
PAD_TOLERANCE_DB = 0.05
HZ_PER_MHZ = 1e6
# How sure a factory value is: legible on the label; partly legible
# (cf_legible holds the digits read); or estimated.
CONFIDENCES = ("read", "partial", "inferred")
# The keys a sensor file may hold, at the top, in [factory] and in a point.
SENSOR_KEYS = {"model", "serial", "min_dBm", "max_dBm", "levels_dBm", "factory"}
FACTORY_KEYS = {"ref_cf_percent", "reference_pad_dB", "points"}
POINT_KEYS = {"mhz", "cf_percent", "rho", "cf_confidence", "cf_legible"}


@dataclasses.dataclass
class SensorInfo:
    model: str
    serial: str
    min_dBm: float
    max_dBm: float
    cal_points: list[tuple[float, float, float]]  # Hz, CF%, Rho
    # The label's REF CF, the cal factor at 50 MHz; None if not known.
    ref_cf_percent: float | None = None
    # Attenuation between POWER REF and the sensor (an 11708A is 30 dB).
    reference_pad_dB: float = 0.0
    # The levels a run measures at.
    levels_dBm: list[float] = dataclasses.field(default_factory=list)


def _unknown_keys(where: str, table: dict, allowed: set[str]) -> None:
    if unknown := set(table) - allowed:
        raise ValueError(f"{where}: unknown keys {sorted(unknown)}")


def _point(where: str, point: dict) -> tuple[float, float, float]:
    _unknown_keys(where, point, POINT_KEYS)
    confidence = point.get("cf_confidence", "read")
    if confidence not in CONFIDENCES:
        raise ValueError(f"{where}: cf_confidence {confidence!r} not in {CONFIDENCES}")
    if confidence == "partial" and "cf_legible" not in point:
        raise ValueError(f"{where}: a partial cf_percent needs cf_legible")
    return (
        float(point["mhz"]) * HZ_PER_MHZ,
        float(point["cf_percent"]),
        float(point.get("rho", math.nan)),
    )


def load_sensor(path: Path) -> SensorInfo:
    """A sensor file: identity, range, run levels and the label's data."""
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
        )
    except KeyError as error:
        raise ValueError(f"{path}: missing {error}") from error


def corrected_dBm(measured_dBm: float, cf_percent: float) -> float:
    """A reading taken at a 100% cal factor, corrected for a sensor that
    delivers `cf_percent` of the incident power: a ratio of powers, so an
    offset in dB."""
    return measured_dBm - 10 * math.log10(cf_percent / PERCENT)


def expected_reference_dBm(sensor_info: SensorInfo) -> float | None:
    """What the meter reads on POWER REF, with its cal factor at 100%, after
    CAL ADJ was set with the dial at the label's REF CF; None if the REF CF
    is not known."""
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
    reading_dBm: float, expected_dBm: float | None, tolerance_dB: float
) -> str | None:
    """Why the POWER REF reading suggests CAL ADJ is off, or None."""
    if expected_dBm is None:
        return "REF CF not known; POWER REF reading recorded but not checked"
    if abs(reading_dBm - expected_dBm) > tolerance_dB:
        return (
            f"POWER REF read {reading_dBm:.2f} dBm, expected {expected_dBm:.2f} dBm:"
            " check CAL ADJ"
        )
    return None
