from pathlib import Path

import pytest

from ee_instruments import bjt_profile
from ee_instruments.bjt_bench import check
from ee_instruments.bjt_profile import (
    DEVICES,
    PROFILES,
    Device,
    Kind,
    Limits,
    Polarity,
    clamp_a,
    limits,
    load_devices,
    load_profile,
    profile_path,
)

DEVICE = """
[T1]
polarity = "PNP"
package = "TO-92"
ic_max_a = 0.2
vceo_v = 40
p_max_w = 0.6
source = "a data sheet"
hfe = [{ ic_a = 0.01, vce_v = 1, least = 100 }]
"""
PROFILE = """
[pulse]
width_s = 5e-3
delay_s = 2e-3
aperture_s = 1e-3
duty = 0.01
[base]
ohm = 100
power_w = 10
[saturation]
beta = 10
vce_limit_v = 2
ic_points_a = [2, 0.5]
"""


def written(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "file.toml"
    path.write_text(text)
    return path


def test_the_devices_here_load() -> None:
    devices = load_devices()
    assert {"NTE53", "2N6308", "1854-0657", "MJ16012"} <= set(devices)
    assert devices["2N6308"].hfe_references[1].most is None


@pytest.mark.parametrize("name", ["NTE53", "2N6308", "1854-0657", "MJ16012"])
def test_the_power_profile_suits_each_of_them(name: str) -> None:
    profile = load_profile(profile_path("power"))
    check(limits(load_devices()[name], profile), profile, most_v=30.0)


@pytest.mark.parametrize("path", sorted(PROFILES.glob("*.toml")), ids=lambda p: p.stem)
def test_each_profile_here_has_every_test_and_a_supply_that_reaches_it(
    path: Path,
) -> None:
    profile = load_profile(path)
    assert profile.tests() == list(Kind)
    ample = Device(
        name="T",
        polarity=Polarity.NPN,
        package="",
        ic_max_a=100.0,
        vceo_v=100.0,
        p_max_w=1000.0,
        source="test",
    )
    # An E3631A's largest.
    check(limits(ample, profile), profile, most_v=25.0)


def test_a_device_is_read_with_its_polarity_and_references(tmp_path: Path) -> None:
    device = bjt_profile.device("T1", written(tmp_path, DEVICE))
    assert device.polarity.sign == -1
    assert device.hfe_references[0].least == 100
    assert device.saturation_references == ()


def test_a_device_not_there_is_named_with_those_that_are(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no device T2; it has T1"):
        bjt_profile.device("T2", written(tmp_path, DEVICE))


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('"PNP"', '"NPM"', "polarity is not NPN or PNP"),
        ("ic_max_a = 0.2", "ic_max_a = -1", "ic_max_a: -1 is not a number above 0"),
        ("ic_max_a = 0.2", "", "lacks ic_max_a"),
        ("vceo_v", "vceo", "no such setting: vceo"),
        ('source = "a data sheet"', "source = 5", "source: 5 is not text"),
        ("[T1]", "[T1", "not TOML"),
    ],
)
def test_a_device_entry_that_is_wrong_is_refused(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        load_devices(written(tmp_path, DEVICE.replace(old, new)))


def test_a_profile_has_the_tests_it_has_tables_for(tmp_path: Path) -> None:
    profile = load_profile(written(tmp_path, PROFILE))
    assert profile.name == "file"
    assert profile.tests() == [Kind.SATURATION]
    assert profile.saturation is not None
    assert profile.saturation.ic_points_a == (0.5, 2.0)
    assert profile.match.hfe_percent == 10.0
    assert profile.match.vce_sat_v == 0.1


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("[base]", "[bass]", "no such table: bass"),
        ("duty = 0.01", "duty = 1.5", "duty 1.5"),
        ("delay_s = 2e-3", "delay_s = 4e-3", "no room"),
        ("beta = 10", "beta = true", "beta: True"),
        ("[2, 0.5]", "2", "not a list"),
        ("[2, 0.5]", "[]", "not a list"),
        ("[saturation]", "[limits]", "no such setting"),
    ],
)
def test_a_profile_that_is_wrong_is_refused(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        load_profile(written(tmp_path, PROFILE.replace(old, new)))


def test_a_profile_with_no_test_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no test"):
        load_profile(written(tmp_path, PROFILE.partition("[saturation]")[0]))


def test_limits_default_to_parts_of_the_ratings_and_the_profile_overrides(
    tmp_path: Path,
) -> None:
    device = bjt_profile.device("2N6308", DEVICES)
    profile = load_profile(
        written(tmp_path, PROFILE + "[limits]\nic_a = 3\npulse_power_w = 20\n")
    )
    assert profile.limits == Limits(ic_a=3.0, pulse_power_w=20.0)
    run = limits(device, profile)
    assert (run.ic_a, run.pulse_power_w) == (3.0, 20.0)
    assert (run.vce_v, run.ib_a, run.duty) == (87.5, 0.8, 0.01)


def test_a_limit_above_the_rating_is_refused(tmp_path: Path) -> None:
    device = bjt_profile.device("2N6308", DEVICES)
    profile = load_profile(written(tmp_path, PROFILE + "[limits]\nic_a = 9\n"))
    with pytest.raises(ValueError, match="IC limit 9 above 2N6308's 8"):
        limits(device, profile)


def test_the_clamp_is_the_least_of_the_limits_and_the_headroom() -> None:
    run = bjt_profile.RunLimits(
        ic_a=4.0, ib_a=1.0, vce_v=50.0, pulse_power_w=12.0, duty=0.01
    )
    assert clamp_a(run, vce_v=1.0, ic_a=2.0, source_a=3.03) == 2.5
    assert clamp_a(run, vce_v=5.0, ic_a=2.0, source_a=3.03) == pytest.approx(2.4)
    assert clamp_a(run, vce_v=1.0, ic_a=2.0, source_a=2.2) == 2.2
