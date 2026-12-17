"""tiny_pfa_analysis on synthetic logs with known steps and gaps."""

import csv
import datetime
from pathlib import Path

import numpy as np
import pytest

from ee_instruments import csv_comments, tiny_pfa, tiny_pfa_analysis
from ee_instruments.tiny_pfa_analysis import Channel

TAU_S = 0.1
START = datetime.datetime(2026, 12, 12, 22, 0, tzinfo=datetime.UTC)
NOISE_S = 1e-12
SEED = 1


def _write_log(
    path: Path, phase_s: np.ndarray, *, lost: range = range(0), tag: str = "ChA"
) -> None:
    """A log of phase_s, every TAU_S, with the samples in lost replaced by a
    gap row."""
    with path.open("w", newline="") as f:
        f.write("# tinyPFA unwrapped phase log\n# tau: 0.100\n")
        writer = csv.DictWriter(f, tiny_pfa.COLUMNS)
        writer.writeheader()
        for i, phase in enumerate(phase_s):
            utc = (START + datetime.timedelta(seconds=i * TAU_S)).isoformat()
            if i in lost:
                continue
            if lost and i == lost.stop:
                writer.writerow({"utc": utc, "missing": len(lost)})
            writer.writerow(
                {
                    "utc": utc,
                    "monotonic_s": i * TAU_S,
                    "channel": tag,
                    "phase_s": repr(float(phase)),
                }
            )


def _noise(count: int) -> np.ndarray:
    return np.random.default_rng(SEED).normal(0, NOISE_S, count)


def test_read_log_fills_a_gap_with_a_straight_line(tmp_path: Path) -> None:
    phase = np.arange(100) * 1e-12
    _write_log(tmp_path / "a.csv", phase, lost=range(40, 45))
    header, (channel,) = tiny_pfa_analysis.read_log(tmp_path / "a.csv")
    assert tiny_pfa_analysis.tau_of(header) == TAU_S
    assert channel.filled == 5
    np.testing.assert_allclose(channel.phase_s, phase, atol=1e-20)
    assert channel.utc[40] is None
    assert channel.utc[45] == START + datetime.timedelta(seconds=4.5)


def test_read_log_keeps_each_channel_apart(tmp_path: Path) -> None:
    path = tmp_path / "a.csv"
    _write_log(path, np.zeros(10))
    with path.open("a", newline="") as f:
        csv.writer(f).writerow([START.isoformat(), "0", "ChB", "1e-9", ""])
    _, channels = tiny_pfa_analysis.read_log(path)
    assert [(c.tag, len(c.phase_s)) for c in channels] == [("ChA", 10), ("ChB", 1)]


def test_a_log_without_tau_is_refused() -> None:
    with pytest.raises(ValueError, match="no tau"):
        tiny_pfa_analysis.tau_of({})


def test_analyze_refuses_a_log_without_readings(tmp_path: Path) -> None:
    path = tmp_path / "a.csv"
    _write_log(path, np.zeros(0))
    with pytest.raises(ValueError, match="no readings"):
        tiny_pfa_analysis.analyze(path, step_window_s=100.0, timezone=None)


def _channel(phase_s: np.ndarray) -> Channel:
    utc = [START + datetime.timedelta(seconds=i * TAU_S) for i in range(len(phase_s))]
    return Channel("ChA", list(utc), phase_s, 0)


def test_phase_steps_finds_a_jump() -> None:
    phase = _noise(5000)
    phase[3000:] += 50e-12
    (step,) = tiny_pfa_analysis.phase_steps(_channel(phase))
    assert step.index == 3000
    assert step.size == pytest.approx(50e-12, abs=5 * NOISE_S)
    assert step.utc == START + datetime.timedelta(seconds=300)


def test_frequency_steps_finds_a_change_of_slope() -> None:
    count = 20000
    seconds = np.arange(count) * TAU_S
    step_at = 12000
    change = 1e-11
    phase = _noise(count) + np.where(
        np.arange(count) >= step_at, (seconds - seconds[step_at]) * change, 0.0
    )
    (step,) = tiny_pfa_analysis.frequency_steps(
        _channel(phase), tau_s=TAU_S, window_s=100.0
    )
    assert abs(step.index - step_at) <= 10
    assert step.size == pytest.approx(change, rel=0.05)


def test_no_steps_in_white_noise() -> None:
    channel = _channel(_noise(20000))
    assert tiny_pfa_analysis.phase_steps(channel) == []
    assert tiny_pfa_analysis.frequency_steps(channel, tau_s=TAU_S, window_s=100.0) == []


def test_deviation_taus_go_to_a_tenth_of_the_run() -> None:
    taus = tiny_pfa_analysis.deviation_taus(864000, TAU_S)
    assert taus[0] == TAU_S
    assert taus[-1] <= 8640.0 < 2 * taus[-1]


def test_deviations_of_white_phase_noise_fall_as_one_over_tau() -> None:
    results = tiny_pfa_analysis.deviations(_noise(100000), TAU_S)
    assert set(results) == {"adev", "mdev", "tdev"}
    taus, adev, _, _ = results["adev"]
    slope = np.polyfit(np.log10(taus[2:8]), np.log10(adev[2:8]), 1)[0]
    assert slope == pytest.approx(-1.0, abs=0.1)


def test_analyze_writes_every_output(tmp_path: Path) -> None:
    phase = _noise(20000)
    phase[15000:] += 50e-12
    path = tmp_path / "run.csv"
    _write_log(path, phase, lost=range(100, 103))
    tiny_pfa_analysis.analyze(path, step_window_s=100.0, timezone="Etc/GMT+8")
    for suffix in (
        "steps.csv",
        "deviations.csv",
        "ChA_phase.png",
        "ChA_frequency.png",
        "ChA_adev.png",
        "ChA_tdev.png",
    ):
        assert (tmp_path / f"run_{suffix}").stat().st_size > 0
    with (tmp_path / "run_steps.csv").open() as f:
        assert f.readline() == csv_comments.revision()
        (step,) = list(csv.DictReader(f))
    assert step["kind"] == "phase"
    assert step["unit"] == "ns"
    assert float(step["size"]) == pytest.approx(0.05, abs=0.005)
    assert step["local"] == "2026-12-12T14:25:00-08:00"
