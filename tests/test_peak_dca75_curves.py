import csv
import signal
import struct
from pathlib import Path
from typing import Any

import matplotlib
import pytest
from fake_peak_dca75 import (
    MT2_OHM,
    TRANSISTOR,
    FakeDca75,
    FakeDiode,
    FakePart,
    FakeRegulator,
    channel,
    transistor,
)

from ee_instruments import csv_comments, peak_dca75, peak_dca75_curves
from ee_instruments.peak_dca75 import Command, GateStatus, PeakDca75
from ee_instruments.peak_dca75_curves import (
    CURVES,
    Curve,
    config_of,
    diode,
    hfe_ic,
    hfe_vce,
    ic_ib,
    ic_vbe,
    ic_vce,
    id_vds,
    id_vgs,
    igbt_ic_vce,
    main,
    regulator,
    spread,
)
from ee_instruments.peak_dca75_results import (
    Config,
    DeviceClass,
    Diodes,
    DiodeType,
    Igbt,
    Mosfet,
    Regulator,
    decode,
)

CURVE = {curve.name: curve for curve in CURVES}
# A silicon diode, its anode red and its cathode blue.
DIODE = (
    bytes([0x85, 2, DeviceClass.DIODE, 1, 1 << 4, DiodeType.JUNCTION, 6])
    + struct.pack("<7f", 0.6, 5, 0, 0, 0, 0, 0)
).ljust(64, b"\0")

# The same leads, a Zener diode of 5.6 V.
ZENER = (
    bytes([0x85, 2, DeviceClass.DIODE, 1, 1 << 4, DiodeType.ZENER, 6])
    + struct.pack("<7f", 0.7, 5, 5.6, 5, 0, 0, 0)
).ljust(64, b"\0")


def gated(found: DeviceClass, config: Config, *floats: float) -> bytes:
    """The result of a MOSFET, JFET, IGBT or regulator."""
    head = bytes([0x85, 2, found, config, 1])
    return (head + struct.pack(f"<{len(floats)}f", *floats)).ljust(64, b"\0")


# On at 2 V and 5 mA, 2.5 mA and 10 mA/V between, off at 1 V.
MOSFET = gated(DeviceClass.MOSFET, Config.N_12G, 2, 5, 0, 2.5, 1, 0.005, 10)
IGBT = gated(DeviceClass.IGBT, Config.N_12G, 4, 5, 0, 2.5, 3, 0.005, 5)
# Off at -2 V, on at -0.3 V.
JFET = gated(DeviceClass.JFET, Config.N_12G, -2, 0.001, -0.3, 5, 2.5, 5)
REGULATOR = gated(DeviceClass.REGULATOR, Config.P_12G, 5, 5, 3, 1, 0)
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
    assert "the trace at 0.3 ends at 11: above 12 mA" in caplog.text


@pytest.mark.parametrize(
    "status", [GateStatus.TIMED_OUT, GateStatus.ACQUIRED | GateStatus.FAILED]
)
def test_a_base_current_not_reached_ends_its_trace(
    status: GateStatus, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakePart(transistor())
    fake.status = status
    assert ic_vce(PeakDca75(fake), Config.P_21G, ib_ma=[0.1], supply_v=[1]) == []
    assert "not as set in 2000 ms" in caplog.text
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
        (10.0, 0.1, "it needs a supply above 12 V"),
        (2.0, 0.13, "above 12 mA"),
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
    assert "2 V does not settle" in caplog.text


@pytest.mark.parametrize("config", CONFIGS)
def test_ic_against_vbe(config: Config) -> None:
    fake = FakePart(transistor(), config=config)
    points = ic_vbe(PeakDca75(fake), config, vce_v=[2.0], vbe_v=[0.0, 0.6, 0.64, 0.7])
    # 0.7 V is above 12 mA.
    assert [point.sweep for point in points] == [0.0, 0.6, 0.64]
    assert points[1].i2_ma == pytest.approx(1.0, rel=1e-3)
    assert points[2].i2_ma == pytest.approx(10 ** (0.04 / 0.06), rel=1e-3)
    assert points[1].v21 == pytest.approx(2.0, abs=0.003)
    assert points[2].v21 == pytest.approx(2.0, abs=0.003)
    assert points[2].vg1 == pytest.approx(0.64, abs=1e-5)
    modes = gate_modes(fake)
    assert modes[0] == 7 and set(modes[1:]) == {8}
    assert made_safe(fake)


def test_a_vbe_point_is_kept_with_its_vce_when_the_tries_run_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(peak_dca75_curves, "VBE_TRIES", 1)
    fake = FakePart(transistor())
    (point,) = ic_vbe(PeakDca75(fake), Config.P_21G, vce_v=[2.0], vbe_v=[0.64])
    assert point.v21 < 1.0


def test_a_vbe_not_reached(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakePart(transistor())
    fake.shots_left = 1
    points = ic_vbe(PeakDca75(fake), Config.P_21G, vce_v=[2.0], vbe_v=[0.0, 0.1])
    assert len(points) == 1
    assert "not as set in 2000 ms" in caplog.text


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
    assert "above 12 mA" in caplog.text
    assert made_safe(fake)


def test_a_diode_in_reverse() -> None:
    fake = FakeDiode(result=ZENER, drop_v=5.6)
    points = diode(
        PeakDca75(fake), Config.N_1G2, supply_v=[0.0, 5.0, 12.0], reverse=True
    )
    # The cathode red, the anode green: the other way about from test_a_diode.
    assert list(fake.drives) == [2, 1, 0]
    assert points[1].v21 == pytest.approx(5.0, abs=1e-5)
    assert points[1].i2_ma == pytest.approx(0, abs=1e-3)
    assert points[2].v21 == pytest.approx(5.6, abs=1e-5)
    assert points[2].i2_ma == pytest.approx(6.4 * 1000 / MT2_OHM, rel=1e-4)
    assert made_safe(fake)


@pytest.mark.parametrize(
    "measure, values",
    [
        (ic_vce, {"ib_ma": [10.1], "supply_v": [1]}),
        (ic_vce, {"ib_ma": [1], "supply_v": [12.1]}),
        (hfe_vce, {"ib_ma": [0.00009], "supply_v": [1]}),
        (hfe_vce, {"ib_ma": [1], "supply_v": [-0.1]}),
        (hfe_ic, {"vce_v": [10.1], "ib_ma": [1]}),
        (hfe_ic, {"vce_v": [1], "ib_ma": [0.0]}),
        (ic_ib, {"vce_v": [1], "ib_ma": [-0.1]}),
        (ic_vbe, {"vce_v": [12.1], "vbe_v": [1]}),
        (ic_vbe, {"vce_v": [1], "vbe_v": [-0.1]}),
        (diode, {"supply_v": [12.1]}),
        (id_vds, {"vgs_v": [10.1], "supply_v": [1]}),
        (id_vds, {"vgs_v": [1], "supply_v": [12.1]}),
        (igbt_ic_vce, {"vge_v": [-10.1], "supply_v": [1]}),
        (id_vgs, {"vds_v": [-0.1], "vgs_v": [1]}),
        (id_vgs, {"vds_v": [1], "vgs_v": [10.1]}),
        (regulator, {"vin_v": [12.6]}),
    ],
)
def test_out_of_range_is_refused_with_nothing_driven(
    measure: Any, values: dict[str, list[float]]
) -> None:
    fake = FakePart(transistor())
    with pytest.raises(ValueError, match="not from"):
        measure(PeakDca75(fake), Config.P_21G, **values)
    assert Command.MODE not in fake.commands()


@pytest.mark.parametrize("config", CONFIGS)
def test_id_against_vds_with_the_gate_on_either_side(config: Config) -> None:
    for threshold, gates in ((1.0, [1.5, 2.0]), (-2.0, [-1.0, -0.5])):
        fake = FakePart(channel(threshold_v=threshold), config=config)
        points = id_vds(PeakDca75(fake), config, vgs_v=gates, supply_v=[0, 5, 10])
        assert [(point.step, point.sweep) for point in points] == [
            (gate, volts) for gate in gates for volts in (0, 5, 10)
        ]
        for point in points:
            assert point.vg1 == pytest.approx(point.step, abs=1e-5)
            dropped = point.i2_ma * MT2_OHM / 1000
            assert point.v21 + dropped == pytest.approx(point.sweep, abs=1e-4)
        over = gates[0] - threshold
        assert points[2].i2_ma == pytest.approx(5 * over**2, rel=1e-4)
        assert made_safe(fake)
        assert {frame[2] for frame in fake.sent if frame[0] == Command.CONNECT} == {
            config
        }


def test_a_gate_below_the_source_limits_the_drain(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakePart(channel(threshold_v=-5.0, ms_per_v=0.5), config=Config.N_12G)
    points = id_vds(PeakDca75(fake), Config.N_12G, vgs_v=[-4.0], supply_v=[1, 8.5, 8.6])
    assert [point.sweep for point in points] == [1, 8.5]
    assert "the gate cannot be -4 V below 8.6 V" in caplog.text
    assert made_safe(fake)


def gate_modes(fake: FakeDca75) -> list[int]:
    """The modes the gate's voltage was set in."""
    return [
        frame[2]
        for frame in fake.sent
        if frame[0] == Command.GATE_VOLTAGE and frame[2] in (1, 7, 8)
    ]


def test_an_igbts_gate_is_set_once_a_trace() -> None:
    fake = FakePart(channel(threshold_v=3.0), config=Config.N_12G)
    unit = PeakDca75(fake)
    points = igbt_ic_vce(unit, Config.N_12G, vge_v=[3.5, 4], supply_v=[1, 2, 3])
    assert len(points) == 6
    assert gate_modes(fake) == [7, 7]
    fake.sent.clear()
    id_vds(unit, Config.N_12G, vgs_v=[3.5], supply_v=[1, 2])
    assert gate_modes(fake) == [1, 1, 1]


@pytest.mark.parametrize("config", CONFIGS)
def test_vds_is_held_for_id_against_vgs(config: Config) -> None:
    fake = FakePart(channel(threshold_v=-1.5), config=config)
    points = id_vgs(PeakDca75(fake), config, vds_v=[3.0, 6.0], vgs_v=[-2, -1, -0.5, 0])
    # At 0 V, 11.25 mA takes 6.3 V of the 12 V.
    assert [point.sweep for point in points] == [-2, -1, -0.5, 0, -2, -1, -0.5]
    for point in points:
        assert point.v21 == pytest.approx(point.step, abs=0.007)
        assert point.vg1 == pytest.approx(point.sweep, abs=1e-5)
        assert point.i2_ma == pytest.approx(
            5 * max(point.sweep + 1.5, 0) ** 2, abs=1e-3
        )
    assert made_safe(fake)


@pytest.mark.parametrize("config", [Config.P_12G, Config.P_2G1, Config.N_12G])
def test_a_regulator(config: Config) -> None:
    fake = FakeRegulator(config=config, vout_v=5.0, result=REGULATOR)
    points = regulator(PeakDca75(fake), config, vin_v=[0.0, 5.0, 12.5])
    assert [point.sweep for point in points] == [0.0, 5.0, 12.5]
    drop = 3.0 * MT2_OHM / 1000
    for point, vin, vout, iq in zip(
        points,
        (0, 5 - drop, 12.5 - drop),
        (0, 4 - drop, 5),
        (0, 3, 3),
        strict=True,
    ):
        assert point.v21 == pytest.approx(vin, abs=1e-5)
        assert point.v2g == pytest.approx(vout, abs=1e-5)
        assert point.i2_ma == pytest.approx(iq, abs=1e-4)
    assert points[2].ig_ma is not None
    assert points[2].ig_ma > 0
    assert made_safe(fake)


def test_no_gate_is_read_of_a_diode() -> None:
    with pytest.raises(ValueError, match="the gate is not read"):
        _ = peak_dca75_curves.Point(step=0, sweep=0, v21=0, i2_ma=0).v2g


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
    # So high a gain that the least IB is above a fifth of the most; and none
    # measured.
    for hfe, most in ((30000, 1 / 3000), (0, 0.0001)):
        steps, _ = CURVE["hfe-vce"].ranges(decode(with_floats(at5=hfe)))
        assert steps == pytest.approx((0.0001, most))
    # A tenth of the most IB, below the usual least.
    _, sweep = CURVE["hfe-ic"].ranges(decode(with_floats(at5=5000)))
    assert sweep == pytest.approx((0.0002, 0.002))
    # So low a one that 10 mA is the most IB.
    assert CURVE["ic-vce"].ranges(decode(with_floats(at5=0.5)))[0] == (2.0, 10.0)


@pytest.mark.parametrize(
    "name, result, steps, sweep",
    [
        # 10 mA is at 2.5 V: a fifth of the way there from 1 V.
        ("id-vds", MOSFET, (1.3, 2.5), (0, 12)),
        # 12 mA is at 2.7 V.
        ("id-vgs", MOSFET, (2.4, 12), (1.3, 2.7)),
        # 2.5 mA is at 3.5 V; 12 mA at 5.4 V.
        ("igbt-ic-vce", IGBT, (3.5, 4.0), (0, 12)),
        ("igbt-ic-vge", IGBT, (2.4, 12), (3.5, 5.4)),
        # On at -0.3 V: a fifth of the way there from -2 V.
        ("id-vds", JFET, (-1.7, -0.3), (0, 10.8)),
        ("id-vgs", JFET, (2.4, 10.5), (-2.0, -0.3)),
        ("vout-vin", REGULATOR, (0, 0), (0, 12.5)),
    ],
)
def test_the_default_ranges_of_gated_parts(
    name: str, result: bytes, steps: tuple[float, float], sweep: tuple[float, float]
) -> None:
    found_steps, found_sweep = CURVE[name].ranges(decode(result))
    assert found_steps == pytest.approx(steps)
    assert found_sweep == pytest.approx(sweep)


def test_default_gate_voltages_stay_apart_and_in_range() -> None:
    # No transconductance; and an on voltage at the limit.
    for on, expected in ((2, (2.0, 2.1)), (10.2, (9.9, 10.0))):
        flat = gated(DeviceClass.IGBT, Config.N_12G, on, 5, 0, 5, on, 0.005, 0)
        for name in ("igbt-ic-vce", "igbt-ic-vge"):
            ranges = CURVE[name].ranges(decode(flat))
            gate = ranges[0] if name == "igbt-ic-vce" else ranges[1]
            assert gate == pytest.approx(expected)


def test_a_part_with_no_gate_has_no_gate_ranges() -> None:
    with pytest.raises(TypeError, match="no gate: PNP"):
        CURVE["id-vds"].ranges(decode(TRANSISTOR))
    with pytest.raises(TypeError, match="not a transistor: N-channel"):
        CURVE["ic-vce"].ranges(decode(MOSFET))


def test_a_part_a_curve_is_not_for() -> None:
    with pytest.raises(ValueError, match="diode: not for this part: PNP silicon"):
        config_of(decode(TRANSISTOR), CURVE["diode"])
    pair = bytearray(DIODE)
    pair[3] = 2
    pair[35:37] = bytes([DiodeType.JUNCTION, 1])
    with pytest.raises(ValueError, match="for a single diode: 2 diode junctions"):
        config_of(decode(bytes(pair)), CURVE["diode"])
    assert config_of(decode(DIODE), CURVE["diode"]) is Config.N_G21
    with pytest.raises(ValueError, match="zener: not for this part: diode junction"):
        config_of(decode(DIODE), CURVE["zener"])
    for name in ("diode", "zener"):
        assert config_of(decode(ZENER), CURVE[name]) is Config.N_G21


def opens(monkeypatch: pytest.MonkeyPatch, fake: FakeDca75) -> None:
    monkeypatch.setattr(peak_dca75, "find_device", lambda *, serial: serial)
    monkeypatch.setattr(peak_dca75, "UsbTransport", lambda device: fake)


def table(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(csv_comments.uncommented(text.splitlines())))


def part_for(curve: Curve) -> FakeDca75:
    """A fake with a part that a curve is for."""
    at = Config.N_12G
    if curve.name == "zener":
        return FakeDiode(result=ZENER, drop_v=5.6)
    if Diodes in curve.parts:
        return FakeDiode(result=DIODE)
    if Regulator in curve.parts:
        return FakeRegulator(config=Config.P_12G, vout_v=5, result=REGULATOR)
    if Igbt in curve.parts:
        return FakePart(channel(threshold_v=3), config=at, result=IGBT)
    if Mosfet in curve.parts:
        return FakePart(channel(threshold_v=1), config=at, result=MOSFET)
    return FakePart(transistor())


@pytest.mark.parametrize("name", [curve.name for curve in CURVES])
def test_each_curves_csv_and_plot(
    name: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    curve = CURVE[name]
    fake = part_for(curve)
    opens(monkeypatch, fake)
    file, drawn = tmp_path / "curve.csv", tmp_path / "curve.png"
    arguments = [name, str(file), "--points", "4", "--plot", str(drawn)]
    if curve.step is not None:
        arguments += ["--traces", "2"]
    assert main(arguments) == 0
    text = file.read_text()
    assert "# instrument: Peak Atlas DCA Pro DCA75, serial 097139" in text
    rows = table(text)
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


def test_traces_of_one_point_are_no_curve(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    opens(monkeypatch, FakePart(transistor(hfe=1000)))
    file = tmp_path / "curve.csv"
    # The second point of each is above 12 mA.
    arguments = ["ic-vce", str(file), "--steps", "1m,2m", "--points", "2"]
    with pytest.raises(RuntimeError, match="no trace has more than one point"):
        main(arguments)
    assert not file.exists()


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


@pytest.mark.parametrize(
    "config, label", [(Config.P_12G, "VIN (V)"), (Config.N_12G, "-VIN (V)")]
)
def test_a_negative_regulators_plot_has_its_signs_reversed(
    config: Config,
    label: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    result = gated(DeviceClass.REGULATOR, config, 5, 5, 3, 1, 0)
    opens(monkeypatch, FakeRegulator(config=config, vout_v=5, result=result))
    drawn = tmp_path / "out.svg"
    monkeypatch.setitem(matplotlib.rcParams, "svg.fonttype", "none")
    arguments = ["vout-vin", str(tmp_path / "out.csv"), "--points", "3"]
    assert main([*arguments, "--plot", str(drawn)]) == 0
    assert f">{label}<" in drawn.read_text()
