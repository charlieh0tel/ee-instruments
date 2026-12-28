"""What a bipolar transistor is tested with: its entry in the devices file
(`Device`), a test profile (`Profile`), and the limits of a run, from both
(`limits()`).  Both files are TOML; bjt/devices.toml and bjt/profiles/ are
the ones here.

Every current and voltage is a magnitude, for a PNP device too: the tests
apply the polarity.
"""

import dataclasses
import tomllib
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, TypeVar

from ee_instruments.units import check_range

BJT = Path(__file__).resolve().parents[2] / "bjt"
DEVICES = BJT / "devices.toml"
PROFILES = BJT / "profiles"
SUFFIX = ".toml"
# The default limits, as fractions of a device's ratings.
IC_FRACTION = 0.5
IB_FRACTION = 0.1
VCE_FRACTION = 0.25
POWER_FRACTION = 0.25
# The collector is clamped this far above the largest current wanted, so
# that a sweep can pass it, unless a limit is lower.
CLAMP_HEADROOM = 1.25
# The least the clamp may be above it.
LEAST_HEADROOM = 1.05
# The supply's voltage allowed for the base-emitter junction and the leads.
VBE_ALLOWED_V = 1.2

T = TypeVar("T")


class Polarity(StrEnum):
    NPN = "NPN"
    PNP = "PNP"

    @property
    def sign(self) -> int:
        """Of the collector's voltage and current at the emitter."""
        return 1 if self is Polarity.NPN else -1


class Kind(StrEnum):
    """The tests; a profile has a table for each it is set up for."""

    HFE = "hfe"
    SATURATION = "saturation"
    CURVES = "curves"


@dataclass(frozen=True, kw_only=True)
class HfeReference:
    """A data sheet's hFE at a point; None where it gives no limit."""

    ic_a: float
    vce_v: float
    least: float | None = None
    most: float | None = None


@dataclass(frozen=True, kw_only=True)
class SaturationReference:
    """A data sheet's most VCE(sat) at a point."""

    ic_a: float
    ib_a: float
    most_v: float


@dataclass(frozen=True, kw_only=True)
class Device:
    """A part: its polarity and its ratings, continuous, at 25 C."""

    name: str
    polarity: Polarity
    package: str
    ic_max_a: float
    vceo_v: float
    p_max_w: float
    # Where the ratings are from.
    source: str
    # The base-emitter junction's reverse voltage, the collector open; None
    # where the data sheet is not at hand.
    vebo_v: float | None = None
    hfe_references: tuple[HfeReference, ...] = ()
    saturation_references: tuple[SaturationReference, ...] = ()


@dataclass(frozen=True, kw_only=True)
class Limits:
    """A run's hard limits.  In a profile, None is the ratings' default."""

    ic_a: float | None = None
    ib_a: float | None = None
    vce_v: float | None = None
    pulse_power_w: float | None = None


@dataclass(frozen=True, kw_only=True)
class RunLimits:
    """A run's hard limits, each decided."""

    ic_a: float
    ib_a: float
    vce_v: float
    pulse_power_w: float
    duty: float


@dataclass(frozen=True, kw_only=True)
class PulseTiming:
    """The collector's pulse: the measurement starts `delay_s` into it and
    integrates for `aperture_s`."""

    width_s: float
    delay_s: float
    aperture_s: float
    duty: float


@dataclass(frozen=True, kw_only=True)
class BaseResistor:
    """The resistor between the base's supply and the base."""

    ohm: float
    power_w: float


@dataclass(frozen=True, kw_only=True)
class HfeTest:
    """hFE against IC at a VCE: IB in `points` steps, logarithmic, to
    `ib_stop_a` or the largest of `ic_points_a`, where hFE is reported."""

    vce_v: float
    ib_start_a: float
    ib_stop_a: float
    points: int
    ic_points_a: tuple[float, ...]


@dataclass(frozen=True, kw_only=True)
class SaturationTest:
    """VCE(sat) at each IC with IB = IC / beta; at `vce_limit_v` the device
    is not saturated."""

    beta: float
    vce_limit_v: float
    ic_points_a: tuple[float, ...]


@dataclass(frozen=True, kw_only=True)
class CurvesTest:
    """IC against VCE, in `points` equal steps to `vce_stop_v`, for each
    IB."""

    ib_a: tuple[float, ...]
    vce_stop_v: float
    points: int


@dataclass(frozen=True, kw_only=True)
class StorageTest:
    """The storage time at each IC, the base driven with IC / beta to turn
    on and as much, reversed, to turn off (ee_instruments.bjt_storage).  A
    setup of its own, not one of `Kind`."""

    ic_points_a: tuple[float, ...]
    beta: float
    # From the supply to the collector, and from the generator to the base,
    # as measured.
    load_ohm: float
    base_ohm: float
    # The base's pulse, and how many a second.
    width_s: float
    rate_hz: float
    # Pulses averaged by the scope for a record, and the records of an IC.
    averages: int
    repeats: int


@dataclass(frozen=True, kw_only=True)
class Tolerances:
    """How far apart a matched pair may be."""

    hfe_percent: float = 10.0
    vce_sat_v: float = 0.1


@dataclass(frozen=True, kw_only=True)
class Profile:
    """A test profile."""

    name: str
    pulse: PulseTiming
    base: BaseResistor
    limits: Limits = field(default_factory=Limits)
    hfe: HfeTest | None = None
    saturation: SaturationTest | None = None
    curves: CurvesTest | None = None
    storage: StorageTest | None = None
    match: Tolerances = field(default_factory=Tolerances)

    def tests(self) -> list[Kind]:
        """The tests it is set up for."""
        return [test for test in Kind if getattr(self, test) is not None]


def _number(value: object, where: str, *, whole: bool = False) -> float:
    kinds = (int,) if whole else (int, float)
    if isinstance(value, bool) or not isinstance(value, kinds) or not value > 0:
        kind = "whole number" if whole else "number"
        raise ValueError(f"{where}: {value!r} is not a {kind} above 0")
    return value if whole else float(value)


def _numbers(value: object, where: str) -> tuple[float, ...]:
    """In rising order."""
    if not isinstance(value, list) or not value:
        raise ValueError(f"{where}: {value!r} is not a list of numbers")
    return tuple(sorted(_number(each, where) for each in value))


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{where}: {value!r} is not text")
    return value


def _build(cls: type[T], table: object, where: str, **known: Any) -> T:
    """A `cls` from a TOML table of its fields: text for `str`, a list for
    a tuple, else a number above 0.  `known` are fields already read.
    Raises ValueError for a key it lacks or does not have."""
    if not isinstance(table, dict):
        raise ValueError(f"{where}: not a table")
    fields = {each.name: each for each in dataclasses.fields(cls)}  # type: ignore[arg-type]
    if unknown := sorted(set(table) - set(fields) | set(table) & set(known)):
        raise ValueError(f"{where}: no such setting: {', '.join(unknown)}")
    values = dict(known)
    for name, value in table.items():
        place = f"{where}: {name}"
        kind = fields[name].type
        if kind is str:
            values[name] = _text(value, place)
        elif kind == tuple[float, ...]:
            values[name] = _numbers(value, place)
        else:
            values[name] = _number(value, place, whole=kind is int)
    missing = [
        name
        for name, each in fields.items()
        if name not in values
        and each.default is dataclasses.MISSING
        and each.default_factory is dataclasses.MISSING
    ]
    if missing:
        raise ValueError(f"{where}: lacks {', '.join(missing)}")
    return cls(**values)


def _load(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text())
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise ValueError(f"{path}: not TOML: {error}") from error


def load_devices(path: Path = DEVICES) -> dict[str, Device]:
    """The devices of a file, a table each, by name."""
    devices = {}
    for name, table in _load(path).items():
        where = f"{path}: {name}"
        if not isinstance(table, dict):
            raise ValueError(f"{where}: not a table")
        rest = dict(table)
        try:
            polarity = Polarity(rest.pop("polarity", None))
        except ValueError:
            raise ValueError(f"{where}: polarity is not NPN or PNP") from None
        devices[name] = _build(
            Device,
            {
                key: value
                for key, value in rest.items()
                if key not in ("hfe", "saturation")
            },
            where,
            name=name,
            polarity=polarity,
            hfe_references=tuple(
                _build(HfeReference, each, f"{where}: hfe")
                for each in rest.get("hfe", [])
            ),
            saturation_references=tuple(
                _build(SaturationReference, each, f"{where}: saturation")
                for each in rest.get("saturation", [])
            ),
        )
    return devices


def device(name: str, path: Path = DEVICES) -> Device:
    devices = load_devices(path)
    if name not in devices:
        raise ValueError(f"{path}: no device {name}; it has {', '.join(devices)}")
    return devices[name]


# A profile's tables.
TABLES: dict[str, type] = {
    "pulse": PulseTiming,
    "base": BaseResistor,
    "limits": Limits,
    "hfe": HfeTest,
    "saturation": SaturationTest,
    "curves": CurvesTest,
    "storage": StorageTest,
    "match": Tolerances,
}


def profile_path(name: str) -> Path:
    """The file of a profile named, one of PROFILES', or the path given."""
    path = Path(name)
    return path if path.suffix == SUFFIX else PROFILES / f"{name}{SUFFIX}"


def load_profile(path: Path) -> Profile:
    """Raises ValueError for one with no test, or a pulse with no room for
    its measurement."""
    tables = _load(path)
    if unknown := sorted(set(tables) - set(TABLES)):
        raise ValueError(f"{path}: no such table: {', '.join(unknown)}")
    if missing := [name for name in ("pulse", "base") if name not in tables]:
        raise ValueError(f"{path}: lacks {', '.join(missing)}")
    profile = Profile(
        name=path.stem,
        **{
            name: _build(TABLES[name], table, f"{path}: {name}")
            for name, table in tables.items()
        },
    )
    if not profile.tests():
        raise ValueError(f"{path}: no test: {', '.join(Kind)}")
    pulse = profile.pulse
    check_range(f"{path}: duty", pulse.duty, (0, 1))
    # Twice: the voltage and the current may be integrated in turn.
    if pulse.delay_s + 2 * pulse.aperture_s > pulse.width_s:
        raise ValueError(
            f"{path}: a pulse of {pulse.width_s:g} s has no room for a delay of"
            f" {pulse.delay_s:g} s and twice an aperture of {pulse.aperture_s:g} s"
        )
    if (test := profile.hfe) is not None and (
        test.points < 2 or test.ib_stop_a <= test.ib_start_a
    ):
        raise ValueError(f"{path}: hfe: IB takes 2 points or more, rising")
    if profile.curves is not None and profile.curves.points < 2:
        raise ValueError(f"{path}: curves: VCE takes 2 points or more")
    return profile


def limits(device: Device, profile: Profile) -> RunLimits:
    """A run's limits: the profile's, else the default fraction of the
    ratings.  Raises ValueError for a limit above the rating."""
    given = profile.limits

    def chosen(what: str, value: float | None, rating: float, part: float) -> float:
        if value is None:
            return rating * part
        if value > rating:
            raise ValueError(f"{what} limit {value:g} above {device.name}'s {rating:g}")
        return value

    return RunLimits(
        ic_a=chosen("IC", given.ic_a, device.ic_max_a, IC_FRACTION),
        ib_a=chosen("IB", given.ib_a, device.ic_max_a, IB_FRACTION),
        vce_v=chosen("VCE", given.vce_v, device.vceo_v, VCE_FRACTION),
        pulse_power_w=chosen(
            "power", given.pulse_power_w, device.p_max_w, POWER_FRACTION
        ),
        duty=profile.pulse.duty,
    )


def clamp_a(run: RunLimits, *, vce_v: float, ic_a: float, source_a: float) -> float:
    """The collector's current limit for a test at `vce_v` that wants up to
    `ic_a`, from a source that has `source_a` there.  At the clamp no limit
    is passed, whatever the base does.  Raises ValueError if a limit is in
    the way of the test."""
    if vce_v > run.vce_v:
        raise ValueError(f"VCE {vce_v:g} V above the limit, {run.vce_v:g} V")
    allowed = min(run.ic_a, run.pulse_power_w / vce_v, source_a)
    if allowed < ic_a * LEAST_HEADROOM:
        raise ValueError(
            f"IC {ic_a:g} A at VCE {vce_v:g} V: the limits allow {allowed:.4g} A, not"
            f" {LEAST_HEADROOM:g} times that (IC {run.ic_a:g} A, pulse power"
            f" {run.pulse_power_w:g} W, source {source_a:g} A)"
        )
    return min(allowed, ic_a * CLAMP_HEADROOM)


def check_base(
    run: RunLimits, base: BaseResistor, *, ib_a: float, most_v: float
) -> None:
    """Raises ValueError for an IB above the limit, beyond the resistor's
    power, or that a supply of up to `most_v` does not reach."""
    if ib_a > run.ib_a:
        raise ValueError(f"IB {ib_a:g} A above the limit, {run.ib_a:g} A")
    if (power_w := ib_a**2 * base.ohm) > base.power_w:
        raise ValueError(
            f"IB {ib_a:g} A: {power_w:.3g} W in {base.ohm:g} ohm, rated"
            f" {base.power_w:g} W"
        )
    if (needed_v := ib_a * base.ohm + VBE_ALLOWED_V) > most_v:
        raise ValueError(
            f"IB {ib_a:g} A through {base.ohm:g} ohm needs {needed_v:.3g} V; the"
            f" supply has {most_v:g} V"
        )
