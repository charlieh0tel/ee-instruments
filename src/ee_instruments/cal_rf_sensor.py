"""Calibrate an RF power sensor on a 436A against a signal generator.

  cal_rf_sensor --sensor rf_sensors/sensors/<model>_SN<serial>.toml [--siggen NAME]
      [--notes TEXT]

Writes the readings to sensor_<model>_SN<serial>_<siggen>_<yyyymmdd>.csv in
rf_sensors/runs (or --out-dir), and the run's settings beside it, in a .toml
of the same name.  The settings are written once POWER REF is read and each
reading as it is taken, so a run that fails keeps what it measured.

Before anything is sent, every level in the sensor file is checked against
the sensor's range (one outside it is an error), and the levels and
frequencies the generator cannot make are listed and left out.
"""

import argparse
import csv
import datetime
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from ee_instruments import hp_436a, hp_8662a, rs_smb100a
from ee_instruments.rf_sensor import (
    DEFAULT_POWER_METER_RESOURCE,
    RF_SENSORS,
    CalPoint,
    SensorInfo,
    corrected_dBm,
    expected_reference_dBm,
    load_sensor,
    reference_tolerance_dB,
    reference_warning,
    toml_text,
)
from ee_instruments.scpi import resource_manager
from ee_instruments.signal_generator import SignalGenerator

DEFAULT_RS_SMB100A_SIG_GEN_RESOURCE = "TCPIP::rssmb100a180609.local::INSTR"
DEFAULT_HP_8663A_SIG_GEN_RESOURCE = "TCPIP::e5810a::gpib0,25::INSTR"
# --siggen names, as the run files name them.
HP_8663A = "hp8663a"
RS_SMB100A = "rssmb100a"
SIGGENS = (HP_8663A, RS_SMB100A)
# The power meter, as a run's settings name it.
METER = "hp436a"
# The columns of a run's CSV.
COLUMNS = ("hz", "cf", "power_level_dBm", "measured_dBm", "corrected_measured_dBm")
# How long the generator is given at a new frequency before a reading.
SETTLE_S = 1.0
# One reading: column -> value.
Row = dict[str, float]


def check_levels(sensor_info: SensorInfo) -> None:
    """Raises ValueError if a level the run would set is outside the
    sensor's range."""
    low, high = sensor_info.min_dBm, sensor_info.max_dBm
    if beyond := [
        level for level in sensor_info.levels_dBm if not low <= level <= high
    ]:
        raise ValueError(
            f"levels {beyond} dBm are outside the sensor's {low:g} to {high:g} dBm"
        )


def plan(
    sensor_info: SensorInfo, siggen: SignalGenerator
) -> tuple[list[float], list[CalPoint]]:
    """The levels and label points a run on `siggen` measures: those the
    generator can make, the rest named on stdout.  Nothing is sent.  Raises
    ValueError as check_levels() does."""
    check_levels(sensor_info)
    low_dBm, high_dBm = siggen.POWER_RANGE_DBM
    low_hz, high_hz = siggen.FREQUENCY_RANGE_HZ
    levels, points = [], []
    for level in sensor_info.levels_dBm:
        if low_dBm <= level <= high_dBm:
            levels.append(level)
        else:
            print(f"{level} dBm is out of the generator's range")
    for point in sensor_info.cal_points:
        if low_hz <= point.hz <= high_hz:
            points.append(point)
        else:
            print(f"{point.hz} Hz is out of the generator's range")
    return levels, points


def row_writer(file: TextIO) -> Callable[[Row], None]:
    """Writes the CSV's header to `file`, and returns what writes a row and
    flushes it, so the file holds every reading taken so far."""
    writer = csv.DictWriter(file, COLUMNS, lineterminator="\n")
    writer.writeheader()
    file.flush()

    def write(row: Row) -> None:
        writer.writerow(row)
        file.flush()

    return write


def read_reference(pm: hp_436a.HP436A, sensor_info: SensorInfo) -> float:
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


def measure_point(
    pm: hp_436a.HP436A, power_level_dBm: float, hz: float
) -> float | None:
    """The settled reading at one level and frequency, dBm; None, with the
    reason on stderr, for one that did not settle or is not a valid
    measurement (under or over range), so the point is skipped."""
    try:
        return pm.read_with_settling_dBm()
    except TimeoutError:
        reason = "the reading did not settle"
    except hp_436a.InvalidReading as error:
        reason = str(error)
    print(f"skipped {power_level_dBm} dBm at {hz} Hz: {reason}", file=sys.stderr)
    return None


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


def open_siggen(name: str) -> SignalGenerator:
    if name == RS_SMB100A:
        resource = DEFAULT_RS_SMB100A_SIG_GEN_RESOURCE
        return rs_smb100a.RhodeSchwarzSMB100A(resource_manager(resource), resource)
    resource = DEFAULT_HP_8663A_SIG_GEN_RESOURCE
    return hp_8662a.HP8663A(resource_manager(resource), resource)


def measure_levels(
    siggen: SignalGenerator,
    pm: hp_436a.HP436A,
    levels_dBm: list[float],
    points: list[CalPoint],
    keep: Callable[[Row], None],
) -> None:
    """At each level, zero the meter with the output off, then read each
    point; `keep` takes each reading's row as it is made."""
    for power_level_dBm in levels_dBm:
        siggen.set_output(False)
        print("zeroing....")
        pm.zero_meter()
        siggen.set_power(power_level_dBm)
        siggen.set_output(True)

        for point in points:
            hz, cf = point.hz, point.cf_percent
            print(f"frequency set to {hz} Hz")
            siggen.set_frequency(hz)
            time.sleep(SETTLE_S)
            measured_dBm = measure_point(pm, power_level_dBm, hz)
            if measured_dBm is None:
                continue
            corrected_measured_dBm = corrected_dBm(measured_dBm, cf)
            print(f"power_level: {power_level_dBm} dBm, ", end="")
            print(f"corrected: {corrected_measured_dBm:6.2f} dBm, ", end="")
            abs_err_dB = abs(corrected_measured_dBm - power_level_dBm)
            print(f"abs_error_dB: {abs_err_dB:4.2f} dB")
            keep(
                {
                    "hz": hz,
                    "cf": cf,
                    "power_level_dBm": power_level_dBm,
                    "measured_dBm": measured_dBm,
                    "corrected_measured_dBm": corrected_measured_dBm,
                }
            )


def run(
    sensor_info: SensorInfo,
    sensor_name: str,
    siggy_name: str,
    notes: str,
    out_dir: Path,
) -> int:
    siggy = open_siggen(siggy_name)
    levels_dBm, points = plan(sensor_info, siggy)

    power_meter_resource = DEFAULT_POWER_METER_RESOURCE
    yyyymmdd = datetime.datetime.now().astimezone().strftime("%Y%m%d")
    output = out_dir / (
        f"sensor_{sensor_info.model}_SN{sensor_info.serial}_{siggy_name}_{yyyymmdd}"
    )

    with siggy as siggen:
        siggen.reset()
        siggen.system_preset()
        siggen.set_output(False)

        try:
            with hp_436a.HP436A(
                resource_manager(power_meter_resource), power_meter_resource
            ) as pm:
                pm.set_range(pm.Range.Auto)
                pm.set_mode(pm.Mode.dBm)
                pm.set_cal_factor(pm.CalFactor.Disable)
                reference_dBm = read_reference(pm, sensor_info)
                record = run_record(
                    sensor_info, sensor_name, siggy_name, reference_dBm, notes
                )
                output.with_suffix(".toml").write_text(toml_text(record))
                with output.with_suffix(".csv").open("w", newline="") as file:
                    try:
                        measure_levels(siggen, pm, levels_dBm, points, row_writer(file))
                    finally:
                        print(f"the readings taken are in {file.name}, by its .toml")
        finally:
            siggen.set_output(False)

    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument(
        "--sensor",
        type=Path,
        required=True,
        help="the sensor's file, in rf_sensors/sensors/",
    )
    p.add_argument("--siggen", choices=SIGGENS, default=HP_8663A)
    p.add_argument(
        "--notes",
        default="",
        help="kept with the run: how the sensor was connected, and the like",
    )
    p.add_argument(
        "--out-dir",
        type=Path,
        default=RF_SENSORS / "runs",
        help="where the run's files go (default: rf_sensors/runs)",
    )
    args = p.parse_args(argv)
    sensor_info = load_sensor(args.sensor)
    try:
        check_levels(sensor_info)
    except ValueError as error:
        p.error(f"{args.sensor}: {error}")
    return run(sensor_info, args.sensor.stem, args.siggen, args.notes, args.out_dir)


if __name__ == "__main__":
    sys.exit(main())
