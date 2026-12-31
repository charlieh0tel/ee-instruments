"""Tests for danl, danl_file and hp_8560e's measure-danl, against the fake
8560E with a carrier at its input, its noise marker reading `danl_model()`;
and for the measured noise in place of the specified, in phase_noise and
hp_8560e's phase noise verbs (--danl)."""

import dataclasses
import hashlib
import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import pyvisa
from fake_hp_8560e import RESOURCE
from fake_scpi import FakeManager
from test_phase_noise import (
    BANDWIDTHS_HZ,
    NOISE,
    SERIAL,
    FakeSource,
    decade_trace,
    joined,
    reduced,
)
from test_phase_noise import cli as phase_noise_cli

from ee_instruments import danl, danl_file, hp_8560e, noise_cli, phase_noise_file
from ee_instruments.danl import Danl, Point, Settings
from ee_instruments.hp_8560e import HP8560E
from ee_instruments.phase_noise import Flag, MeasuredNoise
from ee_instruments.spectrum_analyzer import Detector

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

NOISE_FLOORS = Path(__file__).resolve().parents[1] / "noise_floors"
SETTINGS = Settings(
    start_hz=1e6,
    stop_hz=10e6,
    points_per_decade=1,
    resolution_bandwidths_hz=(1e3,),
    reference_levels_dBm=(-60.0, -40.0),
    attenuation_dB=0,
)
MEASURED = Danl(
    when=datetime(2026, 12, 14, 20, 0, 0, tzinfo=UTC),
    identity="HP8560E,002,H03",
    serial_number=SERIAL,
    firmware="971024",
    settings=SETTINGS,
    points=(
        Point(
            frequency_hz=1e6,
            measured_hz=((1e6, 975e3),),
            noise_dBm_Hz=((-149.5, -148.25),),
            bounded=((False, False),),
            residual=((False, True),),
        ),
        Point(
            frequency_hz=10e6,
            measured_hz=((10e6, 10e6),),
            noise_dBm_Hz=((-153.25, -151.0),),
            bounded=((True, False),),
            residual=((False, False),),
        ),
    ),
)


# What the verbs take for now: an hour after MEASURED was measured.
NOW = datetime(2026, 12, 14, 21, 0, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The verbs' clock at NOW, not the computer's."""
    monkeypatch.setattr(noise_cli, "_now", lambda: NOW)


def danl_model(frequency_hz: float) -> float:
    """The fake's noise marker, dBm/Hz: -150 rising 1 dB a GHz."""
    return -150.0 + frequency_hz / 1e9


# What the fake's noise marker reads more for each dB of reference level
# above -60 dBm.
RISE_PER_DB = 0.1


def risen(frequency_hz: float, reference_level_dBm: float) -> float:
    """What the fake's noise marker reads at a reference level."""
    return danl_model(frequency_hz) + RISE_PER_DB * (reference_level_dBm + 60.0)


class Terminated(FakeSource):
    """The fake with its input terminated: its noise marker reads
    `risen()` wherever it is tuned."""

    def __init__(self) -> None:
        super().__init__(model=danl_model)
        self.found = (0.0, 0.0)

    def _write(self, message: str) -> None:
        super()._write(message)
        if message == "MKNOISE ON;":
            level = float(self.answers["RL?"])
            read = float(self.answers["MKA?"]) + RISE_PER_DB * (level + 60.0)
            self.answers["MKA?"] = str(read)


def terminated() -> Terminated:
    return Terminated()


def verb(
    monkeypatch: pytest.MonkeyPatch, resource: FakeSource, file: Path, *argv: str
) -> None:
    """measure-danl from 1 to 10 MHz, a point a decade, through 1 kHz and at
    -60 and -40 dBm unless told, into `file`."""
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    grid = ["--start", "1M", "--stop", "10M", "--points-per-decade", "1"]
    if "--reference-levels" not in argv:
        grid += ["--reference-levels", "-40,-60"]
    if "--rbws" not in argv:
        grid += ["--rbws", "1k"]
    assert hp_8560e.main(["measure-danl", str(file), *grid, *argv]) == 0


@pytest.mark.parametrize(
    ("frequencies_hz", "span_hz", "cleared_hz"),
    [
        # Through 30 kHz, a span of 3 MHz: half the reference, 5 MHz, the
        # most there is between its harmonics.
        (
            [3e6, 30e6, 300e6, 2898.5e6],
            3e6,
            [3e6, 35e6, 305e6, 2895e6],
        ),
        # Through 1 kHz, a span of 100 kHz: 300 kHz, on each one's side, but
        # where that leaves the range.
        ([1e6, 9.9e6, 10.1e6, 100e6], 100e3, [1e6, 9.7e6, 10.3e6, 99.7e6]),
        # Clear already, or below the first harmonic.
        ([4.9e6, 25e6], 3e6, [4.9e6, 25e6]),
        # Two moved onto one.
        ([1e6, 12e6, 18e6, 30e6], 3e6, [1e6, 15e6, 25e6]),
    ],
)
def test_the_grid_is_kept_clear_of_the_references_harmonics(
    frequencies_hz: list[float], span_hz: float, cleared_hz: list[float]
) -> None:
    assert danl.clear_of_harmonics(frequencies_hz, span_hz=span_hz) == [
        pytest.approx(f) for f in cleared_hz
    ]


@pytest.mark.parametrize(
    ("frequencies_hz", "span_hz", "frequency", "harmonic"),
    [
        # 6 to 14 MHz through 30 kHz: 5 MHz from 10 MHz is 5 or 15 MHz.
        ([6e6, 14e6], 3e6, "6e\\+06", "1e\\+07"),
        # 9.9 to 10.2 MHz through 1 kHz: 300 kHz from 10 MHz is 9.7 or 10.3.
        ([9.9e6, 10.2e6], 100e3, "9.9e\\+06", "1e\\+07"),
    ],
)
def test_a_frequency_with_no_clear_side_in_the_range_is_refused(
    frequencies_hz: list[float], span_hz: float, frequency: str, harmonic: str
) -> None:
    with pytest.raises(
        ValueError, match=f"{frequency} Hz is within .* harmonic at {harmonic} Hz"
    ):
        danl.clear_of_harmonics(frequencies_hz, span_hz=span_hz)


def test_a_frequency_moved_stays_in_the_range_asked_for() -> None:
    # The range's ends, each on the side of its harmonic that is in it.
    frequencies_hz = [6e6, 16e6]
    assert danl.clear_of_harmonics(frequencies_hz, span_hz=3e6) == [15e6]
    for span_hz in (100e3, 1e6, 3e6):
        cleared = danl.clear_of_harmonics([1e6, 12e6, 29e6, 31e6], span_hz=span_hz)
        assert min(cleared) >= 1e6
        assert max(cleared) <= 31e6


def test_the_grid_is_evenly_spaced_in_the_log_to_the_stop() -> None:
    assert danl.grid(start_hz=1e6, stop_hz=100e6, points_per_decade=2) == [
        pytest.approx(f) for f in (1e6, 1e6 * 10**0.5, 10e6, 10e6 * 10**0.5, 100e6)
    ]
    assert danl.grid(start_hz=1e6, stop_hz=100e6, points_per_decade=2)[-1] == 100e6
    assert danl.grid(start_hz=1e6, stop_hz=5e6, points_per_decade=1) == [1e6, 5e6]


@pytest.mark.parametrize(
    ("start", "stop", "per_decade", "message"),
    [
        (1e6, 1e6, 1, "not rising"),
        (0.0, 1e6, 1, "not rising"),
        (1e6, 1e7, 0, "0 points per decade"),
    ],
)
def test_a_grid_that_is_none_is_refused(
    start: float, stop: float, per_decade: int, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        danl.grid(start_hz=start, stop_hz=stop, points_per_decade=per_decade)


def test_the_highest_frequency_leaves_room_for_half_the_span() -> None:
    assert danl.highest_hz(HP8560E, resolution_bandwidth_hz=1e3) == 2.9e9 - 50e3


def test_the_default_reference_levels_are_those_the_attenuation_allows() -> None:
    class Lower(HP8560E):
        MAX_REFERENCE_OVER_ATTENUATION_DB = -20.0

    levels = danl.DEFAULT_REFERENCE_LEVELS_DBM
    assert danl.default_reference_levels_dBm(HP8560E, attenuation_dB=0) == levels
    assert danl.default_reference_levels_dBm(Lower, attenuation_dB=0) == levels[:-1]
    assert danl.default_reference_levels_dBm(Lower, attenuation_dB=10) == levels


def test_each_sweep_is_about_its_frequency_with_the_sample_detector() -> None:
    sweep = danl.sweep(5e6, SETTINGS, bandwidth_hz=1e3, reference_level_dBm=-60.0)
    assert (sweep.frequency.start_hz, sweep.frequency.stop_hz) == (4.95e6, 5.05e6)
    assert sweep.detector is Detector.SAMPLE
    assert (sweep.resolution_bandwidth_hz, sweep.video_bandwidth_hz) == (1e3, 100.0)
    assert (sweep.attenuation_dB, sweep.reference_level_dBm) == (0, -60.0)


def test_below_10_db_the_band_is_checked_before_the_attenuation_is_set(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = terminated()
    file = tmp_path / "danl.json"
    verb(monkeypatch, resource, file)
    written = resource.written
    assert written.index("IP;") < written.index("FA 0.0HZ;") < written.index("AT 0DB;")
    measured = danl_file.parse(file.read_text(encoding="ascii"))
    # 10 MHz, a harmonic of the reference, moved 300 kHz off it, into
    # the grid's range.
    assert [p.frequency_hz for p in measured.points] == [1e6, 9.7e6]
    # Each reading where its point is: none read again.
    assert [p.measured_hz for p in measured.points] == [
        ((1e6, 1e6),),
        ((9.7e6, 9.7e6),),
    ]
    # At each reference level, sorted, of each frequency.
    # Through the one bandwidth.
    assert [p.noise_dBm_Hz[0] for p in measured.points] == [
        pytest.approx((risen(f, -60.0), risen(f, -40.0))) for f in (1e6, 9.7e6)
    ]
    assert all(len(p.noise_dBm_Hz) == 1 for p in measured.points)
    assert written.index("RL -60.0DBM;") < written.index("RL -40.0DBM;")
    assert (measured.serial_number, measured.firmware) == (SERIAL, "971024")
    assert measured.identity == "HP8560E,002,H03"
    assert measured.settings == SETTINGS
    assert measured.when.tzinfo is UTC
    assert measured.when.microsecond == 0
    # Each point as it is read, beside the specification's: -140 dBm in a
    # 1 Hz bandwidth below 10 MHz, -145 from it, and 2.27 dB.
    out = capsys.readouterr().out
    assert "dBm/Hz at reference levels -60 -40 dBm\n" in out
    assert "1000000.0 Hz, 1000 Hz RBW: -150.00 -148.00, specified -137.73\n" in out
    assert "9700000.0 Hz, 1000 Hz RBW: -149.99 -147.99, specified -137.73\n" in out


def test_at_10_db_the_band_is_not_checked_and_the_reading_is_normalized(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = terminated()
    file = tmp_path / "danl.json"
    verb(monkeypatch, resource, file, "--attenuation", "10")
    assert "FA 0.0HZ;" not in resource.written
    assert "AT 10DB;" in resource.written
    measured = danl_file.parse(file.read_text(encoding="ascii"))
    assert measured.settings.attenuation_dB == 10
    # The reading less the attenuation: the noise with none.
    assert [p.noise_dBm_Hz[0] for p in measured.points] == [
        pytest.approx((risen(f, -60.0) - 10, risen(f, -40.0) - 10))
        for f in (1e6, 9.7e6)
    ]


def test_a_strong_signal_in_the_band_refuses_0_db_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = terminated()
    resource.band[300] = -9.5
    file = tmp_path / "danl.json"
    with pytest.raises(ValueError, match="at -9.5 dBm at the mixer"):
        verb(monkeypatch, resource, file)
    assert "AT 0DB;" not in resource.written
    assert not file.exists()


def test_a_reading_in_the_bottom_division_is_kept_as_a_bound(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """At -10 dBm, the highest at 0 dB: -150 dBm/Hz in 1 kHz is -122 dBm
    on the display, whose bottom division is from -100.  The bound is the
    reading itself, the noise at or below it; the run goes on."""
    file = tmp_path / "danl.json"
    resource = terminated()
    verb(monkeypatch, resource, file, "--reference-levels", "-60,-10")
    measured = danl_file.parse(file.read_text(encoding="ascii"))
    for point in measured.points:
        assert point.bounded == ((False, True),)
        assert point.noise_dBm_Hz[0] == pytest.approx(
            (risen(point.frequency_hz, -60.0), risen(point.frequency_hz, -10.0))
        )
    out = capsys.readouterr().out
    bound = risen(1e6, -10.0)
    assert f"1000000.0 Hz, 1000 Hz RBW: -150.00 <={bound:.2f}," in out
    assert resource.written.count("MKNOISE ON;") == 4


# One measurement at 1 MHz, through 1 kHz, at -60 dBm.
ONE = dataclasses.replace(
    SETTINGS,
    start_hz=1e6,
    stop_hz=2e6,
    points_per_decade=1,
    reference_levels_dBm=(-60.0,),
)


def at_1_mhz(resource: Terminated) -> Point:
    """The fake's reading at 1 MHz, through ONE."""
    analyzer = HP8560E(FakeManager(resource), RESOURCE).open()
    return next(danl.measure(analyzer, NOISE, ONE))


@pytest.mark.parametrize(
    ("dip_hz", "dip_dBm", "below_screen_dBm", "bounded"),
    [
        (None, -170.0, None, False),
        # In the bottom division, above its edge at -160 dBm: noise read.
        (500.0, -159.8, None, False),
        # Below the screen: held at the edge, or read as a level below it.
        (500.0, -170.0, None, True),
        (500.0, -170.0, -1000.0, True),
        (2.5e3, -170.0, None, True),
        (3e3, -170.0, None, False),
        (-3e3, -170.0, None, False),
    ],
)
def test_a_reading_is_a_bound_if_a_trace_point_it_averages_is_pinned_at_the_edge(
    dip_hz: float | None,
    dip_dBm: float,
    below_screen_dBm: float | None,
    bounded: bool,
) -> None:
    """The trace at -149.9 dBm at -60 dBm, in the bottom division, from
    -150, but a point dipping to `dip_dBm`, `dip_hz` from 1 MHz: the noise
    marker averages the 33 trace points of 601 about it in a span of 100
    kHz, those within about 2.67 kHz.  The reading is kept, as a bound or
    not."""
    correction = NOISE.correction_dB(1e3)
    # A trace point is 100 kHz / 600 apart.
    step_hz = 100e3 / 600

    def model(frequency_hz: float) -> float:
        dipped = dip_hz is not None and abs(frequency_hz - 1e6 - dip_hz) < step_hz / 2
        return (dip_dBm if dipped else -149.9) + correction

    resource = terminated()
    resource.model = model
    resource.below_screen_dBm = below_screen_dBm
    point = at_1_mhz(resource)
    assert point.bounded == ((bounded,),)
    assert point.noise_dBm_Hz[0] == pytest.approx((-149.9 + correction,))


@pytest.mark.parametrize(
    ("above_edge_dB", "bounded"), [(0.17, True), (0.67, True), (1.2, False)]
)
def test_a_trace_held_above_the_edge_with_no_point_at_it_is_a_bound(
    above_edge_dB: float, bounded: bool
) -> None:
    correction = NOISE.correction_dB(1e3)
    resource = terminated()
    resource.model = lambda frequency_hz: -160.0 + above_edge_dB + correction
    point = at_1_mhz(resource)
    assert point.bounded == ((bounded,),)
    assert point.noise_dBm_Hz[0] == pytest.approx(
        (-160.0 + above_edge_dB + correction,)
    )


def test_held_bounds_are_found_from_the_readings() -> None:
    """At 10 dB of attenuation, readings 0.5 and 5 dB above the edge at
    -60 dBm and at -40: the first a bound, the last one already."""
    correction = NOISE.correction_dB(1e3)
    settings = dataclasses.replace(SETTINGS, attenuation_dB=10)
    measured = dataclasses.replace(
        MEASURED,
        settings=settings,
        points=(
            Point(
                frequency_hz=1e6,
                measured_hz=((1e6, 1e6),),
                noise_dBm_Hz=((-159.5 - 10 + correction, -135.0 - 10 + correction),),
                bounded=((False, True),),
                residual=((False, False),),
            ),
            Point(
                frequency_hz=2e6,
                measured_hz=((2e6, 2e6),),
                noise_dBm_Hz=((-155.0 - 10 + correction, -139.5 - 10 + correction),),
                bounded=((False, False),),
                residual=((False, False),),
            ),
        ),
    )
    found = danl.with_held_bounds(measured, noise=NOISE)
    assert [point.bounded for point in found.points] == [
        ((True, True),),
        ((False, True),),
    ]
    assert danl.with_held_bounds(found, noise=NOISE) == found


@pytest.mark.parametrize(
    "path", sorted(NOISE_FLOORS.glob("*_danl.json")), ids=lambda path: path.stem
)
def test_a_survey_here_has_its_held_readings_as_bounds(path: Path) -> None:
    measured = danl_file.parse(path.read_text(encoding="ascii"))
    noise = hp_8560e.own_noise(measured.serial_number)
    assert danl.with_held_bounds(measured, noise=noise) == measured


# Where a reading with a line by its noise marker at 1 MHz is read again:
# a quarter of a span of 100 kHz lower.
RETRIED_HZ = 1e6 - 25e3


@pytest.mark.parametrize(
    ("tones_hz", "retried", "residual"),
    [
        # None by the marker, which averages about 2.67 kHz about it.
        ([], False, False),
        ([1e6 + 20e3], False, False),
        # One by it: read again lower, where there is none.
        ([1e6], True, False),
        ([1e6 - 2e3], True, False),
        # One there too: kept, flagged.
        ([1e6, RETRIED_HZ], True, True),
    ],
)
def test_a_reading_with_a_line_by_it_is_read_again_off_it_and_flagged_if_still(
    caplog: pytest.LogCaptureFixture,
    tones_hz: list[float],
    retried: bool,
    residual: bool,
) -> None:
    """Residual responses at -100 dBm, 22 dB above the noise on the display
    through 1 kHz."""
    resource = terminated()
    resource.tones = [(tone_hz, -100.0) for tone_hz in tones_hz]
    point = at_1_mhz(resource)
    assert point.residual == ((residual,),)
    assert point.bounded == ((False,),)
    assert point.frequency_hz == 1e6
    assert point.measured_hz == ((RETRIED_HZ if retried else 1e6,),)
    assert ("CF 975000.0HZ;" in resource.written) is retried
    where = "1e+06 Hz, 1000 Hz RBW, -60 dBm: a line by the noise marker"
    expected = [f"{where}; read again at 975000 Hz"] if retried else []
    if residual:
        expected.append(f"{where} at 975000 Hz too; kept, flagged")
    assert [
        r.getMessage() for r in caplog.records if r.name == "ee_instruments.danl"
    ] == expected


def test_only_a_reading_read_again_is_measured_off_its_points_frequency() -> None:
    """A line 7 kHz above 1 MHz: clear of the trace points the marker
    averages through 1 kHz, about 2.67 kHz about it, and among those
    through 3 kHz, about 8 kHz, which is read again a quarter of its span
    of 300 kHz lower."""
    resource = terminated()
    resource.tones = [(1e6 + 7e3, -100.0)]
    analyzer = HP8560E(FakeManager(resource), RESOURCE).open()
    settings = dataclasses.replace(ONE, resolution_bandwidths_hz=(1e3, 3e3))
    point = next(danl.measure(analyzer, NOISE, settings))
    assert point.frequency_hz == 1e6
    assert point.measured_hz == ((1e6,), (925e3,))
    assert point.residual == ((False,), (False,))


def test_a_reading_of_a_residual_is_a_bound_to_phase_noise() -> None:
    measured = dataclasses.replace(
        MEASURED,
        points=tuple(
            dataclasses.replace(
                point, bounded=((False, False),), residual=((True, False),)
            )
            for point in MEASURED.points
        ),
    )
    found = danl.analyzer_noise(NOISE, measured).measured
    assert found is not None
    assert found.bounded == (((True, False),),) * 2


def test_a_noise_marker_away_from_the_frequency_is_refused() -> None:
    """More than a trace point, 100 kHz / 600, from it."""

    class Moved(Terminated):
        def _write(self, message: str) -> None:
            super()._write(message)
            if message == "MKNOISE ON;":
                self.answers["MKF?"] = str(1e6 + 200.0)

    with pytest.raises(ValueError, match="read at 1.0002e"):
        at_1_mhz(Moved())


def test_a_trace_point_at_the_reference_level_by_the_marker_is_refused() -> None:
    """A signal, not noise: the input is not terminated."""
    correction = NOISE.correction_dB(1e3)
    resource = terminated()
    resource.model = lambda frequency_hz: (
        (-60.0 if frequency_hz == 1e6 + 100e3 / 600 else -150.0) + correction
    )
    with pytest.raises(ValueError, match="at the reference level, -60 dBm, by 1e"):
        at_1_mhz(resource)


class Failing(Terminated):
    """The fake, raising `error` when sent `at` the `nth` time, 1 the
    first."""

    def __init__(self, at: str, nth: int, error: BaseException) -> None:
        super().__init__()
        self.at, self.nth, self.error = at, nth, error

    def _write(self, message: str) -> None:
        if message == self.at:
            self.nth -= 1
            if not self.nth:
                raise self.error
        super()._write(message)


def test_the_analyzer_is_preset_after_measuring(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = terminated()
    verb(monkeypatch, resource, tmp_path / "danl.json")
    assert preset_last(resource.written)


def preset_last(written: list[str]) -> bool:
    """Whether a fake sent these was preset at the start and after its last
    setting."""
    last = len(written) - written[::-1].index("IP;") - 1
    settings = [w for w in written[last + 1 :] if not w.endswith("?;")]
    return written.count("IP;") == 2 and not settings


@pytest.mark.parametrize(
    "error", [ValueError("by the marker"), KeyboardInterrupt(), TimeoutError("gone")]
)
def test_the_analyzer_is_preset_after_a_failure_and_nothing_is_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: BaseException
) -> None:
    """Failed or interrupted at the second reading, at 0 dB."""
    resource = Failing("MKNOISE ON;", 2, error)
    file = tmp_path / "danl.json"
    with pytest.raises(type(error)):
        verb(monkeypatch, resource, file)
    assert preset_last(resource.written)
    assert not file.exists()


def test_settings_refused_leave_the_analyzer_as_it_was(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = terminated()
    file = tmp_path / "danl.json"
    with pytest.raises(ValueError, match="reference level 10 dBm above"):
        verb(monkeypatch, resource, file, "--reference-levels", "10,-60")
    assert "IP;" not in resource.written
    assert not file.exists()


def test_a_preset_that_fails_after_a_failure_does_not_hide_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = Failing("MKNOISE ON;", 2, ValueError("by the marker"))
    fail_preset = resource._write

    def write(message: str) -> None:
        if message == "IP;" and resource.written.count("IP;") == 1:
            raise TimeoutError("no answer")
        fail_preset(message)

    monkeypatch.setattr(resource, "_write", write)
    with pytest.raises(ValueError, match="by the marker"):
        verb(monkeypatch, resource, tmp_path / "danl.json")
    assert "preset after the failure failed too: no answer" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["measure-danl", "danl.json"],
        ["measure-phase-noise", "run.json", "--carrier", "300M"],
        [
            "sweep",
            "--center",
            "300M",
            "--span",
            "1M",
            "--attenuation",
            "0",
            "--reference-level",
            "-10",
        ],
    ],
)
def test_another_model_is_refused_before_the_band_is_checked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, argv: list[str]
) -> None:
    """An 8563E's band is wider than the 8560E's the check sweeps."""
    monkeypatch.chdir(tmp_path)
    resource = terminated()
    resource.idn = "HP8563E,002"
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match="of the HP8560E only, not HP8563E"):
        hp_8560e.main(argv)
    assert "IP;" not in resource.written
    assert not any(command.startswith("FA ") for command in resource.written)
    assert not list(tmp_path.iterdir())


def test_a_file_there_is_not_written_over_and_nothing_is_sent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = terminated()
    file = tmp_path / "danl.json"
    file.write_text("kept", encoding="ascii")
    with pytest.raises(FileExistsError, match="not written over"):
        verb(monkeypatch, resource, file)
    assert file.read_text(encoding="ascii") == "kept"
    assert not resource.written


def test_without_a_stop_the_grid_runs_to_the_top_of_the_band(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Less half a span of the widest bandwidth."""
    resource = terminated()
    file = tmp_path / "danl.json"
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    argv = ["measure-danl", str(file), "--start", "1G", "--points-per-decade", "1"]
    assert hp_8560e.main([*argv, "--reference-levels", "-60", "--rbws", "1k"]) == 0
    measured = danl_file.parse(file.read_text(encoding="ascii"))
    # Each 300 kHz from a harmonic of the reference, within the range.
    assert [p.frequency_hz for p in measured.points] == [1.0003e9, 2.8997e9]


def test_by_default_the_bandwidths_are_the_decades_and_the_grid_fits_the_widest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The decades from 100 Hz to 10 MHz are swept through 10 Hz to 30
    kHz; a span of 30 kHz bandwidths is 3 MHz, from 0 Hz about 3 MHz."""
    resource = terminated()
    file = tmp_path / "danl.json"
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    argv = ["measure-danl", str(file), "--points-per-decade", "1"]
    assert hp_8560e.main([*argv, "--reference-levels", "-60"]) == 0
    settings = danl_file.parse(file.read_text(encoding="ascii")).settings
    bandwidths = danl.decade_bandwidths_hz(HP8560E, NOISE)
    assert bandwidths == (10.0, 100.0, 300.0, 3e3, 30e3)
    assert settings.resolution_bandwidths_hz == bandwidths
    assert (settings.start_hz, settings.stop_hz) == (3e6, 2.9e9 - 1.5e6)
    assert resource.written.count("MKNOISE ON;") == 5 * 4
    assert danl.least_start_hz((10.0, 1e3)) == danl.DEFAULT_START_HZ


def test_a_sweep_the_analyzer_has_not_got_is_refused_before_anything_is_sent() -> None:
    resource = terminated()
    analyzer = HP8560E(FakeManager(resource), RESOURCE).open()
    sent = len(resource.written)
    # A span of 100 kHz about 10 kHz reaches below 0 Hz.
    low = dataclasses.replace(SETTINGS, start_hz=10e3)
    with pytest.raises(ValueError, match="not within"):
        list(danl.measure(analyzer, NOISE, low))
    assert len(resource.written) == sent


def test_the_file_reads_back_the_same() -> None:
    text = danl_file.as_json(MEASURED)
    assert text.isascii()
    assert danl_file.parse(text) == MEASURED
    # A point a line.
    assert (
        '  {"frequency_hz": 1000000.0, "noise_dBm_Hz": [[-149.5, -148.25]],'
        ' "measured_hz": [[1000000.0, 975000.0]],'
        ' "bounded": [[false, false]], "residual": [[false, true]]},\n'
    ) in text
    assert json.loads(text)["settings"]["reference_levels_dBm"] == [-60.0, -40.0]
    assert json.loads(text)["date"] == "2026-12-14T20:00:00+00:00"


def edited(**changes: object) -> str:
    """The file of MEASURED with keys of it replaced."""
    file = json.loads(danl_file.as_json(MEASURED))
    file.update(changes)
    return json.dumps(file)


def row(frequency_hz: float, *levels: float) -> dict[str, object]:
    """A point of the file: through 1 kHz, a level for each of -60 and -40
    dBm."""
    noise = list(levels or (-150.0,) * 2)
    return {
        "frequency_hz": frequency_hz,
        "noise_dBm_Hz": [noise],
        "measured_hz": [[frequency_hz] * len(noise)],
        "bounded": [[False] * len(noise)],
        "residual": [[False] * len(noise)],
    }


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (edited(format="other"), "not a file of the format"),
        (edited(version=2), "version 2: not 1"),
        (edited(extra=1), "has 'extra', not of the form"),
        (
            edited(points=[row(1e6, -150.0, math.nan)]),
            "point 1: noise_dBm_Hz 1 2 is not finite",
        ),
        (
            edited(points=[{**row(1e6), "noise_dBm_Hz": -150.0}]),
            "point 1: noise_dBm_Hz is not a list",
        ),
        (
            edited(points=[{**row(1e6), "bounded": False}]),
            "point 1: bounded is not a list",
        ),
        (
            edited(points=[{**row(1e6), "bounded": [[False, 0]]}]),
            "point 1: bounded 1 2 is not true or false",
        ),
        (
            edited(points=[{**row(1e6), "bounded": [[False]]}]),
            "bounds' flags at 1000000.0 Hz not one for each of 1 resolution",
        ),
        (
            edited(points=[{**row(1e6), "residual": [[False]]}]),
            "residuals' flags at 1000000.0 Hz not one for each of 1 resolution",
        ),
        (
            edited(points=[{**row(1e6), "residual": [[False, 0]]}]),
            "point 1: residual 1 2 is not true or false",
        ),
        (edited(points=[row(math.inf)]), "point 1: frequency_hz is not finite"),
        (
            edited(points=[{k: v for k, v in row(1e6).items() if k != "measured_hz"}]),
            "point 1 lacks",
        ),
        (
            edited(points=[{**row(1e6), "measured_hz": 1e6}]),
            "point 1: measured_hz is not a list",
        ),
        (
            edited(points=[{**row(1e6), "measured_hz": [[1e6, math.nan]]}]),
            "point 1: measured_hz 1 2 is not finite",
        ),
        (
            edited(points=[{**row(1e6), "measured_hz": [[1e6]]}]),
            "frequencies measured at 1000000.0 Hz not one for each of 1 resolution",
        ),
        (
            edited(points=[{**row(1e6), "measured_hz": [[1e6, 0.0]]}]),
            "frequencies measured .* at 1000000.0 Hz not finite and above 0",
        ),
        (edited(points=[row(2e6), row(1e6)]), "not by rising frequency"),
        (edited(points=[row(1e6), row(1e6)]), "not by rising frequency"),
        (edited(points=[]), "a DANL has a point"),
        (edited(points=[row(0.0)]), "not above 0"),
        (
            edited(points=[row(1e6, -150.0)]),
            "levels at 1000000.0 Hz not one for each of 1 resolution bandwidths",
        ),
        (edited(date="today"), "date: "),
        (edited(settings={"start_hz": 1e6}), "settings lacks"),
        (
            edited(
                settings={
                    **json.loads(danl_file.as_json(MEASURED))["settings"],
                    "reference_levels_dBm": [-40.0, -60.0],
                }
            ),
            "reference level -60.0 dBm after -40.0: not rising",
        ),
        (
            edited(
                settings={
                    **json.loads(danl_file.as_json(MEASURED))["settings"],
                    "reference_levels_dBm": [],
                },
                points=[
                    {
                        "frequency_hz": 1e6,
                        "noise_dBm_Hz": [[]],
                        "measured_hz": [[]],
                        "bounded": [[]],
                        "residual": [[]],
                    }
                ],
            ),
            "a DANL has a reference level",
        ),
        (
            edited(
                settings={
                    **json.loads(danl_file.as_json(MEASURED))["settings"],
                    "resolution_bandwidths_hz": [1e3, 100.0],
                }
            ),
            "resolution bandwidth 100.0 Hz after 1000.0: not rising",
        ),
        (
            edited(
                settings={
                    **json.loads(danl_file.as_json(MEASURED))["settings"],
                    "resolution_bandwidths_hz": [0.0],
                }
            ),
            "resolution bandwidth 0.0 Hz not above 0",
        ),
        (
            edited(
                settings={
                    **json.loads(danl_file.as_json(MEASURED))["settings"],
                    "resolution_bandwidths_hz": [],
                }
            ),
            "a DANL has a resolution bandwidth",
        ),
        (
            edited(points=[{**row(1e6), "noise_dBm_Hz": [-150.0, -150.0]}]),
            "point 1: noise_dBm_Hz 1 is not a list",
        ),
    ],
)
def test_a_file_not_of_the_form_is_refused(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        danl_file.parse(text)


# The reference levels `measured_at()` has, dBm: a run of the fake's, its
# carrier at -10 dBm, is at -30.
LEVELS = (-60.0, -40.0, -20.0)
# The resolution bandwidths `measured_at()` has, Hz: those of the decades.
BANDWIDTHS = tuple(sorted(BANDWIDTHS_HZ.values()))


def measured_at(
    *points: tuple[float, float],
    serial_number: str = SERIAL,
    levels: tuple[float, ...] = LEVELS,
    bandwidths: tuple[float, ...] = BANDWIDTHS,
    bounded: bool = False,
) -> Danl:
    """MEASURED with these points, each a frequency and dBm/Hz, the same
    through each of `bandwidths` at each of `levels`, each a bound or
    not."""
    return dataclasses.replace(
        MEASURED,
        serial_number=serial_number,
        settings=dataclasses.replace(
            SETTINGS, resolution_bandwidths_hz=bandwidths, reference_levels_dBm=levels
        ),
        points=tuple(
            Point(
                frequency_hz=f,
                measured_hz=((f,) * len(levels),) * len(bandwidths),
                noise_dBm_Hz=((n,) * len(levels),) * len(bandwidths),
                bounded=((bounded,) * len(levels),) * len(bandwidths),
                residual=((False,) * len(levels),) * len(bandwidths),
            )
            for f, n in points
        ),
    )


def test_the_measured_noise_is_the_greater_of_the_points_either_side() -> None:
    measured = measured_at(
        (290e6, -160.0), (300e6, -158.0), (310e6, -157.0), bandwidths=(1e3,)
    )
    noise = danl.analyzer_noise(NOISE, measured)

    def at(tuned_hz: float, bandwidth_hz: float = 1e3) -> float:
        return noise.displayed_dBm_Hz(
            tuned_hz, resolution_bandwidth_hz=bandwidth_hz, mixer_level_dBm=-60.0
        )

    # From each point's frequency up to the next's, the greater of the two;
    # at the last, its own.
    assert at(290e6) == pytest.approx(-158.0)
    assert at(299.9e6) == pytest.approx(-158.0)
    assert at(300e6) == pytest.approx(-157.0)
    assert at(305e6) == pytest.approx(-157.0)
    assert at(310e6) == pytest.approx(-157.0)
    # The specified below the first and above the last: -145 dBm and 2.27 dB.
    for outside_hz in (289.9e6, 310.1e6, 2e9):
        assert at(outside_hz) == pytest.approx(-142.7325, abs=1e-4)
    assert at(5e6) == NOISE.displayed_dBm_Hz(5e6)
    # Through a bandwidth not measured, or without a bandwidth and a
    # reference level, the specified.
    assert at(295e6, 1e3) == pytest.approx(-158.0)
    assert at(295e6, 10e3) == NOISE.displayed_dBm_Hz(295e6)
    assert noise.displayed_dBm_Hz(300e6) == NOISE.displayed_dBm_Hz(300e6)
    # Its other figures are the specified ones.
    assert dataclasses.replace(noise, measured=None) == NOISE


@pytest.mark.parametrize(
    ("noise_dBm_Hz", "bounded", "expected"),
    # At -70, -60, -50, -40 and -39.9 dBm at the mixer, measured at -60 and
    # -40: the lowest's below it, along the line between the two, and above
    # the highest the greater of its and the specified, -137.73 at 1 MHz,
    # no bound.
    [
        ((-150.0, -148.0), (False, False), (-150.0, -150.0, -149.0, -148.0, -137.73)),
        ((-150.0, -130.0), (False, False), (-150.0, -150.0, -140.0, -130.0, -130.0)),
        ((-150.0, -130.0), (True, False), (-150.0, -150.0, -140.0, -130.0, -130.0)),
    ],
)
def test_the_measured_noise_is_along_the_line_between_levels(
    noise_dBm_Hz: tuple[float, float],
    bounded: tuple[bool, bool],
    expected: tuple[float, ...],
) -> None:
    measured = dataclasses.replace(
        MEASURED,
        points=(
            Point(
                frequency_hz=1e6,
                measured_hz=((1e6, 1e6),),
                noise_dBm_Hz=(noise_dBm_Hz,),
                bounded=(bounded,),
                residual=((False, False),),
            ),
        ),
    )
    noise = danl.analyzer_noise(NOISE, measured)
    levels = (-70.0, -60.0, -50.0, -40.0, -39.9)
    found = [
        noise.displayed(1e6, resolution_bandwidth_hz=1e3, mixer_level_dBm=level)
        for level in levels
    ]
    assert [level for level, _ in found] == pytest.approx(expected, abs=1e-2)
    # A bound where one of the levels it is of is.
    assert [b for _, b in found] == [
        bounded[0],
        bounded[0],
        any(bounded),
        bounded[1],
        False,
    ]


def test_the_measured_noise_is_of_the_decades_own_bandwidth() -> None:
    measured = dataclasses.replace(
        MEASURED,
        settings=dataclasses.replace(SETTINGS, resolution_bandwidths_hz=(10.0, 1e3)),
        points=(
            Point(
                frequency_hz=1e6,
                measured_hz=((1e6, 1e6), (1e6, 1e6)),
                noise_dBm_Hz=((-142.0, -136.0), (-148.0, -147.0)),
                bounded=((False, False), (False, False)),
                residual=((False, False), (False, False)),
            ),
        ),
    )
    noise = danl.analyzer_noise(NOISE, measured)
    for bandwidth_hz, expected in ((10.0, -142.0), (1e3, -148.0)):
        assert (
            noise.displayed_dBm_Hz(
                1e6, resolution_bandwidth_hz=bandwidth_hz, mixer_level_dBm=-60.0
            )
            == expected
        )
    for unmeasured_hz in (100.0, 300.0, 30e3):
        assert noise.displayed_dBm_Hz(
            1e6, resolution_bandwidth_hz=unmeasured_hz, mixer_level_dBm=-60.0
        ) == NOISE.displayed_dBm_Hz(1e6)


@pytest.mark.parametrize(
    ("survey_dB", "reference_level_dBm", "attenuation_dB", "expected"),
    # A survey at 0 dB has its rows at its reference levels: a decade at
    # -30 dBm through 10 dB is at -40 dBm at the mixer, the -40 row.
    [
        (0, -30.0, 10, -148.0),
        # -30 at the mixer, between the -40 and -20 rows.
        (0, -30.0, 0, -147.0),
        (0, -50.0, 20, -150.0),
        # Surveyed through 10 dB, its rows are at -70, -50 and -30 at the
        # mixer: -40 is between the -50 and -30 rows.
        (10, -30.0, 10, -147.0),
    ],
)
def test_the_measured_noise_is_looked_up_by_the_level_at_the_mixer(
    survey_dB: int, reference_level_dBm: float, attenuation_dB: int, expected: float
) -> None:
    measured = dataclasses.replace(
        MEASURED,
        settings=dataclasses.replace(
            SETTINGS, reference_levels_dBm=LEVELS, attenuation_dB=survey_dB
        ),
        points=(
            Point(
                frequency_hz=1e6,
                measured_hz=((1e6,) * 3,),
                noise_dBm_Hz=((-150.0, -148.0, -146.0),),
                bounded=((False,) * 3,),
                residual=((False,) * 3,),
            ),
        ),
    )
    noise = danl.analyzer_noise(NOISE, measured)
    broadband = noise.broadband_dBc_Hz(
        tuned_hz=1e6,
        carrier_dBm=-10.0,
        attenuation_dB=attenuation_dB,
        resolution_bandwidth_hz=1e3,
        reference_level_dBm=reference_level_dBm,
    )
    assert broadband == pytest.approx(expected + attenuation_dB + 10.0)


def test_the_measured_noise_steps_where_the_specified_does_below_and_above() -> None:
    """Points from 5 to 8 MHz: the specified's step at 10 MHz stays, and
    so does its own below 1 MHz."""
    measured = measured_at((5e6, -150.0), (8e6, -151.0), bandwidths=(1e3,))
    noise = danl.analyzer_noise(NOISE, measured)

    def at(tuned_hz: float) -> float:
        return noise.displayed_dBm_Hz(
            tuned_hz, resolution_bandwidth_hz=1e3, mixer_level_dBm=-60.0
        )

    for outside_hz in (9e6, 20e6, 500e3):
        assert at(outside_hz) == NOISE.displayed_dBm_Hz(outside_hz)
    assert at(6e6) == -150.0


def test_covers_is_from_the_first_point_to_the_last_to_the_highest_level() -> None:
    measured = measured_at((1e6, -150.0), (10e6, -151.0), bandwidths=(10.0, 1e3))

    def covers(
        low_hz: float, high_hz: float, level: float, bandwidth_hz: float = 1e3
    ) -> bool:
        return danl.covers(
            measured,
            low_hz=low_hz,
            high_hz=high_hz,
            resolution_bandwidth_hz=bandwidth_hz,
            mixer_level_dBm=level,
        )

    assert covers(1e6, 10e6, -20)
    assert covers(1e6, 10e6, -90)
    assert covers(1e6, 10e6, -20, 10.0)
    assert not covers(0.9e6, 10e6, -60)
    assert not covers(1e6, 10.1e6, -60)
    assert not covers(1e6, 10e6, -19.9)
    assert not covers(1e6, 10e6, -60, 100.0)


@pytest.mark.parametrize(
    ("measured_dBm_Hz", "bounded", "flagged"),
    # The source at -115 dBc/Hz of a -10 dBm carrier through 10 dB.  A bound
    # of -140 dBm/Hz is -120 dBc/Hz, within 10 dB: flagged against the bound
    # and marked a bound.
    [
        (-140.0, True, {Flag.ANALYZER_NOISE, Flag.ANALYZER_BOUND}),
        (-140.0, False, {Flag.ANALYZER_NOISE}),
    ],
)
def test_a_bound_of_the_measured_noise_is_flagged_against_and_marked(
    measured_dBm_Hz: float, bounded: bool, flagged: set[Flag]
) -> None:
    measured = measured_at(
        (290e6, measured_dBm_Hz), (320e6, measured_dBm_Hz), bounded=bounded
    )
    noise = danl.analyzer_noise(NOISE, measured)
    points = reduced(decade_trace(100e3, lambda offset: -115.0), 100e3, noise=noise)
    analyzer = {Flag.ANALYZER_NOISE, Flag.ANALYZER_BOUND}
    assert all(p.flags & analyzer == flagged for p in points)


def test_a_bound_below_the_specified_sideband_is_no_bound_of_the_analyzers_noise() -> (
    None
):
    """A bound of -200 dBm/Hz in the decade from 10 kHz, where the specified
    sideband is: the sideband is the analyzer's noise, and no bound."""
    measured = measured_at((290e6, -200.0), (320e6, -200.0), bounded=True)
    noise = danl.analyzer_noise(NOISE, measured)
    points = reduced(decade_trace(10e3, lambda offset: -115.0), 10e3, noise=noise)
    assert all(NOISE.sideband_dBc_Hz(p.offset_hz, 300e6) is not None for p in points)
    assert not any(Flag.ANALYZER_BOUND in p.flags for p in points)
    # Above the sideband's offsets, the bound is the analyzer's noise.
    above = reduced(decade_trace(1e6, lambda offset: -115.0), 1e6, noise=noise)
    assert all(Flag.ANALYZER_BOUND in p.flags for p in above)


@pytest.mark.parametrize(
    ("measured_dBm_Hz", "flagged"),
    # The source at -115 dBc/Hz of a -10 dBm carrier through 10 dB: the
    # specified noise, -122.7 dBc/Hz, is within 10 dB of it; measured at
    # -160 dBm/Hz it is -140, and at -140 it is -120.
    [(None, True), (-160.0, False), (-140.0, True)],
)
def test_the_measured_noise_is_what_a_reading_is_flagged_against(
    measured_dBm_Hz: float | None, flagged: bool
) -> None:
    noise = NOISE
    if measured_dBm_Hz is not None:
        measured = measured_at((290e6, measured_dBm_Hz), (320e6, measured_dBm_Hz))
        noise = danl.analyzer_noise(NOISE, measured)
    # At a reference level of -20 dBm, the highest measured.
    points = reduced(decade_trace(100e3, lambda offset: -115.0), 100e3, noise=noise)
    assert all((Flag.ANALYZER_NOISE in p.flags) is flagged for p in points)
    if measured_dBm_Hz is not None:
        assert [p.analyzer_dBc_Hz for p in points] == [
            pytest.approx(measured_dBm_Hz + 10 + 10)
        ] * len(points)
    # At a reference level less the attenuation above it, the specified:
    # flagged.
    above = reduced(
        decade_trace(100e3, lambda offset: -115.0),
        100e3,
        noise=noise,
        reference_level_dBm=0.0,
    )
    assert all(Flag.ANALYZER_NOISE in p.flags for p in above)


def phase_noise_verb(
    monkeypatch: pytest.MonkeyPatch, file: Path, *argv: str
) -> FakeSource:
    """measure-phase-noise of the fake's carrier at 300 MHz, 100 kHz to
    1 MHz of offset, into `file`."""
    return phase_noise_cli(
        monkeypatch,
        str(file),
        "--carrier",
        "300M",
        "--min-offset",
        "100k",
        "--max-offset",
        "1M",
        *argv,
    )


def write_danl(path: Path, measured: Danl) -> Path:
    path.write_text(danl_file.as_json(measured), encoding="ascii")
    return path


def test_measure_phase_noise_takes_the_measured_noise_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    measured = measured_at((290e6, -170.0), (320e6, -170.0))
    danl_path = write_danl(tmp_path / "danl.json", measured)
    plain, with_danl = tmp_path / "plain.json", tmp_path / "danl_run.json"
    phase_noise_verb(monkeypatch, plain)
    phase_noise_verb(monkeypatch, with_danl, "--danl", str(danl_path))
    out = capsys.readouterr()
    assert (
        "the analyzer's displayed noise: measured, danl.json,"
        " 2026-12-14 20:00:00+00:00\n" in out.out
    )
    assert "warning: the decade" not in out.err
    before = phase_noise_file.parse(plain.read_text(encoding="ascii"))
    after = phase_noise_file.parse(with_danl.read_text(encoding="ascii"))
    assert before.measured_noise is None
    assert after.measured_noise == MeasuredNoise(
        file="danl.json",
        when=MEASURED.when,
        sha256=hashlib.sha256(danl_path.read_bytes()).hexdigest(),
    )
    # -170 dBm/Hz is 27.27 dB below the specified, -145 dBm and 2.27 dB.
    assert [p.analyzer_dBc_Hz for p in after.measurement.points] == [
        pytest.approx(p.analyzer_dBc_Hz - 27.2675, abs=1e-3)
        for p in before.measurement.points
    ]


def test_measure_phase_noise_refuses_another_analyzers_danl(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    other = measured_at((290e6, -150.0), serial_number="3632A00001")
    danl_path = write_danl(tmp_path / "danl.json", other)
    with pytest.raises(ValueError, match="of serial number 3632A00001, not 3517A01898"):
        phase_noise_verb(monkeypatch, tmp_path / "run.json", "--danl", str(danl_path))
    assert not (tmp_path / "run.json").exists()


def test_measure_phase_noise_refuses_a_bad_danl_file_before_opening(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bad = tmp_path / "danl.json"
    bad.write_text(edited(points=[]), encoding="ascii")
    resource = FakeSource()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match=r"danl\.json: a DANL has a point"):
        hp_8560e.main(
            ["measure-phase-noise", str(tmp_path / "r.json"), "--carrier", "300M"]
            + ["--danl", str(bad)]
        )
    assert not resource.written


def test_tuned_outside_the_measured_noise_is_warned_of(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Points to 300.5 MHz: offsets above 500 kHz take the specified."""
    measured = measured_at((290e6, -170.0), (300.5e6, -170.0))
    danl_path = write_danl(tmp_path / "danl.json", measured)
    run_path = tmp_path / "run.json"
    phase_noise_verb(monkeypatch, run_path, "--danl", str(danl_path))
    assert (
        "warning: the decade from 100000 Hz, tuned to 300100000.0 to 301000000.0"
        " Hz through 3000 Hz at a reference level of -30 dBm, -40 dBm at the"
        " mixer, is not all within the displayed noise measured from 2.9e+08 to"
        " 3.005e+08 Hz through 10,100,300,3000,30000 Hz at up to -20 dBm at the"
        " mixer: the specified is taken outside it, and above its levels the"
        " greater of the specified and its highest's\n"
    ) in capsys.readouterr().err
    points = phase_noise_file.parse(run_path.read_text(encoding="ascii")).measurement
    specified = {
        offset: NOISE.own_dBc_Hz(
            offset,
            carrier_hz=300e6,
            carrier_dBm=-10.0,
            attenuation_dB=points.attenuation_dB,
        )
        for offset in (p.offset_hz for p in points.points)
    }
    for p in points.points:
        if p.offset_hz > 500e3:
            assert p.analyzer_dBc_Hz == pytest.approx(specified[p.offset_hz])
        else:
            assert p.analyzer_dBc_Hz < specified[p.offset_hz] - 20


def test_a_bandwidth_not_measured_is_warned_of_and_specified(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Measured through 1 kHz only: the decades through 3 and 30 kHz take
    the specified."""
    measured = measured_at((290e6, -170.0), (320e6, -170.0), bandwidths=(1e3,))
    danl_path = write_danl(tmp_path / "danl.json", measured)
    plain, run_path = tmp_path / "plain.json", tmp_path / "run.json"
    phase_noise_verb(monkeypatch, plain)
    phase_noise_verb(monkeypatch, run_path, "--danl", str(danl_path))
    err = capsys.readouterr().err
    assert "through 3000 Hz at a reference level" in err
    assert "through 1000 Hz at up to -20 dBm at the mixer: the specified" in err
    before = phase_noise_file.parse(plain.read_text(encoding="ascii"))
    after = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    assert [p.analyzer_dBc_Hz for p in after.measurement.points] == [
        p.analyzer_dBc_Hz for p in before.measurement.points
    ]


def test_a_reference_level_above_the_measured_is_warned_of_and_specified(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Measured to -40 dBm: the run at -30 takes the specified."""
    measured = measured_at((290e6, -170.0), (320e6, -170.0), levels=(-60.0, -50.0))
    danl_path = write_danl(tmp_path / "danl.json", measured)
    plain, run_path = tmp_path / "plain.json", tmp_path / "run.json"
    phase_noise_verb(monkeypatch, plain)
    phase_noise_verb(monkeypatch, run_path, "--danl", str(danl_path))
    assert "at up to -50 dBm at the mixer: the specified" in capsys.readouterr().err
    before = phase_noise_file.parse(plain.read_text(encoding="ascii"))
    after = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    assert [p.analyzer_dBc_Hz for p in after.measurement.points] == [
        p.analyzer_dBc_Hz for p in before.measurement.points
    ]


def test_plot_phase_noise_flags_a_run_again_with_the_danl_given(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    measured = measured_at((290e6, -170.0), (320e6, -170.0))
    danl_path = write_danl(tmp_path / "danl.json", measured)
    run_path = tmp_path / "run.json"
    phase_noise_verb(monkeypatch, run_path)
    capsys.readouterr()
    picture = tmp_path / "plot.svg"
    plot = ["plot-phase-noise", str(run_path), str(picture)]
    assert hp_8560e.main([*plot, "--danl", str(danl_path)]) == 0
    err = capsys.readouterr().err
    assert (
        f"{run_path}: flagged again with the displayed noise measured,"
        " danl.json, 2026-12-14 20:00:00+00:00, in place of specified"
    ) in err
    text = joined(picture)
    assert (
        "the analyzer's displayed noise measured (danl.json, 2026-12-14"
        " 20:00:00+00:00), specified outside it, at 10 dB of attenuation"
    ) in text
    # Without --danl, the run as saved: nothing flagged again.
    assert hp_8560e.main(plot[:2] + [str(tmp_path / "again.svg")]) == 0
    assert "flagged again" not in capsys.readouterr().err
    # Another analyzer's is refused.
    other = write_danl(
        tmp_path / "other.json",
        measured_at((290e6, -170.0), serial_number="3632A00001"),
    )
    with pytest.raises(ValueError, match="not 3517A01898"):
        hp_8560e.main([*plot, "--danl", str(other)])


def test_plot_phase_noise_without_a_danl_flags_a_measured_run_with_the_specified(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    danl_path = write_danl(
        tmp_path / "danl.json", measured_at((290e6, -170.0), (320e6, -170.0))
    )
    run_path = tmp_path / "run.json"
    phase_noise_verb(monkeypatch, run_path, "--danl", str(danl_path))
    capsys.readouterr()
    picture = tmp_path / "plot.svg"
    assert hp_8560e.main(["plot-phase-noise", str(run_path), str(picture)]) == 0
    assert (
        "flagged again with the displayed noise specified, in place of measured,"
        " danl.json"
    ) in capsys.readouterr().err
    assert "the analyzer's specified displayed noise, at 10 dB" in picture.read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize("link", ["same", "symbolic", "hard"])
@pytest.mark.parametrize("output", ["--csv", "--plot", "file"])
def test_an_output_that_is_the_danl_file_is_refused_before_the_analyzer_is_opened(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, link: str, output: str
) -> None:
    danl_path = write_danl(tmp_path / "danl.svg", measured_at((290e6, -170.0)))
    kept = danl_path.read_text(encoding="ascii")
    other = tmp_path / "other.svg"
    if link == "same":
        other = tmp_path / "sub" / ".." / "danl.svg"
    elif link == "symbolic":
        other.symlink_to(danl_path)
    else:
        other.hardlink_to(danl_path)
    run_path = other if output == "file" else tmp_path / "run.json"
    argv = ["measure-phase-noise", str(run_path), "--carrier", "300M"]
    if output != "file":
        argv += [output, str(other)]
    resource = FakeSource()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match="the same file as .*danl.svg, not written"):
        hp_8560e.main([*argv, "--danl", str(danl_path)])
    assert not resource.written
    assert danl_path.read_text(encoding="ascii") == kept


def test_two_outputs_that_are_one_file_are_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    run_path = tmp_path / "run.json"
    with pytest.raises(ValueError, match="the same file as .*run.json, not written"):
        phase_noise_cli(
            monkeypatch, str(run_path), "--carrier", "300M", "--csv", str(run_path)
        )


@pytest.mark.parametrize("input_", ["run", "danl"])
def test_a_plot_that_is_one_of_its_inputs_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, input_: str
) -> None:
    danl_path = write_danl(tmp_path / "danl.svg", measured_at((290e6, -170.0)))
    run_path = tmp_path / "run.svg"
    phase_noise_verb(monkeypatch, run_path)
    kept = run_path.read_text(encoding="ascii")
    picture = tmp_path / "link.svg"
    picture.symlink_to(run_path if input_ == "run" else danl_path)
    plot = ["plot-phase-noise", str(run_path), str(picture), "--danl", str(danl_path)]
    with pytest.raises(ValueError, match="the same file as"):
        hp_8560e.main(plot)
    assert run_path.read_text(encoding="ascii") == kept


@pytest.mark.parametrize(("days", "warned"), [(30, False), (31, True), (-31, True)])
def test_a_danl_file_far_from_the_run_is_warned_of_and_used(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    days: int,
    warned: bool,
) -> None:
    measured = dataclasses.replace(
        measured_at((290e6, -170.0), (320e6, -170.0)),
        when=NOW - timedelta(days=days),
    )
    danl_path = write_danl(tmp_path / "danl.json", measured)
    run_path = tmp_path / "run.json"
    phase_noise_verb(monkeypatch, run_path, "--danl", str(danl_path))
    err = capsys.readouterr().err
    assert ("more than 30 days from the run's" in err) is warned
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    assert run.measured_noise is not None
    # Plotted, against the run's own date.
    picture = tmp_path / "plot.svg"
    assert (
        hp_8560e.main(
            ["plot-phase-noise", str(run_path), str(picture), "--danl", str(danl_path)]
        )
        == 0
    )
    assert ("more than 30 days from the run's" in capsys.readouterr().err) is warned


def test_a_danl_file_edited_since_the_run_flags_it_again(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The same name and date, another noise: the plot does not take the
    saved flags for its."""
    danl_path = write_danl(
        tmp_path / "danl.json", measured_at((290e6, -170.0), (320e6, -170.0))
    )
    run_path = tmp_path / "run.json"
    phase_noise_verb(monkeypatch, run_path, "--danl", str(danl_path))
    picture = tmp_path / "plot.svg"
    plot = ["plot-phase-noise", str(run_path), str(picture), "--danl", str(danl_path)]
    capsys.readouterr()
    assert hp_8560e.main(plot) == 0
    assert "flagged again" not in capsys.readouterr().err
    write_danl(danl_path, measured_at((290e6, -100.0), (320e6, -100.0)))
    assert hp_8560e.main(plot) == 0
    assert f"{run_path}: flagged again" in capsys.readouterr().err


def test_a_run_file_with_a_sha256_not_of_hex_is_refused() -> None:
    with pytest.raises(ValueError, match="is not a SHA-256 in hex"):
        MeasuredNoise(file="danl.json", when=MEASURED.when, sha256="0" * 63)
