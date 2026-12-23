"""The plotting scripts in rf_sensors/runs, on run files as cal_rf_sensor
writes them."""

import io
from pathlib import Path

import pandas as pd
import pytest
import rs_vs_hp
import sensor_plot

from ee_instruments.cal_rf_sensor import _row_writer

# Hz of each row, and the levels set.
FREQUENCIES_HZ = (50e6, 1e9)
LEVELS_DBM = (-20.0, 0.0)


def run_text(offset_dB: float) -> str:
    """A run's CSV, revision comment first: every reading `offset_dB` above
    its level."""
    file = io.StringIO()
    write = _row_writer(file)
    for level in LEVELS_DBM:
        for hz in FREQUENCIES_HZ:
            write(
                {
                    "hz": hz,
                    "cf": 100.0,
                    "power_level_dBm": level,
                    "measured_dBm": level + offset_dB,
                    "corrected_measured_dBm": level + offset_dB,
                }
            )
    return file.getvalue()


@pytest.fixture
def runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The working directory, with a sensor's runs of a day on two
    generators and a CSV that is no run's."""
    monkeypatch.chdir(tmp_path)
    # The scripts show each plot; the tests' backend has no window.
    monkeypatch.setattr("matplotlib.pyplot.show", lambda: None)
    (tmp_path / "sensor_8482A_SN1_hp8663a_20261222.csv").write_text(run_text(0.25))
    (tmp_path / "sensor_8482A_SN1_rssmb100a_20261222.csv").write_text(run_text(0.0))
    (tmp_path / "notes.csv").write_text("a,b\n1,2\n")
    return tmp_path


def test_a_run_begins_with_a_comment(runs: Path) -> None:
    text = (runs / "sensor_8482A_SN1_hp8663a_20261222.csv").read_text()
    assert text.startswith("# revision: abc1234\nhz,cf,")


def test_sensor_plot_reads_a_run_with_its_comment(runs: Path) -> None:
    name = "sensor_8482A_SN1_hp8663a_20261222"
    assert sensor_plot.main(["sensor_plot", str(runs / f"{name}.csv")]) == 0
    assert (runs / f"{name}_measured.png").stat().st_size > 0
    assert (runs / f"{name}_error.png").stat().st_size > 0


def test_rs_vs_hp_compares_the_two_generators_runs(
    runs: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert rs_vs_hp.main(["rs_vs_hp"]) == 0
    assert "8482A SN1 20261222: 2" in capsys.readouterr().out
    assert (runs / "8482A_SN1_20261222_siggen_compare.png").stat().st_size > 0
    combined = pd.read_parquet(runs / "8482A_SN1_20261222.parquet")
    assert sorted(combined["siggen"].unique()) == ["hp8663a", "rssmb100a"]
    assert len(combined) == 2 * len(LEVELS_DBM) * len(FREQUENCIES_HZ)
    assert combined["hz"].dtype == float


@pytest.mark.parametrize(
    ("name", "found"),
    [
        (
            "sensor_8482A_SN1_hp8663a_20261222.csv",
            rs_vs_hp.Run("8482A", "SN1", "hp8663a", "20261222"),
        ),
        ("sensor_8482A_SN1_hp8663a_20261222.toml", None),
        ("sensor_8482A_SN1_hp8663a_2026122.csv", None),
        ("sensor_8482A_1_hp8663a_20261222.csv", None),
        ("notes.csv", None),
    ],
)
def test_a_runs_name_is_its_sensor_generator_and_day(
    name: str, found: rs_vs_hp.Run | None
) -> None:
    assert rs_vs_hp.run(name) == found
