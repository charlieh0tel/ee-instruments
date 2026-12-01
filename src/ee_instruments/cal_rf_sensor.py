"""Calibrate an RF power sensor on a 436A against a signal generator.

  cal_rf_sensor --sensor sensors/<model>_SN<serial>.toml [--siggen NAME]
      [--notes TEXT]

Writes the readings to sensor_<model>_SN<serial>_<siggen>_<yyyymmdd>.csv and
the run's settings beside it, in a .toml of the same name.
"""

import argparse
import dataclasses
import datetime
import json
import math
import sys
import time
import tomllib
from pathlib import Path

import pandas as pd
import pyvisa

from ee_instruments import hp_436a, hp_8662a, rs_smb100a

DEFAULT_RS_SMB100A_SIG_GEN_RESOURCE = "TCPIP::rssmb100a180609.local::INSTR"
DEFAULT_HP_8663A_SIG_GEN_RESOURCE = "TCPIP::e5810a::gpib0,25::INSTR"
DEFAULT_POWER_METER_RESOURCE = "TCPIP::e5810a::gpib0,13::INSTR"
PERCENT = 100.0
# --siggen names, as the run files name them.
HP_8663A = "hp8663a"
RS_SMB100A = "rssmb100a"
SIGGENS = (HP_8663A, RS_SMB100A)
# The power meter, as a run's settings name it.
METER = "hp436a"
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


def read_reference(pm, sensor_info: SensorInfo) -> float:
    """Read POWER REF once, to record how CAL ADJ was left."""
    pad = (
        f" through the {sensor_info.reference_pad_dB:g} dB pad"
        if sensor_info.reference_pad_dB
        else ""
    )
    input(f"Sensor on POWER REF{pad}, POWER REF off; press Enter to zero.")
    pm.zero_meter()
    input("POWER REF on; press Enter to read it.")
    reading_dBm = pm.read_with_settling_dBm()
    expected_dBm = expected_reference_dBm(sensor_info)
    expected = "unknown" if expected_dBm is None else f"{expected_dBm:.2f} dBm"
    print(f"POWER REF: {reading_dBm:.2f} dBm, expected {expected}")
    tolerance_dB = reference_tolerance_dB(sensor_info)
    if warning := reference_warning(reading_dBm, expected_dBm, tolerance_dB):
        print(f"warning: {warning}", file=sys.stderr)
    input("POWER REF off, sensor on the generator; press Enter to measure.")
    return reading_dBm


def toml_text(record: dict[str, object]) -> str:
    """A flat table of strings, numbers and lists of numbers, as TOML."""
    lines = []
    for key, value in record.items():
        if isinstance(value, list):
            text = "[" + ", ".join(repr(v) for v in value) + "]"
        elif isinstance(value, str):
            # A JSON string of ASCII is a TOML basic string.
            text = json.dumps(value)
        else:
            text = repr(value)
        lines.append(f"{key} = {text}")
    return "\n".join(lines) + "\n"


def run_record(
    sensor_info: SensorInfo,
    sensor_name: str,
    siggen_name: str,
    reference_dBm: float,
    notes: str,
) -> dict[str, object]:
    """A run's settings, for the file beside its readings."""
    record: dict[str, object] = {
        "date": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "sensor": sensor_name,
        "generator": siggen_name,
        "meter": METER,
        "levels_dBm": sensor_info.levels_dBm,
        "reference_dBm": reference_dBm,
    }
    if (expected := expected_reference_dBm(sensor_info)) is not None:
        record["expected_reference_dBm"] = expected
    if sensor_info.reference_pad_dB:
        record["reference_pad_dB"] = sensor_info.reference_pad_dB
    record["notes"] = notes
    return record


def open_siggen(name: str, rm):
    if name == RS_SMB100A:
        return rs_smb100a.RhodeSchwarzSMB100A(rm, DEFAULT_RS_SMB100A_SIG_GEN_RESOURCE)
    return hp_8662a.HP8663A(DEFAULT_HP_8663A_SIG_GEN_RESOURCE)


def run(sensor_info: SensorInfo, sensor_name: str, siggy_name: str, notes: str) -> int:
    rm = pyvisa.ResourceManager("@py")
    siggy = open_siggen(siggy_name, rm)
    power_levels_dBm = sensor_info.levels_dBm

    power_meter_resource = DEFAULT_POWER_METER_RESOURCE

    readings = []
    with siggy as siggen:
        siggen.reset()
        siggen.system_preset()
        siggen.set_output(False)

        try:
            with hp_436a.HP436A(power_meter_resource) as pm:
                pm.set_range(pm.Range.Auto)
                pm.set_mode(pm.Mode.dBm)
                pm.set_cal_factor(pm.CalFactor.Disable)
                reference_dBm = read_reference(pm, sensor_info)

                for power_level_dBm in power_levels_dBm:
                    assert sensor_info.min_dBm <= power_level_dBm <= sensor_info.max_dBm

                    siggen.set_output(False)
                    print("zeroing....")
                    pm.zero_meter()
                    try:
                        siggen.set_power(power_level_dBm)
                    except ValueError:
                        print(f"{power_level_dBm} dBm is out of range")
                        continue

                    siggen.set_output(True)

                    for hz, cf, _rho in sensor_info.cal_points:
                        print(f"frequency set to {hz} Hz")
                        try:
                            siggen.set_frequency(hz)
                        except ValueError:
                            print(f"{hz} Hz is out of range")
                            continue

                        time.sleep(1.0)
                        try:
                            measured_dBm = pm.read_with_settling_dBm()
                        except TimeoutError:
                            print("timeout!")
                            continue
                        corrected_measured_dBm = corrected_dBm(measured_dBm, cf)
                        print(f"power_level: {power_level_dBm} dBm, ", end="")
                        print(f"corrected: {corrected_measured_dBm:6.2f} dBm, ", end="")
                        abs_err_dB = abs(corrected_measured_dBm - power_level_dBm)
                        print(f"abs_error_dB: {abs_err_dB:4.2f} dB")
                        readings.append(
                            {
                                "hz": hz,
                                "cf": cf,
                                "power_level_dBm": power_level_dBm,
                                "measured_dBm": measured_dBm,
                                "corrected_measured_dBm": corrected_measured_dBm,
                            }
                        )
        finally:
            siggen.set_output(False)

    df = pd.DataFrame(readings)
    print(df)

    yyyymmdd = datetime.datetime.now().astimezone().strftime("%Y%m%d")
    output_basename = (
        f"sensor_{sensor_info.model}_SN{sensor_info.serial}_{siggy_name}_{yyyymmdd}"
    )
    df.to_csv(output_basename + ".csv", index=False)
    record = run_record(sensor_info, sensor_name, siggy_name, reference_dBm, notes)
    Path(output_basename + ".toml").write_text(toml_text(record))

    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument(
        "--sensor", type=Path, required=True, help="the sensor's file, in sensors/"
    )
    p.add_argument("--siggen", choices=SIGGENS, default=HP_8663A)
    p.add_argument(
        "--notes",
        default="",
        help="kept with the run: how the sensor was connected, and the like",
    )
    args = p.parse_args(argv)
    sensor_info = load_sensor(args.sensor)
    return run(sensor_info, args.sensor.stem, args.siggen, args.notes)


if __name__ == "__main__":
    sys.exit(main())
