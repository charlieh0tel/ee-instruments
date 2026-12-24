from collections import deque

import pytest
from test_spectrum_analyzer import Analyzer

from ee_instruments import noise_marker
from ee_instruments.noise_marker import NoiseMarkerAverage
from ee_instruments.spectrum_analyzer import AmplitudeUnit, MarkerState

# Ten readings of an SSA3021X Plus's noise marker at the same settings,
# dBm/Hz (docs/testing/siglent_ssa3000x.md).
NOISE_READINGS = (
    -158.25,
    -140.67,
    -150.46,
    -141.84,
    -140.89,
    -147.93,
    -148.05,
    -141.57,
    -145.64,
    -142.89,
)


class Noisy(Analyzer):
    """An analyzer whose noise marker reads `readings` in turn; `calls` is
    the sweeps and the readings, in order."""

    def __init__(
        self, *readings: float, unit: AmplitudeUnit = AmplitudeUnit.DBM
    ) -> None:
        super().__init__()
        self.readings = deque(readings)
        self.unit = unit
        self.calls: list[str] = []

    def take_sweep(self, *, timeout_s: float | None = None) -> None:
        self.calls.append("sweep")

    def read_noise_marker(self, *, frequency_hz: float) -> MarkerState:
        self.calls.append("read")
        return MarkerState(
            frequency_hz=frequency_hz, amplitude=self.readings.popleft(), unit=self.unit
        )


class NoisySweeping(Noisy):
    """One whose noise marker takes its own sweep."""

    NOISE_MARKER_SWEEPS = True


def test_the_noise_marker_is_averaged_in_dB_with_its_spread() -> None:
    average = noise_marker.average(Noisy(*NOISE_READINGS), frequency_hz=1e8, count=10)
    assert average.mean.frequency_hz == 1e8
    assert average.mean.unit is AmplitudeUnit.DBM
    # In power it would be -143.7.
    assert average.mean.amplitude == pytest.approx(-145.819)
    assert average.count == 10
    assert average.standard_deviation_dB == pytest.approx(5.566, abs=1e-3)


def test_a_sweep_is_taken_before_each_reading_unless_the_marker_takes_it() -> None:
    plain, sweeping = Noisy(-1.0, -2.0), NoisySweeping(-1.0, -2.0)
    for noisy in (plain, sweeping):
        noise_marker.average(noisy, frequency_hz=1e8, count=2)
    assert plain.calls == ["sweep", "read"] * 2
    assert sweeping.calls == ["read"] * 2


def test_one_reading_is_its_own_mean_and_has_no_spread() -> None:
    noisy = Noisy(-140.5)
    assert noise_marker.average(noisy, frequency_hz=1e8, count=1) == NoiseMarkerAverage(
        mean=MarkerState(frequency_hz=1e8, amplitude=-140.5, unit=AmplitudeUnit.DBM),
        count=1,
        standard_deviation_dB=None,
    )


@pytest.mark.parametrize(
    ("frequency_hz", "count", "match"),
    [(1e8, 0, "fewer than 1"), (1e8, -1, "fewer than 1"), (2e9, 2, "marker")],
)
def test_an_average_with_a_bad_count_or_frequency_raises_before_sending(
    frequency_hz: float, count: int, match: str
) -> None:
    noisy = Noisy(-1.0, -2.0)
    with pytest.raises(ValueError, match=match):
        noise_marker.average(noisy, frequency_hz=frequency_hz, count=count)
    assert noisy.calls == []


@pytest.mark.parametrize("unit", [AmplitudeUnit.VOLT, AmplitudeUnit.WATT])
def test_readings_not_in_dB_are_not_averaged(unit: AmplitudeUnit) -> None:
    noisy = Noisy(1e-6, 2e-6, unit=unit)
    with pytest.raises(ValueError, match="not in dB"):
        noise_marker.average(noisy, frequency_hz=1e8, count=2)
    assert noisy.calls == ["sweep", "read"]
