"""The noise verbs (noise_cli) on an SSA3000X Plus."""

import math
from pathlib import Path

import pytest
import pyvisa
from fake_scpi import FakeManager
from fake_siglent_ssa3000x import GAUSSIAN_NOISE_BANDWIDTH_DB, FakeNoiseSSA

from ee_instruments import danl_file, phase_noise_file, siglent_ssa3000x
from ee_instruments.phase_noise import Flag
from ee_instruments.siglent_ssa3000x import (
    MODEL_NOISE,
    NOISE_BANDWIDTH_FACTOR,
    own_noise,
    swept_time_s,
)
from ee_instruments.siglent_ssa3000x_base import (
    MODELS,
)

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

CARRIER_HZ = 100e6
CARRIER_DBM = -5.0
SERIAL = "SSA3XXXX0X00000"


def sideband(frequency_hz: float) -> float:
    """-60 dBc/Hz at 10 kHz from the carrier, falling 20 dB a decade."""
    offset_hz = max(abs(frequency_hz - CARRIER_HZ), 1.0)
    return CARRIER_DBM - 60.0 - 20.0 * math.log10(offset_hz / 10e3)


def cli(
    monkeypatch: pytest.MonkeyPatch, resource: FakeNoiseSSA, *argv: str
) -> FakeNoiseSSA:
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert siglent_ssa3000x.main(list(argv)) == 0
    return resource


def test_every_model_has_its_noise_to_its_highest_frequency() -> None:
    assert MODEL_NOISE.keys() == MODELS.keys()
    for model, limits in MODELS.items():
        noise = own_noise(model)
        assert noise.displayed_noise_dBm[-1][0] == 100e3
        assert noise.displayed_noise_dBm[0][0] < limits.frequency_range_hz[1]
        steps = [least_hz for least_hz, _ in noise.displayed_noise_dBm]
        assert steps == sorted(steps, reverse=True)


@pytest.mark.parametrize(
    ("frequency_hz", "specified"),
    [(100e3, -107.0), (1e6, -132.0), (100e6, -137.0), (1e9, -135.0), (2e9, -126.0)],
)
def test_the_displayed_noise_is_the_data_sheets(
    frequency_hz: float, specified: float
) -> None:
    correction = 2.5 - GAUSSIAN_NOISE_BANDWIDTH_DB
    assert own_noise("SSA3021X Plus").displayed_dBm_Hz(frequency_hz) == pytest.approx(
        specified + correction, abs=1e-3
    )


def test_the_sidebands_are_the_data_sheets_and_none_outside_them() -> None:
    noise = own_noise("SSA3021X Plus")
    for offset_hz, specified in ((10e3, -95.0), (100e3, -96.0), (1e6, -115.0)):
        assert noise.sideband_dBc_Hz(offset_hz, 1e9) == pytest.approx(specified)
    assert noise.sideband_dBc_Hz(1e3, 1e9) is None
    assert noise.sideband_dBc_Hz(3e6, 1e9) is None


def test_the_noise_bandwidth_is_a_gaussian_filters() -> None:
    assert pytest.approx(1.0645, abs=1e-4) == NOISE_BANDWIDTH_FACTOR


def test_a_model_not_in_the_table_is_refused() -> None:
    with pytest.raises(ValueError, match="no noise known of 'SVA1032X'"):
        own_noise("SVA1032X")


def test_the_swept_time_is_by_the_slower_filter() -> None:
    for resolution_hz, video_hz in ((1e3, 100.0), (1e3, 1e3), (100.0, 1e6)):
        slower = min(resolution_hz, video_hz)
        assert swept_time_s(
            span_hz=1e6,
            resolution_bandwidth_hz=resolution_hz,
            video_bandwidth_hz=video_hz,
        ) == pytest.approx(2.5e6 / (resolution_hz * slower))


def test_measure_danl_writes_the_noise_and_resets_after(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    path = tmp_path / "danl.json"
    resource = cli(
        monkeypatch,
        FakeNoiseSSA(lambda frequency_hz: -130.0),
        "measure-danl",
        str(path),
        "--start",
        "12M",
        "--stop",
        "18M",
        "--points-per-decade",
        "1",
        "--rbws",
        "10k",
    )
    measured = danl_file.parse(path.read_text(encoding="ascii"))
    assert (measured.identity, measured.serial_number) == ("SSA3021X Plus", SERIAL)
    assert measured.firmware == "3.2.2.6.3R16"
    # -10 dBm is above the highest reference level at 0 dB.
    levels = (-60.0, -50.0, -40.0, -30.0, -20.0)
    assert measured.settings.reference_levels_dBm == levels
    for point in measured.points:
        # The marker takes off the resolution bandwidth itself.
        assert point.noise_dBm_Hz[0] == pytest.approx(
            [-130.0 + GAUSSIAN_NOISE_BANDWIDTH_DB] * 5, abs=1e-3
        )
        assert point.bounded == ((False,) * 5,)
        assert point.residual == ((False,) * 5,)
    assert resource.written[-4:-2] == ["*RST", "*OPC"]
    assert "specified -134.77" in capsys.readouterr().out


def test_a_danl_reading_below_the_display_is_a_bound(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "danl.json"
    options = ["--start", "12M", "--stop", "13M", "--points-per-decade", "1"]
    cli(
        monkeypatch,
        FakeNoiseSSA(lambda frequency_hz: -140.0),
        *["measure-danl", str(path), *options],
        *["--rbws", "100", "--reference-levels=-40,-20"],
    )
    measured = danl_file.parse(path.read_text(encoding="ascii"))
    assert measured.points[0].bounded == ((False, True),)


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--start", "50k", "--rbws", "10"], "no displayed noise for 50000.0 Hz"),
        (["--reference-levels=-10"], "above -20, the highest at 0 dB"),
    ],
)
def test_measure_danl_refused_sets_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, options: list[str], message: str
) -> None:
    path = tmp_path / "danl.json"
    resource = FakeNoiseSSA(lambda frequency_hz: -130.0)
    with pytest.raises(ValueError, match=message):
        cli(monkeypatch, resource, "measure-danl", str(path), *options)
    assert set(resource.written) == {"*ESR?", "*CLS", "*IDN?", ":INSTrument?"}
    assert not path.exists()


def test_measure_danl_refuses_a_model_of_unknown_noise(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = FakeNoiseSSA(
        lambda frequency_hz: -130.0, idn="Siglent Technologies,SVA1032X,SVA0,1.0"
    )
    with pytest.raises(ValueError, match="no noise known"):
        cli(monkeypatch, resource, "measure-danl", str(tmp_path / "danl.json"))
    assert set(resource.written) == {"*ESR?", "*CLS", "*IDN?", ":INSTrument?"}


def test_measure_phase_noise_reads_the_sidebands(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    path = tmp_path / "run.json"
    resource = FakeNoiseSSA(sideband, carrier=(CARRIER_HZ, CARRIER_DBM))
    options = ["--carrier", "100M", "--min-offset", "10k", "--max-offset", "100k"]
    cli(
        monkeypatch,
        resource,
        *["measure-phase-noise", str(path), *options, "--cross-check"],
    )
    run = phase_noise_file.parse(path.read_text(encoding="ascii"))
    assert run.identity == "SSA3021X Plus"
    measurement = run.measurement
    # The least that puts -5 dBm at -20 dBm or less at the mixer.
    assert measurement.attenuation_dB == 15
    (decade,) = measurement.decades
    assert decade.resolution_bandwidth_hz == 1e3
    assert len(decade.traces) == 8
    for point in measurement.points:
        assert point.noise_dBc_Hz == pytest.approx(
            -60.0 - 20.0 * math.log10(point.offset_hz / 10e3), abs=0.2
        )
        assert Flag.ANALYZER_NOISE not in point.flags
    (check,) = measurement.cross_checks
    assert check.difference_dB == pytest.approx(-GAUSSIAN_NOISE_BANDWIDTH_DB, abs=0.02)
    assert "--attenuation 0 puts" not in capsys.readouterr().err


def test_an_fft_sweeps_time_of_0_s_is_measured_and_its_floor_too(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    run, floor = tmp_path / "run.json", tmp_path / "floor.json"
    resource = FakeNoiseSSA(sideband, carrier=(CARRIER_HZ, CARRIER_DBM))
    resource.answers[":SWEep:TIME?"] = "0"
    options = ["--carrier", "100M", "--min-offset", "10k", "--max-offset", "100k"]
    waits: list[float] = []
    initiate = siglent_ssa3000x.SiglentSSA3000X._initiate

    def waited(self: siglent_ssa3000x.SiglentSSA3000X, *, timeout_s: float) -> None:
        waits.append(timeout_s)
        initiate(self, timeout_s=timeout_s)

    monkeypatch.setattr(siglent_ssa3000x.SiglentSSA3000X, "_initiate", waited)
    cli(monkeypatch, resource, "measure-phase-noise", str(run), *options)
    # 90 kHz through 1 kHz and 100 Hz: 2.25 s, and 10 s.
    assert max(waits) == pytest.approx(12.25, abs=0.1)
    terminated = FakeNoiseSSA(lambda frequency_hz: -130.0)
    cli(monkeypatch, terminated, "measure-floor", str(run), str(floor))
    assert floor.exists()
    assert ":SWEep:TIME:AUTO ON" in terminated.written


def test_plot_danl_opens_no_analyzer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pytest.importorskip("matplotlib")
    path, picture = tmp_path / "danl.json", tmp_path / "danl.svg"
    options = ["--start", "12M", "--stop", "18M", "--rbws", "10k"]
    cli(
        monkeypatch,
        FakeNoiseSSA(lambda frequency_hz: -130.0),
        *["measure-danl", str(path), *options],
    )
    unopened = FakeNoiseSSA(lambda frequency_hz: -130.0)
    cli(monkeypatch, unopened, "plot-danl", str(path), str(picture))
    assert picture.exists()
    assert unopened.written == []
