import tomllib
from pathlib import Path

import pytest

from ee_instruments import cal_rf_sensor
from ee_instruments.cal_rf_sensor import measure_point, run_record
from ee_instruments.hp_436a import HP436A, InvalidReading
from ee_instruments.rf_sensor import SensorInfo, load_sensor, toml_text

SENSORS = Path(__file__).parent.parent / "rf_sensors" / "sensors"


MEASUREMENTS = Path(__file__).parent.parent / "rf_sensors" / "runs"


def test_a_run_record_is_toml() -> None:
    sensor = load_sensor(SENSORS / "8484A_SN2237A11252.toml")
    record = run_record(sensor, "8484A_SN2237A11252", "rssmb100a", -30.15, 'a "note"')
    parsed = tomllib.loads(toml_text(record))
    assert parsed == record
    assert parsed["expected_reference_dBm"] == pytest.approx(-30.132, abs=1e-3)
    assert parsed["reference_pad_dB"] == 30


def test_main_runs_the_sensor_file(monkeypatch: pytest.MonkeyPatch) -> None:
    # The arguments of each run() call.
    calls: list[tuple[SensorInfo, str, str, str, Path]] = []

    def run(
        sensor: SensorInfo, name: str, siggen: str, notes: str, out_dir: Path
    ) -> int:
        calls.append((sensor, name, siggen, notes, out_dir))
        return 0

    monkeypatch.setattr(cal_rf_sensor, "run", run)
    path = SENSORS / "8482A_SN2652A12432.toml"
    argv = ["--sensor", str(path), "--siggen", "rssmb100a", "--notes", "direct"]
    assert cal_rf_sensor.main(argv) == 0
    sensor, name, siggen, notes, out_dir = calls[0]
    assert out_dir.parts[-2:] == ("rf_sensors", "runs")
    assert (sensor.model, name, siggen, notes) == (
        "8482A",
        "8482A_SN2652A12432",
        "rssmb100a",
        "direct",
    )


@pytest.mark.parametrize(
    "path", sorted(MEASUREMENTS.glob("*.toml")), ids=lambda p: p.stem
)
def test_every_run_record_names_a_sensor_file(path: Path) -> None:
    with path.open("rb") as file:
        record = tomllib.load(file)
    assert (SENSORS / f"{record['sensor']}.toml").exists()
    assert path.with_suffix(".csv").exists()


class Meter(HP436A):
    """An HP436A, never opened, whose settled reading is `outcome`: dBm, or
    the error reading it raises."""

    def __init__(self, outcome: float | Exception) -> None:
        self.outcome = outcome

    def read_with_settling_dBm(self, timeout_seconds: float = 100.0) -> float:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def test_a_point_is_its_settled_reading(capsys: pytest.CaptureFixture[str]) -> None:
    assert measure_point(Meter(-10.02), -10.0, 50e6) == -10.02
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutError(), "did not settle"),
        (
            InvalidReading(
                "meter",
                HP436A.StatusOutput.UnderRangeOndB,
                HP436A.ModeOutput.dBm,
                HP436A.ModeOutput.dBm,
            ),
            "UnderRangeOndB",
        ),
    ],
)
def test_a_point_not_settled_or_not_valid_is_skipped_and_logged(
    error: Exception, reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert measure_point(Meter(error), -55.0, 18e9) is None
    err = capsys.readouterr().err
    assert "skipped -55.0 dBm at 18000000000.0 Hz" in err
    assert reason in err
