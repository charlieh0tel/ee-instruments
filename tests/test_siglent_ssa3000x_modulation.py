"""Analog modulation analysis by an SSA3000X Plus."""

import math
from collections import deque

import pytest
import pyvisa
from fake_scpi import FakeManager
from fake_siglent_ssa3000x import (
    RESOURCE,
    Clock,
    FakeEmiSSA,
    FakeModulationSSA,
    FakeSSA,
)

from ee_instruments import siglent_ssa3000x
from ee_instruments.scpi import ScpiError
from ee_instruments.siglent_ssa3000x_base import MODE_SETTLE_S, NoOption, WrongMode
from ee_instruments.siglent_ssa3000x_modulation import (
    HOLD_SETTLE_S,
    IF_BANDWIDTHS_HZ,
    LOW_PASS_DIVIDERS,
    LOW_PASS_OFF_HZ,
    WAVEFORM_POINTS,
    Modulation,
    ModulationResult,
    SiglentModulation,
    TraceMarker,
    WaveformNotHeld,
    low_pass_divider,
    low_pass_hz,
)

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

MEASURE = ("modulation-measure", "am", "--center", "100M")


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    return Clock(monkeypatch)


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
    resource = FakeModulationSSA()
    resource.answers[":SYSTem:OPTions?"] = "Meas,EMI,DM"
    with pytest.raises(NoOption, match="SSA3000XP-AMA"):
        cli(monkeypatch, resource, *argv)
    assert settings(resource) == []


def test_a_measurement_is_set_and_its_third_new_result_printed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeModulationSSA()
    cli(monkeypatch, resource, *MEASURE)
    assert settings(resource) == [
        ":ADEMod:STYLe AM",
        ":TRIGger:SOURce IMMediate",
        ":FREQuency:CENTer 100000000.0 Hz",
        ":POWer:ATTenuation:AUTO ON",
        ":AVERage OFF",
    ]
    assert resource.written.count(":READ:ADEMod?") == 4
    assert capsys.readouterr().out.splitlines() == [
        "carrier power: -10.02 dBm",
        "rate: 999.8 Hz",
        "depth: 50.2 %",
        "carrier offset: +/-38.6 Hz",
    ]


def test_status_prints_the_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeModulationSSA()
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
        "measuring: continuous",
        "trigger source: IMM",
    ]


def test_an_average_starts_anew_takes_its_count_and_prints_the_averages(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeModulationSSA()
    options = ["--average", "3", "--attenuation", "10"]
    cli(monkeypatch, resource, "modulation-measure", "fm", "--center", "1G", *options)
    sent = settings(resource)
    assert sent[:8] == [
        ":ADEMod:STYLe FM",
        ":TRIGger:SOURce IMMediate",
        ":FREQuency:CENTer 1000000000.0 Hz",
        ":POWer:ATTenuation:AUTO OFF",
        ":POWer:ATTenuation 10",
        ":AVERage:COUNt 3",
        ":AVERage ON",
        ":CALCulate:RESTart",
    ]
    # The one there was, and the count and 2 more.
    assert resource.written.count(":READ:ADEMod?") == 1 + 3 + 2
    assert resource.written[-1] == ":READ:ADEMod:AVG?"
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
    resource = FakeModulationSSA()
    cli(monkeypatch, resource, *MEASURE, *options)
    assert [s for s in settings(resource) if s.startswith(":CALCulate")] == sent


def test_a_low_pass_the_analyzers_ifbw_does_not_give_is_refused_before_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeModulationSSA()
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
    resource = FakeModulationSSA()
    resource.answers[":CALCulate:IFBW:INDEx?"] = "0"
    resource.answers[":CALCulate:EQLPf:INDEx?"] = "0"
    cli(monkeypatch, resource, "modulation-status")
    lines = capsys.readouterr().out.splitlines()
    assert "IFBW: 60000 Hz" in lines
    assert "low-pass: off" in lines
    assert opened(resource).demodulation().low_pass_hz == LOW_PASS_OFF_HZ


@pytest.mark.parametrize("answer", ["9", "-1", "0.5", ""])
def test_an_index_there_is_not_raises(answer: str) -> None:
    resource = FakeModulationSSA()
    resource.answers[":CALCulate:IFBW:INDEx?"] = answer
    with pytest.raises(ValueError, match="IFBW:INDEx"):
        opened(resource).demodulation()


def test_a_result_is_read_and_starts_nothing() -> None:
    resource = FakeModulationSSA()
    resource.answers[":ADEMod:STYLe?"] = "FM"
    driver = opened(resource)
    assert driver.read_result() == ModulationResult(
        modulation=Modulation.FM,
        carrier_power_dBm=-10.02,
        rate_hz=999.8,
        amount=50.2,
        displayed_sinad_dB=41.5,
        carrier_offset_hz=-38.6,
    )
    assert resource.written == [":ADEMod:STYLe?", ":READ:ADEMod?"]


@pytest.mark.parametrize("answer", ["", "1,2,3,4", "1,2,3,4,5,6", "1,2,----,4,5"])
def test_a_result_of_other_than_five_numbers_raises(answer: str) -> None:
    resource = FakeModulationSSA()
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
    resource = FakeModulationSSA()
    with pytest.raises(ValueError, match=match):
        cli(monkeypatch, resource, "modulation-measure", "am", *argv)
    assert resource.written == []


def test_a_carrier_the_model_found_has_not_is_refused_before_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeModulationSSA()
    with pytest.raises(ValueError, match="center"):
        cli(monkeypatch, resource, "modulation-measure", "am", "--center", "3G")
    assert settings(resource) == []


def test_the_result_is_the_third_new_one(clock: Clock) -> None:
    resource = FakeModulationSSA()
    driver = opened(resource)
    resource.reads_per_capture = 2
    # The first new one is still of the signal before.
    resource.amounts.extend(["50.3", "20.1", "20.2", "20.3"])
    assert driver.take_measurement().amount == 20.2
    assert not [sent for sent in resource.written if not sent.endswith("?")]


@pytest.mark.parametrize(
    ("ifbw", "low_pass", "expected_s"),
    # IFBW 60 kHz over 20, 3 kHz; over 2000, 30 Hz; off.
    [("0", "5", 10.96), ("0", "1", 26.8), ("0", "0", 10.808)],
)
def test_the_wait_is_by_the_low_pass_filter(
    clock: Clock, ifbw: str, low_pass: str, expected_s: float
) -> None:
    resource = FakeModulationSSA()
    resource.answers[":CALCulate:IFBW:INDEx?"] = ifbw
    resource.answers[":CALCulate:EQLPf:INDEx?"] = low_pass
    resource.measuring = False
    with pytest.raises(TimeoutError, match="0 new results of 3 .*mode modulation"):
        opened(resource).take_measurement()
    assert clock.now == pytest.approx(expected_s, abs=0.2)


def test_a_measurement_stopped_raises_and_the_mode_is_left(clock: Clock) -> None:
    resource = FakeModulationSSA()
    driver = opened(resource)
    resource.measuring = False
    with pytest.raises(TimeoutError, match=r"in 1 s: if .*stopped, `mode spectrum`"):
        driver.take_measurement(timeout_s=1.0)
    resource.answers[":TRIGger:SOURce?"] = "VID"
    with pytest.raises(TimeoutError, match="waits for a trigger, its source being VID"):
        driver.take_measurement(timeout_s=1.0)
    resource.answers[":INITiate:CONTinuous?"] = "0"
    before = clock.now
    with pytest.raises(TimeoutError, match=r"continuous is off: if .*mode modulation"):
        driver.take_measurement()
    assert clock.now == before
    assert not [sent for sent in resource.written if not sent.endswith("?")]


def test_a_measurement_after_a_power_up_sets_free_run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeModulationSSA()
    resource.answers[":TRIGger:SOURce?"] = "VID"
    cli(monkeypatch, resource, "modulation-status")
    assert "trigger source: VID" in capsys.readouterr().out.splitlines()
    cli(monkeypatch, resource, *MEASURE)
    assert "depth: 50.2 %" in capsys.readouterr().out.splitlines()


def test_a_measurement_alone_leaves_the_trigger_and_names_it() -> None:
    resource = FakeModulationSSA()
    driver = opened(resource)
    resource.answers[":TRIGger:SOURce?"] = "VID"
    with pytest.raises(TimeoutError, match="its source being VID, not free run"):
        driver.take_measurement()
    assert resource.answers[":TRIGger:SOURce?"] == "VID"


def modes_sent(resource: FakeSSA) -> list[str]:
    """The changes of the mode, and of continuous."""
    return [
        sent
        for sent in settings(resource)
        if sent.startswith((":INSTrument", ":INITiate"))
    ]


@pytest.mark.parametrize("mode", ["spectrum", "emi"])
def test_the_mode_entered_measuring_is_entered_once(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    resource = FakeModulationSSA()
    cli(monkeypatch, resource, "mode", mode)
    # As a sweep leaves it, which does not matter.
    resource.answers[":INITiate:CONTinuous?"] = "0"
    resource.written.clear()
    cli(monkeypatch, resource, "mode", "modulation")
    assert modes_sent(resource) == [":INSTrument MA"]
    cli(monkeypatch, resource, *MEASURE)


def test_the_mode_entered_stopped_is_entered_again_and_measures(
    monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    resource = FakeModulationSSA()
    # As Single at the front panel does.
    resource.answers[":INITiate:CONTinuous?"] = "0"
    resource.measuring = False
    with pytest.raises(TimeoutError, match="continuous is off"):
        cli(monkeypatch, resource, *MEASURE)
    cli(monkeypatch, resource, "mode", "spectrum")
    resource.written.clear()
    clock.slept.clear()
    cli(monkeypatch, resource, "mode", "modulation")
    # After each of the three changes.
    assert clock.slept == [MODE_SETTLE_S] * 3
    assert modes_sent(resource) == [
        ":INSTrument MA",
        ":INITiate:CONTinuous ON",
        ":INSTrument SA",
        ":INSTrument MA",
    ]
    cli(monkeypatch, resource, *MEASURE)


def test_a_marker_is_placed_and_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeModulationSSA()
    cli(monkeypatch, resource, "modulation-marker", "1m", "--trace", "2")
    assert settings(resource) == [
        ":TRACe2:MARKer1:ENABle ON",
        ":TRACe2:MARKer1:TYPE POSition",
        ":TRACe2:MARKer1:X 0.001",
    ]
    assert capsys.readouterr().out == "x 0.001\ny -10.5\n"


def test_a_marker_there_already_is_not_placed() -> None:
    resource = FakeModulationSSA()
    driver = opened(resource)
    assert driver.read_marker(trace=1, x=0.0) == TraceMarker(x=0.0, y=49.5)
    assert ":TRACe1:MARKer1:X 0.0" not in resource.written
    with pytest.raises(ValueError, match="no trace 5"):
        driver.read_marker(trace=5, x=0.0)


TRIGGERS = [":TRIGger:SOURce EXTernal", ":TRIGger:SOURce IMMediate"]


def triggers(resource: FakeSSA) -> list[str]:
    return [sent for sent in settings(resource) if sent.startswith(":TRIGger")]


def test_a_waveform_is_held_read_and_resumed(clock: Clock) -> None:
    resource = FakeModulationSSA()
    # IFBW 60 kHz, low-pass 3 kHz.
    resource.answers[":CALCulate:IFBW:INDEx?"] = "0"
    resource.answers[":CALCulate:EQLPf:INDEx?"] = "5"
    resource.waveform = lambda time_s: 3000.0 * time_s
    driver = opened(resource)
    samples = driver.read_waveform()
    assert len(samples) == WAVEFORM_POINTS
    assert samples[0].time_s == 0.0
    assert samples[-1].time_s == pytest.approx(0.01958 * 399 / 400)
    # Of one capture.
    assert all(s.value == pytest.approx(3000.0 * s.time_s) for s in samples)
    assert triggers(resource) == TRIGGERS
    assert clock.slept == [HOLD_SETTLE_S] * 2
    # Not for each point.
    assert resource.written.count("*ESR?") < 10
    # Again, the marker not where it was.
    assert len(driver.read_waveform()) == WAVEFORM_POINTS


def test_the_hold_waits_for_a_long_capture(clock: Clock) -> None:
    resource = FakeModulationSSA()
    resource.answers[":CALCulate:IFBW:INDEx?"] = "0"
    # 30 Hz.
    resource.answers[":CALCulate:EQLPf:INDEx?"] = "1"
    resource.waveform = lambda time_s: time_s
    opened(resource).read_waveform()
    assert clock.slept == [pytest.approx(4.2), HOLD_SETTLE_S]


def test_a_waveform_resumes_after_an_error() -> None:
    resource = FakeModulationSSA()
    resource.waveform = lambda time_s: math.nan
    driver = opened(resource)
    with pytest.raises(ValueError, match="MARKer1:Y"):
        driver.read_waveform()
    assert triggers(resource) == TRIGGERS
    resource.waveform = lambda time_s: 0.0
    resource.trace_s = 0.0
    resource.written.clear()
    with pytest.raises(ValueError, match="trace 1 ends at"):
        driver.read_waveform()
    assert triggers(resource) == TRIGGERS


def test_a_marker_refused_while_a_waveform_is_read_raises() -> None:
    resource = FakeModulationSSA()
    resource.waveform = lambda time_s: 0.0
    driver = opened(resource)
    resource.refused.add(":TRACe1:MARKer1:X")
    with pytest.raises(ScpiError, match="refused"):
        driver.read_waveform()
    assert triggers(resource) == TRIGGERS


def test_a_waveform_not_held_raises_and_resumes() -> None:
    resource = FakeModulationSSA()
    resource.waveform = lambda time_s: 0.0
    driver = opened(resource)
    resource.sequences[":READ:ADEMod?"] = deque(["1,1,1,1,1", "1,1,1,2,1"])
    with pytest.raises(WaveformNotHeld):
        driver.read_waveform()
    assert triggers(resource) == TRIGGERS
