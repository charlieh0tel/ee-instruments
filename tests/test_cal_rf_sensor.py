import csv
import dataclasses
import datetime
import time
import tomllib
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import ClassVar, Self

import pytest
import pyvisa
from fake_hp_436a import FakeMeter
from fake_hp_e4418b import FakeE4418B
from fake_scpi import FakeManager, FakeResource, like_a_function_generator
from fake_signal_generator import FakeGenerator

from ee_instruments import cal_rf_sensor, csv_comments, hp_436a
from ee_instruments.cal_rf_sensor import (
    COLUMNS,
    Asked,
    Point,
    Step,
    _asked,
    _ByHand,
    _Driven,
    _measure_point,
    _measure_steps,
    _plan,
    _plan_by_hand,
    _row_writer,
    _run_record,
)
from ee_instruments.config import Config
from ee_instruments.function_generator_source import (
    HP33120ASource,
    Keysight33500BSource,
)
from ee_instruments.hp_436a import (
    HP436A,
    Code,
    InvalidReading,
    ModeOutput,
    Status,
)
from ee_instruments.hp_33120a import HP33120A
from ee_instruments.keysight_33500b import Keysight33500B
from ee_instruments.power_meter import NoReading
from ee_instruments.rf_sensor import (
    NEAR_MINIMUM_DB,
    CalPoint,
    SensorInfo,
    load_sensor,
    toml_text,
)
from ee_instruments.rs_smb100a import RhodeSchwarzSMB100A

SENSORS = Path(__file__).parent.parent / "rf_sensors" / "sensors"


MEASUREMENTS = Path(__file__).parent.parent / "rf_sensors" / "runs"


def test_a_run_record_is_toml() -> None:
    sensor = load_sensor(SENSORS / "8484A_SN2237A11252.toml")
    record = _run_record(
        datetime.datetime(2026, 12, 24, 17, 14, 4, tzinfo=datetime.UTC),
        sensor,
        "8484A_SN2237A11252",
        "rssmb100a",
        "hp436a",
        Asked([-55.0, -45.0, -20.0], [50e6, 1e9]),
        [step(-55.0, [50e6, 1e9]), step(-45.0, [1e9])],
        -30.15,
        'a "note"',
    )
    parsed = tomllib.loads(toml_text(record))
    assert parsed == record
    assert parsed["levels_dBm"] == [-55.0, -45.0]
    assert parsed["asked_levels_dBm"] == [-55.0, -45.0, -20.0]
    assert parsed["asked_frequencies_hz"] == [50e6, 1e9]
    assert parsed["revision"] == "abc1234"
    assert parsed["date"] == "2026-12-24T17:14:04+00:00"
    assert parsed["expected_reference_dBm"] == pytest.approx(-30.132, abs=1e-3)
    assert parsed["reference_pad_dB"] == 30


def test_main_runs_the_sensor_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The arguments of each run() call.
    calls: list[tuple[SensorInfo, str, str, str, Path, Config]] = []
    asked: list[tuple[Sequence[float] | None, Sequence[float] | None]] = []

    def run(
        sensor: SensorInfo,
        name: str,
        siggen: str,
        notes: str,
        out_dir: Path,
        *,
        levels_dBm: Sequence[float] | None,
        frequencies_hz: Sequence[float] | None,
        by_hand: bool,
        read_reference: bool,
        meter: str,
        settings: Config,
    ) -> int:
        assert meter == "hp436a"
        assert read_reference
        assert not by_hand
        asked.append((levels_dBm, frequencies_hz))
        calls.append((sensor, name, siggen, notes, out_dir, settings))
        return 0

    monkeypatch.setattr(cal_rf_sensor, "run", run)
    path = SENSORS / "8482A_SN2652A12432.toml"
    config_path = tmp_path / "instruments.toml"
    config_path.write_text('[hp_436a]\nresource = "GPIB0::13::INSTR"\n')
    argv = ["--sensor", str(path), "--siggen", "rssmb100a", "--notes", "direct"]
    assert cal_rf_sensor.main([*argv, "--config", str(config_path)]) == 0
    sensor, name, siggen, notes, out_dir, settings = calls[0]
    assert out_dir.parts[-2:] == ("rf_sensors", "runs")
    assert settings.resource(hp_436a.CONFIG_SECTION) == "GPIB0::13::INSTR"
    assert (sensor.model, name, siggen, notes) == (
        "8482A",
        "8482A_SN2652A12432",
        "rssmb100a",
        "direct",
    )
    lists = ["--levels", "-20,-10", "--frequencies", "100k,1.5G"]
    assert cal_rf_sensor.main([*argv, *lists, "--config", str(config_path)]) == 0
    assert asked == [(None, None), ((-20.0, -10.0), (100e3, 1.5e9))]


@pytest.mark.parametrize(
    "path", sorted(MEASUREMENTS.glob("*.toml")), ids=lambda p: p.stem
)
def test_every_run_record_names_a_sensor_file(path: Path) -> None:
    with path.open("rb") as file:
        record = tomllib.load(file)
    assert (SENSORS / f"{record['sensor']}.toml").exists()
    assert path.with_suffix(".csv").exists()


class Meter(HP436A):
    """An HP436A, never opened, whose settled reading is `outcome`: dBm, or
    the error reading it raises."""

    def __init__(self, outcome: float | Exception) -> None:
        self.outcome = outcome

    def read_with_settling_dBm(self, *, timeout_s: float = 100.0) -> float:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def test_a_point_is_its_settled_reading(capsys: pytest.CaptureFixture[str]) -> None:
    assert _measure_point(Meter(-10.02), -10.0, 50e6) == -10.02
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutError(), "did not settle"),
        (
            InvalidReading(
                "meter",
                Status.DB_UNDER_RANGE,
                ModeOutput.DBM,
                ModeOutput.DBM,
            ),
            "DB_UNDER_RANGE",
        ),
    ],
)
def test_a_point_not_settled_or_not_valid_is_skipped_and_logged(
    error: Exception, reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _measure_point(Meter(error), -55.0, 18e9) is None
    err = capsys.readouterr().err
    assert "skipped -55.0 dBm at 18000000000.0 Hz" in err
    assert reason in err


class RunMeter(FakeMeter):
    readings: ClassVar[list[float | Exception]] = []
    settings: ClassVar[list[Code]] = []


def a_sensor(**changes: object) -> SensorInfo:
    """Levels of -20 and 0 dBm, and label points at 50 MHz and 1 GHz."""
    sensor = SensorInfo(
        model="8482A",
        serial="1",
        min_dBm=-40.0,
        max_dBm=20.0,
        cal_points=[CalPoint(50e6, 100.0, 0.01), CalPoint(1e9, 97.0, 0.02)],
        ref_cf_percent=100.0,
        levels_dBm=[-20.0, 0.0],
    )
    return dataclasses.replace(sensor, **changes)  # type: ignore[arg-type]


@pytest.mark.parametrize("levels", [[0.0, 20.5], [-40.1], [float("nan")]])
def test_a_level_outside_the_sensors_range_is_refused(levels: list[float]) -> None:
    with pytest.raises(ValueError, match="outside the sensor's -40 to 20 dBm"):
        _asked(a_sensor(levels_dBm=levels), None, None)
    with pytest.raises(ValueError, match="outside the sensor's -40 to 20 dBm"):
        _asked(a_sensor(), levels, None)
    assert _asked(a_sensor(), [-40.0, 20.0], None).levels_dBm == [-40.0, 20.0]


@pytest.mark.parametrize("hz", [49e6, 1.1e9, float("nan")])
def test_a_frequency_outside_the_label_is_refused(hz: float) -> None:
    with pytest.raises(ValueError, match="outside the label's 50 to 1000 MHz"):
        _asked(a_sensor(), None, [100e6, hz])


def test_what_is_asked_is_by_default_the_sensor_files() -> None:
    assert _asked(a_sensor(), None, None) == ([-20.0, 0.0], [50e6, 1e9])


def test_what_is_asked_rises_once_each() -> None:
    asked = _asked(a_sensor(), [0.0, -10.0, 0.0], [1e9, 525e6, 1e9])
    assert asked == ([-10.0, 0.0], [525e6, 1e9])


def test_power_ref_above_the_sensors_maximum_is_refused() -> None:
    low = {"min_dBm": -65.0, "max_dBm": -20.0, "levels_dBm": [-25.0]}
    with pytest.raises(ValueError, match="POWER REF through 0 dB, 0 dBm, is above"):
        _asked(a_sensor(**low), None, None)
    _asked(a_sensor(**low, reference_pad_dB=30.0), None, None)


def step(level_dBm: float, frequencies_hz: list[float]) -> Step:
    return [Point(hz, level_dBm) for hz in frequencies_hz]


def plan(sensor: SensorInfo, generator: FakeGenerator) -> list[Step]:
    """The steps of a run at the sensor file's levels and points."""
    return _plan(_asked(sensor, None, None), generator)


def test_main_refuses_such_a_level_before_anything_is_opened(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run(*args: object) -> int:
        raise AssertionError("run() was called")

    monkeypatch.setattr(cal_rf_sensor, "run", run)
    monkeypatch.setattr(
        cal_rf_sensor, "load_sensor", lambda path: a_sensor(levels_dBm=[25.0])
    )
    with pytest.raises(SystemExit):
        cal_rf_sensor.main(["--sensor", "sensor.toml", "--siggen", "rssmb100a"])
    assert "[25.0] dBm are outside the sensor's" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("option", "message"),
    [
        ("--levels=-20,21", "[21.0] dBm are outside the sensor's"),
        ("--frequencies=50M,2G", "2000 MHz is outside the label's"),
        ("--frequencies=50MHz", "at most one SI prefix"),
        ("--levels=0,", "argument --levels: invalid numbers value: '0,'"),
    ],
)
def test_main_refuses_what_it_is_asked_before_anything_is_opened(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    option: str,
    message: str,
) -> None:
    def run(*args: object) -> int:
        raise AssertionError("run() was called")

    monkeypatch.setattr(cal_rf_sensor, "run", run)
    monkeypatch.setattr(cal_rf_sensor, "load_sensor", lambda path: a_sensor())
    with pytest.raises(SystemExit):
        cal_rf_sensor.main(["--sensor", "s.toml", "--siggen", "rssmb100a", option])
    assert message in " ".join(capsys.readouterr().err.split())


def test_a_plan_leaves_out_what_the_generator_cannot_make_and_sends_nothing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    generator = FakeGenerator()
    sensor = a_sensor(
        levels_dBm=[-20.0, 15.0],
        cal_points=[CalPoint(50e6, 100.0, 0.01), CalPoint(18e9, 90.0, 0.1)],
    )
    assert plan(sensor, generator) == [step(-20.0, [50e6])]
    assert generator.calls == []
    out = capsys.readouterr().out
    assert (
        "left out: 15.0 dBm, which the generator does not make:"
        " power 15.0 dBm not from -100.0 to 10.0" in out
    )
    assert "18000000000.0 Hz is out of the generator's range" in out


class LowTopGenerator(FakeGenerator):
    """Specified to 0 dBm above 500 MHz."""

    @classmethod
    def max_power_dBm(cls, frequency_hz: float) -> float:
        return 0.0 if frequency_hz > 500e6 else super().max_power_dBm(frequency_hz)


def test_a_plan_leaves_out_a_level_above_the_specified_maximum_at_that_point_only(
    capsys: pytest.CaptureFixture[str],
) -> None:
    steps = plan(a_sensor(levels_dBm=[-20.0, 5.0]), LowTopGenerator())
    assert steps == [step(-20.0, [50e6, 1e9]), step(5.0, [50e6])]
    assert capsys.readouterr().out == (
        "left out: 5.0 dBm at 1000000000.0 Hz:"
        " power 5.0 dBm above the 0.0 dBm specified at 1000000000.0 Hz\n"
    )


def test_the_smb100a_makes_10_dBm_where_it_is_specified_for_it() -> None:
    sensor = load_sensor(SENSORS / "8482A_SN2652A12432.toml")
    # Never opened: a plan sends nothing.
    generator = RhodeSchwarzSMB100A.at("GPIB0::28::INSTR")
    steps = _plan(_asked(sensor, None, None), generator)
    assert [points[0].level_dBm for points in steps] == [-20.0, -10.0, 0.0, 10.0]
    assert len(steps[2]) == len(sensor.cal_points)
    assert steps[3][0].hz == 30e6
    assert len(steps[3]) == 7


@pytest.mark.parametrize(
    ("source", "levels"),
    [
        (
            HP33120ASource(HP33120A(FakeManager(FakeResource()), "")),
            [-20.0, -10.0, 0.0, 10.0],
        ),
        (
            Keysight33500BSource(Keysight33500B(FakeManager(FakeResource()), "")),
            [-30.0, -20.0, -10.0, 0.0, 10.0],
        ),
    ],
)
def test_the_function_generators_make_the_8482as_points_to_10_mhz(
    source: HP33120ASource | Keysight33500BSource, levels: list[float]
) -> None:
    sensor = load_sensor(SENSORS / "8482A_SN2652A12432.toml")
    # Never opened: a plan sends nothing.
    steps = _plan(_asked(sensor, [-30.0, *sensor.levels_dBm], None), source)
    assert steps == [step(level, [0.1e6, 0.3e6, 1e6, 3e6, 10e6]) for level in levels]
    # The sensor's lowest is above the generators'.
    with pytest.raises(ValueError, match="outside the label's 0.1 to 4200 MHz"):
        _asked(sensor, None, [99e3])


def test_a_function_generator_makes_none_of_an_8484as_points() -> None:
    sensor = load_sensor(SENSORS / "8484A_SN2237A11252.toml")
    source = HP33120ASource(HP33120A(FakeManager(FakeResource()), ""))
    with pytest.raises(ValueError, match="nothing to measure"):
        _plan(_asked(sensor, None, None), source)


def test_a_33120a_is_held_off_after_a_run_is_interrupted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, site_settings: Config
) -> None:
    resource = FakeResource(echo=like_a_function_generator)
    source = HP33120ASource(HP33120A(FakeManager(resource), "GPIB0::10::INSTR"))
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: object())
    monkeypatch.setattr(cal_rf_sensor, "cw_source", lambda name, settings: source)
    monkeypatch.setattr(hp_436a, "HP436A", RunMeter)

    def interrupted(meter: RunMeter) -> float:
        raise KeyboardInterrupt

    monkeypatch.setattr(RunMeter, "read_with_settling_dBm", interrupted)
    with pytest.raises(KeyboardInterrupt):
        cal_rf_sensor.run(
            a_sensor(cal_points=[CalPoint(10e6, 100.0, 0.01)]),
            "sensor",
            "hp33120a",
            "",
            tmp_path,
            read_reference=False,
            settings=site_settings,
        )
    applied = [w for w in resource.written if w.startswith(("APPL", "BM:STAT"))]
    held = ["APPL:SINusoid 1000.0,0.05,0.0", "BM:STAT ON"]
    # Preset, off, the zero, the point, off.
    assert applied == [*held * 3, "APPL:SINusoid 10000000.0,-20.0,0.0", *held]
    assert resource.closed


class Watched(LowTopGenerator):
    """Raises if what it is set to is ever above what it is specified for."""

    def __init__(self) -> None:
        super().__init__()
        self.frequency_hz, self.power_dBm = 1e9, -30.0

    def _set_frequency(self, frequency_hz: float) -> None:
        super()._set_frequency(frequency_hz)
        self.frequency_hz = frequency_hz
        self.check_power_at(power_dBm=self.power_dBm, frequency_hz=frequency_hz)

    def _set_power(self, power_dBm: float) -> None:
        super()._set_power(power_dBm)
        self.power_dBm = power_dBm
        self.check_power_at(power_dBm=power_dBm, frequency_hz=self.frequency_hz)


def test_stepping_never_sets_a_level_above_the_specified_maximum(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    generator, sensor = Watched(), a_sensor()
    # As asked, the level falls: the steps rise all the same.
    asked = _asked(sensor, [5.0, 0.0, -20.0], [1e9, 100e6, 50e6])
    steps = _plan(asked, generator)
    RunMeter.readings = [0.0] * 8
    rows: list[dict[str, float]] = []
    meter: HP436A = RunMeter(None, "")  # type: ignore[assignment]
    _measure_steps(_Driven(generator), meter, sensor, steps, rows.append, Counter())
    assert [(row["power_level_dBm"], row["hz"]) for row in rows] == [
        *((-20.0, hz) for hz in (50e6, 100e6, 1e9)),
        *((0.0, hz) for hz in (50e6, 100e6, 1e9)),
        *((5.0, hz) for hz in (50e6, 100e6)),
    ]
    # Between label points the cal factor is linear between theirs.
    assert rows[1]["cf"] == pytest.approx(100 - 3 * 50 / 950)


@pytest.mark.parametrize(
    "changes",
    [{"levels_dBm": [15.0]}, {"cal_points": [CalPoint(18e9, 90.0, 0.1)]}],
)
def test_a_plan_with_nothing_the_generator_can_make_is_refused(
    changes: dict[str, object],
) -> None:
    with pytest.raises(ValueError, match="nothing to measure"):
        plan(a_sensor(**changes), FakeGenerator())


class NoReset(FakeGenerator):
    def reset(self) -> None:
        super().reset()
        raise TimeoutError("generator")


def test_a_generator_whose_reset_fails_has_its_output_turned_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, site_settings: Config
) -> None:
    generator = NoReset()
    monkeypatch.setattr(cal_rf_sensor, "cw_source", lambda name, settings: generator)
    with pytest.raises(TimeoutError):
        cal_rf_sensor.run(
            a_sensor(), "sensor", "rssmb100a", "", tmp_path, settings=site_settings
        )
    assert generator.calls == [("open",), ("reset",), ("output", False), ("close",)]


def test_a_row_is_in_the_file_as_soon_as_it_is_written(tmp_path: Path) -> None:
    path = tmp_path / "run.csv"
    with path.open("w", newline="") as file:
        write = _row_writer(file)
        assert path.read_text() == csv_comments.revision() + ",".join(COLUMNS) + "\n"
        write(dict(zip(COLUMNS, (50e6, 99.3, -5.0, -4.99, -4.9594), strict=True)))
        assert path.read_text().splitlines()[2] == "50000000.0,99.3,-5.0,-4.99,-4.9594"


def test_each_level_is_zeroed_with_the_output_off_then_read_at_each_point(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    generator, sensor = FakeGenerator(), a_sensor()
    RunMeter.readings = [-20.0, -20.2, 0.0, TimeoutError()]
    rows: list[dict[str, float]] = []
    meter: HP436A = RunMeter(None, "")  # type: ignore[assignment]
    steps = plan(sensor, generator)
    _measure_steps(_Driven(generator), meter, sensor, steps, rows.append, Counter())
    assert generator.calls == [
        ("output", False),
        ("frequency", 50e6),
        ("power", -20.0),
        ("output", True),
        ("frequency", 1e9),
        ("output", False),
        ("frequency", 50e6),
        ("power", 0.0),
        ("output", True),
        ("frequency", 1e9),
    ]
    # The point that did not settle has no row.
    assert [(row["power_level_dBm"], row["hz"]) for row in rows] == [
        (-20.0, 50e6),
        (-20.0, 1e9),
        (0.0, 50e6),
    ]
    assert rows[1]["corrected_measured_dBm"] == pytest.approx(-20.2 + 0.1323, abs=1e-3)


def test_a_run_that_fails_keeps_its_settings_and_the_readings_taken(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, site_settings: Config
) -> None:
    generator = FakeGenerator()
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: object())
    monkeypatch.setattr(cal_rf_sensor, "cw_source", lambda name, settings: generator)
    monkeypatch.setattr(hp_436a, "HP436A", RunMeter)
    # POWER REF, two points, then the meter stops answering.
    RunMeter.readings = [0.01, -20.0, -20.2, NoReading("meter")]
    with pytest.raises(NoReading):
        cal_rf_sensor.run(
            a_sensor(),
            "8482A_SN1",
            "hp8663a",
            "direct",
            tmp_path,
            settings=site_settings,
        )
    (record_path,) = tmp_path.glob("*.toml")
    with record_path.open("rb") as file:
        record = tomllib.load(file)
    assert record["reference_read"] is True
    assert record["zeros"] == [1, 1]
    assert record["reference_dBm"] == 0.01
    assert record["sensor"] == "8482A_SN1"
    assert record["levels_dBm"] == [-20.0, 0.0]
    with record_path.with_suffix(".csv").open() as file:
        rows = list(csv.DictReader(csv_comments.uncommented(file)))
    assert [(row["power_level_dBm"], row["hz"]) for row in rows] == [
        ("-20.0", "50000000.0"),
        ("-20.0", "1000000000.0"),
    ]
    assert generator.calls[-2:] == [("output", False), ("close",)]


@pytest.mark.parametrize("suffix", [".toml", ".csv"])
def test_a_run_of_the_same_second_is_not_written_over_and_nothing_is_opened(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, suffix: str
) -> None:
    def generator(name: str, settings: Config) -> None:
        raise AssertionError("the generator was opened")

    class Then(datetime.datetime):
        @classmethod
        def now(cls, tz: datetime.tzinfo | None = None) -> Self:
            return cls(2026, 12, 14, 23, 59, 59, tzinfo=datetime.UTC)

    monkeypatch.setattr(cal_rf_sensor, "cw_source", generator)
    monkeypatch.setattr(datetime, "datetime", Then)
    sensor = a_sensor()
    started = f"{Then.now().astimezone():%Y%m%dT%H%M%S}"
    there = tmp_path / f"sensor_8482A_SN1_hp8663a_{started}{suffix}"
    there.write_text("before")
    with pytest.raises(FileExistsError, match="not written over"):
        cal_rf_sensor.run(
            sensor,
            "8482A_SN1",
            "hp8663a",
            "direct",
            tmp_path,
            settings=Config.load(),
        )
    assert there.read_text() == "before"


def test_main_without_a_generator_runs_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run(*args: object) -> int:
        raise AssertionError("run() was called")

    monkeypatch.setattr(cal_rf_sensor, "run", run)
    with pytest.raises(SystemExit):
        cal_rf_sensor.main(["--sensor", str(SENSORS / "8482A_SN2652A12432.toml")])
    assert "--siggen" in capsys.readouterr().err


def test_a_run_records_the_levels_it_sets_not_those_left_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, site_settings: Config
) -> None:
    generator = FakeGenerator()
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: object())
    monkeypatch.setattr(cal_rf_sensor, "cw_source", lambda name, settings: generator)
    monkeypatch.setattr(hp_436a, "HP436A", RunMeter)
    # POWER REF, then two points at the one level the generator makes.
    RunMeter.readings = [0.01, -20.0, -20.2]
    sensor = a_sensor(levels_dBm=[-20.0, 15.0])
    assert sensor.max_dBm >= 15.0 > FakeGenerator.POWER_RANGE_DBM[1]
    cal_rf_sensor.run(
        sensor, "8482A_SN1", "hp8663a", "direct", tmp_path, settings=site_settings
    )
    (record_path,) = tmp_path.glob("*.toml")
    with record_path.open("rb") as file:
        record = tomllib.load(file)
    assert record["levels_dBm"] == [-20.0]
    assert record["asked_levels_dBm"] == [-20.0, 15.0]
    assert record["asked_frequencies_hz"] == [50e6, 1e9]
    assert [call[1] for call in generator.calls if call[0] == "power"] == [-20.0]


class Stepped(FakeGenerator):
    """A generator whose level command carries tenths of a dB."""

    POWER_STEP_DB = 0.1


def test_a_plan_leaves_out_a_level_between_the_generators_steps(
    capsys: pytest.CaptureFixture[str],
) -> None:
    sensor = a_sensor(levels_dBm=[-20.0, -0.25, 0.3])
    assert [points[0].level_dBm for points in plan(sensor, Stepped())] == [-20.0, 0.3]
    assert (
        "left out: -0.25 dBm, which the generator does not make:"
        " power -0.25 dBm not a multiple of 0.1 dB" in capsys.readouterr().out
    )
    assert len(plan(sensor, FakeGenerator())) == 3


class SteppedLowTop(LowTopGenerator):
    POWER_STEP_DB = 0.1


def test_a_plan_checks_the_steps_and_the_specified_maximum_together() -> None:
    sensor = a_sensor(levels_dBm=[-20.0, -0.25, 0.3, -0.3])
    assert plan(sensor, SteppedLowTop()) == [
        step(-20.0, [50e6, 1e9]),
        step(-0.3, [50e6, 1e9]),
        step(0.3, [50e6]),
    ]


def test_a_run_on_an_e4418b_switches_power_ref_itself_and_names_the_meter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, site_settings: Config
) -> None:
    generator, prompts = FakeGenerator(), list[str]()
    # POWER REF, then two points at one level, each read twice to settle.
    resource = FakeE4418B("0.01", "0.01", "-20", "-20", "-20.2", "-20.2")
    # A sensor table on: read at 100% all the same, and it is on after.
    resource._write('SENS1:CORR:CSET1:SEL "HP8482A"')
    resource._write("SENS1:CORR:CSET1:STAT ON")
    manager = FakeManager(resource)

    def prompted(prompt: str) -> str:
        prompts.append(prompt)
        return ""

    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr("builtins.input", prompted)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    monkeypatch.setattr(cal_rf_sensor, "cw_source", lambda name, settings: generator)
    cal_rf_sensor.run(
        a_sensor(levels_dBm=[-20.0]),
        "8482A_SN1",
        "hp8663a",
        "direct",
        tmp_path,
        meter="hpe4418b",
        settings=site_settings,
    )
    assert prompts == [
        "Sensor on POWER REF; press Enter to zero and read it.",
        "Sensor on the generator; press Enter to measure.",
    ]
    of_note = ("OUTP:ROSC", "CAL1:ZERO", "READ1?")
    assert [m for m in resource.written if m.startswith(of_note)] == [
        "OUTP:ROSC OFF",
        "CAL1:ZERO:AUTO ONCE",
        "OUTP:ROSC ON",
        *["READ1?"] * 2,
        "OUTP:ROSC OFF",
        "CAL1:ZERO:AUTO ONCE",
        *["READ1?"] * 4,
    ]
    first, *_, last = [
        m
        for m in resource.written
        if m.endswith("CFAC 100.0")
        or m.startswith("SENS1:CORR:CSET1:STAT O")
        or m == "READ1?"
    ][1:]
    assert (first, last) == ("SENS1:CORR:CFAC 100.0", "SENS1:CORR:CSET1:STAT ON")
    assert resource.answers["SENS1:CORR:CFAC?"] == "97.5"
    (record_path,) = tmp_path.glob("*.toml")
    with record_path.open("rb") as file:
        assert tomllib.load(file)["meter"] == "hpe4418b"


def test_a_run_without_the_reference_asks_nothing_and_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, site_settings: Config
) -> None:
    def prompted(prompt: str) -> str:
        raise AssertionError(prompt)

    # Two points at one level, each read twice to settle, and no POWER REF.
    resource = FakeE4418B("-20", "-20", "-20.2", "-20.2")
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr("builtins.input", prompted)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda b: FakeManager(resource))
    monkeypatch.setattr(
        cal_rf_sensor, "cw_source", lambda name, settings: FakeGenerator()
    )
    monkeypatch.setattr(cal_rf_sensor, "load_sensor", lambda path: a_sensor())
    monkeypatch.setattr(Config, "load", lambda path: site_settings)
    argv = ["--sensor", "8482A_SN1.toml", "--siggen", "hp8663a", "--levels", "-20"]
    more = ["--no-reference", "--meter-model", "hpe4418b", "--out-dir", str(tmp_path)]
    assert cal_rf_sensor.main([*argv, *more]) == 0
    assert not [m for m in resource.written if m.startswith("OUTP:ROSC")]
    # The level is zeroed all the same.
    assert "CAL1:ZERO:AUTO ONCE" in resource.written
    (record_path,) = tmp_path.glob("*.toml")
    with record_path.open("rb") as file:
        record = tomllib.load(file)
    assert record["reference_read"] is False
    assert "reference_dBm" not in record
    assert record["expected_reference_dBm"] == 0.0
    assert len(record_path.with_suffix(".csv").read_text().splitlines()) == 4


def test_a_plan_by_hand_has_a_step_for_each_of_the_fewer() -> None:
    assert _plan_by_hand(Asked([-20.0, 0.0], [50e6, 100e6, 1e9])) == [
        step(-20.0, [50e6, 100e6, 1e9]),
        step(0.0, [50e6, 100e6, 1e9]),
    ]
    assert _plan_by_hand(Asked([-20.0, -10.0, 0.0], [50e6, 1e9])) == [
        [Point(50e6, -20.0), Point(50e6, -10.0), Point(50e6, 0.0)],
        [Point(1e9, -20.0), Point(1e9, -10.0), Point(1e9, 0.0)],
    ]
    assert len(_plan_by_hand(Asked([-20.0, 0.0], [50e6, 1e9]))) == 2


@pytest.fixture
def by_hand(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, site_settings: Config
) -> Path:
    """Where the files of a run by hand go, read by an E4418B; no generator
    is there to open."""

    def generator(name: str, settings: Config) -> None:
        raise AssertionError("a generator was opened")

    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr(cal_rf_sensor, "cw_source", generator)
    monkeypatch.setattr(cal_rf_sensor, "load_sensor", lambda path: a_sensor())
    monkeypatch.setattr(Config, "load", lambda path: site_settings)
    return tmp_path


def run_by_hand(out_dir: Path, *more: str) -> int:
    argv = ["--sensor", "8482A_SN1.toml", "--siggen", "manual", "--no-reference"]
    meter = ["--meter-model", "hpe4418b", "--out-dir", str(out_dir)]
    return cal_rf_sensor.main([*argv, "--siggen-name", "my-gen", *meter, *more])


def test_a_run_by_hand_asks_for_each_point_and_the_output_off_before_each_zero(
    by_hand: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Three points, each read twice to settle.
    resource = FakeE4418B("-20", "-20", "0.1", "0.1", "-0.2", "-0.2")
    # What the meter was sent before each prompt.
    prompts: list[tuple[str, int]] = []
    # Zero; read; an answer that is none, then skip; zero; read; read.
    answers = iter(["", "", "x", "S ", "", "", ""])

    def prompted(prompt: str) -> str:
        zeros = resource.written.count("CAL1:ZERO:AUTO ONCE")
        prompts.append((prompt, zeros))
        return next(answers)

    monkeypatch.setattr("builtins.input", prompted)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda b: FakeManager(resource))
    assert run_by_hand(by_hand) == 0
    off = "Generator's output off; press Enter to zero."
    enter = ", output on; press Enter to read, s to skip: "
    assert prompts == [
        (off, 0),
        (f"Set 50 MHz, -20 dBm{enter}", 1),
        (f"Set 1000 MHz, -20 dBm{enter}", 1),
        (f"Set 1000 MHz, -20 dBm{enter}", 1),
        (off, 1),
        (f"Set 50 MHz, 0 dBm{enter}", 2),
        (f"Set 1000 MHz, 0 dBm{enter}", 2),
    ]
    said = capsys.readouterr()
    assert "skipped 1000 MHz, -20 dBm: as told" in said.err
    assert said.out.rstrip().endswith("Turn the generator's output off.")
    (record_path,) = by_hand.glob("sensor_8482A_SN1_my-gen_*.toml")
    with record_path.open("rb") as file:
        record = tomllib.load(file)
    assert record["generator"] == "my-gen"
    assert record["levels_dBm"] == [-20.0, 0.0]
    with record_path.with_suffix(".csv").open() as lines:
        rows = list(csv.DictReader(csv_comments.uncommented(lines)))
    assert [(row["power_level_dBm"], row["hz"]) for row in rows] == [
        ("-20.0", "50000000.0"),
        ("0.0", "50000000.0"),
        ("0.0", "1000000000.0"),
    ]


def test_a_run_by_hand_interrupted_asks_for_the_output_off(
    by_hand: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answers = iter([""])

    def prompted(prompt: str) -> str:
        for answer in answers:
            return answer
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", prompted)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda b: FakeManager(FakeE4418B()))
    with pytest.raises(KeyboardInterrupt):
        run_by_hand(by_hand)
    assert "Turn the generator's output off." in capsys.readouterr().out


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--siggen", "manual"], "--siggen manual and --siggen-name go together"),
        (["--siggen", "hp8663a", "--siggen-name", "x"], "go together"),
        (["--siggen", "manual", "--siggen-name", "a_b"], "not letters, digits and"),
        (["--siggen", "manual", "--siggen-name", "../x"], "not letters, digits and"),
        (["--siggen", "manual", "--siggen-name", ""], "not letters, digits and"),
    ],
)
def test_a_generator_by_hand_and_its_name_go_together(
    argv: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        cal_rf_sensor.main(["--sensor", "sensor.toml", *argv])
    assert message in capsys.readouterr().err


def measured(
    monkeypatch: pytest.MonkeyPatch, generator: FakeGenerator, sensor: SensorInfo
) -> Counter[float]:
    """The zeros of a run at the sensor file's levels and points."""
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    steps = plan(sensor, generator)
    points = sum(len(each) for each in steps)
    RunMeter.readings = [0.0 for _ in range(points)]
    rows: list[dict[str, float]] = []
    zeros: Counter[float] = Counter()
    meter = RunMeter(None, "")
    _measure_steps(_Driven(generator), meter, sensor, steps, rows.append, zeros)
    assert len(rows) == points
    return zeros


def test_near_the_sensors_minimum_it_zeroes_before_each_point(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generator = FakeGenerator()
    # The margin itself is near; a tenth above it is not.
    level = a_sensor().min_dBm + NEAR_MINIMUM_DB
    zeros = measured(monkeypatch, generator, a_sensor(levels_dBm=[level, level + 0.1]))
    assert zeros == {level: 2, level + 0.1: 1}
    # The output off, the next frequency set, and then the level.
    assert generator.calls == [
        ("output", False),
        ("frequency", 50e6),
        ("power", level),
        ("output", True),
        ("output", False),
        ("frequency", 1e9),
        ("power", level),
        ("output", True),
        ("output", False),
        ("frequency", 50e6),
        ("power", level + 0.1),
        ("output", True),
        ("frequency", 1e9),
    ]


def test_zeroing_within_a_level_never_sets_one_above_the_specified_maximum(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sensor = a_sensor(min_dBm=0.0, levels_dBm=[0.0, 5.0])
    assert measured(monkeypatch, Watched(), sensor) == {0.0: 2, 5.0: 1}


@pytest.mark.parametrize(
    ("name", "near"),
    [
        ("8481H_SN2703A09730", [-5.0, 0.0]),
        ("8482A_SN2652A12432", [-20.0]),
        ("8484A_SN2237A11252", [-55.0]),
    ],
)
def test_the_sensors_levels_near_their_minimum(
    monkeypatch: pytest.MonkeyPatch, name: str, near: list[float]
) -> None:
    sensor = load_sensor(SENSORS / f"{name}.toml")
    zeros = measured(monkeypatch, FakeGenerator(), sensor)
    assert [level for level, count in sorted(zeros.items()) if count > 1] == near


def test_by_hand_the_output_is_asked_off_and_on_again_for_each_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prompts: list[str] = []

    def prompted(prompt: str) -> str:
        prompts.append(prompt.partition(";")[0])
        return ""

    monkeypatch.setattr("builtins.input", prompted)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    RunMeter.readings = [0.0, 0.0]
    steps = [step(-35.0, [50e6, 1e9])]
    meter = RunMeter(None, "")
    _measure_steps(_ByHand(), meter, a_sensor(), steps, lambda row: None, Counter())
    assert prompts == [
        "Generator's output off",
        "Set 50 MHz, -35 dBm, output on",
        "Generator's output off",
        "Set 1000 MHz, -35 dBm, output on",
    ]
