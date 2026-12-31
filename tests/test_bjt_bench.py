import math
from datetime import datetime

import pytest
from fake_bjt import Circuit, FakeMeter, FakeSmu, FakeSupply, switches

from ee_instruments import bjt_bench
from ee_instruments.bjt_bench import (
    BjtBench,
    Reading,
    ResistorDrive,
    check,
    ib_error_a,
    ib_steps,
    pulsed_current,
    range_for,
    source_current_a,
)
from ee_instruments.bjt_profile import (
    CLAMP_HEADROOM,
    BaseResistor,
    CurvesTest,
    Device,
    HfeTest,
    Limits,
    Polarity,
    Profile,
    PulseTiming,
    RunLimits,
    SaturationTest,
    limits,
)
from ee_instruments.keysight_b2901a import Function, LowTerminal

PULSE = PulseTiming(width_s=5e-3, delay_s=2.5e-3, aperture_s=1e-3, duty=0.01)
RESISTOR = BaseResistor(ohm=100.0, power_w=10.0)
HFE = HfeTest(
    vce_v=5.0, ib_start_a=1e-3, ib_stop_a=0.2, points=16, ic_points_a=(0.1, 1.0, 2.0)
)
SATURATION = SaturationTest(beta=10.0, vce_limit_v=2.0, ic_points_a=(0.5, 1.0, 2.0))
CURVES = CurvesTest(ib_a=(0.01, 0.05), vce_stop_v=5.0, points=5)
PROFILE = Profile(
    name="power",
    pulse=PULSE,
    base=RESISTOR,
    hfe=HFE,
    saturation=SATURATION,
    curves=CURVES,
)
OFF_IN_ORDER = [("collector", False), ("base", False)]


def part(polarity: Polarity = Polarity.NPN) -> Device:
    return Device(
        name="T1",
        polarity=polarity,
        package="TO-3",
        ic_max_a=8.0,
        vceo_v=350.0,
        p_max_w=125.0,
        source="test",
    )


@pytest.fixture
def circuit(monkeypatch: pytest.MonkeyPatch) -> Circuit:
    made = Circuit()
    monkeypatch.setattr("time.sleep", made.sleep)
    monkeypatch.setattr("time.monotonic", lambda: made.now)
    return made


def bench(
    circuit: Circuit,
    *,
    device: Device | None = None,
    run: RunLimits | None = None,
    model: str | None = "34461A",
) -> BjtBench:
    device = device or part()
    return BjtBench(
        smu=FakeSmu(circuit),
        base=ResistorDrive(
            supply=FakeSupply(circuit),
            meter=None if model is None else FakeMeter(circuit, model=model),
            resistor=RESISTOR,
        ),
        device=device,
        limits=run or limits(device, PROFILE),
        pulse=PULSE,
    )


def pulses(circuit: Circuit) -> list[tuple[float, float]]:
    """Each pulse's level and current."""
    return [
        (float(str(each[1])), float(str(each[2])))
        for each in circuit.log
        if each[0] == "pulse"
    ]


def test_the_hfe_found_is_the_devices(circuit: Circuit) -> None:
    with bench(circuit) as tester:
        readings = list(tester.hfe(HFE))
    assert readings[-1].ic_a >= 2.0
    assert not readings[-1].limited
    for each in readings:
        assert each.hfe == pytest.approx(circuit.ic(each.ib_a) / each.ib_a, rel=2e-3)
        assert each.vce_v == pytest.approx(5.0)
    assert [each.ic_a for each in readings] == sorted(each.ic_a for each in readings)


def test_ib_is_the_pulses_not_what_the_base_has_between_them(circuit: Circuit) -> None:
    with bench(circuit) as tester:
        # Held: a sweep let go of turns the base off.
        sweep = tester.hfe(HFE)
        first = next(iter(sweep))
        assert first.ib_a == pytest.approx(1e-3, rel=bjt_bench.SWEEP_TOLERANCE)
        # 0.1 V of VBE over 100 ohms.
        assert circuit.ib(pulsed=False) > first.ib_a + 0.8e-3


def test_without_a_meter_ib_is_computed_within_the_error_stated(
    circuit: Circuit,
) -> None:
    with bench(circuit, model=None) as tester:
        # What the simulated base draws at each reading, and its report.
        found = [(circuit.ib(pulsed=True), each.ib_a) for each in tester.hfe(HFE)]
    assert found[-1][0] > 0.03
    for drawn, reported in found:
        assert reported == pytest.approx(drawn, abs=ib_error_a(RESISTOR))


def test_no_pulse_passes_the_clamp(circuit: Circuit) -> None:
    circuit.hfe, circuit.knee_a = 1000.0, 1e6
    with bench(circuit) as tester:
        readings = list(tester.hfe(HFE))
    clamp = 2.0 * CLAMP_HEADROOM
    assert max(ic for _, ic in pulses(circuit)) <= clamp
    assert readings[-1].ic_a >= 2.0


def test_the_base_goes_on_first_and_off_last(circuit: Circuit) -> None:
    with bench(circuit) as tester:
        list(tester.hfe(HFE))
        list(tester.saturation(SATURATION))
    once = [("base", True), ("collector", True), *OFF_IN_ORDER]
    assert switches(circuit) == once * 2


@pytest.mark.parametrize("error", [KeyboardInterrupt(), RuntimeError("lost")])
def test_a_failure_turns_both_off_the_collector_first(
    circuit: Circuit, error: BaseException
) -> None:
    tester = bench(circuit)
    assert isinstance(tester.smu, FakeSmu)
    tester.smu.fails = (4, error)
    with pytest.raises(type(error)), tester:
        list(tester.hfe(HFE))
    assert switches(circuit)[-2:] == OFF_IN_ORDER
    assert not circuit.supply_on


def test_the_base_goes_off_though_the_collector_does_not_answer(
    circuit: Circuit, monkeypatch: pytest.MonkeyPatch
) -> None:
    tester = bench(circuit)

    def lost(*, on: bool) -> None:
        raise OSError("lost")

    with pytest.raises(OSError, match="lost"), tester:
        for _ in tester.hfe(HFE):
            monkeypatch.setattr(tester.smu, "set_output", lost)
    assert not circuit.supply_on


def test_a_test_left_part_way_turns_both_off(circuit: Circuit) -> None:
    with bench(circuit) as tester:
        for _ in tester.hfe(HFE):
            break
    assert switches(circuit)[-1] == ("base", False)
    assert ("collector", False) in switches(circuit)


def test_pulses_keep_to_the_duty_cycle(circuit: Circuit) -> None:
    ends = []
    pulse = circuit.pulse

    def noted(*args: object) -> object:
        ends.append(circuit.now)
        return pulse(*args)  # type: ignore[arg-type]

    circuit.pulse = noted  # type: ignore[method-assign, assignment]
    with bench(circuit) as tester:
        list(tester.curves(CURVES))
    periods = [after - before for before, after in zip(ends, ends[1:], strict=False)]
    assert min(periods) >= PULSE.width_s / PULSE.duty - PULSE.width_s


def test_saturation_is_at_the_forced_beta(circuit: Circuit) -> None:
    with bench(circuit) as tester:
        readings = list(tester.saturation(SATURATION))
    assert [each.ic_set_a for each in readings] == [0.5, 1.0, 2.0]
    for each in readings:
        assert each.ic_a / each.ib_a == pytest.approx(10, rel=0.021)
        assert each.vce_v == pytest.approx(0.05 + 0.1 * each.ic_a)
        assert not each.limited


def test_a_device_not_saturated_reads_at_the_limit(circuit: Circuit) -> None:
    circuit.hfe = 8.0
    with bench(circuit) as tester:
        readings = list(tester.saturation(SATURATION))
    assert readings[-1].limited
    assert readings[-1].vce_v == SATURATION.vce_limit_v


def test_a_pnp_device_is_pulsed_negative_and_read_as_magnitudes(
    circuit: Circuit,
) -> None:
    circuit.device_sign = -1
    with bench(circuit, device=part(Polarity.PNP)) as tester:
        readings = list(tester.hfe(HFE))
    assert all(level < 0 for level, _ in pulses(circuit))
    assert all(each.ic_a > 0 and each.vce_v > 0 for each in readings)
    assert readings[-1].hfe is not None


def test_curves_stop_at_what_the_limits_allow(circuit: Circuit) -> None:
    run = RunLimits(ic_a=4.0, ib_a=0.8, vce_v=50.0, pulse_power_w=5.0, duty=0.01)
    with bench(circuit, run=run) as tester:
        readings = list(tester.curves(CURVES))
    assert max(ic for _, ic in pulses(circuit)) <= 1.0
    low = [each for each in readings if each.ib_set_a == 0.01]
    high = [each for each in readings if each.ib_set_a == 0.05]
    assert [each.vce_set_v for each in low] == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert [each.limited for each in high] == [True]


def test_curves_are_at_the_ib_wanted(circuit: Circuit) -> None:
    with bench(circuit) as tester:
        for each in tester.curves(CURVES):
            assert each.ib_a == pytest.approx(each.ib_set_a, rel=0.021)


def test_low_currents_are_read_in_a_low_range(circuit: Circuit) -> None:
    tester = bench(circuit)
    assert isinstance(tester.smu, FakeSmu)
    with tester:
        for reading in tester.hfe(HFE):
            held = tester.smu.current_range
            wanted = range_for(Function.CURRENT, reading.ic_a / bjt_bench.RANGE_FILL)
            assert held >= reading.ic_a
            assert held <= max(wanted, 0.1)


def test_the_collector_is_4_wire_and_floats(circuit: Circuit) -> None:
    tester = bench(circuit)
    assert isinstance(tester.smu, FakeSmu)
    with tester:
        assert tester.smu.settings is not None
        assert tester.smu.settings.remote_sense
        assert tester.smu.settings.low_terminal is LowTerminal.FLOATING
        assert tester.smu.shape is not None
        assert tester.smu.shape.width_s == PULSE.width_s


def test_the_preflight_passes_a_good_device(circuit: Circuit) -> None:
    with bench(circuit) as tester:
        tester.preflight(ib_a=0.014, ic_a=2.0)
    assert max(level for level, _ in pulses(circuit)) == bjt_bench.PREFLIGHT_VCE_V


@pytest.mark.parametrize("polarity", list(Polarity))
def test_a_device_of_its_polarity_passes_at_low_power(
    circuit: Circuit, polarity: Polarity
) -> None:
    circuit.device_sign = polarity.sign
    with bench(circuit, device=part(polarity)) as tester:
        found = tester.check_polarity(ic_a=2.0)
    assert found.forward_a == 0.0
    assert found.reverse_a == pytest.approx(0.4 / RESISTOR.ohm)
    assert found.base_a == pytest.approx(found.reverse_a, rel=1e-2)
    assert [level for level, _ in pulses(circuit)] == [polarity.sign, -polarity.sign]


@pytest.mark.parametrize(
    ("setting", "value", "message"),
    [
        ("device_sign", -1, "conducts as PNP, not NPN"),
        ("short_ohm", 10.0, "both ways"),
        ("open", True, "neither way"),
        ("swapped", True, "base and emitter swapped"),
    ],
)
def test_a_wrong_device_is_stopped_before_the_base_is_driven(
    circuit: Circuit, setting: str, value: object, message: str
) -> None:
    setattr(circuit, setting, value)
    tester = bench(circuit)
    assert isinstance(tester.base, ResistorDrive)
    supply = tester.base.supply
    assert isinstance(supply, FakeSupply)
    with tester, pytest.raises(RuntimeError, match=message):
        tester.check_polarity(ic_a=2.0)
    assert {each.voltage_v for each in supply.set} == {0.0}
    assert max(ic for _, ic in pulses(circuit)) <= 0.02
    assert switches(circuit)[-2:] == OFF_IN_ORDER


def test_the_preflight_stops_a_device_with_no_gain(circuit: Circuit) -> None:
    circuit.hfe = 0.5
    with bench(circuit) as tester, pytest.raises(RuntimeError, match="no gain"):
        tester.preflight(ib_a=0.014, ic_a=2.0)


def test_the_preflight_stops_with_no_base_current(circuit: Circuit) -> None:
    circuit.resistor_ohm = 1e9
    with bench(circuit) as tester, pytest.raises(RuntimeError, match="IB is"):
        tester.preflight(ib_a=0.014, ic_a=2.0)


def test_the_supply_starts_at_0_v_and_its_leads_are_let_settle(
    circuit: Circuit,
) -> None:
    tester = bench(circuit)
    assert isinstance(tester.base, ResistorDrive)
    supply = tester.base.supply
    assert isinstance(supply, FakeSupply)
    with tester:
        next(iter(tester.hfe(HFE)))
    assert supply.set[0].voltage_v == 0.0
    assert supply.set[0].current_a == pytest.approx(0.2 + bjt_bench.SUPPLY_MARGIN_A)


def test_a_pulse_that_outlasts_the_meters_readings_raises(
    circuit: Circuit, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("fake_bjt.SWEEP_S", 0.6)
    with bench(circuit) as tester, pytest.raises(RuntimeError, match="longer than"):
        list(tester.hfe(HFE))


def test_a_34401a_warns_of_an_ib_low_in_its_range(
    circuit: Circuit, caplog: pytest.LogCaptureFixture
) -> None:
    low = HfeTest(
        vce_v=5.0, ib_start_a=2e-5, ib_stop_a=1e-3, points=3, ic_points_a=(0.01,)
    )
    with bench(circuit, model="34401A") as tester:
        next(iter(tester.hfe(low)))
    assert "read poorly" in caplog.text


def test_a_meter_of_unknown_ranges_is_refused(circuit: Circuit) -> None:
    with pytest.raises(ValueError, match="2015"):
        bench(circuit, model="2015")


def test_a_pulse_too_short_for_the_meter_is_refused(circuit: Circuit) -> None:
    tester = bench(circuit)
    with pytest.raises(ValueError, match="the meter needs"):
        tester.base.read_during(lambda: None, width_s=1e-3)


def test_an_overload_of_the_meter_is_an_error(
    circuit: Circuit, monkeypatch: pytest.MonkeyPatch
) -> None:
    def overloaded(self: FakeMeter) -> list[float | None]:
        return [1e-3, None, 1e-3]

    monkeypatch.setattr(FakeMeter, "fetch_values", overloaded)
    with (
        bench(circuit) as tester,
        pytest.raises(RuntimeError, match="IB is over the multimeter's 0.01 A range"),
    ):
        list(tester.hfe(HFE))


def test_with_no_base_current_the_supply_goes_no_higher(circuit: Circuit) -> None:
    circuit.resistor_ohm = 1e9
    tester = bench(circuit)
    assert isinstance(tester.base, ResistorDrive)
    supply = tester.base.supply
    assert isinstance(supply, FakeSupply)
    with tester, pytest.raises(RuntimeError, match="IB is"):
        tester.preflight(ib_a=0.014, ic_a=2.0)
    most_v = 0.014 * RESISTOR.ohm + bjt_bench.MOST_VBE_V
    assert max(each.voltage_v for each in supply.set) <= most_v


def test_without_a_meter_the_polarity_is_checked_by_the_collector_alone(
    circuit: Circuit,
) -> None:
    with bench(circuit, model=None) as tester:
        assert tester.check_polarity(ic_a=2.0).base_a is None


def test_pulsed_current_is_the_run_farthest_from_the_usual() -> None:
    assert pulsed_current([5.0, 5.0, 5.0, 4.0, 2.0, 2.0, 2.0, 5.0, 5.0], 3) == 2.0
    assert pulsed_current([0.0, 0.0, 0.0, 0.0, 3.0, 3.0, 0.0], 2) == 3.0
    with pytest.raises(ValueError, match="2 readings"):
        pulsed_current([1.0, 1.0], 3)


def test_the_steps_are_logarithmic_from_end_to_end() -> None:
    steps = ib_steps(HFE)
    assert len(steps) == HFE.points
    assert steps[0] == HFE.ib_start_a
    assert steps[-1] == pytest.approx(HFE.ib_stop_a)
    assert steps[2] / steps[1] == pytest.approx(steps[1] / steps[0])


@pytest.mark.parametrize(
    ("voltage_v", "current_a"), [(6.0, 3.03), (6.1, 1.515), (210.0, 0.105)]
)
def test_the_source_has_its_envelope(voltage_v: float, current_a: float) -> None:
    assert source_current_a(voltage_v) == current_a


def test_the_source_has_no_more_than_210_v() -> None:
    with pytest.raises(ValueError, match="210"):
        source_current_a(211.0)


def test_a_reading_with_no_current_has_no_hfe() -> None:
    circuit = Circuit()
    assert circuit.ib(pulsed=True) == 0.0
    reading = Reading(
        time=datetime.now().astimezone(),
        ib_set_a=1e-3,
        ib_a=0.0,
        vce_set_v=5.0,
        ic_set_a=None,
        vce_v=5.0,
        ic_a=1e-9,
        limited=False,
    )
    assert reading.hfe is None


def test_a_profile_within_the_limits_passes_the_check() -> None:
    check(limits(part(), PROFILE), PROFILE, most_v=30.0)


@pytest.mark.parametrize(
    ("given", "message"),
    [
        (Limits(ic_a=2.0), "the limits allow 2 A"),
        (Limits(pulse_power_w=9.0), "the limits allow 1.8 A"),
        (Limits(vce_v=4.0), "VCE 5 V above the limit"),
        (Limits(ib_a=0.1), "IB 0.2 A above the limit"),
    ],
)
def test_a_test_that_passes_a_limit_is_refused(given: Limits, message: str) -> None:
    profile = Profile(name="p", pulse=PULSE, base=RESISTOR, hfe=HFE, limits=given)
    with pytest.raises(ValueError, match=message):
        check(limits(part(), profile), profile, most_v=30.0)


@pytest.mark.parametrize(
    ("resistor", "message"),
    [
        (BaseResistor(ohm=100.0, power_w=2.0), "4 W in 100 ohm"),
        (BaseResistor(ohm=150.0, power_w=10.0), "the supply has 30 V"),
    ],
)
def test_a_resistor_that_will_not_do_is_refused(
    resistor: BaseResistor, message: str
) -> None:
    profile = Profile(name="p", pulse=PULSE, base=resistor, hfe=HFE)
    with pytest.raises(ValueError, match=message):
        check(limits(part(), profile), profile, most_v=30.0)


def test_the_first_guess_does_not_carry_from_a_test_to_the_next(
    circuit: Circuit,
) -> None:
    tester = bench(circuit)
    with tester:
        list(tester.hfe(HFE))
        before = len(circuit.log)
        first = next(iter(tester.hfe(HFE)))
    assert first.ib_a == pytest.approx(1e-3, rel=bjt_bench.SWEEP_TOLERANCE)
    drawn = [float(str(each[2])) for each in circuit.log[before:] if each[0] == "pulse"]
    assert max(drawn) < 0.2
    assert math.isfinite(first.ic_a)
