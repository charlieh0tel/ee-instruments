from typing import Any

import pytest

from ee_instruments.network_analyzer import (
    TWO_PORT,
    Measurement,
    Stimulus,
    Sweep,
    spaced,
)

# A sweep of 1 to 2 MHz.
SWEEP: dict[str, Any] = {
    "start_hz": 1e6,
    "stop_hz": 2e6,
    "points": 201,
    "power_dbm": 0.0,
    "if_bandwidth_hz": 3000,
}


def test_two_port_is_in_a_touchstone_files_order() -> None:
    assert TWO_PORT == (
        Measurement.S11,
        Measurement.S21,
        Measurement.S12,
        Measurement.S22,
    )


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"stop_hz": 1e6}, "not below"),
        ({"start_hz": 3e6}, "not below"),
        ({"sweep": Sweep.LIST}, "not a sweep over a frequency range"),
        ({"sweep": Sweep.POWER}, "not a sweep over a frequency range"),
        ({"sweep": Sweep.CW_TIME}, "not a sweep over a frequency range"),
    ],
)
def test_a_stimulus_that_is_no_frequency_sweep_raises(
    changes: dict[str, Any], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        Stimulus(**{**SWEEP, **changes})


def test_a_stimulus_by_center_and_span() -> None:
    centered = Stimulus.centered(
        center_hz=1.5e6,
        span_hz=1e6,
        points=201,
        power_dbm=0.0,
        if_bandwidth_hz=3000,
    )
    assert centered == Stimulus(**SWEEP)


def test_a_linear_sweeps_frequencies() -> None:
    assert spaced(Sweep.LINEAR, 1e6, 2e6, 5) == [1e6, 1.25e6, 1.5e6, 1.75e6, 2e6]


def test_a_log_sweeps_frequencies() -> None:
    assert spaced(Sweep.LOG, 1e6, 1e8, 3) == pytest.approx([1e6, 1e7, 1e8])
    assert spaced(Sweep.LOG, 1e6, 1e8, 3)[::2] == [1e6, 1e8]


@pytest.mark.parametrize(
    ("sweep", "points", "match"),
    [(Sweep.POWER, 3, "not a sweep over"), (Sweep.LINEAR, 1, "fewer than 2")],
)
def test_no_frequencies_for_another_sweep_or_one_point(
    sweep: Sweep, points: int, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        spaced(sweep, 1e6, 2e6, points)
