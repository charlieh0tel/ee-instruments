"""Measure RF power with a power meter, corrected by the sensor's cal factor.

    measure_power --sensor rf_sensors/sensors/<model>_SN<serial>.toml --mhz F
        [--meter-model hp436a|hpe4418b] [--resource RESOURCE] [--readings N]
        [--zero] [--strict]

Set a 436A's CAL ADJ first, as the sensor's label says; calibrate an E4418B
first, its reference cal factor at the label's REF CF (hp_e4418b).  The
meter reads with its cal factor at 100%: a 436A is set to before each
reading, wherever its dial is, and an E4418B meanwhile, a sensor calibration
table on or not, its own put back after (`meter_correction.uncorrected()`).
An E4418B with an offset or a duty cycle on is refused.  Each reading is
corrected by the cal factor at F, linear between the label's points.  Warns
when that cal factor comes from a point whose CF% was not fully legible,
that check_sensors found suspect or that it has no verdict on (no check file
for the sensor, one naming another sensor, or one without the point), or a
reading is outside the sensor's range; with --strict, refuses such a cal
factor.  Without --zero, it warns once of a reading
`rf_sensor.NEAR_MINIMUM_DB` or less above the sensor's minimum, or below
it: whether the meter was zeroed from its front panel it cannot tell.  A
reading the meter marks as not valid (under or over range) is reported on
stderr and the exit status is 1.
"""

import argparse
import sys
from pathlib import Path

from ee_instruments import cli, power_meters
from ee_instruments.check_sensors import SUSPECT, check_path, load_checks
from ee_instruments.meter_correction import uncorrected
from ee_instruments.power_meter import InvalidReading
from ee_instruments.rf_sensor import (
    NEAR_MINIMUM_DB,
    CalPoint,
    corrected_dBm,
    is_near_minimum,
    load_sensor,
)
from ee_instruments.units import HZ_PER_MHZ

# A point's confidence and verdict, when they are not worth a note.
NOT_NOTED = {"read", "trusted"}


def describe(point: CalPoint, verdict: str | None) -> str:
    """A label point, as the report names it."""
    text = f"{point.hz / HZ_PER_MHZ:g} MHz {point.cf_percent:g}%"
    notes = [
        note
        for note in (point.cf_confidence, verdict)
        if note is not None and note not in NOT_NOTED
    ]
    if notes:
        text += f" ({', '.join(notes)})"
    return text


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
    p.add_argument("--mhz", type=float, required=True, help="the signal's frequency")
    cli.add_config_argument(p)
    power_meters.add_meter_arguments(p, "--resource")
    p.add_argument("--readings", type=int, default=1)
    p.add_argument("--zero", action="store_true", help="zero first, with the RF off")
    p.add_argument(
        "--strict",
        action="store_true",
        help="refuse a cal factor not fully legible, found suspect or with no"
        " verdict of check_sensors",
    )
    args = p.parse_args(argv)

    sensor = load_sensor(args.sensor)
    hz = args.mhz * HZ_PER_MHZ
    try:
        points = sorted(set(sensor.bracket(hz)))
    except ValueError as error:
        p.error(str(error))
    cf = sensor.cf_at(hz)
    problems = []
    checks_file = check_path(args.sensor)
    try:
        checks = load_checks(checks_file)
    except ValueError as error:
        problems.append(f"no verdict on the CF%: {error}")
        checks = {}
    else:
        if checks is None:
            problems.append(
                f"no verdict on the CF%: check_sensors has not checked the"
                f" sensor (no {checks_file})"
            )
            checks = {}
        elif missing := [point for point in points if point.hz not in checks]:
            at = ", ".join(f"{point.hz / HZ_PER_MHZ:g}" for point in missing)
            problems.append(
                f"no verdict on the CF%: {checks_file} has no point at {at} MHz;"
                " run check_sensors"
            )
    described = (describe(point, checks.get(point.hz)) for point in points)
    print(f"CF {cf:.2f}% from {' and '.join(described)}")
    if any(point.cf_confidence != "read" for point in points):
        problems.append("the CF% is not fully legible on the label")
    if any(checks.get(point.hz) == SUSPECT for point in points):
        problems.append("check_sensors found the CF% suspect")
    if problems and args.strict:
        p.error("; ".join(problems))
    for problem in problems:
        print(f"warning: {problem}", file=sys.stderr)

    resource = power_meters.resource(args.resource, args)
    with power_meters.power_meter(args.meter_model, resource) as pm, uncorrected(pm):
        pm.set_dBm()
        if args.zero:
            input("RF off; press Enter to zero.")
            pm.zero_meter()
            input("RF on; press Enter to measure.")
        zero_warned = args.zero
        for _ in range(args.readings):
            try:
                measured_dBm = pm.read_with_settling_dBm()
            except InvalidReading as error:
                print(f"error: not a valid measurement: {error}", file=sys.stderr)
                return 1
            power_dBm = corrected_dBm(measured_dBm, cf)
            print(f"{args.mhz:g} MHz: {power_dBm:.2f} dBm (read {measured_dBm:.2f})")
            if not sensor.min_dBm <= power_dBm <= sensor.max_dBm:
                print(
                    f"warning: outside the sensor's {sensor.min_dBm:g} to"
                    f" {sensor.max_dBm:g} dBm",
                    file=sys.stderr,
                )
            if not zero_warned and is_near_minimum(power_dBm, min_dBm=sensor.min_dBm):
                zero_warned = True
                print(
                    f"warning: {NEAR_MINIMUM_DB:g} dB or less above the sensor's"
                    f" minimum, {sensor.min_dBm:g} dBm, and no --zero",
                    file=sys.stderr,
                )
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
