import csv
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fake_bjt import Circuit, FakeMeter, FakeSmu, FakeSupply

from ee_instruments import bjt
from ee_instruments.bjt_bench import Reading
from ee_instruments.bjt_data import (
    Run,
    Sample,
    hfe_at,
    latest,
    load,
    match,
    ranked,
    samples,
    write,
)
from ee_instruments.bjt_profile import Kind, Tolerances, load_profile, profile_path
from ee_instruments.hp_34401a import HP34401A
from ee_instruments.keysight_b2901a import KeysightB2901A
from ee_instruments.siglent_spd1000x import SiglentSPD1000X

STARTED = datetime(2026, 12, 27, 12, tzinfo=UTC)
TOLERANCES = Tolerances()


def reading(ib_a: float, ic_a: float, *, limited: bool = False) -> Reading:
    return Reading(
        time=STARTED,
        ib_set_a=ib_a,
        ib_a=ib_a,
        vce_set_v=5.0,
        ic_set_a=None,
        vce_v=5.0,
        ic_a=ic_a,
        limited=limited,
    )


def forced(ic_a: float, vce_v: float, *, limited: bool = False) -> Reading:
    return replace(
        reading(ic_a / 10, ic_a, limited=limited),
        vce_set_v=None,
        ic_set_a=ic_a,
        vce_v=vce_v,
    )


def run(
    sample: str,
    readings: Sequence[Reading],
    *,
    test: Kind = Kind.HFE,
    part: str = "T1",
    minutes: int = 0,
) -> Run:
    return Run(
        part=part,
        sample=sample,
        test=test,
        started=STARTED + timedelta(minutes=minutes),
        readings=list(readings),
        notes={"profile": "power", "ratings": "IC 8 A: a: b"},
    )


def device(sample: str, hfe: float | None, vce_v: float | None = 0.2) -> Sample:
    return Sample(part="T1", sample=sample, hfe={1.0: hfe}, vce_sat_v={2.0: vce_v})


def test_hfe_is_interpolated_on_logarithmic_axes() -> None:
    readings = [reading(1e-3, 0.1), reading(0.1, 2.5)]
    assert hfe_at(readings, 0.1) == pytest.approx(100)
    assert hfe_at(readings, 2.5) == pytest.approx(25)
    # Halfway in log IC, the geometric mean.
    assert hfe_at(readings, 0.5) == pytest.approx(50)


def test_hfe_is_not_extrapolated_nor_taken_at_the_clamp() -> None:
    readings = [
        reading(1e-3, 0.1),
        reading(0.01, 1.0),
        reading(0.05, 2.5, limited=True),
    ]
    assert hfe_at(readings, 0.05) is None
    assert hfe_at(readings, 2.0) is None
    assert hfe_at([], 1.0) is None


def test_a_run_reads_back_as_it_was_written(tmp_path: Path) -> None:
    written = run("A1", [reading(1e-3, 0.1), forced(1.0, 0.25), forced(2.0, 2.0)])
    path = write(written, tmp_path)
    assert path.name == "T1_A1_hfe_20261227T120000.csv"
    found = load(path)
    assert found.readings == written.readings
    assert (found.part, found.sample, found.test) == ("T1", "A1", Kind.HFE)
    assert found.started == STARTED
    assert found.notes["ratings"] == "IC 8 A: a: b"
    with pytest.raises(FileExistsError):
        write(written, tmp_path)


def test_a_file_that_is_not_a_run_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "other.csv"
    path.write_text("a,b\n1,2\n")
    with pytest.raises(ValueError, match="not a bjt file: lacks 'part'"):
        load(path)
    path = write(run("A1", [reading(1e-3, 0.1)]), tmp_path)
    path.write_text(path.read_text().replace("0.001", "x"))
    with pytest.raises(ValueError, match="not a bjt file"):
        load(path)


def test_the_latest_run_of_a_test_is_the_devices() -> None:
    old, new = run("A1", [reading(1e-3, 0.1)]), run("A1", [], minutes=5)
    assert latest([new, old]) == [new]


def test_a_sample_has_its_results_at_the_profiles_points() -> None:
    profile = load_profile(profile_path("power"))
    swept = run("A1", [reading(2e-3, 0.1), reading(0.02, 1.0)])
    dropped = run(
        "A1",
        [forced(1.0, 0.25), forced(2.0, 2.0, limited=True)],
        test=Kind.SATURATION,
    )
    [found] = samples([swept, dropped], profile)
    assert found.hfe[0.5] == pytest.approx(50)
    assert found.hfe[2.0] is None
    assert found.vce_sat_v == {1.0: 0.25, 2.0: None}


def test_pairs_within_the_tolerances_match_the_nearest_first() -> None:
    found = [device("A", 50), device("B", 54), device("C", 51), device("D", 80)]
    pairs = match(found, TOLERANCES)
    names = [(each.first.sample, each.second.sample) for each in pairs]
    assert names[:3] == [("A", "C"), ("B", "C"), ("A", "B")]
    assert [not each.reasons for each in pairs] == [True] * 3 + [False] * 3
    assert "hFE" in pairs[-1].reasons[0]


def test_a_pair_apart_in_vce_sat_does_not_match() -> None:
    [pair] = match([device("A", 50, 0.2), device("B", 50, 0.35)], TOLERANCES)
    assert pair.reasons == ("VCE(sat) 0.150 V apart",)


@pytest.mark.parametrize(
    ("first", "second", "reason"),
    [
        (device("A", 50), device("B", None), "only one has hFE at 1 A"),
        (device("A", 50, None), device("B", 50), "only one has VCE(sat) at 2 A"),
        (device("A", None, None), device("B", None, None), "no point in common"),
    ],
)
def test_a_point_that_only_one_has_is_no_match(
    first: Sample, second: Sample, reason: str
) -> None:
    [pair] = match([first, second], TOLERANCES)
    assert reason in pair.reasons


def test_devices_of_different_parts_are_not_paired() -> None:
    other = replace(device("B", 50), part="T2")
    assert match([device("A", 50), other], TOLERANCES) == []


def test_devices_are_ranked_by_hfe_within_their_part() -> None:
    found = [device("A", 50), device("B", None), device("C", 60)]
    assert [each.sample for each in ranked(found)] == ["C", "A", "B"]


@pytest.fixture
def circuit(monkeypatch: pytest.MonkeyPatch) -> Circuit:
    """The command's instruments, a simulated circuit's; each opened once."""
    made = Circuit()
    monkeypatch.setattr("time.sleep", made.sleep)
    monkeypatch.setattr("time.monotonic", lambda: made.now)
    monkeypatch.setattr(KeysightB2901A, "at", lambda resource: FakeSmu(made))
    monkeypatch.setattr(HP34401A, "at", lambda resource: FakeMeter(made))
    monkeypatch.setattr(SiglentSPD1000X, "at", lambda resource: FakeSupply(made))
    return made


def measure(out: Path, sample: str, *more: str) -> int:
    return bjt.main(
        [
            *("measure", "--part", "2N6308", "--sample", sample),
            *("--profile", "power", "--out", str(out)),
            *("--smu", "A::", "--meter", "B::", "--supply-resource", "C::"),
            *more,
        ]
    )


def test_devices_are_measured_then_reported(
    circuit: Circuit, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for sample, hfe in (("A1", 40.0), ("A2", 41.0), ("A3", 60.0)):
        circuit.hfe = hfe
        assert measure(tmp_path / "runs", sample) == 0
    files = sorted((tmp_path / "runs").glob("*.csv"))
    assert len(files) == 9
    assert load(files[0]).notes["base supply"].endswith("CH1")
    capsys.readouterr()
    out = tmp_path / "report"
    argv = ["report", *map(str, files), "--profile", "power", "--out", str(out)]
    assert bjt.main(argv) == 0
    assert "match" in capsys.readouterr().out
    with (out / bjt.SUMMARY).open(newline="") as file:
        rows = list(csv.reader(file))
    assert rows[0][:3] == ["part", "sample", "hFE@0.1A"]
    assert [row[1] for row in rows[1:]] == ["A3", "A2", "A1"]
    # As the simulated device has it at 1 A: 40 / (1 + 40 IB / 5).
    assert float(rows[3][5]) == pytest.approx(40 * (1 - 1 / 5), rel=0.01)
    with (out / bjt.MATCHING).open(newline="") as file:
        pairs = list(csv.reader(file))
    assert [row[-1] == "match" for row in pairs[1:]] == [True, False, False]
    assert {path.name for path in out.glob("*.png")} == {
        "2N6308_hfe.png",
        "2N6308_ic_ib.png",
        "2N6308_curves.png",
    }


def test_what_a_test_cut_short_has_read_is_kept(
    circuit: Circuit, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    smu = FakeSmu(circuit)
    smu.fails = (12, KeyboardInterrupt())
    monkeypatch.setattr(KeysightB2901A, "at", lambda resource: smu)
    with pytest.raises(KeyboardInterrupt):
        measure(tmp_path, "A1")
    [path] = tmp_path.glob("*.csv")
    assert load(path).readings
    assert not circuit.supply_on
    assert not smu.on


def test_without_a_meter_none_is_opened_and_the_file_says_so(
    circuit: Circuit, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def opened(resource: str) -> None:
        raise AssertionError(resource)

    monkeypatch.setattr(HP34401A, "at", opened)
    assert measure(tmp_path, "A1", "--no-meter", "--test", "hfe") == 0
    [path] = tmp_path.glob("*.csv")
    assert "IB is computed" in load(path).notes["base meter"]
    assert "off by 0.002 A" in load(path).notes["base meter"]


def test_only_the_tests_named_are_run(circuit: Circuit, tmp_path: Path) -> None:
    assert measure(tmp_path, "A1", "--test", "saturation") == 0
    [path] = tmp_path.glob("*.csv")
    assert load(path).test is Kind.SATURATION


def test_a_resistor_that_will_not_do_is_refused_with_nothing_opened(
    circuit: Circuit, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="needs"):
        measure(tmp_path, "A1", "--resistor", "200")
    assert circuit.log == []


@pytest.mark.parametrize("sample", ["", "a/b", "a_b"])
def test_a_sample_that_would_not_do_in_a_files_name_is_refused(
    circuit: Circuit, tmp_path: Path, sample: str
) -> None:
    with pytest.raises(ValueError, match="want letters"):
        measure(tmp_path, sample)
    assert circuit.log == []


def test_a_supply_of_several_channels_needs_one_named(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="--channel"):
        measure(tmp_path, "A1", "--supply", "hp_e3631a")


def test_a_plan_prints_the_limits_and_opens_nothing(
    circuit: Circuit, capsys: pytest.CaptureFixture[str]
) -> None:
    assert bjt.main(["plan", "--part", "NTE53", "--profile", "power"]) == 0
    out = capsys.readouterr().out
    assert "IC 7.5 A, IB 1.5 A, VCE 100 V, pulse power 43.75 W, duty 0.01" in out
    assert circuit.log == []
