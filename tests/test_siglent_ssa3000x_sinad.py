"""The SINAD computed from an SSA3000X Plus's demodulated waveform."""

import math
import random
from collections.abc import Callable

import pytest
import pyvisa
from fake_scpi import FakeManager
from fake_siglent_ssa3000x import Clock, FakeModulationSSA

from ee_instruments import siglent_ssa3000x
from ee_instruments.siglent_ssa3000x_modulation import WaveformSample
from ee_instruments.siglent_ssa3000x_sinad import (
    DEFAULT_CAPTURES,
    ToneFit,
    ToneNotFound,
    fit_tone,
    sinad_dB,
)

pytestmark = pytest.mark.usefixtures("site_settings")

# The waveform of an SSA3021X Plus at a low-pass of 3 kHz.
LENGTH_S = 0.01958
POINTS = 400
SINAD = ("modulation-sinad", "fm", "--center", "100M")


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    return Clock(monkeypatch)


def tones(*parts: tuple[float, float]) -> Callable[[float], float]:
    """An offset and tones of (frequency, amplitude), each of its own phase."""
    return lambda time_s: (
        40.0
        + sum(
            amplitude * math.sin(2 * math.pi * hz * time_s + index)
            for index, (hz, amplitude) in enumerate(parts)
        )
    )


def sampled(
    value: Callable[[float], float], *, length_s: float = LENGTH_S
) -> list[WaveformSample]:
    times = [length_s * index / POINTS for index in range(POINTS)]
    return [WaveformSample(time_s=time_s, value=value(time_s)) for time_s in times]


def radio_dB(ratio: float) -> float:
    """The SINAD of a tone with another of `ratio` its amplitude."""
    return 10 * math.log10((1 + ratio**2) / ratio**2)


@pytest.mark.parametrize("other_hz", [2000.0, 1500.0])
@pytest.mark.parametrize(
    ("ratio", "expected_dB"),
    # S/(N+D) would be 20.00, 12.04, 6.02 and 3.74.
    [(0.1, 20.04), (0.25, 12.30), (0.5, 6.99), (0.65, 5.27)],
)
def test_a_second_tone_gives_the_radio_sinad(
    other_hz: float, ratio: float, expected_dB: float
) -> None:
    assert radio_dB(ratio) == pytest.approx(expected_dB, abs=0.01)
    samples = sampled(tones((999.8, 3000.0), (other_hz, 3000.0 * ratio)))
    fit = fit_tone(samples, near_hz=1003.0)
    assert sinad_dB([fit]) == pytest.approx(expected_dB, abs=0.15)
    assert fit.frequency_hz == pytest.approx(999.8, abs=2.0)


@pytest.mark.parametrize("expected_dB", [3.0, 6.0, 12.0, 20.0])
def test_noise_gives_the_radio_sinad(expected_dB: float) -> None:
    noise = random.Random(1)
    residual = 0.5 / (10 ** (expected_dB / 10) - 1)
    clean = tones((1000.0, 1.0))
    fits = [
        fit_tone(
            sampled(lambda time_s: clean(time_s) + noise.gauss(0, math.sqrt(residual))),
            near_hz=1000.0,
        )
        for _ in range(20)
    ]
    assert sinad_dB(fits) == pytest.approx(expected_dB, abs=0.3)


@pytest.mark.parametrize("near_hz", [970.0, 999.0, 1000.0, 1003.3, 1030.0])
def test_a_rate_a_little_off_leaves_nothing_in_the_residual(near_hz: float) -> None:
    samples = sampled(tones((1000.0, 3000.0)))
    fit = fit_tone(samples, near_hz=near_hz)
    assert fit.frequency_hz == pytest.approx(1000.0, abs=0.01)
    assert fit.tone_power == pytest.approx(3000.0**2 / 2)
    assert sinad_dB([fit]) > 80


def test_a_tone_not_there_is_not_found() -> None:
    value = tones((1000.0, 1.0))
    # Beyond the span searched, and a sidelobe within it.
    with pytest.raises(ToneNotFound, match="within 51.* of 1060 Hz"):
        fit_tone(sampled(value), near_hz=1060.0)
    with pytest.raises(ToneNotFound, match="near 1100 Hz"):
        fit_tone(sampled(value), near_hz=1100.0)
    noise = random.Random(2)
    with pytest.raises(ToneNotFound):
        fit_tone(sampled(lambda time_s: noise.gauss(0, 1.0)), near_hz=1000.0)


def test_under_four_cycles_are_refused() -> None:
    value = tones((1000.0, 1.0))
    assert fit_tone(sampled(value, length_s=0.0042), near_hz=1000.0)
    with pytest.raises(ValueError, match="cycles of 1000 Hz .* narrower low-pass"):
        fit_tone(sampled(value, length_s=0.0039), near_hz=1000.0)
    for near_hz in (0.0, -1000.0, math.nan):
        with pytest.raises(ValueError, match="cycles"):
            fit_tone(sampled(value), near_hz=near_hz)
    with pytest.raises(ValueError, match="cycles"):
        fit_tone([], near_hz=1000.0)


def test_a_tone_over_half_the_sampling_rate_is_refused() -> None:
    with pytest.raises(ValueError, match="too few for 11000 Hz"):
        fit_tone(sampled(tones((1000.0, 1.0))), near_hz=11e3)


def test_the_powers_are_averaged_and_not_the_dB() -> None:
    fits = [
        ToneFit(frequency_hz=1000.0, tone_power=99.0, residual_power=1.0),
        ToneFit(frequency_hz=1000.0, tone_power=9.0, residual_power=1.0),
    ]
    # 20 and 10 dB: the mean power over the mean residual is 55.
    assert sinad_dB(fits) == pytest.approx(10 * math.log10(55))


def test_no_residual_is_infinite_and_no_power_is_refused() -> None:
    clean = ToneFit(frequency_hz=1000.0, tone_power=1.0, residual_power=0.0)
    assert sinad_dB([clean]) == math.inf
    flat = ToneFit(frequency_hz=1000.0, tone_power=0.0, residual_power=0.0)
    with pytest.raises(ValueError, match="flat"):
        sinad_dB([flat])


def cli(
    monkeypatch: pytest.MonkeyPatch, resource: FakeModulationSSA, *argv: str
) -> None:
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert siglent_ssa3000x.main(list(argv)) == 0


@pytest.mark.parametrize(
    ("options", "captures"), [([], DEFAULT_CAPTURES), (["--captures", "2"], 2)]
)
def test_the_verb_prints_the_sinad_of_the_waveforms(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    options: list[str],
    captures: int,
) -> None:
    resource = FakeModulationSSA()
    resource.waveform = tones((999.8, 3000.0), (1999.6, 1500.0))
    resource.amounts.clear()
    resource.amounts.append("3000")
    cli(monkeypatch, resource, *SINAD, "--ifbw", "60k", "--low-pass", "3k", *options)
    rate, deviation, sinad = capsys.readouterr().out.splitlines()
    assert float(rate.removeprefix("rate: ").removesuffix(" Hz")) == pytest.approx(
        999.8, abs=2.0
    )
    assert deviation == "deviation: 3000 Hz"
    found_dB = float(sinad.removeprefix("SINAD: ").removesuffix(" dB"))
    assert found_dB == pytest.approx(6.99, abs=0.15)
    assert resource.written.count(":TRIGger:SOURce EXTernal") == captures
    assert resource.answers[":TRIGger:SOURce?"] == "IMMediate"


def test_a_tone_given_takes_the_place_of_the_rate(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeModulationSSA()
    resource.waveform = tones((2500.0, 1.0))
    with pytest.raises(ToneNotFound):
        cli(monkeypatch, resource, *SINAD, "--captures", "1")
    cli(monkeypatch, resource, *SINAD, "--captures", "1", "--tone", "2.5k")
    assert capsys.readouterr().out.startswith("rate: 2500.00 Hz\n")


@pytest.mark.parametrize(
    ("options", "match"),
    [
        (["--captures", "0"], "captures 0"),
        (["--tone", "0"], "tone 0 Hz"),
        (["--ifbw", "100k"], "IFBW"),
    ],
)
def test_what_cannot_be_is_refused_before_the_analyzer_is_opened(
    monkeypatch: pytest.MonkeyPatch, options: list[str], match: str
) -> None:
    resource = FakeModulationSSA()
    with pytest.raises(ValueError, match=match):
        cli(monkeypatch, resource, *SINAD, *options)
    assert resource.written == []
