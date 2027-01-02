import csv
import signal
import struct
from pathlib import Path
from typing import Any

import pytest
from fake_peak_dca75 import (
    MT2_OHM,
    TRANSISTOR,
    FakeDca75,
    FakeDiode,
    FakePart,
    transistor,
)

from ee_instruments import csv_comments, peak_dca75, peak_dca75_curves
from ee_instruments.peak_dca75 import Command, GateStatus, PeakDca75
from ee_instruments.peak_dca75_curves import (
    CURVES,
    config_of,
    diode,
    hfe_ic,
    hfe_vce,
    ic_ib,
    ic_vbe,
    ic_vce,
    main,
    spread,
)
from ee_instruments.peak_dca75_results import Config, DeviceClass, DiodeType, decode

CURVE = {curve.name: curve for curve in CURVES}
# A silicon diode, its anode red and its cathode blue.
DIODE = (
    bytes([0x85, 2, DeviceClass.DIODE, 1, 1 << 4, DiodeType.JUNCTION, 6])
    + struct.pack("<7f", 0.6, 5, 0, 0, 0, 0, 0)
).ljust(64, b"\0")
CONFIGS = [Config.N_12G, Config.N_2G1, Config.P_21G, Config.P_G12]


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("SETTLE_S", "RELEASE_S", "SHOT_POLL_S"):
        monkeypatch.setattr(peak_dca75_curves, name, 0.0)
    monkeypatch.setattr(peak_dca75, "TEST_POLL_S", 0.0)


def made_safe(fake: FakeDca75) -> bool:
    """Whether the last that was sent made the leads safe and gave the unit
    its own mode back."""
    return [frame[:3] for frame in fake.sent[-2:]] == [
        bytes([Command.LEADS_SAFE, 0, 0]),
        bytes([Command.MODE, 0, 0]),
    ]


@pytest.mark.parametrize("config", CONFIGS)
def test_ic_against_vce(config: Config) -> None:
    fake = FakePart(transistor(), config=config)
    points = ic_vce(
        PeakDca75(fake), config, ib_ma=[0.04, 0.16], supply_v=[0.0, 6.0, 12.0]
    )
    assert [(point.step, point.sweep) for point in points] == [
        (0.04, 0.0),
        (0.04, 6.0),
        (0.04, 12.0),
        (0.16, 0.0),
        (0.16, 6.0),
        (0.16, 12.0),
    ]
    last = points[-1]
    assert last.i2_ma == pytest.approx(8.0, abs=1e-3)
    assert last.v21 == pytest.approx(12.0 - 8.0 * MT2_OHM / 1000, abs=1e-3)
    assert last.ig_ma == pytest.approx(0.16, abs=1e-4)
    assert last.vg1 == pytest.approx(0.65, abs=1e-4)
    assert last.hfe is None
    assert made_safe(fake)
    # 470 kohm and 68 kohm: the largest with at most 10.2 V at the IB.
    connected = [frame for frame in fake.sent if frame[0] == Command.CONNECT]
    assert {frame[2] for frame in connected} == {config.as_n}


def test_the_gate_resistor_is_the_largest_the_base_current_allows() -> None:
    fake = FakePart(transistor(hfe=1))
    ic_vce(
        PeakDca75(fake), Config.P_21G, ib_ma=[0.0, 0.02, 0.04, 1.2, 10.0], supply_v=[6]
    )
    chosen = []
    for frame in fake.sent:
        if frame[0] == Command.GATE_RESISTOR:
            last = frame[2]
        elif frame[0] == Command.CONNECT:
            chosen.append(last)
    assert chosen == [4, 4, 3, 2, 1]


def test_a_trace_ends_before_the_current_limit(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakePart(transistor())
    points = ic_vce(
        PeakDca75(fake), Config.P_21G, ib_ma=[0.3, 0.1], supply_v=[2.0, 4.0, 11.0]
    )
    assert [(point.step, point.sweep) for point in points] == [
        (0.3, 2.0),
        (0.3, 4.0),
        (0.1, 2.0),
        (0.1, 4.0),
        (0.1, 11.0),
    ]
    assert "the trace at 0.3 ends at 11: IC is above 12 mA" in caplog.text


@pytest.mark.parametrize(
    "status", [GateStatus.TIMED_OUT, GateStatus.ACQUIRED | GateStatus.FAILED]
)
def test_a_base_current_not_reached_ends_its_trace(
    status: GateStatus, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakePart(transistor())
    fake.status = status
    assert ic_vce(PeakDca75(fake), Config.P_21G, ib_ma=[0.1], supply_v=[1]) == []
    assert "IB is not reached" in caplog.text
    # The gate drive off.
    assert bytes([Command.GATE_CURRENT, 0, 0]) in [frame[:3] for frame in fake.sent]
    assert made_safe(fake)


@pytest.mark.parametrize("config", CONFIGS)
def test_hfe_has_the_leakage_taken_off(config: Config) -> None:
    fake = FakePart(transistor(hfe=80, leak_ma=0.5), config=config)
    points = hfe_vce(PeakDca75(fake), config, ib_ma=[0.05], supply_v=[6.0, 12.0])
    assert [point.hfe for point in points] == [pytest.approx(80, rel=1e-3)] * 2
    assert points[0].i2_ma == pytest.approx(4.5, abs=1e-3)
    assert made_safe(fake)


@pytest.mark.parametrize("config", CONFIGS)
def test_vce_is_held_for_hfe_against_ic(config: Config) -> None:
    fake = FakePart(transistor(hfe=100), config=config)
    points = hfe_ic(PeakDca75(fake), config, vce_v=[2.0, 5.0], ib_ma=[0.01, 0.05, 0.1])
    assert len(points) == 6
    for point in points:
        assert point.v21 == pytest.approx(point.step, abs=0.005)
        assert point.i2_ma == pytest.approx(100 * point.sweep, rel=1e-3)
        assert point.hfe == pytest.approx(100, rel=1e-3)
    assert made_safe(fake)


def test_ic_against_ib_from_no_base_current() -> None:
    fake = FakePart(transistor(hfe=100))
    first, last = ic_ib(PeakDca75(fake), Config.P_21G, vce_v=[3.0], ib_ma=[0.0, 0.05])
    assert first.i2_ma == pytest.approx(0, abs=1e-6)
    assert first.hfe is None
    assert last.hfe == pytest.approx(100, rel=1e-3)


@pytest.mark.parametrize(
    "vce_v, ib_ma, why",
    [
        (10.0, 0.1, "VCE needs more than 12 V"),
        (2.0, 0.13, "IC is above 12 mA"),
    ],
)
def test_a_vce_that_cannot_be_held(
    vce_v: float, ib_ma: float, why: str, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakePart(transistor(hfe=100))
    points = ic_ib(PeakDca75(fake), Config.P_21G, vce_v=[vce_v], ib_ma=[0.01, ib_ma])
    assert [point.sweep for point in points] == [0.01]
    assert why in caplog.text
    assert made_safe(fake)


def test_a_vce_that_does_not_settle(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(peak_dca75_curves, "HELD_TRIES", 1)
    fake = FakePart(transistor(hfe=100))
    assert ic_ib(PeakDca75(fake), Config.P_21G, vce_v=[2.0], ib_ma=[0.05]) == []
    assert "VCE does not settle" in caplog.text


@pytest.mark.parametrize("config", CONFIGS)
def test_ic_against_vbe(config: Config) -> None:
    fake = FakePart(transistor(), config=config)
    points = ic_vbe(PeakDca75(fake), config, vce_v=[2.0], vbe_v=[0.0, 0.6, 0.64, 0.7])
    # 0.7 V is above 12 mA.
    assert [point.sweep for point in points] == [0.0, 0.6, 0.64]
    assert points[1].i2_ma == pytest.approx(1.0, rel=1e-3)
    assert points[2].i2_ma == pytest.approx(10 ** (0.04 / 0.06), rel=1e-3)
    assert points[1].v21 == pytest.approx(2.0, abs=0.003)
    # The servo's tries run out first: the point is kept, with its VCE.
    assert points[2].v21 == pytest.approx(2.0, abs=0.03)
    assert points[2].vg1 == pytest.approx(0.64, abs=1e-5)
    modes = [
        frame[2]
        for frame in fake.sent
        if frame[0] == Command.GATE_VOLTAGE and frame[2] in (1, 7, 8)
    ]
    assert modes[0] == 7 and set(modes[1:]) == {8}
    assert made_safe(fake)


def test_a_vbe_not_reached(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakePart(transistor())
    fake.shots_left = 1
    points = ic_vbe(PeakDca75(fake), Config.P_21G, vce_v=[2.0], vbe_v=[0.0, 0.1])
    assert len(points) == 1
    assert "VBE is not reached" in caplog.text


def test_a_reversed_collector_current_ends_the_trace(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakePart(transistor())
    unit = PeakDca75(fake)
    real = fake.convert

    def reversed_in_a_shot() -> None:
        real()
        if fake.drive is not None:
            fake.volts[9] = fake.volts[8] - 0.1 * fake.sign * -1

    fake.convert = reversed_in_a_shot  # type: ignore[method-assign]
    assert ic_vbe(unit, Config.P_21G, vce_v=[2.0], vbe_v=[0.5]) == []
    assert "IC is reversed" in caplog.text


@pytest.mark.parametrize(
    "config, drives",
    [(Config.N_1G2, [1, 2, 0]), (Config.N_G21, [2, 0, 1]), (Config.N_2G1, [0, 2, 1])],
)
def test_a_diode(
    config: Config, drives: list[int], caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakeDiode(result=DIODE)
    points = diode(PeakDca75(fake), config, supply_v=[0.0, 0.5, 6.0, 12.0])
    assert list(fake.drives) == drives
    # 12 V is above 12 mA.
    assert [point.sweep for point in points] == [0.0, 0.5, 6.0]
    assert points[1].i2_ma == pytest.approx(0, abs=1e-3)
    assert points[2].v21 == pytest.approx(0.6, abs=1e-5)
    assert points[2].i2_ma == pytest.approx(5.4 * 1000 / MT2_OHM, rel=1e-4)
    assert "IF is above 12 mA" in caplog.text
    assert made_safe(fake)


@pytest.mark.parametrize(
    "measure, values",
    [
        (ic_vce, {"ib_ma": [10.1], "supply_v": [1]}),
        (ic_vce, {"ib_ma": [1], "supply_v": [12.1]}),
        (hfe_vce, {"ib_ma": [0.003], "supply_v": [1]}),
        (hfe_vce, {"ib_ma": [1], "supply_v": [-0.1]}),
        (hfe_ic, {"vce_v": [10.1], "ib_ma": [1]}),
        (hfe_ic, {"vce_v": [1], "ib_ma": [0.0]}),
        (ic_ib, {"vce_v": [1], "ib_ma": [-0.1]}),
        (ic_vbe, {"vce_v": [12.1], "vbe_v": [1]}),
        (ic_vbe, {"vce_v": [1], "vbe_v": [-0.1]}),
        (diode, {"supply_v": [12.1]}),
    ],
)
def test_out_of_range_is_refused_with_nothing_driven(
    measure: Any, values: dict[str, list[float]]
) -> None:
    fake = FakePart(transistor())
    with pytest.raises(ValueError, match="not from"):
        measure(PeakDca75(fake), Config.P_21G, **values)
    assert Command.MODE not in fake.commands()


def test_ctrl_c_makes_the_leads_safe() -> None:
    fake = FakePart(transistor())
    unit = PeakDca75(fake)
    fake.failures[Command.GATE_CURRENT] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        ic_vce(unit, Config.P_21G, ib_ma=[0.1], supply_v=[1, 2])
    assert made_safe(fake)


def test_spread() -> None:
    assert spread((0, 12), 4) == [0, 4, 8, 12]
    assert spread((1, 2), 1) == [1]
    assert spread((3, 3), 5) == [3]


def with_floats(**changes: float) -> bytes:
    """TRANSISTOR with other floats, by their places."""
    frame = bytearray(TRANSISTOR)
    for name, value in changes.items():
        struct.pack_into("<f", frame, 5 + 4 * int(name.removeprefix("at")), value)
    return bytes(frame)


def test_the_default_ranges_are_by_the_test() -> None:
    found = decode(with_floats(at5=100))
    steps, sweep = CURVE["ic-vce"].ranges(found)
    assert steps == pytest.approx((0.02, 0.1))
    assert sweep == (0, 12)
    for name, least in (("hfe-ic", 0.004), ("ic-ib", 0.0)):
        steps, sweep = CURVE[name].ranges(found)
        assert steps == (2, 10)
        assert sweep == pytest.approx((least, 0.1))
    vbe = CURVE["ic-vbe"].ranges(found)[1]
    assert vbe == pytest.approx((0, 0.67266), abs=1e-5)
    # So high a gain that the least IB is the most; and none measured.
    for hfe in (30000, 0):
        steps, _ = CURVE["hfe-vce"].ranges(decode(with_floats(at5=hfe)))
        assert steps == (0.004, 0.004)
    # So low a one that 10 mA is the most IB.
    assert CURVE["ic-vce"].ranges(decode(with_floats(at5=0.5)))[0] == (2.0, 10.0)


def test_a_part_a_curve_is_not_for() -> None:
    with pytest.raises(ValueError, match="diode: not for this part: PNP silicon"):
        config_of(decode(TRANSISTOR), CURVE["diode"])
    pair = bytearray(DIODE)
    pair[3] = 2
    pair[35:37] = bytes([DiodeType.JUNCTION, 1])
    with pytest.raises(ValueError, match="for a single diode: 2 diode junctions"):
        config_of(decode(bytes(pair)), CURVE["diode"])
    assert config_of(decode(DIODE), CURVE["diode"]) is Config.N_G21


def opens(monkeypatch: pytest.MonkeyPatch, fake: FakeDca75) -> None:
    monkeypatch.setattr(peak_dca75, "_chosen", lambda *, serial: serial)
    monkeypatch.setattr(peak_dca75, "UsbTransport", lambda device: fake)


def table(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(csv_comments.uncommented(text.splitlines())))


@pytest.mark.parametrize("name", [curve.name for curve in CURVES])
def test_each_curves_csv_and_plot(
    name: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = FakeDiode(result=DIODE) if name == "diode" else FakePart(transistor())
    opens(monkeypatch, fake)
    file, drawn = tmp_path / "curve.csv", tmp_path / "curve.png"
    arguments = [name, str(file), "--points", "4", "--plot", str(drawn)]
    if name != "diode":
        arguments += ["--traces", "2"]
    assert main(arguments) == 0
    text = file.read_text()
    assert "# instrument: Peak Atlas DCA Pro DCA75, serial 097139" in text
    rows = table(text)
    curve = CURVE[name]
    assert list(rows[0])[-len(curve.columns) :] == [
        axis.column for axis in curve.columns.values()
    ]
    assert len(rows) >= 2
    assert drawn.read_bytes().startswith(b"\x89PNG")
    assert capsys.readouterr().out == ""
    assert fake.closed


def test_ranges_are_typed_in_amperes_and_volts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    opens(monkeypatch, FakePart(transistor()))
    arguments = ["ic-vce", "--steps", "40u,80u", "--traces", "2"]
    assert main([*arguments, "--sweep", "1,2", "--points", "2"]) == 0
    rows = table(capsys.readouterr().out)
    assert [(row["ib_set_ma"], row["supply_set_v"]) for row in rows] == [
        ("0.04", "1"),
        ("0.04", "2"),
        ("0.08", "1"),
        ("0.08", "2"),
    ]


@pytest.mark.parametrize(
    "arguments",
    [["--traces", "0"], ["--points", "10001"], ["same.png", "--plot", "same.png"]],
)
def test_what_is_refused_before_the_unit_is_opened(arguments: list[str]) -> None:
    with pytest.raises(ValueError):
        main(["ic-vce", *arguments])


def test_a_file_there_is_not_measured_over(tmp_path: Path) -> None:
    file = tmp_path / "curve.csv"
    file.write_text("kept")
    with pytest.raises(FileExistsError, match="not written over"):
        main(["ic-vce", str(file)])


@pytest.mark.parametrize("text", ["1", "1,2,3", "a,b"])
def test_a_range_is_two_numbers(text: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["ic-vce", "--sweep", text])
    assert "want FIRST,LAST" in capsys.readouterr().err


def test_no_point_measured(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakePart(transistor())
    fake.status = GateStatus.FAILED
    opens(monkeypatch, fake)
    with pytest.raises(RuntimeError, match="no point was measured"):
        main(["ic-vce"])


def test_sigterm_makes_the_leads_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakePart(transistor())
    opens(monkeypatch, fake)
    before = signal.getsignal(signal.SIGTERM)
    real = fake.convert

    def terminated() -> None:
        real()
        signal.raise_signal(signal.SIGTERM)

    fake.convert = terminated  # type: ignore[method-assign]
    with pytest.raises(KeyboardInterrupt):
        main(["ic-vce"])
    assert made_safe(fake)
    assert fake.closed
    assert signal.getsignal(signal.SIGTERM) is before
