"""Test bipolar transistors with pulses: hFE against IC, VCE(sat) at a
forced beta and output curves, to match pairs and qualify substitutes.

    bjt plan --part PART --profile PROFILE
    bjt measure --part PART --sample ID --profile PROFILE --out DIR
    bjt report FILE... --profile PROFILE --out DIR
    bjt storage --part PART --sample ID --profile PROFILE --out DIR

PROFILE is one of bjt/profiles/, or a TOML file; PART is an entry of
bjt/devices.toml, or of --devices.

Wiring, for an NPN device: the B2901A's High Force and High Sense to the
collector, its Low Force and Low Sense to the emitter, each pair joined at
the device's leads.  The supply's + through the resistor and the
multimeter's current input to the base, its - to the emitter.  For a PNP
device the supply's leads are reversed.  Nothing else is grounded.

`plan` prints a run's limits, and refuses one that would pass them; it
opens no instrument.  `measure` does the same, then checks the device's
polarity, with the base off, and its gain, both at a low VCE, and runs the
profile's tests, or those of --test, a CSV file each.
`report` reads such files, prints each device's results and which pairs of
a part match, and writes them as summary.csv and matching.csv, with the
plots; it needs matplotlib (the plot extra).

`storage` measures the storage time of an NPN device, in a circuit of its
own (docs/testing/bjt_storage_wiring_npn.png, ee_instruments.bjt_storage):
the supply through the load to the collector, a Keysight 33500B's two
outputs in parallel to the base, and a Keysight scope.  It checks the leads
at 2 V, then runs the profile's [storage], and writes a CSV file of the
results and a .npz of each record.

The multimeter is optional: with --no-meter, the resistor goes straight to
the base, and IB is computed from the supply's voltage and the resistance,
so give --resistor its measured value.  The error in IB, printed and kept in
the files, is the same in amperes at every IB: hFE at low IC is poor, though
devices of a part, whose VBE is alike, still compare.

The instruments are the settings', by their drivers' tables.
"""

import argparse
import csv
import dataclasses
import logging
import math
import sys
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

from ee_instruments import (
    bjt_data,
    bjt_plots,
    bjt_storage,
    checkout,
    cli,
    hp_34401a,
    hp_e3631a,
    keysight_33500b,
    keysight_b2901a,
    keysight_mso,
    siglent_spd1000x,
)
from ee_instruments.bjt_bench import (
    ASSUMED_VBE_V,
    BjtBench,
    Reading,
    ResistorDrive,
    check,
    ib_error_a,
)
from ee_instruments.bjt_data import Pair, Run, Sample
from ee_instruments.bjt_profile import (
    DEVICES,
    BaseResistor,
    Device,
    Kind,
    Profile,
    RunLimits,
    device,
    limits,
    load_devices,
    load_profile,
    profile_path,
)
from ee_instruments.hp_34401a import HP34401A
from ee_instruments.hp_e3631a import HPE3631A
from ee_instruments.keysight_33500b import Keysight33500B
from ee_instruments.keysight_b2901a import KeysightB2901A
from ee_instruments.keysight_mso import KeysightMSO
from ee_instruments.siglent_spd1000x import SiglentSPD1000X
from ee_instruments.units import SI_EPILOG, arguments, si_number

# The base's supplies, by their drivers' names, and their settings' tables.
SUPPLIES: dict[str, tuple[type[SiglentSPD1000X] | type[HPE3631A], str]] = {
    "siglent_spd1000x": (SiglentSPD1000X, siglent_spd1000x.CONFIG_SECTION),
    "hp_e3631a": (HPE3631A, hp_e3631a.CONFIG_SECTION),
}
# The supplies' largest voltage where a plan has no supply to ask: an
# SPD1305X's.
PLAN_VOLTAGE_V = 30.0
SUMMARY, MATCHING = "summary.csv", "matching.csv"
NO_VALUE = "-"
COLUMN_WIDTH = 10


def _profile(args: argparse.Namespace) -> Profile:
    """The profile, with the resistor of the options if they give one."""
    profile = load_profile(profile_path(args.profile))
    if args.resistor is None and args.resistor_power is None:
        return profile
    resistor = BaseResistor(
        ohm=args.resistor or profile.base.ohm,
        power_w=args.resistor_power or profile.base.power_w,
    )
    return dataclasses.replace(profile, base=resistor)


def _describe(part: Device, profile: Profile, run: RunLimits) -> dict[str, str]:
    """The run's settings, a line each."""
    lines = {
        "polarity": part.polarity.value,
        "package": part.package,
        "ratings": f"IC {part.ic_max_a:g} A, VCEO {part.vceo_v:g} V,"
        f" {part.p_max_w:g} W ({part.source})",
        "profile": profile.name,
        "limits": f"IC {run.ic_a:g} A, IB {run.ib_a:g} A, VCE {run.vce_v:g} V,"
        f" pulse power {run.pulse_power_w:g} W, duty {run.duty:g}",
    }
    for name in ("pulse", "base", *profile.tests()):
        settings = dataclasses.asdict(getattr(profile, name))
        lines[name] = ", ".join(
            f"{key} {_listed(value)}" for key, value in settings.items()
        )
    return lines


def _listed(value: float | tuple[float, ...]) -> str:
    values = value if isinstance(value, tuple) else (value,)
    return " ".join(f"{each:g}" for each in values)


def _plan(args: argparse.Namespace) -> None:
    part, profile = device(args.part, args.devices), _profile(args)
    run = limits(part, profile)
    check(run, profile, most_v=PLAN_VOLTAGE_V)
    for name, text in _describe(part, profile, run).items():
        print(f"{name}: {text}")


def _asked(given: str | None, what: str) -> str:
    """An option's value, or the operator's answer.  Raises ValueError for
    one that would not do in a file's name."""
    if given is None:
        print(f"{what}: ", end="", file=sys.stderr, flush=True)
        given = sys.stdin.readline().strip()
    if not given or not all(each.isalnum() or each in "-." for each in given):
        raise ValueError(f"{what} {given!r}: want letters, digits, - and .")
    return given


def _preflight(profile: Profile) -> tuple[float, float]:
    """The IB to check a device at, and the largest IC of the tests."""
    if (test := profile.hfe) is not None:
        return math.sqrt(test.ib_start_a * test.ib_stop_a), test.ic_points_a[-1]
    if (forced := profile.saturation) is not None:
        return forced.ic_points_a[0] / forced.beta, forced.ic_points_a[-1]
    assert profile.curves is not None
    # With no IC given, what an hFE of 10 would take.
    return profile.curves.ib_a[0], profile.curves.ib_a[-1] * 10


def _tests(
    bench: BjtBench, profile: Profile, chosen: Sequence[Kind]
) -> Iterator[tuple[Kind, Iterator[Reading]]]:
    """The tests chosen that the profile has, each not yet begun."""
    if profile.hfe is not None and Kind.HFE in chosen:
        yield Kind.HFE, bench.hfe(profile.hfe)
    if profile.saturation is not None and Kind.SATURATION in chosen:
        yield Kind.SATURATION, bench.saturation(profile.saturation)
    if profile.curves is not None and Kind.CURVES in chosen:
        yield Kind.CURVES, bench.curves(profile.curves)


def _measure(args: argparse.Namespace) -> None:
    part_name = _asked(args.part, "part")
    part, profile = device(part_name, args.devices), _profile(args)
    sample = _asked(args.sample, "sample")
    chosen = args.test or profile.tests()
    if lacking := [test for test in chosen if test not in profile.tests()]:
        raise ValueError(f"profile {profile.name}: no {', '.join(lacking)}")
    run = limits(part, profile)
    supply_class, section = SUPPLIES[args.supply]
    channels = supply_class.RANGES
    if args.channel is None and len(channels) > 1:
        raise ValueError(f"--channel: one of {', '.join(channels)}")
    if args.channel is not None and args.channel not in channels:
        raise ValueError(f"--channel {args.channel}: not one of {', '.join(channels)}")
    channel = args.channel or next(iter(channels))
    check(run, profile, most_v=channels[channel].voltage_v[1])
    settings = _describe(part, profile, run)
    without = (
        f"none: IB is computed, VBE taken as {ASSUMED_VBE_V:g} V, and may be off by"
        f" {ib_error_a(profile.base):.2g} A and the resistor's error"
    )
    if args.no_meter:
        print(f"base meter: {without}", file=sys.stderr)
    for name, text in settings.items():
        print(f"{name}: {text}", file=sys.stderr)
    args.out.mkdir(parents=True, exist_ok=True)
    smu = KeysightB2901A.at(
        cli.resource(args.smu, args, section=keysight_b2901a.CONFIG_SECTION)
    )
    meter = (
        None
        if args.no_meter
        else HP34401A.at(
            cli.resource(args.meter, args, section=hp_34401a.CONFIG_SECTION)
        )
    )
    supply = supply_class.at(cli.resource(args.supply_resource, args, section=section))
    runs = []
    with smu, meter or nullcontext(), supply:
        notes = {
            **settings,
            "collector source": smu.identity(),
            "base meter": without if meter is None else meter.identity(),
            "base supply": f"{supply.identity()}, {channel}",
        }
        base = ResistorDrive(
            supply=supply, meter=meter, resistor=profile.base, channel=channel
        )
        with BjtBench(
            smu=smu, base=base, device=part, limits=run, pulse=profile.pulse
        ) as bench:
            ib_a, ic_a = _preflight(profile)
            print(
                f"polarity checked: {bench.check_polarity(ic_a=ic_a)}", file=sys.stderr
            )
            bench.preflight(ib_a=ib_a, ic_a=ic_a)
            for test, readings in _tests(bench, profile, chosen):
                started = datetime.now().astimezone()
                kept: list[Reading] = []
                try:
                    for reading in readings:
                        kept.append(reading)
                        print(_reading_line(test, reading), file=sys.stderr)
                finally:
                    # What a test cut short has read is kept.
                    if kept:
                        runs.append(
                            Run(
                                part=part.name,
                                sample=sample,
                                test=test,
                                started=started,
                                readings=kept,
                                notes=notes,
                            )
                        )
                        print(bjt_data.write(runs[-1], args.out))
    _print_samples(bjt_data.samples(runs, profile))


def _storage(args: argparse.Namespace) -> None:
    part_name = _asked(args.part, "part")
    part = device(part_name, args.devices)
    profile = load_profile(profile_path(args.profile))
    sample = _asked(args.sample, "sample")
    if (test := profile.storage) is None:
        raise ValueError(f"profile {profile.name}: no {bjt_storage.TEST}")
    if args.load is not None:
        test = dataclasses.replace(test, load_ohm=args.load)
    run = limits(part, profile)
    supply = SiglentSPD1000X.at(
        cli.resource(
            args.supply_resource, args, section=siglent_spd1000x.CONFIG_SECTION
        )
    )
    generator = Keysight33500B.at(
        cli.resource(args.generator, args, section=keysight_33500b.CONFIG_SECTION)
    )
    scope = KeysightMSO.at(
        cli.resource(args.scope, args, section=keysight_mso.CONFIG_SECTION)
    )
    bench = bjt_storage.StorageBench(
        supply=supply,
        generator=generator,
        scope=scope,
        device=part,
        limits=run,
        test=test,
    )
    settings = dataclasses.asdict(test)
    args.out.mkdir(parents=True, exist_ok=True)
    started = datetime.now().astimezone()
    stem = f"{part.name}_{sample}_{bjt_storage.TEST}_{started.strftime(bjt_data.STAMP)}"
    found: list[tuple[bjt_storage.Record, bjt_storage.StorageTimes, str]] = []
    with (
        bjt_storage.connected(supply),
        bjt_storage.connected(generator),
        scope,
        bench,
    ):
        notes = {
            bjt_data.PART: part.name,
            bjt_data.SAMPLE: sample,
            bjt_data.TEST: bjt_storage.TEST,
            bjt_data.STARTED: started.isoformat(),
            **{name: _listed(value) for name, value in settings.items()},
            "collector supply": supply.identity(),
            "base generator": generator.identity(),
            "scope": scope.identity(),
        }
        print(f"leads checked: {bench.check_leads()}", file=sys.stderr)
        try:
            for number, record in enumerate(bench.records(), 1):
                path = args.out / f"{stem}_{number}.npz"
                bjt_storage.write_waveforms(record, path)
                print(path)
                times = bjt_storage.storage_times(record, load_ohm=test.load_ohm)
                found.append((record, times, path.name))
                print(_storage_line(times), file=sys.stderr)
        finally:
            # What a run cut short has read is kept.
            if found:
                path = args.out / f"{stem}.csv"
                bjt_storage.write_times(path, notes, found)
                print(path)


def _storage_line(found: bjt_storage.StorageTimes) -> str:
    return (
        f"IC {found.ic_a:.3f} A, IB {found.ib_on_a * 1e3:.1f} mA on,"
        f" {found.ib_off_a * 1e3:.1f} mA off: storage {found.storage_s * 1e6:.3f} us,"
        f" rise {found.rise_s * 1e6:.3f} us, collector peak {found.peak_v:.1f} V"
    )


def _reading_line(test: Kind, reading: Reading) -> str:
    hfe = NO_VALUE if reading.hfe is None else f"{reading.hfe:.1f}"
    return (
        f"{test}: IB {reading.ib_a:.4g} A, IC {reading.ic_a:.4g} A,"
        f" VCE {reading.vce_v:.4g} V, IC/IB {hfe}"
        + (" at the limit" if reading.limited else "")
    )


def _cells(values: Iterable[float | None], form: str) -> list[str]:
    return [NO_VALUE if value is None else form.format(value) for value in values]


def _table(found: Sequence[Sample]) -> list[list[str]]:
    """The devices' results: a header, then a row each."""
    gains = sorted({ic_a for each in found for ic_a in each.hfe})
    drops = sorted({ic_a for each in found for ic_a in each.vce_sat_v})
    header = [
        "part",
        "sample",
        *(f"hFE@{ic_a:g}A" for ic_a in gains),
        *(f"Vsat@{ic_a:g}A" for ic_a in drops),
    ]
    return [
        header,
        *(
            [
                each.part,
                each.sample,
                *_cells((each.hfe.get(ic_a) for ic_a in gains), "{:.1f}"),
                *_cells((each.vce_sat_v.get(ic_a) for ic_a in drops), "{:.3f}"),
            ]
            for each in found
        ),
    ]


def _print_table(rows: Iterable[Sequence[str]]) -> None:
    for row in rows:
        print(" ".join(cell.ljust(COLUMN_WIDTH) for cell in row).rstrip())


def _print_samples(found: Sequence[Sample]) -> None:
    _print_table(_table(found))
    if any(None in each.vce_sat_v.values() for each in found):
        print(f"Vsat {NO_VALUE}: not saturated at the voltage limit, or not measured")


def _matching(pairs: Iterable[Pair]) -> list[list[str]]:
    """The pairs: a header, then a row each."""
    return [
        ["part", "first", "second", "hFE %", "Vsat V", "verdict"],
        *(
            [
                each.first.part,
                each.first.sample,
                each.second.sample,
                *_cells([each.hfe_percent], "{:.1f}"),
                *_cells([each.vce_sat_v], "{:.3f}"),
                "; ".join(each.reasons) or "match",
            ]
            for each in pairs
        ),
    ]


def _write(path: Path, rows: Iterable[Sequence[str]]) -> None:
    with path.open("w", newline="") as file:
        csv.writer(file, lineterminator="\n").writerows(rows)


def _report(args: argparse.Namespace) -> None:
    profile = load_profile(profile_path(args.profile))
    devices = load_devices(args.devices)
    runs = []
    for path in args.files:
        if bjt_data.named_test(path) == bjt_storage.TEST:
            print(f"{path}: storage times, not reported", file=sys.stderr)
        else:
            runs.append(bjt_data.load(path))
    found = bjt_data.ranked(bjt_data.samples(runs, profile))
    args.out.mkdir(parents=True, exist_ok=True)
    _print_samples(found)
    _write(args.out / SUMMARY, _table(found))
    pairs = bjt_data.match(found, profile.match)
    if pairs:
        tolerances = profile.match
        print(
            f"\nPairs of a part, the nearest first; hFE within"
            f" {tolerances.hfe_percent:g}%, VCE(sat) within"
            f" {tolerances.vce_sat_v:g} V:"
        )
        _print_table(_matching(pairs))
    _write(args.out / MATCHING, _matching(pairs))
    latest = bjt_data.latest(runs)
    for part in dict.fromkeys(each.part for each in found):
        of_part = [run for run in latest if run.part == part]
        for path in bjt_plots.draw(part, of_part, devices.get(part), args.out):
            print(path)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(format="%(message)s")
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=SI_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    verbs = parser.add_subparsers(required=True, metavar="VERB")

    def add(
        name: str, action: Callable[[argparse.Namespace], None], text: str
    ) -> argparse.ArgumentParser:
        verb = verbs.add_parser(name, help=text, description=text)
        verb.set_defaults(action=action)
        verb.add_argument("--profile", required=True, help="its name, or a TOML file")
        verb.add_argument(
            "--devices",
            type=checkout.path,
            default=str(DEVICES),
            metavar="FILE",
            help="the devices (default: bjt/devices.toml)",
        )
        return verb

    plan = add("plan", _plan, "print a run's limits and settings")
    plan.add_argument("--part", required=True)
    measure = add("measure", _measure, "test a device")
    storage = add("storage", _storage, "measure an NPN device's storage time")
    for verb in (measure, storage):
        verb.add_argument("--part", help="its entry in the devices (asked if left out)")
        verb.add_argument("--sample", metavar="ID", help="asked if left out")
        verb.add_argument("--out", type=Path, required=True, metavar="DIR")
        cli.add_config_argument(verb)
    measure.add_argument(
        "--test",
        type=Kind,
        choices=list(Kind),
        action="append",
        help="only this test; repeat for more (default: the profile's)",
    )
    for verb in (plan, measure):
        verb.add_argument(
            "--resistor",
            type=si_number,
            metavar="OHM",
            help="the resistor in the base (default: the profile's)",
        )
        verb.add_argument(
            "--resistor-power", type=si_number, metavar="W", help="its rating"
        )
    for option, section, whose in (
        ("--smu", keysight_b2901a.CONFIG_SECTION, "the B2901A"),
        ("--meter", hp_34401a.CONFIG_SECTION, "the multimeter"),
    ):
        cli.add_resource_argument(measure, option, section=section, whose=whose)
    measure.add_argument(
        "--no-meter",
        action="store_true",
        help="no multimeter in the base: IB is computed",
    )
    measure.add_argument(
        "--supply",
        choices=SUPPLIES,
        default=next(iter(SUPPLIES)),
        help="the base's supply, by its driver (default: %(default)s)",
    )
    measure.add_argument(
        "--supply-resource",
        metavar="RESOURCE",
        help="its VISA resource (default: its driver's table in --config)",
    )
    measure.add_argument(
        "--channel", help="the supply's channel; needed where it has several"
    )
    storage.add_argument(
        "--load",
        type=si_number,
        metavar="OHM",
        help="from the supply to the collector, measured (default: the profile's)",
    )
    for option, section, whose in (
        ("--supply-resource", siglent_spd1000x.CONFIG_SECTION, "the supply"),
        ("--generator", keysight_33500b.CONFIG_SECTION, "the 33500B"),
        ("--scope", keysight_mso.CONFIG_SECTION, "the scope"),
    ):
        cli.add_resource_argument(storage, option, section=section, whose=whose)
    report = add("report", _report, "compare the devices tested")
    report.add_argument("files", nargs="+", type=Path, metavar="FILE")
    report.add_argument("--out", type=Path, required=True, metavar="DIR")
    args = parser.parse_args(arguments(argv))
    args.action(args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
