"""Calibrate an RF power sensor on a power meter against a signal generator.

    cal_rf_sensor --sensor rf_sensors/sensors/<model>_SN<serial>.toml --siggen NAME
        [--meter-model hp436a|hpe4418b] [--notes TEXT] [--config FILE]

Writes the readings to `sensor_<model>_SN<serial>_<siggen>_<yyyymmdd>.csv` in
rf_sensors/runs (or --out-dir), and the run's settings (the levels it sets
among them, not those left out) and the revision that took it beside it, in
a .toml of the same name.  The settings are
written once POWER REF is read and each reading as it is taken, so a run
that fails keeps what it measured.

Before anything is sent, every level in the sensor file is checked against
the sensor's range (one outside it is an error), and the levels and
frequencies the generator cannot make (outside its range, or a level
between its steps) are listed and left out.

The generator and the meter are at their resources in the site's settings
(ee_instruments.config, or --config).

The meter reads with its cal factor at 100%: a 436A is set to before each
reading, wherever its dial is, and an E4418B meanwhile, a sensor calibration
table on or not, its own put back after (`meter_correction.uncorrected()`).
An E4418B with an offset or a duty cycle on is refused.  On an E4418B, POWER
REF is turned on and off here, not by hand.
"""

import argparse
import csv
import datetime
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from ee_instruments import cli, csv_comments, power_meters, provenance
from ee_instruments.config import Config
from ee_instruments.generators import GENERATORS, generator
from ee_instruments.meter_correction import uncorrected
from ee_instruments.power_meter import InvalidReading, PowerMeter, ReferenceSwitch
from ee_instruments.rf_sensor import (
    POWER_REF_DBM,
    RF_SENSORS,
    CalPoint,
    SensorInfo,
    check_power,
    corrected_dBm,
    expected_reference_dBm,
    load_sensor,
    reference_tolerance_dB,
    reference_warning,
    toml_text,
)
from ee_instruments.signal_generator import SignalGenerator

# The columns of a run's CSV.
COLUMNS = ("hz", "cf", "power_level_dBm", "measured_dBm", "corrected_measured_dBm")
# How long the generator is given at a new frequency before a reading.
SETTLE_S = 1.0
# One reading: column -> value.
Row = dict[str, float]


def _check_levels(sensor_info: SensorInfo) -> None:
    """Raises ValueError if a level the run would set is outside the
    sensor's range, or POWER REF through the sensor's pad is above it."""
    check_power(
        sensor_info,
        POWER_REF_DBM - sensor_info.reference_pad_dB,
        f"POWER REF through {sensor_info.reference_pad_dB:g} dB",
    )
    low, high = sensor_info.min_dBm, sensor_info.max_dBm
    if beyond := [
        level for level in sensor_info.levels_dBm if not low <= level <= high
    ]:
        raise ValueError(
            f"levels {beyond} dBm are outside the sensor's {low:g} to {high:g} dBm"
        )


def _plan(
    sensor_info: SensorInfo, siggen: SignalGenerator
) -> tuple[list[float], list[CalPoint]]:
    """The levels and label points a run on `siggen` measures: the points in
    its range, and the levels it makes and is specified for at each of them
    (`check_power_at()`), the rest named on stdout.  Nothing is sent.  Raises
    ValueError as _check_levels() does, and if no level or no point is
    left."""
    _check_levels(sensor_info)
    low_hz, high_hz = siggen.FREQUENCY_RANGE_HZ
    levels, points = [], []
    for point in sensor_info.cal_points:
        if low_hz <= point.hz <= high_hz:
            points.append(point)
        else:
            print(f"{point.hz} Hz is out of the generator's range")
    for level in sensor_info.levels_dBm:
        try:
            for point in points:
                siggen.check_power_at(power_dBm=level, frequency_hz=point.hz)
        except ValueError as error:
            print(f"{level} dBm is not a level the generator makes: {error}")
        else:
            levels.append(level)
    if not levels or not points:
        raise ValueError(
            f"nothing to measure: {len(levels)} levels and {len(points)} points"
            " in the generator's range"
        )
    return levels, points


def _row_writer(file: TextIO) -> Callable[[Row], None]:
    """Writes the CSV's revision comment and header to `file`, and returns
    what writes a row and flushes it, so the file holds every reading taken
    so far."""
    file.write(csv_comments.revision())
    writer = csv.DictWriter(file, COLUMNS, lineterminator="\n")
    writer.writeheader()
    file.flush()

    def write(row: Row) -> None:
        writer.writerow(row)
        file.flush()

    return write


def _read_reference(pm: PowerMeter, sensor_info: SensorInfo) -> float:
    """Read POWER REF once, to record how the meter's gain was left.  POWER
    REF is turned on and off by the meter where it can be, else by hand."""
    switch = pm if isinstance(pm, ReferenceSwitch) else None
    pad = (
        f" through the {sensor_info.reference_pad_dB:g} dB pad"
        if sensor_info.reference_pad_dB
        else ""
    )
    if switch is None:
        input(f"Sensor on POWER REF{pad}, POWER REF off; press Enter to zero.")
        pm.zero_meter()
        input("POWER REF on; press Enter to read it.")
    else:
        input(f"Sensor on POWER REF{pad}; press Enter to zero and read it.")
        switch.set_reference_output(False)
        pm.zero_meter()
        switch.set_reference_output(True)
    reading_dBm = pm.read_with_settling_dBm()
    expected_dBm = expected_reference_dBm(sensor_info)
    expected = "unknown" if expected_dBm is None else f"{expected_dBm:.2f} dBm"
    print(f"POWER REF: {reading_dBm:.2f} dBm, expected {expected}")
    tolerance_dB = reference_tolerance_dB(sensor_info)
    warning = reference_warning(
        reading_dBm, expected_dBm, tolerance_dB, adjustment=pm.REFERENCE_ADJUSTMENT
    )
    if warning:
        print(f"warning: {warning}", file=sys.stderr)
    if switch is None:
        input("POWER REF off, sensor on the generator; press Enter to measure.")
    else:
        switch.set_reference_output(False)
        input("Sensor on the generator; press Enter to measure.")
    return reading_dBm


def _measure_point(pm: PowerMeter, power_level_dBm: float, hz: float) -> float | None:
    """The settled reading at one level and frequency, dBm; None, with the
    reason on stderr, for one that did not settle or is not a valid
    measurement (under or over range), so the point is skipped."""
    try:
        return pm.read_with_settling_dBm()
    except TimeoutError:
        reason = "the reading did not settle"
    except InvalidReading as error:
        reason = str(error)
    print(f"skipped {power_level_dBm} dBm at {hz} Hz: {reason}", file=sys.stderr)
    return None


def _run_record(
    sensor_info: SensorInfo,
    sensor_name: str,
    siggen_name: str,
    meter_name: str,
    levels_dBm: list[float],
    reference_dBm: float,
    notes: str,
) -> dict[str, object]:
    """A run's settings, for the file beside its readings, and the revision
    that took it.  `levels_dBm` are those the run sets, not every level of
    the sensor file."""
    record: dict[str, object] = {
        provenance.NAME: provenance.revision(),
        "date": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "sensor": sensor_name,
        "generator": siggen_name,
        "meter": meter_name,
        "levels_dBm": levels_dBm,
        "reference_dBm": reference_dBm,
    }
    if (expected := expected_reference_dBm(sensor_info)) is not None:
        record["expected_reference_dBm"] = expected
    if sensor_info.reference_pad_dB:
        record["reference_pad_dB"] = sensor_info.reference_pad_dB
    record["notes"] = notes
    return record


def _measure_levels(
    siggen: SignalGenerator,
    pm: PowerMeter,
    levels_dBm: list[float],
    points: list[CalPoint],
    keep: Callable[[Row], None],
) -> None:
    """At each level, zero the meter with the output off, set the first
    point's frequency and then the level, which on a generator whose level
    turns the output on (hp_8662a) is the output on, then turn the output
    on and read each point; `keep` takes each reading's row as it is
    made."""
    for power_level_dBm in levels_dBm:
        siggen.set_output(False)
        print("zeroing....")
        pm.zero_meter()
        siggen.set_frequency(points[0].hz)
        siggen.set_power(power_level_dBm)
        siggen.set_output(True)

        for point in points:
            hz, cf = point.hz, point.cf_percent
            print(f"frequency set to {hz} Hz")
            siggen.set_frequency(hz)
            time.sleep(SETTLE_S)
            measured_dBm = _measure_point(pm, power_level_dBm, hz)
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
    *,
    meter: str = power_meters.DEFAULT_METER,
    settings: Config,
) -> int:
    yyyymmdd = datetime.datetime.now().astimezone().strftime("%Y%m%d")
    stem = f"sensor_{sensor_info.model}_SN{sensor_info.serial}_{siggy_name}_{yyyymmdd}"
    # Not with_suffix(): a dot in the stem would be taken for one.
    toml_path, csv_path = (out_dir / f"{stem}{suffix}" for suffix in (".toml", ".csv"))
    if there := [str(path) for path in (toml_path, csv_path) if path.exists()]:
        raise FileExistsError(f"not written over: {', '.join(there)}")
    siggy = generator(siggy_name, settings)
    levels_dBm, points = _plan(sensor_info, siggy)
    resource = settings.resource(power_meters.SECTIONS[meter])

    with siggy as siggen:
        try:
            siggen.reset()
            siggen.system_preset()
            siggen.set_output(False)
            with power_meters.power_meter(meter, resource) as pm, uncorrected(pm):
                pm.set_dBm()
                reference_dBm = _read_reference(pm, sensor_info)
                record = _run_record(
                    sensor_info,
                    sensor_name,
                    siggy_name,
                    meter,
                    levels_dBm,
                    reference_dBm,
                    notes,
                )
                with toml_path.open("x") as file:
                    file.write(toml_text(record))
                with csv_path.open("x", newline="") as file:
                    try:
                        _measure_levels(
                            siggen, pm, levels_dBm, points, _row_writer(file)
                        )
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
    p.add_argument("--siggen", choices=GENERATORS, required=True, help="the generator")
    power_meters.add_meter_model_argument(p)
    cli.add_config_argument(p)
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
        _check_levels(sensor_info)
    except ValueError as error:
        p.error(f"{args.sensor}: {error}")
    return run(
        sensor_info,
        args.sensor.stem,
        args.siggen,
        args.notes,
        args.out_dir,
        meter=args.meter_model,
        settings=Config.load(args.config),
    )


if __name__ == "__main__":
    sys.exit(cli.run(main))
