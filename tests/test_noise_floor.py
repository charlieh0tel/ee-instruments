"""Tests for noise_floor, noise_floor_file, hp_8560e's measure-floor and
plot-phase-noise --floor, against the fake 8560E: a run measured with a
carrier at its input (`vco()`), then its sweeps taken again with the fake's
trace a flat floor against the same carrier."""

import dataclasses
import hashlib
import json
import math
import statistics
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import matplotlib.axes
import pytest
import pyvisa
from fake_scpi import FakeManager
from test_danl import preset_last
from test_phase_noise import NOISE, SERIAL, FakeSource, flagged_run, joined, source
from test_phase_noise import cli as phase_noise_cli

from ee_instruments import (
    hp_8560e,
    noise_floor,
    noise_floor_file,
    phase_noise,
    phase_noise_file,
)
from ee_instruments.hp_8560e import TRACE_STEP_DB, Setting
from ee_instruments.noise_floor import Floor, Point
from ee_instruments.phase_noise import Decade, Flag, Run

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

# The fake's floor, dBc/Hz against its carrier of -10 dBm: on the display
# through every decade's bandwidth, from 1 kHz to 100 kHz.
FLOOR_DBC_HZ = -100.0
# One below the display's bottom edge, -130 dBm at -30 dBm, through the
# first decade's 100 Hz (-132 dBm), held at the edge, and in the bottom
# division above it through the second's 300 Hz (-127.2 dBm).
CLIPPED_DBC_HZ = -140.0
OTHER_SERIAL = "3632A00001"


def floor_source(level_dBc_Hz: float = FLOOR_DBC_HZ) -> FakeSource:
    """The fake with its input terminated: a flat floor wherever it is
    tuned, against the carrier the run found."""
    return FakeSource(model=lambda offset_hz: level_dBc_Hz)


def phase_noise_run(monkeypatch: pytest.MonkeyPatch, path: Path, *options: str) -> None:
    """A run of the fake's carrier, 1 kHz to 100 kHz of offset, into
    `path`, with the options given."""
    phase_noise_cli(
        monkeypatch,
        str(path),
        "--carrier",
        "300M",
        "--min-offset",
        "1k",
        "--max-offset",
        "100k",
        *options,
    )


RUN_OFFSETS = ("--carrier", "300M", "--min-offset", "1k", "--max-offset", "100k")


def test_measure_phase_noise_presets_the_analyzer_after(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = phase_noise_cli(monkeypatch, str(tmp_path / "run.json"), *RUN_OFFSETS)
    assert preset_last(resource.written)


def test_measure_phase_noise_presets_the_analyzer_after_a_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def interrupted(*args: object, **kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(phase_noise, "find_carrier", interrupted)
    resource, file = FakeSource(), tmp_path / "run.json"
    with pytest.raises(KeyboardInterrupt):
        phase_noise_cli(monkeypatch, str(file), *RUN_OFFSETS, resource=resource)
    assert preset_last(resource.written)
    assert not file.exists()


def test_measure_phase_noise_leaves_the_analyzer_as_it_was_for_settings_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = FakeSource()
    with pytest.raises(ValueError):
        phase_noise_cli(
            monkeypatch,
            str(tmp_path / "run.json"),
            "--carrier",
            "300M",
            "--min-offset",
            "100k",
            "--max-offset",
            "1k",
            resource=resource,
        )
    assert "IP;" not in resource.written


def measure_floor(
    monkeypatch: pytest.MonkeyPatch,
    run_path: Path,
    out: Path,
    resource: FakeSource | None = None,
) -> FakeSource:
    resource = resource or floor_source()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_8560e.main(["measure-floor", str(run_path), str(out)]) == 0
    return resource


@pytest.fixture
def run_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "run.json"
    phase_noise_run(monkeypatch, path)
    return path


def test_measure_floor_sweeps_the_run_again_and_writes_a_floor_per_point(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    run_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    capsys.readouterr()
    out = tmp_path / "floor.json"
    resource = measure_floor(monkeypatch, run_path, out)
    floor = noise_floor_file.parse(out.read_text(encoding="ascii"))
    assert (floor.serial_number, floor.identity, floor.firmware) == (
        SERIAL,
        "HP8560E,002,H03",
        "971024",
    )
    assert (floor.run_file, floor.run_when) == ("run.json", run.when)
    assert floor.run_sha256 == hashlib.sha256(run_path.read_bytes()).hexdigest()
    assert floor.when.tzinfo is not None
    assert floor.when.microsecond == 0
    # A floor at each of the run's points, the fake's.
    assert [p.offset_hz for p in floor.points] == [
        p.offset_hz for p in run.measurement.points
    ]
    assert [p.floor_dBc_Hz for p in floor.points] == [
        pytest.approx(FLOOR_DBC_HZ, abs=0.01)
    ] * len(floor.points)
    # Each decade swept as many times as the run swept it, at its settings.
    written = resource.written
    sweeps = sum(len(decade.traces) for decade in run.measurement.decades)
    assert written.count("TS;") == sweeps
    assert written.index("SER?;") < written.index("IP;")

    def sent(setting: Setting[float], value: float) -> str:
        return f"{setting.header} {setting.codec.format(value)};"

    for decade in run.measurement.decades:
        trace = decade.traces[0]
        for setting, value in (
            (hp_8560e.START_HZ, trace.start_hz),
            (hp_8560e.STOP_HZ, trace.stop_hz),
            (hp_8560e.REFERENCE_LEVEL, decade.reference_level_dBm),
            (hp_8560e.RESOLUTION_BANDWIDTH_HZ, decade.resolution_bandwidth_hz),
            (hp_8560e.VIDEO_BANDWIDTH_HZ, decade.video_bandwidth_hz),
            (hp_8560e.SWEEP_TIME_S, decade.sweep_time_s),
        ):
            assert sent(setting, value) in written
    assert "DET SMP;" in written
    assert sent(hp_8560e.ATTENUATION_DB, run.measurement.attenuation_dB) in written
    out_text = capsys.readouterr().out
    first = run.measurement.points[0]
    assert out_text.startswith("offset: floor, the run's reading, dBc/Hz\n")
    assert (
        f"{first.offset_hz:.1f} Hz: {FLOOR_DBC_HZ:.2f}, {first.noise_dBc_Hz:.2f}\n"
        in out_text
    )


def test_measure_floor_refuses_another_analyzers_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, run_path: Path
) -> None:
    resource = floor_source()
    resource.answers["SER?"] = OTHER_SERIAL
    out = tmp_path / "floor.json"
    with pytest.raises(ValueError, match=f"of serial number {SERIAL}, not 3632A"):
        measure_floor(monkeypatch, run_path, out, resource)
    assert not out.exists()
    assert "IP;" not in resource.written


def test_measure_floor_refuses_another_model_before_anything_is_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, run_path: Path
) -> None:
    resource = floor_source()
    resource.idn = "HP8563E,002"
    out = tmp_path / "floor.json"
    with pytest.raises(ValueError, match="of the HP8560E only, not HP8563E"):
        measure_floor(monkeypatch, run_path, out, resource)
    assert "IP;" not in resource.written
    assert not out.exists()


def test_measure_floor_presets_the_analyzer_after(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, run_path: Path
) -> None:
    resource = measure_floor(monkeypatch, run_path, tmp_path / "floor.json")
    assert preset_last(resource.written)


def test_measure_floor_leaves_the_analyzer_as_it_was_for_a_run_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, run_path: Path
) -> None:
    def refuse(*args: object) -> None:
        raise ValueError("no decades")

    monkeypatch.setattr(noise_floor, "check", refuse)
    resource = floor_source()
    out = tmp_path / "floor.json"
    with pytest.raises(ValueError, match="no decades"):
        measure_floor(monkeypatch, run_path, out, resource)
    assert "IP;" not in resource.written
    assert not out.exists()


@pytest.mark.parametrize("error", [ValueError("in the trace"), KeyboardInterrupt()])
def test_measure_floor_presets_the_analyzer_after_a_failure_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    run_path: Path,
    error: BaseException,
) -> None:
    def fail(*args: object, **kwargs: object) -> list[Point]:
        raise error

    monkeypatch.setattr(noise_floor, "reduce", fail)
    resource = floor_source()
    out = tmp_path / "floor.json"
    with pytest.raises(type(error)):
        measure_floor(monkeypatch, run_path, out, resource)
    assert "TS;" in resource.written
    assert preset_last(resource.written)
    assert not out.exists()


@pytest.mark.parametrize("strong", [False, True])
def test_measure_floor_of_a_run_below_10_db_checks_the_band_first(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, strong: bool
) -> None:
    """At 0 dB, the band is swept at 10 dB after the preset and before 0 dB
    is set; a signal above the limit in it ends the measurement there."""
    run_path = tmp_path / "run.json"
    phase_noise_run(monkeypatch, run_path, "--attenuation", "0")
    resource = floor_source()
    if strong:
        resource.band[300] = -9.5
    out = tmp_path / "floor.json"
    if strong:
        with pytest.raises(ValueError, match="-9.5 dBm at 1450000000 Hz"):
            measure_floor(monkeypatch, run_path, out, resource)
        assert "AT 0DB;" not in resource.written
        assert not out.exists()
    else:
        measure_floor(monkeypatch, run_path, out, resource)
        written = resource.written
        assert (
            written.index("IP;") < written.index("FA 0.0HZ;") < written.index("AT 0DB;")
        )
    assert preset_last(resource.written)


def test_measure_floor_refuses_a_file_there_or_a_bad_run_before_opening(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, run_path: Path
) -> None:
    resource = floor_source()
    there = tmp_path / "there.json"
    there.write_text("{}", encoding="ascii")
    with pytest.raises(FileExistsError, match="there already"):
        measure_floor(monkeypatch, run_path, there, resource)
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="ascii")
    with pytest.raises(ValueError, match=r"bad\.json: "):
        measure_floor(monkeypatch, bad, tmp_path / "floor.json", resource)
    assert not resource.written
    assert there.read_text(encoding="ascii") == "{}"


def test_a_clipped_floor_is_kept_as_a_bound(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    run_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The first decade's floor is below the screen, held at its bottom
    edge: a bound, the reading itself.  The second's, in the bottom
    division above the edge, is not."""
    out = tmp_path / "floor.json"
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    capsys.readouterr()
    measure_floor(monkeypatch, run_path, out, floor_source(CLIPPED_DBC_HZ))
    floor = noise_floor_file.parse(out.read_text(encoding="ascii"))
    first, second = run.measurement.decades
    assert first.reference_level_dBm == -30.0
    edge = -30.0 - hp_8560e.DISPLAY_RANGE_DB
    held = edge + NOISE.correction_dB(first.resolution_bandwidth_hz) + 10.0
    for point in floor.points:
        clipped = point.offset_hz < second.offset_hz
        assert point.bounded is clipped
        level = held if clipped else CLIPPED_DBC_HZ
        assert point.floor_dBc_Hz == pytest.approx(level, abs=0.01)
    first_point = floor.points[0]
    printed = capsys.readouterr().out
    assert f"{first_point.offset_hz:.1f} Hz: <={held:.2f}," in printed


def first_bin(decade: Decade, *, points_per_decade: int) -> phase_noise.Bin:
    return phase_noise.bins(
        decade.trace,
        carrier=decade.carrier,
        decade_hz=decade.offset_hz,
        bandwidth_hz=decade.resolution_bandwidth_hz,
        noise=NOISE,
        points_per_decade=points_per_decade,
    )[0]


@pytest.mark.parametrize(
    ("dip_dB", "bounded"),
    [
        # In the bottom division, above its edge: noise read.
        (1.0, False),
        # Held at the edge, within half a trace point's step.
        (TRACE_STEP_DB / 2, True),
        # A level below the edge, as a sentinel would be.
        (-900.0, True),
    ],
)
def test_a_floor_with_one_trace_point_pinned_at_the_edge_is_a_bound(
    run_path: Path, dip_dB: float, bounded: bool
) -> None:
    """Its trace in the bottom division, one of its trace points `dip_dB`
    above the display's bottom edge: a bound, the mean itself, if that one
    is pinned there."""
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    decade = run.measurement.decades[0]
    per_decade = run.settings.points_per_decade
    found = first_bin(decade, points_per_decade=per_decade)
    edge = decade.reference_level_dBm - hp_8560e.DISPLAY_RANGE_DB
    amplitudes = [edge + 5.0] * len(decade.trace.amplitudes)
    amplitudes[found.averaged[0]] = edge + dip_dB
    plain = [edge + 5.0] * len(amplitudes)
    for dipped, clipped in ((amplitudes, bounded), (plain, False)):
        trace = dataclasses.replace(decade.trace, amplitudes=tuple(dipped))
        first, *_ = noise_floor.reduce(
            decade, [trace], noise=NOISE, points_per_decade=per_decade
        )
        assert first.bounded is clipped
        mean = statistics.fmean(dipped[at] for at in found.averaged)
        correction = NOISE.correction_dB(decade.resolution_bandwidth_hz)
        assert first.floor_dBc_Hz == pytest.approx(
            mean + correction - decade.carrier.level_dBm
        )


def test_a_bin_that_is_all_the_runs_spurs_takes_its_floor_over_all_of_them(
    monkeypatch: pytest.MonkeyPatch, run_path: Path
) -> None:
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    decade = run.measurement.decades[0]
    every = set(range(len(decade.trace.amplitudes)))
    monkeypatch.setattr(phase_noise, "spur_points", lambda *args, **kwargs: every)
    per_decade = run.settings.points_per_decade
    found = first_bin(decade, points_per_decade=per_decade)
    assert not found.averaged
    level = -100.0
    trace = dataclasses.replace(
        decade.trace,
        amplitudes=tuple(level + at % 2 for at in range(len(every))),
    )
    first, *_ = noise_floor.reduce(
        decade, [trace], noise=NOISE, points_per_decade=per_decade
    )
    mean = statistics.fmean(trace.amplitudes[at] for at in found.members)
    correction = NOISE.correction_dB(decade.resolution_bandwidth_hz)
    assert first.floor_dBc_Hz == pytest.approx(
        mean + correction - decade.carrier.level_dBm
    )


def test_a_floor_not_of_the_runs_span_and_points_is_refused(run_path: Path) -> None:
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    decade = run.measurement.decades[0]
    trace = decade.traces[0]
    short = dataclasses.replace(trace, amplitudes=trace.amplitudes[:-1])
    moved = dataclasses.replace(trace, start_hz=trace.start_hz + 1)
    for wrong in (short, moved):
        with pytest.raises(ValueError, match="not the run's"):
            noise_floor.reduce(decade, [wrong], noise=NOISE, points_per_decade=20)


def test_a_sweep_time_of_0_s_is_left_to_the_analyzer(run_path: Path) -> None:
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    decade = run.measurement.decades[0]
    assert noise_floor.sweep(decade, 10).sweep_time_s == decade.sweep_time_s
    unset = dataclasses.replace(decade, sweep_time_s=0.0)
    assert noise_floor.sweep(unset, 10).sweep_time_s is None


def test_a_run_without_its_traces_is_refused(run_path: Path) -> None:
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    bare = dataclasses.replace(
        run, measurement=dataclasses.replace(run.measurement, decades=())
    )
    analyzer, resource = source(floor_source())
    with pytest.raises(ValueError, match="no decades' traces"):
        noise_floor.check(analyzer, bare)
    assert "IP;" not in resource.written


WHEN = datetime(2026, 12, 14, 20, 0, 0, tzinfo=UTC)
FLOOR = Floor(
    when=WHEN,
    identity="HP8560E,002,H03",
    serial_number=SERIAL,
    firmware="971024",
    run_file="run.json",
    run_when=WHEN - timedelta(hours=1),
    run_sha256="0123456789abcdef" * 4,
    points=(
        Point(
            offset_hz=1000.0,
            resolution_bandwidth_hz=100.0,
            floor_dBc_Hz=-120.5,
            bounded=False,
        ),
        Point(
            offset_hz=1122.0,
            resolution_bandwidth_hz=100.0,
            floor_dBc_Hz=-1.0 / 3,
            bounded=True,
        ),
    ),
)


def test_the_file_reads_back_the_same() -> None:
    text = noise_floor_file.as_json(FLOOR)
    assert noise_floor_file.parse(text) == FLOOR
    file = json.loads(text)
    assert file["run"] == {
        "file": "run.json",
        "date": "2026-12-14T19:00:00+00:00",
        "sha256": FLOOR.run_sha256,
    }
    assert file["format"] == noise_floor_file.FORMAT
    # A line a key but the points, a line a point, and the braces and
    # brackets.
    assert text.count("\n") == len(file) - 1 + len(FLOOR.points) + 4


def edited(change: Callable[[dict[str, Any]], object]) -> str:
    file = json.loads(noise_floor_file.as_json(FLOOR))
    change(file)
    return json.dumps(file)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (edited(lambda f: f["run"].pop("date")), "run lacks date"),
        (edited(lambda f: f["run"].update(date="noon")), "run: date: "),
        (edited(lambda f: f.update(date="noon")), "^date: "),
        (
            edited(lambda f: f.update(date="2026-12-14T20:00:00")),
            "^date: 2026-12-14T20:00:00 has no offset from UTC",
        ),
        (
            edited(lambda f: f["run"].update(date="2026-12-14T20:00:00")),
            "^run: date: 2026-12-14T20:00:00 has no offset from UTC",
        ),
        (
            edited(lambda f: f["run"].update(sha256="0123")),
            "'0123' is not a SHA-256 in hex",
        ),
        (edited(lambda f: f.update(points=[])), "a floor has a point"),
        (
            edited(lambda f: f["points"].reverse()),
            "a point at 1000.0 Hz after 1122.0 Hz: not by rising offset",
        ),
        (
            edited(lambda f: f["points"][0].update(bounded=1)),
            "point 1: bounded is not true or false",
        ),
        (
            edited(lambda f: f["points"][0].update(floor_dBc_Hz="low")),
            "point 1: floor_dBc_Hz is not a number",
        ),
        (edited(lambda f: f.update(version=2)), "version"),
    ],
)
def test_a_file_not_of_the_form_is_refused(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        noise_floor_file.parse(text)


def test_a_floor_with_two_points_of_one_offset_and_bandwidth_is_refused() -> None:
    first = FLOOR.points[0]
    with pytest.raises(ValueError, match="two points of one offset and bandwidth"):
        dataclasses.replace(FLOOR, points=(first, first))
    other = dataclasses.replace(first, resolution_bandwidth_hz=300.0)
    assert dataclasses.replace(FLOOR, points=(first, other)).points == (first, other)


def test_a_floor_is_stale_more_than_its_max_age_from_its_run() -> None:
    at_most = dataclasses.replace(FLOOR, when=FLOOR.run_when + phase_noise.MAX_AGE)
    assert not at_most.stale()
    over = dataclasses.replace(at_most, when=at_most.when + timedelta(seconds=1))
    assert over.stale()
    before = dataclasses.replace(FLOOR, when=FLOOR.run_when - timedelta(days=31))
    assert before.stale()


# How long after its run `floor_of()` has a floor measured: well within
# `phase_noise.MAX_AGE`.
FLOOR_AFTER_RUN = timedelta(hours=1)


def floor_of(
    run_path: Path,
    points: Sequence[phase_noise.Point],
    level_dBc_Hz: float,
    *,
    bounded: bool = False,
) -> Floor:
    """A floor of the run in a file at the points given, flat, measured
    `FLOOR_AFTER_RUN` after it: of any date the run has."""
    data = run_path.read_bytes()
    run_when = phase_noise_file.parse(data.decode("ascii")).when
    return dataclasses.replace(
        FLOOR,
        when=run_when + FLOOR_AFTER_RUN,
        run_when=run_when,
        run_sha256=hashlib.sha256(data).hexdigest(),
        points=tuple(
            Point(
                offset_hz=point.offset_hz,
                resolution_bandwidth_hz=point.resolution_bandwidth_hz,
                floor_dBc_Hz=level_dBc_Hz,
                bounded=bounded,
            )
            for point in points
        ),
    )


def test_flag_changes_only_the_analyzer_noise_and_its_flag(run_path: Path) -> None:
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    points = run.measurement.points
    # A floor at every point but the last, 10 dB below the first reading.
    level = points[0].noise_dBc_Hz
    assert level is not None
    floor = floor_of(run_path, points[:-1], level - 10.0)
    flagged, uncovered = noise_floor.flag(run, floor, NOISE)
    assert uncovered == [points[-1].offset_hz]
    after = flagged.measurement.points
    assert after[-1] == points[-1]
    carrier_hz = run.measurement.decades[0].carrier.frequency_hz
    for before, point in zip(points[:-1], after[:-1], strict=True):
        assert dataclasses.replace(
            point,
            analyzer_dBc_Hz=before.analyzer_dBc_Hz,
            flags=before.flags - {Flag.ANALYZER_NOISE},
        ) == dataclasses.replace(before, flags=before.flags - {Flag.ANALYZER_NOISE})
        sideband = NOISE.sideband_dBc_Hz(before.offset_hz, carrier_hz)
        own = max(level - 10.0, sideband if sideband is not None else -1e9)
        assert point.analyzer_dBc_Hz == pytest.approx(own)
        assert before.noise_dBc_Hz is not None
        assert (Flag.ANALYZER_NOISE in point.flags) is (
            before.noise_dBc_Hz - own < 10.0
        )
    # The first point is 10 dB above the floor: not flagged; the later,
    # lower, readings are.
    assert Flag.ANALYZER_NOISE not in after[0].flags
    assert Flag.ANALYZER_NOISE in after[-2].flags
    assert flagged.measurement.decades == run.measurement.decades


def test_a_bound_of_the_floor_marks_the_points_it_is_the_analyzers_noise_at(
    run_path: Path,
) -> None:
    """A bound of -60 dBc/Hz, above every specified sideband: each point is
    flagged against it and marked a bound; one of -300, below them, only
    where there is no sideband."""
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    every = run.measurement.points
    high = floor_of(run_path, every, -60.0, bounded=True)
    flagged, _ = noise_floor.flag(run, high, NOISE)
    bound = {Flag.ANALYZER_NOISE, Flag.ANALYZER_BOUND}
    assert all(bound <= p.flags for p in flagged.measurement.points)
    low = floor_of(run_path, every, -300.0, bounded=True)
    flagged, _ = noise_floor.flag(run, low, NOISE)
    carrier_hz = run.measurement.decades[0].carrier.frequency_hz
    for point in flagged.measurement.points:
        sideband = NOISE.sideband_dBc_Hz(point.offset_hz, carrier_hz)
        assert (Flag.ANALYZER_BOUND in point.flags) is (sideband is None)
    # Not a bound: not marked.
    flagged, _ = noise_floor.flag(run, floor_of(run_path, every, -60.0), NOISE)
    assert not any(Flag.ANALYZER_BOUND in p.flags for p in flagged.measurement.points)


def test_flag_takes_a_points_floor_by_its_offset_and_bandwidth() -> None:
    """A grid dense enough that a decade's last point is at the next's
    first offset: each of the two is flagged against its own floor."""
    run = flagged_run(NOISE, 2000)
    points = run.measurement.points
    shared = [
        (before, point)
        for before, point in zip(points, points[1:], strict=False)
        if before.offset_hz == point.offset_hz
    ]
    assert shared

    def level(point: phase_noise.Point) -> float:
        return -100.0 + 10.0 * math.log10(point.resolution_bandwidth_hz)

    floor = dataclasses.replace(
        FLOOR,
        run_when=run.when,
        points=tuple(
            Point(
                offset_hz=point.offset_hz,
                resolution_bandwidth_hz=point.resolution_bandwidth_hz,
                floor_dBc_Hz=level(point),
                bounded=False,
            )
            for point in points
        ),
    )
    flagged, uncovered = noise_floor.flag(run, floor, NOISE)
    assert not uncovered
    for before, point in shared:
        assert before.resolution_bandwidth_hz != point.resolution_bandwidth_hz
    for point, after in zip(points, flagged.measurement.points, strict=True):
        decade = phase_noise.decade_of_point(run.measurement, point)
        sideband = NOISE.sideband_dBc_Hz(point.offset_hz, decade.carrier.frequency_hz)
        own, _ = phase_noise.own_noise(sideband, level(point), bounded=False)
        assert after.analyzer_dBc_Hz == pytest.approx(own)


def plot_floor(
    monkeypatch: pytest.MonkeyPatch, run_path: Path, *options: str, times: int = 1
) -> list[Run]:
    """plot-phase-noise of a run, `times` over, with the options given, the
    runs it would draw."""
    drawn: list[Run] = []
    monkeypatch.setattr(
        phase_noise, "plot", lambda runs, path, *, noise, floor: drawn.extend(runs)
    )
    picture = run_path.with_suffix(".svg")
    runs = [str(run_path)] * times
    assert hp_8560e.main(["plot-phase-noise", *runs, str(picture), *options]) == 0
    return drawn


def write_floor(path: Path, floor: Floor) -> Path:
    path.write_text(noise_floor_file.as_json(floor), encoding="ascii")
    return path


def test_plot_flags_a_run_against_its_floor_and_warns_of_points_without(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    run_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    points = run.measurement.points
    floor = floor_of(run_path, points[1:], -60.0)
    floor_path = write_floor(tmp_path / "floor.json", floor)
    capsys.readouterr()
    (drawn,) = plot_floor(monkeypatch, run_path, "--floor", str(floor_path))
    err = capsys.readouterr().err
    assert (
        f"run.json: the analyzer's noise is the floor {floor_path} measured"
        f" {floor.when.isoformat(sep=' ')}\n"
    ) in err
    assert (
        f"warning: {floor_path}: no floor at 1 of the run's points, offsets"
        f" {points[0].offset_hz:g} to {points[0].offset_hz:g} Hz: the displayed"
        " noise specified is taken there\n"
    ) in err
    assert "days from its run's" not in err
    # The readings as saved; every point but the first flagged at -60.
    assert [p.noise_dBc_Hz for p in drawn.measurement.points] == [
        p.noise_dBc_Hz for p in points
    ]
    assert drawn.measurement.points[0] == points[0]
    assert all(
        Flag.ANALYZER_NOISE in p.flags and p.analyzer_dBc_Hz == pytest.approx(-60.0)
        for p in drawn.measurement.points[1:]
    )


def test_plot_warns_of_a_stale_floor_and_uses_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    run_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    floor = floor_of(run_path, run.measurement.points, -60.0)
    stale = dataclasses.replace(floor, when=run.when + timedelta(days=31))
    floor_path = write_floor(tmp_path / "floor.json", stale)
    capsys.readouterr()
    (drawn,) = plot_floor(monkeypatch, run_path, "--floor", str(floor_path))
    assert (
        f"warning: {floor_path}: measured {stale.when.isoformat(sep=' ')}, more"
        f" than 30 days from its run's {run.when.isoformat(sep=' ')}: used still\n"
    ) in capsys.readouterr().err
    assert all(Flag.ANALYZER_NOISE in p.flags for p in drawn.measurement.points)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"serial_number": OTHER_SERIAL}, f"of serial number 3632A00001, not {SERIAL}"),
        (
            {"run_sha256": "0" * 64},
            "of the run run.json, .*, not one of those plotted",
        ),
    ],
)
def test_plot_refuses_a_floor_of_another_analyzer_or_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    run_path: Path,
    change: dict[str, Any],
    message: str,
) -> None:
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    floor = dataclasses.replace(
        floor_of(run_path, run.measurement.points[:1], -60.0), **change
    )
    floor_path = write_floor(tmp_path / "floor.json", floor)
    with pytest.raises(ValueError, match=message):
        plot_floor(monkeypatch, run_path, "--floor", str(floor_path))


def test_plot_refuses_a_floor_of_the_run_before_its_file_was_edited(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, run_path: Path
) -> None:
    """Its file of the same name and date, its bytes another run's."""
    floor = floor_of(
        run_path,
        phase_noise_file.parse(run_path.read_text(encoding="ascii")).measurement.points,
        -60.0,
    )
    floor_path = write_floor(tmp_path / "floor.json", floor)
    run_path.write_text(run_path.read_text(encoding="ascii") + "\n", encoding="ascii")
    with pytest.raises(ValueError, match="not one of those plotted"):
        plot_floor(monkeypatch, run_path, "--floor", str(floor_path))


def test_plot_refuses_two_floors_of_a_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, run_path: Path
) -> None:
    points = phase_noise_file.parse(
        run_path.read_text(encoding="ascii")
    ).measurement.points
    first = write_floor(tmp_path / "first.json", floor_of(run_path, points, -60.0))
    second = write_floor(tmp_path / "second.json", floor_of(run_path, points, -70.0))
    with pytest.raises(
        ValueError, match=r"second\.json: of the run .*run\.json, as .*first\.json is"
    ):
        plot_floor(monkeypatch, run_path, "--floor", str(first), "--floor", str(second))


def test_a_run_plotted_twice_is_flagged_against_its_floor_each_time(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, run_path: Path
) -> None:
    points = phase_noise_file.parse(
        run_path.read_text(encoding="ascii")
    ).measurement.points
    floor_path = write_floor(tmp_path / "floor.json", floor_of(run_path, points, -60.0))
    drawn = plot_floor(monkeypatch, run_path, "--floor", str(floor_path), times=2)
    assert len(drawn) == 2
    for run in drawn:
        assert all(
            p.analyzer_dBc_Hz == pytest.approx(-60.0) for p in run.measurement.points
        )


def test_measured_floor_flags_the_plot_end_to_end(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, run_path: Path
) -> None:
    out = tmp_path / "floor.json"
    measure_floor(monkeypatch, run_path, out)
    (drawn,) = plot_floor(monkeypatch, run_path, "--floor", str(out))
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    for before, point in zip(
        run.measurement.points, drawn.measurement.points, strict=True
    ):
        assert point.noise_dBc_Hz == before.noise_dBc_Hz
        assert point.analyzer_dBc_Hz >= FLOOR_DBC_HZ - 0.01


def test_the_plots_analyzer_line_is_the_floor_and_marks_its_bounds(
    tmp_path: Path, run_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With --floor, the dotted line is the floor, -60 dBc/Hz, with a bound
    at every point but the first, which the floor has not: the displayed
    noise there."""
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    points = run.measurement.points
    floor = floor_of(run_path, points[1:], -60.0, bounded=True)
    floor_path = write_floor(tmp_path / "floor.json", floor)
    picture = tmp_path / "plot.svg"
    argv = ["plot-phase-noise", str(run_path), str(picture), "--floor"]
    assert hp_8560e.main([*argv, str(floor_path)]) == 0
    text = joined(picture)
    assert (
        f"the analyzer's floor measured (floor.json, {floor.when.isoformat(sep=' ')});"
        " where it has no point, its specified displayed noise, at 10 dB of"
        " attenuation"
    ) in text
    assert "the analyzer's floor a bound, at or below it: clipped" in text
    assert "the analyzer's specified displayed noise, at" not in text
    plotted = floor.plotted("floor.json")
    assert plotted.levels == {
        (p.offset_hz, p.resolution_bandwidth_hz): (-60.0, True) for p in points[1:]
    }
    # Without bounds, no mark of them.
    unbounded = write_floor(tmp_path / "plain.json", floor_of(run_path, points, -60.0))
    again = tmp_path / "again.svg"
    argv = ["plot-phase-noise", str(run_path), str(again), "--floor"]
    assert hp_8560e.main([*argv, str(unbounded)]) == 0
    assert "a bound, at or below it" not in again.read_text(encoding="utf-8")


def test_the_plots_limits_take_in_a_floor_below_the_analyzers_own_noise(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, run_path: Path
) -> None:
    """A floor far below the sidebands, which the analyzer's own noise is
    at: its line and bounds are on the plot still."""
    run = phase_noise_file.parse(run_path.read_text(encoding="ascii"))
    floor = floor_of(run_path, run.measurement.points, -300.0, bounded=True)
    limits: list[tuple[float, float]] = []
    set_ylim = matplotlib.axes.Axes.set_ylim

    def record(self: matplotlib.axes.Axes, *args: Any, **kwargs: Any) -> Any:
        # The plot's own call, the limits alone; matplotlib's have keywords.
        if not kwargs:
            limits.append(args)
        return set_ylim(self, *args, **kwargs)

    monkeypatch.setattr(matplotlib.axes.Axes, "set_ylim", record)
    flagged, _ = noise_floor.flag(run, floor, NOISE)
    assert min(p.analyzer_dBc_Hz for p in flagged.measurement.points) > -300.0
    phase_noise.plot(
        [flagged], tmp_path / "plot.svg", noise=NOISE, floor=floor.plotted("f.json")
    )
    [(low, _)] = limits
    assert low <= -300.0
