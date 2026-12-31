"""Analog modulation analysis by an SSA3000X Plus."""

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
from ee_instruments.siglent_ssa3000x_modulation import SiglentModulation, TraceMarker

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


def test_a_measurement_is_set_taken_once_and_its_settings_printed(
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
    assert capsys.readouterr().out.splitlines() == [
        "modulation: am",
        "center: 1e+08 Hz",
        "span: 1.30808e+07 Hz",
        "equivalent bandwidth: 100000 Hz",
        "attenuation: 20 dB (auto)",
        "averaging: off",
        "average count: 10",
        "sweep: single",
    ]


def test_an_average_starts_anew_and_takes_its_count(
    monkeypatch: pytest.MonkeyPatch,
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


@pytest.mark.parametrize(
    ("argv", "match"),
    [
        (["--center", "1M"], "center"),
        (["--center", "9G"], "center"),
        (["--center", "1G", "--attenuation", "60"], "attenuation"),
        (["--center", "1G", "--average", "0"], "average count"),
        (["--center", "1G", "--average", "1001"], "average count"),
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
