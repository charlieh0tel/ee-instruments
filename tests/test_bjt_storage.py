import csv
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import pyvisa
from fake_bjt_storage import RISE_S, Circuit, FakeGenerator, FakeScope, FakeSupply

from ee_instruments import bjt, csv_comments
from ee_instruments.bjt_profile import (
    Device,
    Polarity,
    StorageTest,
    device,
    limits,
    load_profile,
    profile_path,
)
from ee_instruments.bjt_storage import (
    COLLECTOR,
    DRIVE,
    OPEN_TRIES,
    Record,
    StorageBench,
    StorageTimes,
    connected,
    levels,
    storage_times,
)
from ee_instruments.keysight_33500b import Keysight33500B
from ee_instruments.keysight_mso import KeysightMSO
from ee_instruments.sampled import Waveform
from ee_instruments.siglent_spd1000x import SiglentSPD1000X

PROFILE = load_profile(profile_path("power"))
assert PROFILE.storage is not None
TEST: StorageTest = PROFILE.storage
PART = device("NTE53")
OFF = [("supply", False), ("drive 2", False), ("drive 1", False)]


@pytest.fixture
def circuit(monkeypatch: pytest.MonkeyPatch) -> Circuit:
    made = Circuit()
    monkeypatch.setattr("time.sleep", made.sleep)
    return made


def bench(
    circuit: Circuit,
    *,
    scope: FakeScope | None = None,
    test: StorageTest = TEST,
    part: Device = PART,
) -> StorageBench:
    return StorageBench(
        supply=FakeSupply(circuit),
        generator=FakeGenerator(circuit),
        scope=scope or FakeScope(circuit),
        device=part,
        limits=limits(part, PROFILE),
        test=test,
    )


def measured(record: Record) -> StorageTimes:
    return storage_times(record, load_ohm=TEST.load_ohm)


@pytest.mark.parametrize(
    ("ic_a", "supply_v", "high_v", "low_v"),
    [(1.0, 8.29, 3.5, -1.9), (2.0, 16.43, 6.1, -4.5)],
)
def test_the_levels_are_those_of_the_bench(
    ic_a: float, supply_v: float, high_v: float, low_v: float
) -> None:
    found = levels(TEST, ic_a=ic_a)
    assert (found.supply_v, found.high_v, found.low_v) == (supply_v, high_v, low_v)


def test_the_storage_time_is_from_the_drives_fall_to_the_collectors_rise(
    circuit: Circuit,
) -> None:
    with bench(circuit) as made:
        records = list(made.records())
    assert [each.levels.ic_a for each in records] == [1, 1, 2, 2]
    for record in records:
        found, ic_a = measured(record), record.levels.ic_a
        assert found.ic_a == pytest.approx(ic_a, rel=0.02)
        assert found.ib_on_a == pytest.approx(ic_a / 10, rel=0.05)
        assert found.ib_off_a == pytest.approx(-ic_a / 10, rel=0.01)
        wanted_s = circuit.storage_s + 0.1 * RISE_S
        assert found.storage_s == pytest.approx(wanted_s, abs=30e-9)
        assert found.rise_s == pytest.approx(0.8 * RISE_S, abs=20e-9)
        assert found.peak_v == pytest.approx(2 * record.levels.supply_v, rel=0.1)
        assert found.vbe_v == pytest.approx(0.8, abs=0.01)


def test_the_supply_is_on_first_and_off_first(circuit: Circuit) -> None:
    with bench(circuit) as made:
        assert circuit.log == OFF
        circuit.log.clear()
        made.record(ic_a=1.0)
        on = [("supply", True), ("drive 1", True), ("drive 2", True)]
        assert circuit.log == [("phases", True), *on, *OFF]


@pytest.mark.parametrize("raised", [KeyboardInterrupt(), RuntimeError("lost")])
def test_everything_is_off_after_a_failure(
    circuit: Circuit, raised: BaseException
) -> None:
    scope = FakeScope(circuit)
    scope.fails = raised
    with pytest.raises(type(raised)), bench(circuit, scope=scope) as made:
        made.record(ic_a=1.0)
    assert circuit.off()


def test_the_drive_goes_off_though_the_supply_fails_to(
    circuit: Circuit, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(self: FakeSupply, on: bool, *, channel: str | None) -> None:
        if not on:
            raise RuntimeError("no answer")
        circuit.supply_on = on

    made = bench(circuit)
    monkeypatch.setattr(FakeSupply, "_set_output", refuse)
    with pytest.raises(RuntimeError, match="no answer"):
        made.record(ic_a=1.0)
    assert circuit.outputs == {1: False, 2: False}


def test_good_leads_pass_at_a_low_voltage(circuit: Circuit) -> None:
    scope = FakeScope(circuit)
    with bench(circuit, scope=scope) as made:
        found = made.check_leads()
    assert found.fault() is None
    assert circuit.supply_v == 2.0
    assert scope.counts == [None]
    assert scope.trigger is not None
    assert scope.trigger.channel == DRIVE


@pytest.mark.parametrize(
    ("fault", "message"),
    [
        ("collector_open", "no supply voltage at the collector"),
        ("base_open", "the base draws no current"),
        ("drive_open", "no pulse at channel 1"),
        ("swapped", "base and emitter swapped"),
        ("shorted", "collector shorted to emitter"),
    ],
)
def test_a_lead_off_or_a_short_is_named(
    circuit: Circuit, fault: str, message: str
) -> None:
    setattr(circuit, fault, True)
    with bench(circuit) as made, pytest.raises(RuntimeError, match=message):
        made.check_leads()
    assert circuit.off()


def test_a_short_is_found_before_the_base_is_driven(circuit: Circuit) -> None:
    circuit.shorted = True
    with bench(circuit) as made, pytest.raises(RuntimeError, match="shorted"):
        made.record(ic_a=1.0)
    assert ("drive 1", True) not in circuit.log


def test_no_pulse_at_the_collector_is_an_error(circuit: Circuit) -> None:
    circuit.collector_open = True
    with bench(circuit) as made, pytest.raises(RuntimeError, match="no pulse at the c"):
        made.record(ic_a=1.0)
    assert circuit.off()


def test_the_trigger_is_the_collectors_fall_and_the_record_averaged(
    circuit: Circuit,
) -> None:
    scope = FakeScope(circuit)
    with bench(circuit, scope=scope) as made:
        made.record(ic_a=2.0)
    assert scope.trigger is not None
    assert scope.trigger.channel == COLLECTOR
    assert scope.trigger.level_v == pytest.approx(16.43 / 2)
    assert scope.counts == [64]
    # The screen as on the bench: the collector's to 70 V.
    assert scope.channels[COLLECTOR].scale_v == 10
    assert scope.channels[COLLECTOR].offset_v == 30
    assert scope.channels[DRIVE].scale_v == 1


def test_an_ic_whose_peak_would_pass_vceo_is_not_run(circuit: Circuit) -> None:
    # 8.29 V x 3.9 at 1 A: 65 V at 2 A.
    circuit.peak = 3.9
    made = bench(circuit)
    found: list[float] = []
    made.device = replace(PART, vceo_v=50)
    with made, pytest.raises(RuntimeError, match="not run at IC 2 A"):
        found.extend(record.levels.ic_a for record in made.records())
    assert found == [1, 1]


def test_an_ic_after_a_peak_off_the_screen_is_not_run(circuit: Circuit) -> None:
    circuit.peak = 20
    found: list[Record] = []
    with (
        bench(circuit) as made,
        pytest.raises(RuntimeError, match="2 A: the collector's peak was off"),
    ):
        found.extend(made.records())
    assert [each.levels.ic_a for each in found] == [1, 1]
    # The rest of the record is good.
    assert measured(found[0]).peak_v == np.inf
    assert measured(found[0]).ic_a == pytest.approx(1, rel=0.02)


def test_a_rise_that_is_clipped_is_an_error(circuit: Circuit) -> None:
    with bench(circuit) as made:
        record = made.record(ic_a=1.0)
    collector = record.collector.copy()
    collector[record.times > TEST.width_s + circuit.storage_s] = np.inf
    with pytest.raises(RuntimeError, match="rise by 10%: clipped"):
        measured(replace(record, collector=collector))


def test_a_record_with_a_hole_is_an_error(
    circuit: Circuit, monkeypatch: pytest.MonkeyPatch
) -> None:
    def holed(self: FakeScope, channel: int) -> Waveform:
        return Waveform(np.zeros(3), np.array([0.0, np.nan, 0.0]))

    monkeypatch.setattr(FakeScope, "waveform", holed)
    with (
        bench(circuit) as made,
        pytest.raises(RuntimeError, match="channel 1: 1 samples not acquired"),
    ):
        made.check_leads()


@pytest.mark.parametrize(
    ("test", "vebo_v", "message"),
    [
        (replace(TEST, ic_points_a=(1.0, 9.0)), None, "at IC 9 A IC is 9 A"),
        (replace(TEST, beta=1.0), 100.0, "IB is 2 A"),
        (replace(TEST, load_ohm=60.0), None, "the supply is 120 V"),
        (TEST, 4.0, "the base, reversed, is 4.5 V, above 4 V"),
        (replace(TEST, beta=8.0), None, "the base, reversed, is 5.8 V, above 5 V"),
        (replace(TEST, rate_hz=1000.0), None, "the duty is 0.05"),
        (replace(TEST, load_ohm=20.0), None, "voltage"),
        (replace(TEST, beta=4.0), 100.0, "amplitude|peaks beyond"),
    ],
)
def test_a_test_beyond_the_ratings_or_the_instruments_is_refused(
    circuit: Circuit, test: StorageTest, vebo_v: float | None, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        bench(circuit, test=test, part=replace(PART, vebo_v=vebo_v))
    assert circuit.log == []


def test_a_pnp_device_is_refused(circuit: Circuit) -> None:
    with pytest.raises(ValueError, match="NPN only"):
        bench(circuit, part=replace(PART, polarity=Polarity.PNP))


def test_a_collector_that_stays_down_is_an_error(circuit: Circuit) -> None:
    circuit.storage_s = 100e-6
    with bench(circuit) as made:
        record = made.record(ic_a=1.0)
    with pytest.raises(RuntimeError, match="rise by 10%: not in the record"):
        measured(record)


class Refusing(FakeSupply):
    """Refuses the connection so many times, with an error."""

    def __init__(self, circuit: Circuit, *, times: int, code: int) -> None:
        super().__init__(circuit)
        self.left, self.code, self.tries = times, code, 0

    def __enter__(self) -> "Refusing":
        self.tries += 1
        if self.left:
            self.left -= 1
            raise pyvisa.errors.VisaIOError(self.code)
        return self


REFUSED = int(pyvisa.constants.StatusCode.error_resource_not_found)
TIMEOUT = int(pyvisa.constants.StatusCode.error_timeout)


def test_a_refused_connection_is_tried_again(circuit: Circuit) -> None:
    supply = Refusing(circuit, times=OPEN_TRIES - 1, code=REFUSED)
    with connected(supply) as opened:
        assert opened is supply
    assert supply.tries == OPEN_TRIES


@pytest.mark.parametrize(("code", "tries"), [(REFUSED, OPEN_TRIES), (TIMEOUT, 1)])
def test_another_error_or_a_lasting_refusal_is_raised(
    circuit: Circuit, code: int, tries: int
) -> None:
    supply = Refusing(circuit, times=99, code=code)
    with pytest.raises(pyvisa.errors.VisaIOError), connected(supply):
        pass
    assert supply.tries == tries


def test_a_failure_once_connected_is_not_tried_again(circuit: Circuit) -> None:
    supply = Refusing(circuit, times=0, code=REFUSED)
    with pytest.raises(pyvisa.errors.VisaIOError), connected(supply):
        raise pyvisa.errors.VisaIOError(REFUSED)
    assert supply.tries == 1


@pytest.fixture
def command(circuit: Circuit, monkeypatch: pytest.MonkeyPatch) -> Circuit:
    """The command's instruments, the simulated circuit's."""
    monkeypatch.setattr(SiglentSPD1000X, "at", lambda resource: FakeSupply(circuit))
    monkeypatch.setattr(Keysight33500B, "at", lambda resource: FakeGenerator(circuit))
    monkeypatch.setattr(KeysightMSO, "at", lambda resource: FakeScope(circuit))
    return circuit


def run(out: Path, *more: str) -> int:
    return bjt.main(
        [
            *("storage", "--part", "NTE53", "--sample", "2", "--profile", "power"),
            *("--out", str(out), "--supply-resource", "A::", "--generator", "B::"),
            *("--scope", "C::", *more),
        ]
    )


def test_the_command_writes_the_times_and_each_record(
    command: Circuit, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(tmp_path) == 0
    [path] = tmp_path.glob("NTE53_2_storage_*.csv")
    lines = path.read_text().splitlines()
    assert "# test: storage" in lines
    assert "# load_ohm: 8.14" in lines
    rows = list(csv.DictReader(csv_comments.uncommented(lines)))
    assert [float(row["ic_set_a"]) for row in rows] == [1, 1, 2, 2]
    assert float(rows[0]["storage_s"]) == pytest.approx(4.05e-6, abs=30e-9)
    with np.load(tmp_path / rows[2]["waveforms"]) as saved:
        assert float(saved["high_v"]) == 6.1
        assert saved["times_s"].shape == saved["collector_v"].shape
    assert len(list(tmp_path.glob("*.npz"))) == 4
    assert command.off()
    assert "leads checked" in capsys.readouterr().err


def test_a_run_cut_short_keeps_what_it_has(
    command: Circuit, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    whole = StorageBench.record

    def record(self: StorageBench, *, ic_a: float) -> Record:
        if ic_a > 1:
            raise KeyboardInterrupt
        return whole(self, ic_a=ic_a)

    monkeypatch.setattr(StorageBench, "record", record)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path)
    [path] = tmp_path.glob("*.csv")
    lines = path.read_text().splitlines()
    assert len(list(csv.DictReader(csv_comments.uncommented(lines)))) == 2


def test_a_failed_lead_check_measures_nothing(command: Circuit, tmp_path: Path) -> None:
    command.collector_open = True
    with pytest.raises(RuntimeError, match="no supply voltage at the collector"):
        run(tmp_path)
    assert list(tmp_path.iterdir()) == []
    assert command.supply_v == 2.0


def test_the_load_given_sets_the_supply(command: Circuit, tmp_path: Path) -> None:
    assert run(tmp_path, "--load", "10") == 0
    assert command.supply_v == 20.15


def test_a_profile_without_a_storage_test_is_refused(
    command: Circuit, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="no storage"):
        run(tmp_path, "--profile", "small_signal")


def test_the_report_passes_over_storage_times(
    command: Circuit, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(tmp_path) == 0
    files = [str(path) for path in tmp_path.glob("*.csv")]
    out = str(tmp_path / "report")
    assert bjt.main(["report", *files, "--profile", "power", "--out", out]) == 0
    assert "storage times, not reported" in capsys.readouterr().err
