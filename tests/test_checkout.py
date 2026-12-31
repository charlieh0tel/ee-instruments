import argparse
from collections.abc import Callable
from pathlib import Path

import pytest

from ee_instruments import (
    bjt,
    cal_rf_sensor,
    check_sensors,
    checkout,
    hp_8560e,
    hp_e4418b,
    report_sensors,
)

Main = Callable[[list[str]], int]


def test_a_checkout_has_every_directory() -> None:
    root = Path(__file__).resolve().parents[1]
    for directory in checkout.DIRECTORIES:
        assert directory.parent == root
        assert checkout.path(str(directory / "new")) == directory / "new"


def test_a_directory_not_there_is_refused_by_name_and_any_other_is_not(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(checkout, "DIRECTORIES", (tmp_path / "runs",))
    for inside in ("runs", "runs/new"):
        with pytest.raises(argparse.ArgumentTypeError, match=r"no .*/runs: "):
            checkout.path(str(tmp_path / inside))
    for other in (tmp_path / "runs_2", tmp_path / "out", Path("runs")):
        assert checkout.path(str(other)) == other


@pytest.mark.parametrize(
    ("main", "argv", "option", "directory"),
    [
        (check_sensors.main, [], "--sensors", "rf_sensors"),
        (report_sensors.main, ["run.toml"], "--sensors", "rf_sensors"),
        (
            cal_rf_sensor.main,
            ["--sensor", "s.toml", "--siggen", "manual"],
            "--out-dir",
            "rf_sensors",
        ),
        (
            hp_8560e.main,
            ["reduce-flatness", "readings.csv", "dump.bin"],
            "--out-dir",
            "cal_backups",
        ),
        (hp_e4418b.main, ["dump-cal"], "DIR", "cal_backups"),
        (bjt.main, ["plan", "--profile", "p", "--part", "x"], "--devices", "bjt"),
    ],
)
def test_a_command_without_a_checkout_names_the_option_left_out(
    main: Main,
    argv: list[str],
    option: str,
    directory: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(Path, "is_dir", lambda path: False)
    with pytest.raises(SystemExit):
        main(argv)
    said = capsys.readouterr().err
    assert f"argument {option}: no {checkout.CHECKOUT / directory}: " in said
