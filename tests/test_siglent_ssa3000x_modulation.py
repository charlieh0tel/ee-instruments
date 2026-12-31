"""Analog modulation analysis by an SSA3000X Plus."""

import math

import pytest
import pyvisa
from fake_scpi import FakeManager
from fake_siglent_ssa3000x import (
    RESOURCE,
    FakeEmiSSA,
    FakeSSA,
    modulation_analyzer,
)

from ee_instruments import siglent_ssa3000x
from ee_instruments.siglent_ssa3000x_base import NoOption, WrongMode
from ee_instruments.siglent_ssa3000x_modulation import (
    IF_BANDWIDTHS_HZ,
    LOW_PASS_DIVIDERS,
    LOW_PASS_OFF_HZ,
    Modulation,
    ModulationResult,
    SiglentModulation,
    TraceMarker,
    low_pass_divider,
    low_pass_hz,
)

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

INITIATE = ":INITiate:IMMediate"
MEASURE = ("modulation-measure", "am", "--center", "100M")


def opened(resource: FakeSSA) -> SiglentModulation:
    driver = SiglentModulation(FakeManager(resource), RESOURCE).open()
    resource.written.clear()
    return driver


def settings(resource: FakeSSA) -> list[str]:
    """What was sent but queries and what every opening sends."""
    return [
        sent for sent in resource.written if not sent.endswith("?") and sent != "*CLS"
    ]


def cli(monkeypatch: pytest.MonkeyPatch, resource: FakeSSA, *argv: str) -> None:
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert siglent_ssa3000x.main(list(argv)) == 0


@pytest.mark.parametrize(
    "argv", [MEASURE, ("modulation-marker", "0"), ("modulation-status",)]
)
def test_each_verb_is_refused_in_another_mode_and_without_the_option(
    monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...]
) -> None:
    for resource in (FakeSSA(), FakeEmiSSA()):
        with pytest.raises(WrongMode, match="mode modulation"):
            cli(monkeypatch, resource, *argv)
        assert settings(resource) == []
    resource = modulation_analyzer()
    resource.answers[":SYSTem:OPTions?"] = "Meas,EMI,DM"
    with pytest.raises(NoOption, match="SSA3000XP-AMA"):
        cli(monkeypatch, resource, *argv)
    assert settings(resource) == []


def test_a_measurement_is_set_taken_once_and_its_result_printed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = modulation_analyzer()
    cli(monkeypatch, resource, *MEASURE)
    assert settings(resource) == [
        ":ADEMod:STYLe AM",
        ":FREQuency:CENTer 100000000.0 Hz",
        ":POWer:ATTenuation:AUTO ON",
        ":AVERage OFF",
        ":INITiate:CONTinuous OFF",
        INITIATE,
        "*OPC",
    ]
    assert ":READ:ADEMod?" in resource.written
    assert capsys.readouterr().out.splitlines() == [
        "carrier power: -10.02 dBm",
        "rate: 999.8 Hz",
        "depth: 50.2 %",
        "SINAD: 41.5 dB",
        "carrier offset: -38.6 Hz",
    ]


def test_status_prints_the_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = modulation_analyzer()
    cli(monkeypatch, resource, "modulation-status")
    assert settings(resource) == []
    assert capsys.readouterr().out.splitlines() == [
        "modulation: am",
        "center: 1e+08 Hz",
        "span: 1.30808e+07 Hz",
        "equivalent bandwidth: 100000 Hz",
        "IFBW: 1.2e+06 Hz",
        "low-pass: 200000 Hz (IFBW/6)",
        "attenuation: 20 dB (auto)",
        "averaging: off",
        "average count: 10",
        "sweep: continuous",
    ]


def test_an_average_starts_anew_takes_its_count_and_prints_the_averages(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = modulation_analyzer()
    options = ["--average", "3", "--attenuation", "10"]
    cli(monkeypatch, resource, "modulation-measure", "fm", "--center", "1G", *options)
    sent = settings(resource)
    assert sent[:7] == [
        ":ADEMod:STYLe FM",
        ":FREQuency:CENTer 1000000000.0 Hz",
        ":POWer:ATTenuation:AUTO OFF",
        ":POWer:ATTenuation 10",
        ":AVERage:COUNt 3",
        ":AVERage ON",
        ":CALCulate:RESTart",
    ]
    assert sent.count(INITIATE) == 3
    assert ":READ:ADEMod?" not in resource.written
    lines = capsys.readouterr().out.splitlines()
    assert lines[1:3] == ["rate: 1000.1 Hz", "deviation: 50.1 Hz"]


@pytest.mark.parametrize(
    ("options", "sent"),
    [
        (["--ifbw", "60k"], [":CALCulate:IFBW:INDEx 0"]),
        (["--ifbw", "1.2M"], [":CALCulate:IFBW:INDEx 8"]),
        (
            ["--ifbw", "60k", "--low-pass", "3k"],
            [":CALCulate:IFBW:INDEx 0", ":CALCulate:EQLPf:INDEx 5"],
        ),
        # By the IFBW the analyzer has, 1.2 MHz.
        (["--low-pass", "60k"], [":CALCulate:EQLPf:INDEx 5"]),
        (["--low-pass", "off"], [":CALCulate:EQLPf:INDEx 0"]),
        ([], []),
    ],
)
def test_the_filters_given_are_set_and_no_other(
    monkeypatch: pytest.MonkeyPatch, options: list[str], sent: list[str]
) -> None:
    resource = modulation_analyzer()
    cli(monkeypatch, resource, *MEASURE, *options)
    assert [s for s in settings(resource) if s.startswith(":CALCulate")] == sent


def test_a_low_pass_the_analyzers_ifbw_does_not_give_is_refused_before_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = modulation_analyzer()
    with pytest.raises(ValueError, match=r"IFBW of 1\.2e\+06 Hz .* 60000, 200000 Hz"):
        cli(monkeypatch, resource, *MEASURE, "--low-pass", "3k")
    assert settings(resource) == []


def test_every_low_pass_is_found_again_by_its_hertz() -> None:
    for bandwidth_hz in IF_BANDWIDTHS_HZ:
        for divider in LOW_PASS_DIVIDERS:
            hz = low_pass_hz(if_bandwidth_hz=bandwidth_hz, divider=divider)
            assert math.isinf(hz) or hz == round(hz)
            assert (
                low_pass_divider(if_bandwidth_hz=bandwidth_hz, wanted_hz=hz) == divider
            )


def test_status_prints_the_filters(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = modulation_analyzer()
    resource.answers[":CALCulate:IFBW:INDEx?"] = "0"
    resource.answers[":CALCulate:EQLPf:INDEx?"] = "0"
    cli(monkeypatch, resource, "modulation-status")
    lines = capsys.readouterr().out.splitlines()
    assert "IFBW: 60000 Hz" in lines
    assert "low-pass: off" in lines
    assert opened(resource).demodulation().low_pass_hz == LOW_PASS_OFF_HZ


@pytest.mark.parametrize("answer", ["9", "-1", "0.5", ""])
def test_an_index_there_is_not_raises(answer: str) -> None:
    resource = modulation_analyzer()
    resource.answers[":CALCulate:IFBW:INDEx?"] = answer
    with pytest.raises(ValueError, match="IFBW:INDEx"):
        opened(resource).demodulation()


def test_a_result_is_read_and_starts_nothing() -> None:
    resource = modulation_analyzer()
    resource.answers[":ADEMod:STYLe?"] = "FM"
    driver = opened(resource)
    assert driver.read_result() == ModulationResult(
        modulation=Modulation.FM,
        carrier_power_dBm=-10.02,
        rate_hz=999.8,
        amount=50.2,
        sinad_dB=41.5,
        carrier_offset_hz=-38.6,
    )
    assert resource.written == [":ADEMod:STYLe?", ":READ:ADEMod?"]


@pytest.mark.parametrize("answer", ["", "1,2,3,4", "1,2,3,4,5,6", "1,2,----,4,5"])
def test_a_result_of_other_than_five_numbers_raises(answer: str) -> None:
    resource = modulation_analyzer()
    resource.answers[":READ:ADEMod?"] = answer
    with pytest.raises(ValueError, match=r":READ:ADEMod\? answered .* not 5 numbers"):
        opened(resource).read_result()


@pytest.mark.parametrize(
    ("argv", "match"),
    [
        (["--center", "1M"], "center"),
        (["--center", "9G"], "center"),
        (["--center", "1G", "--attenuation", "60"], "attenuation"),
        (["--center", "1G", "--average", "0"], "average count"),
        (["--center", "1G", "--average", "1001"], "average count"),
        (["--center", "1G", "--ifbw", "100k"], "IFBW 100000 Hz"),
        (["--center", "1G", "--ifbw", "60k", "--low-pass", "60k"], "low-pass 60000"),
        (["--center", "1G", "--low-pass", "3.1k"], "no IFBW gives it"),
    ],
)
def test_a_measurement_is_refused_before_the_analyzer_is_opened(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], match: str
) -> None:
    resource = modulation_analyzer()
    with pytest.raises(ValueError, match=match):
        cli(monkeypatch, resource, "modulation-measure", "am", *argv)
    assert resource.written == []


def test_a_carrier_the_model_found_has_not_is_refused_before_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = modulation_analyzer()
    with pytest.raises(ValueError, match="center"):
        cli(monkeypatch, resource, "modulation-measure", "am", "--center", "3G")
    assert settings(resource) == []


def test_a_measurement_not_done_in_time_clears_the_device() -> None:
    resource = modulation_analyzer()
    driver = opened(resource)
    clears = resource.clears
    resource.polls_until_done = 3
    with pytest.raises(TimeoutError, match=r"not done in 0\.1 s"):
        driver.take_measurement(timeout_s=0.1)
    assert resource.clears > clears


def test_a_marker_is_placed_and_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = modulation_analyzer()
    cli(monkeypatch, resource, "modulation-marker", "1m", "--trace", "2")
    assert settings(resource) == [
        ":TRACe2:MARKer1:ENABle ON",
        ":TRACe2:MARKer1:TYPE POSition",
        ":TRACe2:MARKer1:X 0.001",
    ]
    assert capsys.readouterr().out == "x 0.001\ny -10.5\n"


def test_a_marker_there_already_is_not_placed() -> None:
    resource = modulation_analyzer()
    driver = opened(resource)
    assert driver.read_marker(trace=1, x=0.0) == TraceMarker(x=0.0, y=49.5)
    assert ":TRACe1:MARKer1:X 0.0" not in resource.written
    with pytest.raises(ValueError, match="no trace 5"):
        driver.read_marker(trace=5, x=0.0)
