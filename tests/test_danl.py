"""Tests for danl, danl_file and hp_8560e's measure-danl, against the fake
8560E with a carrier at its input, its noise marker reading `danl_model()`."""

import dataclasses
import json
import math
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pyvisa
from fake_hp_8560e import RESOURCE
from fake_scpi import FakeManager
from test_phase_noise import NOISE, SERIAL, FakeSource

from ee_instruments import danl, danl_file, hp_8560e
from ee_instruments.danl import Danl, Point, Settings
from ee_instruments.hp_8560e import HP8560E
from ee_instruments.spectrum_analyzer import Detector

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
            noise_dBm_Hz=((-149.5, -148.25),),
            bounded=((False, False),),
        ),
        Point(
            frequency_hz=10e6,
            noise_dBm_Hz=((-153.25, -151.0),),
            bounded=((True, False),),
        ),
    ),
)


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
    assert [p.frequency_hz for p in measured.points] == [1e6, 10e6]
    # At each reference level, sorted, of each frequency.
    # Through the one bandwidth.
    assert [p.noise_dBm_Hz[0] for p in measured.points] == [
        pytest.approx((risen(f, -60.0), risen(f, -40.0))) for f in (1e6, 10e6)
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
    assert "10000000.0 Hz, 1000 Hz RBW: -149.99 -147.99, specified -142.73\n" in out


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
        pytest.approx((risen(f, -60.0) - 10, risen(f, -40.0) - 10)) for f in (1e6, 10e6)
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
    ("dip_hz", "bounded"),
    [(None, False), (500.0, True), (2.5e3, True), (3e3, False), (-3e3, False)],
)
def test_a_reading_is_a_bound_if_a_trace_point_it_averages_is_in_the_bottom(
    dip_hz: float | None, bounded: bool
) -> None:
    """The trace 0.1 dB above the bottom division at -60 dBm, from -150, but
    a point dipping into it, `dip_hz` from 1 MHz: the noise marker averages
    the 33 trace points of 601 about it in a span of 100 kHz, those within
    about 2.67 kHz.  The reading is kept, as a bound or not."""
    correction = NOISE.correction_dB(1e3)
    # A trace point is 100 kHz / 600 apart.
    step_hz = 100e3 / 600

    def model(frequency_hz: float) -> float:
        dipped = dip_hz is not None and abs(frequency_hz - 1e6 - dip_hz) < step_hz / 2
        return (-151.0 if dipped else -149.9) + correction

    resource = terminated()
    resource.model = model
    point = at_1_mhz(resource)
    assert point.bounded == ((bounded,),)
    assert point.noise_dBm_Hz[0] == pytest.approx((-149.9 + correction,))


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
    assert preset_last(resource)


def preset_last(resource: Terminated) -> bool:
    """Whether the fake was preset at the start and after its last setting."""
    written = resource.written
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
    assert preset_last(resource)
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
        ["sweep", "--center", "300M", "--span", "1M", "--attenuation", "0"],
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
    assert [p.frequency_hz for p in measured.points] == [1e9, 2.9e9 - 50e3]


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
        ' "bounded": [[false, false]]},\n'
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
        "bounded": [[False] * len(noise)],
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
        (edited(points=[row(math.inf)]), "point 1: frequency_hz is not finite"),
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
                points=[{"frequency_hz": 1e6, "noise_dBm_Hz": [[]], "bounded": [[]]}],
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
