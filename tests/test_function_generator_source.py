import pytest
from fake_scpi import (
    FakeManager,
    FakeResource,
    like_a_function_generator,
)

from ee_instruments.function_generator_source import (
    HP33120ASource,
    Keysight33500BSource,
    sine_dBm,
)
from ee_instruments.hp_33120a import HP33120A
from ee_instruments.keysight_33500b import Keysight33500B
from ee_instruments.scpi import ScpiError

RESOURCE = "GPIB0::10::INSTR"
# What set() sends after its commands.
CHECKED = ["*OPC?", "SYST:ERR?"]
# The 33120A's least level, held off.
HELD_OFF = [
    "OUTP:LOAD 50",
    "VOLT:UNIT VPP",
    "APPL:SINusoid 1000.0,0.05,0.0",
    "BM:SOUR INTernal",
    "BM:NCYC 1",
    "TRIG:SOUR BUS",
    "BM:STAT ON",
]


def hp() -> tuple[HP33120ASource, FakeResource]:
    resource = FakeResource(echo=like_a_function_generator)
    return HP33120ASource(HP33120A(FakeManager(resource), RESOURCE)).open(), resource


def keysight() -> tuple[Keysight33500BSource, FakeResource]:
    resource = FakeResource(echo=like_a_function_generator)
    resource.answers.update(
        {"SOUR1:FREQ?": "1E+3", "SOUR1:VOLT:OFFS?": "0", "SOUR1:VOLT:LOW?": "-0.05"}
    )
    source = Keysight33500BSource(Keysight33500B(FakeManager(resource), RESOURCE))
    return source.open(), resource


def sent(resource: FakeResource, start: int) -> list[str]:
    """What was written from `start`, without the checks set() adds."""
    return [w for w in resource.written[start:] if w not in CHECKED]


@pytest.mark.parametrize(
    ("vpp", "dBm"), [(10.0, 23.98), (0.632, 0.0), (0.1, -16.02), (1e-3, -56.02)]
)
def test_a_sines_power_is_the_33500b_guides(vpp: float, dBm: float) -> None:
    assert sine_dBm(vpp) == pytest.approx(dBm, abs=0.01)


def test_the_limits_are_the_amplitudes_inward() -> None:
    assert HP33120ASource.POWER_RANGE_DBM == (-22.04, 23.97)
    assert Keysight33500BSource.POWER_RANGE_DBM == (-56.02, 23.97)
    for source, driver in (
        (HP33120ASource, HP33120A.AMPLITUDE_RANGE_VPP),
        (Keysight33500BSource, (1e-3, 10.0)),
    ):
        least, most = source.POWER_RANGE_DBM
        assert sine_dBm(driver[0]) <= least
        assert most <= sine_dBm(driver[1])
    assert HP33120ASource.FREQUENCY_RANGE_HZ == (100e-6, 15e6)
    assert Keysight33500BSource.FREQUENCY_RANGE_HZ == (1e-6, 20e6)


def test_the_33120a_is_preset_to_its_least_level_held_off_without_a_reset() -> None:
    source, resource = hp()
    start = len(resource.written)
    source.reset()
    assert resource.written[start:] == []
    source.preset()
    # Nothing is read but the checks.
    assert resource.written[start:] == [*HELD_OFF, *CHECKED]


def test_the_33120a_goes_from_held_off_to_the_level_in_one_apply() -> None:
    source, resource = hp()
    source.preset()
    start = len(resource.written)
    # Above 5 MHz, where a burst cannot hold it.
    source.set_frequency(10e6)
    source.set_power(-20.0)
    assert resource.written[start:] == []
    source.set_output(True)
    source.set_frequency(15e6)
    source.set_output(False)
    assert sent(resource, start) == [
        "OUTP:LOAD 50",
        "VOLT:UNIT DBM",
        "APPL:SINusoid 10000000.0,-20.0,0.0",
        "OUTP:LOAD 50",
        "VOLT:UNIT DBM",
        "APPL:SINusoid 15000000.0,-20.0,0.0",
        *HELD_OFF,
    ]


def test_the_33120a_is_held_off_though_a_setting_was_refused() -> None:
    source, resource = hp()
    source.set_frequency(1e6)
    source.set_power(0.0)
    resource.refused.add("APPL:SINusoid")
    with pytest.raises(ScpiError, match="Undefined header"):
        source.set_output(True)
    resource.refused.clear()
    start = len(resource.written)
    source.set_output(False)
    assert sent(resource, start) == HELD_OFF


def test_the_33500b_is_set_with_its_output_off_then_turned_on() -> None:
    source, resource = keysight()
    start = len(resource.written)
    source.reset()
    source.preset()
    source.set_frequency(100e3)
    source.set_power(-20.0)
    assert sent(resource, start) == ["*RST", "OUTP1 OFF"]
    start = len(resource.written)
    source.set_output(True)
    commands = [w for w in sent(resource, start) if not w.endswith("?")]
    assert commands == [
        "OUTP1:LOAD 50",
        "SOUR1:VOLT:UNIT DBM",
        "SOUR1:VOLT:OFFS 0.0",
        "SOUR1:VOLT -20.0",
        "SOUR1:FUNC SINusoid",
        "SOUR1:FREQ 100000.0",
        "OUTP1 ON",
    ]
    start = len(resource.written)
    source.set_output(False)
    assert sent(resource, start) == ["OUTP1 OFF"]


@pytest.mark.parametrize("make", [hp, keysight])
def test_a_level_or_a_frequency_out_of_range_is_refused_with_nothing_sent(
    make: object,
) -> None:
    source, resource = hp() if make is hp else keysight()
    start = len(resource.written)
    least, most = source.POWER_RANGE_DBM
    for power_dBm in (least - 0.01, most + 0.01, float("nan")):
        with pytest.raises(ValueError, match="power"):
            source.set_power(power_dBm)
    with pytest.raises(ValueError, match="frequency"):
        source.set_frequency(source.FREQUENCY_RANGE_HZ[1] + 1)
    source.set_frequency(1e6)
    with pytest.raises(ValueError, match="no level set"):
        source.set_output(True)
    assert resource.written[start:] == []
