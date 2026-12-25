import math
from pathlib import Path

import pytest

from ee_instruments import check_sensors
from ee_instruments.check_sensors import (
    CONSISTENT,
    SUSPECT,
    TRUSTED,
    UNCHECKED,
    Residual,
    _check_text,
    check,
    load_checks,
)
from ee_instruments.rf_sensor import CalPoint, SensorInfo
from ee_instruments.sensor_runs import Generator, load_generator

ROOT = Path(__file__).parent.parent
GHZ = 1e9
SOURCE = Generator("source", 1.6, [(3 * GHZ, 0.5), (20 * GHZ, 0.9)])


def sensor(name: str, rho: float = 0.01) -> SensorInfo:
    points = [CalPoint(f, 97.0, rho) for f in (1 * GHZ, 10 * GHZ, 18 * GHZ)]
    return SensorInfo(name, "0", -10.0, 35.0, points)


def residuals(at_10_ghz: dict[str, float]) -> list[Residual]:
    """Each sensor's residual at 1 and 10 GHz; none at 18 GHz."""
    return [
        Residual(f"run_{name}", name, "source", hz, dB)
        for name, apart in at_10_ghz.items()
        for hz, dB in ((1 * GHZ, 0.05), (10 * GHZ, apart))
    ]


def verdicts(at_10_ghz: dict[str, float]) -> dict[str, list[object]]:
    sensors = {name: sensor(name) for name in at_10_ghz}
    found = check(sensors, {"source": SOURCE}, residuals(at_10_ghz))
    return {name: [p["verdict"] for p in points] for name, points in found.items()}


def test_points_within_the_spec_and_together_are_trusted() -> None:
    found = verdicts({"a": -0.4, "b": -0.5, "c": -0.45})
    assert found["a"] == [TRUSTED, TRUSTED, UNCHECKED]


def test_a_shared_offset_within_the_spec_is_the_generators() -> None:
    found = verdicts({"a": -0.8, "b": -0.85, "c": -0.8})
    assert all(v[1] == TRUSTED for v in found.values())


def test_one_sensor_apart_is_suspect_alone() -> None:
    found = verdicts({"a": -0.3, "b": -0.35, "c": -0.85})
    assert found["c"][1] == SUSPECT
    assert found["a"][1] == found["b"][1] == TRUSTED


def test_a_sensor_with_several_runs_counts_once_in_the_consensus() -> None:
    sensors = {name: sensor(name) for name in "abc"}
    # Three runs of a, apart from b and c: by runs the median would be a's.
    runs = [
        *(Residual(f"run_a{i}", "a", "source", 10 * GHZ, -0.85) for i in range(3)),
        Residual("run_b", "b", "source", 10 * GHZ, -0.3),
        Residual("run_c", "c", "source", 10 * GHZ, -0.35),
    ]
    found = check(sensors, {"source": SOURCE}, runs)
    assert found["a"][1]["verdict"] == SUSPECT
    assert "from the sensors' median" in str(found["a"][1]["why"])
    assert found["b"][1]["verdict"] == found["c"][1]["verdict"] == TRUSTED


def test_a_partial_point_that_passes_is_consistent_not_trusted() -> None:
    sensors = {name: sensor(name) for name in "abc"}
    point = sensors["a"].cal_points[1]
    sensors["a"].cal_points[1] = point._replace(cf_confidence="partial")
    found = check(sensors, {"source": SOURCE}, residuals(dict.fromkeys("abc", -0.4)))
    assert [p["verdict"] for p in found["a"]] == [TRUSTED, CONSISTENT, UNCHECKED]


def test_beyond_the_spec_is_suspect() -> None:
    found = verdicts({"a": -1.2})
    assert found["a"][1] == SUSPECT


def test_the_spec_allows_for_mismatch() -> None:
    # The low side, the larger of the two.
    assert check_sensors._mismatch_dB(SOURCE, 0.1) == pytest.approx(
        -20 * math.log10(1 - 0.6 / 2.6 * 0.1)
    )
    assert check_sensors._mismatch_dB(SOURCE, 0.1) > 20 * math.log10(
        1 + 0.6 / 2.6 * 0.1
    )
    # A label without Rho is assumed poorly matched.
    assert check_sensors._mismatch_dB(SOURCE, math.nan) > check_sensors._mismatch_dB(
        SOURCE, 0.123
    )


def test_a_check_file_round_trips(tmp_path: Path) -> None:
    sensors = {"a": sensor("a")}
    found = check(sensors, {"source": SOURCE}, residuals({"a": -1.2}))
    path = tmp_path / "a.toml"
    path.write_text(_check_text("a", found["a"]))
    assert load_checks(path) == {
        1 * GHZ: TRUSTED,
        10 * GHZ: SUSPECT,
        18 * GHZ: UNCHECKED,
    }


def test_no_check_file_is_not_no_verdicts(tmp_path: Path) -> None:
    assert load_checks(tmp_path / "none.toml") is None


def test_another_sensors_check_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "b.toml"
    path.write_text(_check_text("a", []))
    with pytest.raises(ValueError, match="b.toml: the checks of a, not b"):
        load_checks(path)


def test_the_check_file_is_beside_the_sensor_files() -> None:
    assert check_sensors.check_path(Path("sensors/a.toml")) == Path(
        "sensors/checks/a.toml"
    )


@pytest.mark.parametrize("dB", [math.nan, math.inf])
def test_a_residual_that_is_not_a_number_is_suspect(dB: float) -> None:
    sensors = {name: sensor(name) for name in "abc"}
    found = check(sensors, {"source": SOURCE}, residuals({"a": dB, "b": 0.0, "c": 0.0}))
    point = found["a"][1]
    assert point["verdict"] == SUSPECT
    assert f"residual {dB} dB is not a number" in str(point["why"])
    assert found["a"][0]["verdict"] == TRUSTED


@pytest.mark.parametrize(
    "path", sorted((ROOT / "rf_sensors" / "generators").glob("*.toml"))
)
def test_every_generator_file_loads(path: Path) -> None:
    generator = load_generator(path)
    assert generator.name == path.stem
    assert generator.level_error


def test_the_check_files_are_current(tmp_path: Path) -> None:
    sensors = tmp_path / "sensors"
    sensors.mkdir()
    for path in (ROOT / "rf_sensors" / "sensors").glob("*.toml"):
        (sensors / path.name).write_text(path.read_text())
    assert check_sensors.main(["--sensors", str(sensors)]) == 0
    for path in sorted((sensors / "checks").glob("*.toml")):
        assert (
            path.read_text()
            == (ROOT / "rf_sensors" / "sensors" / "checks" / path.name).read_text()
        )


def test_a_run_is_corrected_by_the_sensor_file_not_its_csv(tmp_path: Path) -> None:
    (tmp_path / "run.toml").write_text('sensor = "a"\ngenerator = "source"\n')
    # The CSV's cf and corrected columns are stale: 90%, as if from an old label.
    (tmp_path / "run.csv").write_text(
        "# revision: abc1234\n"
        "hz,cf,power_level_dBm,measured_dBm,corrected_measured_dBm\n"
        "1000000000.0,90.0,0.0,-0.1,0.358\n"
    )
    sensors = {"a": sensor("a")}
    [residual] = check_sensors._run_residuals(tmp_path / "run.toml", sensors)
    # The sensor file says 97%: -0.1 dBm read is -0.1 + 0.132 dBm.
    assert residual.dB == pytest.approx(-0.1 - 10 * math.log10(0.97), abs=1e-6)


def test_a_sensor_marked_suspect_above_a_frequency() -> None:
    sensors = {name: sensor(name) for name in "abc"}
    sensors["a"].suspect_above_hz = 5 * GHZ
    sensors["a"].suspect_why = "worn connector"
    found = check(sensors, {"source": SOURCE}, residuals(dict.fromkeys("abc", -0.4)))
    assert [p["verdict"] for p in found["a"]] == [TRUSTED, SUSPECT, SUSPECT]
    assert "worn connector" in str(found["a"][2]["why"])


def test_a_run_with_levels_missing_at_a_frequency_is_checked_by_those_there(
    tmp_path: Path,
) -> None:
    # 10 dBm at 1 GHz only, and 5 GHz, which is between label points.
    (tmp_path / "run.toml").write_text('sensor = "a"\ngenerator = "source"\n')
    (tmp_path / "run.csv").write_text(
        "hz,cf,power_level_dBm,measured_dBm,corrected_measured_dBm\n"
        "1000000000.0,97.0,0.0,-0.1,0.0\n"
        "5000000000.0,97.0,0.0,-0.1,0.0\n"
        "1000000000.0,97.0,10.0,9.7,0.0\n"
    )
    sensors = {"a": sensor("a")}
    found = check_sensors._run_residuals(tmp_path / "run.toml", sensors)
    correction_dB = -10 * math.log10(0.97)
    assert {r.hz: r.dB for r in found} == {
        1 * GHZ: pytest.approx(-0.2 + correction_dB),
        5 * GHZ: pytest.approx(-0.1 + correction_dB),
    }
    # 5 GHz has no verdict: it is no point of the label.
    checked = check(sensors, {"source": SOURCE}, found)["a"]
    assert [p["verdict"] for p in checked] == [TRUSTED, UNCHECKED, UNCHECKED]


def test_a_run_on_a_generator_with_no_file_is_left_out_and_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sensors, runs = tmp_path / "sensors", tmp_path / "runs"
    for directory in (sensors, runs):
        directory.mkdir()
    name = "8482A_SN2652A12432"
    for path in (ROOT / "rf_sensors" / "sensors").glob(f"{name}.toml"):
        (sensors / path.name).write_text(path.read_text())
    (runs / "run.toml").write_text(f'sensor = "{name}"\ngenerator = "my-gen"\n')
    (runs / "run.csv").write_text("hz,power_level_dBm,measured_dBm\n1e6,0,5\n")
    argv = ["--sensors", str(sensors), "--runs", str(runs)]
    assert check_sensors.main(argv) == 0
    assert f"left out {runs / 'run.toml'}: no file of my-gen" in capsys.readouterr().err
    checked = load_checks(sensors / "checks" / f"{name}.toml")
    assert checked is not None
    assert set(checked.values()) == {UNCHECKED}
