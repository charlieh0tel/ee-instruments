"""Calibrate an RF power sensor on a power meter against a signal generator.

    cal_rf_sensor --sensor rf_sensors/sensors/<model>_SN<serial>.toml --siggen NAME
        [--siggen-name NAME] [--levels DBM,...] [--frequencies HZ,...] [--no-reference]
        [--meter-model hp436a|hpe4418b] [--notes TEXT] [--config FILE]

Measures at each of the levels and frequencies, both rising: the sensor
file's `levels_dBm` and its label's points, or --levels and --frequencies.
A frequency between label points is corrected by the cal factor linear
between theirs (`SensorInfo.cf_at()`); one outside them is an error.

Writes the readings to
`sensor_<model>_SN<serial>_<siggen>_<yyyymmddThhmmss>.csv`, the day and time
the run was started, its `date` in the .toml, in rf_sensors/runs (or
--out-dir), and the run's settings and the revision that took it beside it,
in a .toml of the same name: `levels_dBm` are the levels
it sets, `asked_levels_dBm` and `asked_frequencies_hz` what it was asked for,
those left out among them.  The settings are
written before the first level and each reading as it is taken, so a run
that fails keeps what it measured.

Before anything is sent, every level is checked against the sensor's range
(one outside it is an error), and what the generator cannot make is listed
and left out: a frequency outside its range, a level outside it or between
its steps, and, at that frequency only, a level above the one specified
there (`CwSource.max_power_dBm()`).  From one level to the next the
frequency is set first, at the lower level, so that the generator is never
set above the level specified at the frequency it is at.

The meter is zeroed, with the output off, before each level, and at a level
`NEAR_MINIMUM_DB` or less above the sensor's minimum before each point.
`zeros`, written to the .toml at the end, is how many zeros came before a
point at each of `levels_dBm`.

--siggen hp33120a or keysight33500b is a function generator as a source
(ee_instruments.function_generator_source): a sine to 15 or 20 MHz, its level
into 50 ohm.  Of the sensors here only the 8482A, from 100 kHz, has label
points in that range.  The 33500B's output is 1, and a run resets both.

With --siggen manual the generator is set by hand, for one with no driver.
--siggen-name NAME is its name, for the files.  The command asks for the
output off before each zero, and at each point prints the frequency and the
level to set and waits for Enter, or `s` to skip the point.  What the
generator can make is not known, so nothing is left out.  The steps are of
one level or of one frequency, whichever there are fewer of, which means
fewer changes by hand and fewer zeros.

POWER REF is read first, the sensor on it, and recorded as `reference_dBm`.
With --no-reference it is not, nor asked for: the meter is calibrated
already and the sensor on the generator.  `reference_read` says which.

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
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import NamedTuple, Protocol, TextIO

from ee_instruments import checkout, cli, csv_comments, power_meters, provenance
from ee_instruments.checkout import RF_SENSORS
from ee_instruments.config import Config
from ee_instruments.generators import CW_SOURCES, cw_source
from ee_instruments.meter_correction import uncorrected
from ee_instruments.power_meter import InvalidReading, PowerMeter, ReferenceSwitch
from ee_instruments.rf_sensor import (
    POWER_REF_DBM,
    SensorInfo,
    check_power,
    corrected_dBm,
    expected_reference_dBm,
    load_sensor,
    reference_tolerance_dB,
    reference_warning,
    toml_text,
)
from ee_instruments.signal_generator import CwSource
from ee_instruments.units import HZ_PER_MHZ, SI_EPILOG, arguments, numbers, si_numbers

# At a level this much or less above the sensor's minimum the meter is zeroed
# before each point.  Zeroed once, an 8481H at -5 dBm, 5 dB above its minimum,
# drifted by about 0.2 dB against 0 dBm over the level's 18 points
# (docs/testing/hp_e4418b.md).
NEAR_MINIMUM_DB = 10.0
# The --siggen of a generator set by hand.
MANUAL = "manual"
# What a generator set by hand may be named: a part of a file's name, whose
# parts underscores separate.
SIGGEN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*")
# What is typed at a point's prompt to read it, and to skip it.
READ, SKIP = "", "s"
# The columns of a run's CSV.
COLUMNS = ("hz", "cf", "power_level_dBm", "measured_dBm", "corrected_measured_dBm")
# How long the generator is given at a new frequency before a reading.
SETTLE_S = 1.0
# One reading: column -> value.
Row = dict[str, float]


class Asked(NamedTuple):
    """What a run is asked to measure at, each rising."""

    levels_dBm: list[float]
    frequencies_hz: list[float]


class Point(NamedTuple):
    """What the generator is set to for a reading."""

    hz: float
    level_dBm: float


# The points measured after one zero, in order.
Step = list[Point]


def _asked(
    sensor_info: SensorInfo,
    levels_dBm: Sequence[float] | None,
    frequencies_hz: Sequence[float] | None,
) -> Asked:
    """The levels and frequencies given, once each; for None, the sensor
    file's levels and its label's points.  Raises ValueError if a level is
    outside the sensor's range or a frequency outside its label's, or POWER
    REF through the sensor's pad is above the range."""
    levels = sensor_info.levels_dBm if levels_dBm is None else levels_dBm
    frequencies = (
        [point.hz for point in sensor_info.cal_points]
        if frequencies_hz is None
        else frequencies_hz
    )
    check_power(
        sensor_info,
        POWER_REF_DBM - sensor_info.reference_pad_dB,
        f"POWER REF through {sensor_info.reference_pad_dB:g} dB",
    )
    low, high = sensor_info.min_dBm, sensor_info.max_dBm
    if beyond := [level for level in levels if not low <= level <= high]:
        raise ValueError(
            f"levels {beyond} dBm are outside the sensor's {low:g} to {high:g} dBm"
        )
    for hz in frequencies:
        sensor_info.bracket(hz)
    return Asked(sorted(set(levels)), sorted(set(frequencies)))


def _plan(asked: Asked, siggen: CwSource) -> list[Step]:
    """The steps of a run on `siggen`, one for each level it makes, rising,
    at the frequencies in its range it is specified for that level at
    (`check_power_at()`), the rest named on stdout.  Nothing is sent.
    Raises ValueError if nothing is left."""
    low_hz, high_hz = siggen.FREQUENCY_RANGE_HZ
    frequencies = []
    for hz in asked.frequencies_hz:
        if low_hz <= hz <= high_hz:
            frequencies.append(hz)
        else:
            print(f"left out: {hz} Hz is out of the generator's range")
    steps = []
    for level in asked.levels_dBm:
        try:
            siggen.check_power(level)
        except ValueError as error:
            print(f"left out: {level} dBm, which the generator does not make: {error}")
            continue
        made = []
        for hz in frequencies:
            try:
                siggen.check_power_at(power_dBm=level, frequency_hz=hz)
            except ValueError as error:
                print(f"left out: {level} dBm at {hz} Hz: {error}")
            else:
                made.append(Point(hz, level))
        if made:
            steps.append(made)
    if not steps:
        raise ValueError(
            f"nothing to measure: none of {len(asked.levels_dBm)} levels at"
            f" {len(asked.frequencies_hz)} frequencies is one the generator makes"
        )
    return steps


def _plan_by_hand(asked: Asked) -> list[Step]:
    """The steps of a run on a generator set by hand, all that is asked for:
    one for each level or one for each frequency, whichever are fewer."""
    if len(asked.levels_dBm) <= len(asked.frequencies_hz):
        return [
            [Point(hz, level) for hz in asked.frequencies_hz]
            for level in asked.levels_dBm
        ]
    return [
        [Point(hz, level) for level in asked.levels_dBm] for hz in asked.frequencies_hz
    ]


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


def _step_levels(steps: Sequence[Step]) -> list[float]:
    """The levels a run sets, rising."""
    return sorted({point.level_dBm for step in steps for point in step})


def _run_record(
    started: datetime.datetime,
    sensor_info: SensorInfo,
    sensor_name: str,
    siggen_name: str,
    meter_name: str,
    asked: Asked,
    steps: Sequence[Step],
    reference_dBm: float | None,
    notes: str,
) -> dict[str, object]:
    """A run's settings, for the file beside its readings, and the revision
    that took it.  `reference_dBm` is None where POWER REF was not read."""
    record: dict[str, object] = {
        provenance.NAME: provenance.revision(),
        "date": started.isoformat(timespec="seconds"),
        "sensor": sensor_name,
        "generator": siggen_name,
        "meter": meter_name,
        "levels_dBm": _step_levels(steps),
        "asked_levels_dBm": asked.levels_dBm,
        "asked_frequencies_hz": asked.frequencies_hz,
        "reference_read": reference_dBm is not None,
    }
    if reference_dBm is not None:
        record["reference_dBm"] = reference_dBm
    if (expected := expected_reference_dBm(sensor_info)) is not None:
        record["expected_reference_dBm"] = expected
    if sensor_info.reference_pad_dB:
        record["reference_pad_dB"] = sensor_info.reference_pad_dB
    record["notes"] = notes
    return record


class _Source(Protocol):
    """The generator of a run."""

    def output_off(self) -> None: ...

    def set_point(self, point: Point) -> bool:
        """The generator at a point with its output on; False for one left
        out."""
        ...


class _ByHand:
    """A generator the operator sets, as asked."""

    def output_off(self) -> None:
        input("Generator's output off; press Enter to zero.")

    def set_point(self, point: Point) -> bool:
        where = f"{point.hz / HZ_PER_MHZ:.12g} MHz, {point.level_dBm:g} dBm"
        prompt = f"Set {where}, output on; press Enter to read, {SKIP} to skip: "
        while (answer := input(prompt).strip().lower()) not in (READ, SKIP):
            print(f"not Enter or {SKIP}: {answer!r}")
        if answer == SKIP:
            print(f"skipped {where}: as told", file=sys.stderr)
        return answer == READ


@contextmanager
def _by_hand() -> Iterator[_ByHand]:
    """Asks for the output off after, whatever is raised within."""
    print("Keep the generator's output off until told to turn it on.")
    try:
        yield _ByHand()
    finally:
        print("Turn the generator's output off.")


class _Driven:
    """A generator set through its driver, each step at one level, rising
    from step to step."""

    def __init__(self, siggen: CwSource) -> None:
        """`siggen` preset, its output off."""
        self._siggen = siggen
        self._on = False

    def output_off(self) -> None:
        self._siggen.set_output(False)
        self._on = False

    def set_point(self, point: Point) -> bool:
        """With the output off, set the frequency and then the level, and
        turn the output on; with it on, at the point's level already, set
        the frequency.

        The level comes last since on a generator whose level turns the
        output on (hp_8662a) it is the output on, and since the frequency is
        then set at the level before, or the preset's: the same or lower, so
        within what is specified there if the point's is."""
        print(f"frequency set to {point.hz} Hz")
        self._siggen.set_frequency(point.hz)
        if not self._on:
            self._siggen.set_power(point.level_dBm)
            self._siggen.set_output(True)
            self._on = True
        return True


@contextmanager
def _driven(siggen: CwSource) -> Iterator[_Driven]:
    """The generator opened and preset, its output off; off again after,
    whatever is raised within."""
    with siggen:
        try:
            siggen.reset()
            siggen.preset()
            siggen.set_output(False)
            yield _Driven(siggen)
        finally:
            siggen.set_output(False)


def _measure_steps(
    source: _Source,
    pm: PowerMeter,
    sensor_info: SensorInfo,
    steps: Sequence[Step],
    keep: Callable[[Row], None],
    zeros: Counter[float],
) -> None:
    """At each step, zero the meter with the output off, then read each
    point, at a level near the sensor's minimum after a zero of its own.
    `keep` takes each reading's row as it is made, and `zeros` counts the
    zeros by the level of the point after each."""
    near_dBm = sensor_info.min_dBm + NEAR_MINIMUM_DB
    for step in steps:
        for point in step:
            if point is step[0] or point.level_dBm <= near_dBm:
                source.output_off()
                print("zeroing....")
                pm.zero_meter()
                zeros[point.level_dBm] += 1
            if not source.set_point(point):
                continue
            hz, power_level_dBm = point
            cf = sensor_info.cf_at(hz)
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
    levels_dBm: Sequence[float] | None = None,
    frequencies_hz: Sequence[float] | None = None,
    by_hand: bool = False,
    read_reference: bool = True,
    meter: str = power_meters.DEFAULT_METER,
    settings: Config,
) -> int:
    """A run at the levels and frequencies given, by default the sensor
    file's and its label's; `by_hand`, on a generator of any name that the
    operator sets, and without `read_reference`, POWER REF is not read
    and nothing asked, the sensor on the generator already.  Raises
    ValueError, before anything is opened, as `_asked()` and `_plan()` do."""
    asked = _asked(sensor_info, levels_dBm, frequencies_hz)
    started = datetime.datetime.now().astimezone()
    sensor = f"{sensor_info.model}_SN{sensor_info.serial}"
    stem = f"sensor_{sensor}_{siggy_name}_{started:%Y%m%dT%H%M%S}"
    # Not with_suffix(): a dot in the stem would be taken for one.
    toml_path, csv_path = (out_dir / f"{stem}{suffix}" for suffix in (".toml", ".csv"))
    if there := [str(path) for path in (toml_path, csv_path) if path.exists()]:
        raise FileExistsError(f"not written over: {', '.join(there)}")
    source_context: AbstractContextManager[_Source]
    if by_hand:
        steps = _plan_by_hand(asked)
        source_context = _by_hand()
    else:
        siggy = cw_source(siggy_name, settings)
        steps = _plan(asked, siggy)
        source_context = _driven(siggy)
    resource = settings.resource(power_meters.SECTIONS[meter])

    with (
        source_context as source,
        power_meters.power_meter(meter, resource) as pm,
        uncorrected(pm),
    ):
        pm.set_dBm()
        reference_dBm = _read_reference(pm, sensor_info) if read_reference else None
        record = _run_record(
            started,
            sensor_info,
            sensor_name,
            siggy_name,
            meter,
            asked,
            steps,
            reference_dBm,
            notes,
        )
        with toml_path.open("x") as file:
            file.write(toml_text(record))
        zeros: Counter[float] = Counter()
        with csv_path.open("x", newline="") as file:
            try:
                _measure_steps(source, pm, sensor_info, steps, _row_writer(file), zeros)
            finally:
                with toml_path.open("a") as record_file:
                    counts = [zeros[level] for level in _step_levels(steps)]
                    record_file.write(toml_text({"zeros": counts}))
                print(f"the readings taken are in {file.name}, by its .toml")

    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__,
        epilog=SI_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--sensor",
        type=Path,
        required=True,
        help="the sensor's file, in rf_sensors/sensors/",
    )
    p.add_argument(
        "--siggen",
        choices=(*CW_SOURCES, MANUAL),
        required=True,
        help=f"the generator; {MANUAL}: one set by hand, as asked",
    )
    p.add_argument(
        "--siggen-name",
        metavar="NAME",
        help=f"with --siggen {MANUAL}, the generator's name, for the run's files:"
        " letters, digits and hyphens",
    )
    p.add_argument(
        "--levels",
        type=numbers,
        metavar="DBM,...",
        help="the levels to set (default: the sensor file's)",
    )
    p.add_argument(
        "--frequencies",
        type=si_numbers,
        metavar="HZ,...",
        help="the frequencies to measure at, within the label's (default: the"
        " label's points)",
    )
    p.add_argument(
        "--no-reference",
        action="store_true",
        help="do not read POWER REF: the meter is calibrated and the sensor on"
        " the generator already",
    )
    power_meters.add_meter_model_argument(p)
    cli.add_config_argument(p)
    p.add_argument(
        "--notes",
        default="",
        help="kept with the run: how the sensor was connected, and the like",
    )
    p.add_argument(
        "--out-dir",
        type=checkout.path,
        default=str(RF_SENSORS / "runs"),
        help="where the run's files go (default: rf_sensors/runs)",
    )
    args = p.parse_args(arguments(argv))
    by_hand = args.siggen == MANUAL
    if by_hand != (args.siggen_name is not None):
        p.error(f"--siggen {MANUAL} and --siggen-name go together")
    if by_hand and not SIGGEN_NAME.fullmatch(args.siggen_name):
        p.error(f"--siggen-name {args.siggen_name!r}: not letters, digits and hyphens")
    sensor_info = load_sensor(args.sensor)
    try:
        _asked(sensor_info, args.levels, args.frequencies)
    except ValueError as error:
        p.error(f"{args.sensor}: {error}")
    return run(
        sensor_info,
        args.sensor.stem,
        args.siggen_name if by_hand else args.siggen,
        args.notes,
        args.out_dir,
        levels_dBm=args.levels,
        frequencies_hz=args.frequencies,
        by_hand=by_hand,
        read_reference=not args.no_reference,
        meter=args.meter_model,
        settings=Config.load(args.config),
    )


if __name__ == "__main__":
    sys.exit(cli.run(main))
