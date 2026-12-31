"""The EMI measurement mode of an SSA3000X Plus."""

from pathlib import Path

import pytest
import pyvisa
from fake_scpi import FakeManager
from fake_siglent_ssa3000x import EMI_BANDS, RESOURCE, FakeEmiSSA, FakeSSA

from ee_instruments import siglent_ssa3000x
from ee_instruments.scpi import ScpiError, SettingsMismatch
from ee_instruments.siglent_ssa3000x_base import LimitPoint, NoOption, WrongMode
from ee_instruments.siglent_ssa3000x_emi import (
    BAND_FREQUENCIES,
    CisprBand,
    EmiDetector,
    EmiSequence,
    Scan,
    SiglentEmi,
    highest,
)
from ee_instruments.spectrum_analyzer import AmplitudeUnit, StartStop, Trace

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

INITIATE = ":INITiate:IMMediate"


def opened(resource: FakeSSA) -> SiglentEmi:
    driver = SiglentEmi(FakeManager(resource), RESOURCE).open()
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


def scan(**changes: object) -> Scan:
    given: dict[str, object] = {
        "frequency": CisprBand.C,
        "detectors": (EmiDetector.PEAK,),
        "reference_level_dBm": 0.0,
        **changes,
    }
    return Scan(**given)  # type: ignore[arg-type]


def test_the_bands_are_the_user_manuals() -> None:
    assert {
        band.value: (ends.start_hz, ends.stop_hz)
        for band, ends in BAND_FREQUENCIES.items()
    } == EMI_BANDS


@pytest.mark.parametrize(
    "argv",
    [
        ["emi-scan", "--band", "C"],
        ["emi-trace"],
        ["emi-status"],
        ["emi-limit-line", "1", "off"],
        ["emi-limit-test", "read"],
        ["emi-meters", "100M"],
        ["emi-meter", "1", "on"],
        ["emi-read-meters"],
    ],
)
def test_each_verb_is_refused_in_the_spectrum_mode_and_without_the_option(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    resource = FakeSSA()
    with pytest.raises(WrongMode, match="mode emi"):
        cli(monkeypatch, resource, *argv)
    assert settings(resource) == []
    resource = FakeEmiSSA()
    resource.answers[":SYSTem:OPTions?"] = "Meas,TG"
    with pytest.raises(NoOption, match="SSA3000XP-EMI"):
        cli(monkeypatch, resource, *argv)
    assert settings(resource) == []


def test_emi_scan_sets_a_band_scans_and_prints_each_detectors_highest_point(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeEmiSSA()
    detectors = ["--detector", "peak", "--detector", "quasi-peak"]
    cli(monkeypatch, resource, "emi-scan", "--band", "C", *detectors)
    assert settings(resource) == [
        ":FSCan:RANGe CISC",
        ":POWer:ATTenuation:AUTO ON",
        ":DISPlay:FSCan:VIEW:WINDow:TRACe:Y:RLEVel 0.0 DBM",
        ":FSCan:SCAN:BWIDth:AUTO ON",
        ":FSCan:SCAN:PRBW:AUTO ON",
        ":DETector:TRACe1 POSitive",
        ":TRACe1:FSCan:TYPE WRITe",
        ":DETector:TRACe2 QPEak",
        ":TRACe2:FSCan:TYPE WRITe",
        ":TRACe3:FSCan:TYPE BLANk",
        ":FSCan:SEQuence SCAN",
        ":INITiate2:CONTinuous OFF",
        INITIATE,
        "*OPC",
        ":FORMat ASCii",
        ":FORMat ASCii",
    ]
    assert capsys.readouterr().out == (
        "peak 99960000.0 Hz 87.0 dBuV\nquasi-peak 99960000.0 Hz 86.0 dBuV\n"
    )


def test_emi_scan_sets_every_option(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = FakeEmiSSA()
    cli(
        monkeypatch,
        resource,
        *("emi-scan", "--start", "99M", "--stop", "101M", "--rbw", "9k"),
        *("--points-per-rbw", "2", "--dwell", "10m", "--attenuation", "10"),
        *("--reference-level", "-30", "--preamp", "on", "--detector", "average"),
    )
    assert settings(resource)[:10] == [
        ":POWer:GAIN ON",
        ":FREQuency:STARt 99000000.0 Hz",
        ":FREQuency:STOP 101000000.0 Hz",
        ":POWer:ATTenuation:AUTO OFF",
        ":POWer:ATTenuation 10",
        ":DISPlay:FSCan:VIEW:WINDow:TRACe:Y:RLEVel -30.0 DBM",
        ":FSCan:SCAN:BWIDth:AUTO OFF",
        ":FSCan:SCAN:BWIDth 9000.0 Hz",
        ":FSCan:SCAN:PRBW:AUTO OFF",
        ":FSCan:SCAN:PRBW 2.0",
    ]
    assert ":FSCan:SCAN:TIME 0.01 s" in resource.written
    assert ":DETector:TRACe1 EAVerage" in resource.written


@pytest.mark.parametrize(
    ("argv", "match"),
    [
        ([], "--band, or --start and --stop"),
        (["--start", "30M"], "--band, or --start and --stop"),
        (["--band", "C", "--start", "30M", "--stop", "40M"], "--band, or"),
        (["--band", "C", "--rbw", "10k"], "resolution bandwidth 10000 Hz"),
        (["--band", "C", "--points-per-rbw", "4"], "4 points in"),
        (["--band", "C", "--dwell", "20"], "dwell time"),
        (["--band", "C", "--attenuation", "60"], "attenuation 60"),
        (["--band", "C", "--reference-level", "40"], "reference level"),
        (["--band", "C", "--attenuation", "10"], "the highest at 10 dB"),
        (
            ["--band", "C", "--attenuation", "20", "--preamp", "on"],
            "preamplifier on",
        ),
        (["--band", "C", "--rbw", "9k", "--points-per-rbw", "1"], "scan points"),
        (["--start", "1M", "--stop", "1.00005M"], "span 50 Hz"),
        (["--start", "1M", "--stop", "9G"], "not within"),
        (["--band", "C", "--detector", "peak", "--detector", "peak"], "twice"),
    ],
)
def test_emi_scan_is_refused_before_the_analyzer_is_opened(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], match: str
) -> None:
    resource = FakeEmiSSA()
    with pytest.raises(ValueError, match=match):
        cli(monkeypatch, resource, "emi-scan", *argv)
    assert resource.written == []


def test_a_scan_the_model_found_has_not_is_refused_before_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeEmiSSA()
    ends = ["--start", "1G", "--stop", "3G"]
    with pytest.raises(ValueError, match="not within"):
        cli(monkeypatch, resource, "emi-scan", *ends, "--preamp", "on")
    assert settings(resource) == []


def test_a_reference_level_the_preamplifier_does_not_allow_is_refused() -> None:
    resource = FakeEmiSSA()
    driver = opened(resource)
    resource.answers[":POWer:GAIN?"] = "1"
    with pytest.raises(ValueError, match="preamplifier on"):
        driver.set_scan(scan(attenuation_dB=20))
    assert settings(resource) == []


@pytest.mark.parametrize("count", [0, 4])
def test_a_scan_has_one_to_three_detectors(count: int) -> None:
    with pytest.raises(ValueError, match=f"{count} detectors"):
        SiglentEmi(FakeManager(FakeEmiSSA()), RESOURCE).check_scan(
            scan(detectors=(EmiDetector.PEAK,) * count)
        )


def test_the_wait_is_by_the_dwell_the_points_the_traces_and_the_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeEmiSSA()
    resource.answers |= {":TRACe2:FSCan:TYPE?": "WRIT", ":SWEep:COUNt?": "3"}
    driver = opened(resource)
    waits: list[float] = []
    monkeypatch.setattr(
        driver, "_initiate", lambda *, timeout_s: waits.append(timeout_s)
    )
    driver.take_scan()
    driver.take_scan(timeout_s=5.0)
    # 2251 points of 1 ms, by 2 traces and 3 scans, and 10 s.
    assert waits == pytest.approx([23.506, 5.0])


@pytest.mark.parametrize("answer", ["1.000000000E-02s", "0.01", "1E-2 s"])
def test_a_dwell_time_is_read_with_its_unit_or_without(answer: str) -> None:
    resource = FakeEmiSSA()
    driver = opened(resource)
    resource.answers[":FSCan:SCAN:TIME?"] = answer
    assert driver.scan().dwell_s == 0.01


@pytest.mark.parametrize("answer", ["10ms", "s", ""])
def test_a_dwell_time_in_another_unit_is_refused(answer: str) -> None:
    resource = FakeEmiSSA()
    driver = opened(resource)
    resource.answers[":FSCan:SCAN:TIME?"] = answer
    with pytest.raises(ValueError, match="SCAN:TIME"):
        driver.scan()


def test_a_dwell_time_set_is_read_back_and_the_points_are_rounded_up() -> None:
    resource = FakeEmiSSA()
    driver = opened(resource)
    ends = StartStop(start_hz=99e6, stop_hz=101e6)
    driver.set_scan(scan(frequency=ends, resolution_bandwidth_hz=9e3, dwell_s=0.05))
    state = driver.scan()
    # As an SSA3021X Plus answered.
    assert (state.dwell_s, state.points) == (0.05, 224)


def test_a_scan_not_done_in_time_clears_the_device() -> None:
    resource = FakeEmiSSA()
    driver = opened(resource)
    clears = resource.clears
    resource.polls_until_done = 3
    with pytest.raises(TimeoutError, match=r"not done in 0\.1 s"):
        driver.take_scan(timeout_s=0.1)
    assert resource.clears > clears


def test_a_sequence_is_selected() -> None:
    resource = FakeEmiSSA()
    opened(resource).set_sequence(sequence=EmiSequence.SCAN_SEARCH_MEASURE)
    assert settings(resource) == [":FSCan:SEQuence SSAMeasure"]


def test_emi_trace_writes_a_trace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = FakeEmiSSA()
    resource.answers[":TRACe1:FSCan:DATA?"] = "20,30.5,"
    resource.answers |= {
        ":FREQuency:STARt?": "1000000",
        ":FREQuency:STOP?": "1120000",
    }
    file = tmp_path / "trace.csv"
    cli(monkeypatch, resource, "emi-trace", str(file))
    assert file.read_text() == (
        "frequency_hz,amplitude_dBuV\n1000000.0,20.0\n1120000.0,30.5\n"
    )


def test_a_trace_blanked_or_of_other_points_is_refused() -> None:
    resource = FakeEmiSSA()
    driver = opened(resource)
    with pytest.raises(ValueError, match="trace 2 is blanked"):
        driver.trace(trace=2)
    with pytest.raises(ValueError, match="no trace 4"):
        driver.trace(trace=4)
    resource.answers[":TRACe1:FSCan:DATA?"] = "20,30"
    with pytest.raises(ValueError, match="2 points, not 2251"):
        driver.trace(trace=1)


def test_the_highest_point_is_the_first_of_equals() -> None:
    trace = Trace(
        start_hz=0.0,
        stop_hz=30.0,
        amplitudes=(1.0, 5.0, 5.0, 2.0),
        unit=AmplitudeUnit.DBUV,
    )
    found = highest(trace)
    assert (found.frequency_hz, found.amplitude, found.unit) == (10.0, 5.0, "dBuV")


def test_emi_status_prints_the_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cli(monkeypatch, FakeEmiSSA(), "emi-status")
    printed = capsys.readouterr().out.splitlines()
    for line in (
        "start: 3e+07 Hz",
        "resolution bandwidth: 120000 Hz (auto)",
        "points: 2251",
        "dwell time: 0.001 s",
        "sequence: scan",
        "trace 1: write, peak",
        "trace 2: blank, quasi-peak",
        "meters: 1.65e+08 Hz, continuous",
        "meters' resolution bandwidth: 9000 Hz (auto)",
        "meter 3: on, average, 0.01 s, limit 60 dBuV off",
    ):
        assert line in printed


def test_a_limit_line_is_set_then_turned_on(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = FakeEmiSSA()
    points = "30M:40,300M:47"
    options = ["--margin", "-6", "--trace", "2"]
    cli(
        monkeypatch, resource, "emi-limit-line", "1", "on", "--points", points, *options
    )
    assert settings(resource) == [
        ":CALCulate:FSCan:LLINe1:MODE POINt",
        ":CALCulate:FSCan:LLINe1:DATA 30000000.0,-66.9897,300000000.0,-59.9897",
        ":CALCulate:FSCan:LLINe1:MARGin -6.0",
        ":CALCulate:FSCan:LLINe1:MARGin:STATe ON",
        ":CALCulate:FSCan:LLINe1:TRACe 2",
        ":CALCulate:FSCan:LLINe1:DISPlay ON",
    ]
    resource = FakeEmiSSA()
    cli(monkeypatch, resource, "emi-limit-line", "3", "on", "--level", "60")
    assert settings(resource) == [
        ":CALCulate:FSCan:LLINe3:MODE LINE",
        ":CALCulate:FSCan:LLINe3:Y -46.9897",
        ":CALCulate:FSCan:LLINe3:DISPlay ON",
    ]
    cli(monkeypatch, resource, "emi-limit-line", "3", "off")
    assert settings(resource)[-1] == ":CALCulate:FSCan:LLINe3:DISPlay OFF"


def test_limit_points_are_read_back_and_their_error_bit_dropped() -> None:
    resource = FakeEmiSSA()
    driver = opened(resource)
    points = [
        LimitPoint(frequency_hz=99e6, level=60.0),
        LimitPoint(frequency_hz=101e6, level=60.0),
    ]
    driver.set_limit_points(line=1, points=points)
    assert driver.errors() == []
    resource.takes_points = False
    driver.set_limit_points(line=1, points=points)
    for others in (points[:1], [points[0], LimitPoint(frequency_hz=101e6, level=61)]):
        with pytest.raises(SettingsMismatch, match="LLINe1:DATA: expected"):
            driver.set_limit_points(line=1, points=others)
    assert driver.errors() == []


@pytest.mark.parametrize(
    ("argv", "match"),
    [
        (["off", "--level", "40"], "with on"),
        (["on", "--margin", "3"], "margin"),
        (["on", "--points", "40M:40,30M:40"], "below the one before"),
    ],
)
def test_a_limit_line_is_refused_before_the_analyzer_is_opened(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], match: str
) -> None:
    resource = FakeEmiSSA()
    with pytest.raises(ValueError, match=match):
        cli(monkeypatch, resource, "emi-limit-line", "1", *argv)
    assert resource.written == []


def test_the_driver_refuses_what_it_has_not() -> None:
    resource = FakeEmiSSA()
    driver = opened(resource)
    point = LimitPoint(frequency_hz=30e6, level=40.0)
    with pytest.raises(ValueError, match="no limit line 4"):
        driver.set_limit_points(line=4, points=[point])
    with pytest.raises(ValueError, match="no meter 0"):
        driver.turn_meter(meter=0, on=True)
    with pytest.raises(ValueError, match="no trace 4"):
        driver.set_limit_trace(line=1, trace=4)
    assert resource.written == []


def test_the_limit_test_is_turned_on_after_a_line_and_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeEmiSSA()
    with pytest.raises(ValueError, match="test is off"):
        cli(monkeypatch, resource, "emi-limit-test", "read")
    with pytest.raises(ValueError, match="turn one on before"):
        cli(monkeypatch, resource, "emi-limit-test", "on")
    assert settings(resource) == []
    cli(monkeypatch, resource, "emi-limit-line", "3", "on")
    cli(monkeypatch, resource, "emi-limit-test", "on")
    assert settings(resource)[-1] == ":CALCulate:LLINe:TEST ON"
    for answer, printed in (("1", "pass\n"), ("0", "fail\n")):
        resource.answers[":CALCulate:LLINe:FAIL?"] = answer
        cli(monkeypatch, resource, "emi-limit-test", "read")
        assert capsys.readouterr().out == printed
    cli(monkeypatch, resource, "emi-limit-line", "3", "off")
    with pytest.raises(ValueError, match="test is off"):
        cli(monkeypatch, resource, "emi-limit-test", "read")
    cli(monkeypatch, resource, "emi-limit-test", "off")


def test_the_limit_test_is_not_read_with_no_line_on() -> None:
    resource = FakeEmiSSA()
    resource.answers[":CALCulate:LLINe:TEST?"] = "1"
    with pytest.raises(ValueError, match="no limit line is on"):
        opened(resource).limit_test_passed()


def test_a_meters_limit_is_read_back_in_dbuv() -> None:
    driver = opened(FakeEmiSSA())
    driver.set_meter_limit(meter=2, level_dBuV=40.5)
    assert [meter.limit_dBuV for meter in driver.meters().meters] == pytest.approx(
        [60, 40.5, 60], abs=0.005
    )


def test_the_meters_that_are_on_are_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeEmiSSA()
    resource.answers[":DISPlay:METer2?"] = "0"
    cli(monkeypatch, resource, "emi-read-meters")
    assert capsys.readouterr().out == "meter 1: 85.3 dBuV\nmeter 3: 84.8 dBuV\n"
    cli(monkeypatch, resource, "emi-read-meters", "--peak-hold")
    assert capsys.readouterr().out == "meter 1: 85.5 dBuV\nmeter 3: 85 dBuV\n"
    assert settings(resource) == []
    for meter in (1, 3):
        resource.answers[f":DISPlay:METer{meter}?"] = "0"
    with pytest.raises(ValueError, match="no meter is on"):
        cli(monkeypatch, resource, "emi-read-meters")


def test_the_meters_answer_of_other_than_three_levels_raises() -> None:
    resource = FakeEmiSSA()
    resource.answers[":CALCulate:METer:POWer?"] = "85.3,81.9"
    with pytest.raises(ValueError, match=r"METer:POWer\? answered '85\.3,81\.9'"):
        opened(resource).read_meters()


def test_the_meters_are_set(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = FakeEmiSSA()
    cli(monkeypatch, resource, "emi-meters", "100M", "--rbw", "120k")
    assert settings(resource) == [
        ":FREQuency:CENTer 100000000.0 Hz",
        ":BWIDth:AUTO OFF",
        ":BWIDth 120000.0 Hz",
        ":INITiate:CONTinuous ON",
    ]
    resource = FakeEmiSSA()
    options = ["--detector", "quasi-peak", "--dwell", "50m", "--limit", "40"]
    cli(monkeypatch, resource, "emi-meter", "2", "on", *options)
    assert settings(resource) == [
        ":METer2:DETector QPEak",
        ":METer2:DETector:DWELl 0.05 s",
        ":CALCulate:METer2:LIMit 40.0 DBUV",
        ":CALCulate:METer2:LIMit:STATe ON",
        ":DISPlay:METer2 ON",
    ]
    resource = FakeEmiSSA()
    cli(monkeypatch, resource, "emi-meter", "1", "on", "--limit-line", "2")
    assert settings(resource)[0] == ":CALCulate:METer1:LIMit:ULLine LIMit2"
    resource = FakeEmiSSA()
    cli(monkeypatch, resource, "emi-meter", "1", "off", "--no-limit")
    assert settings(resource) == [
        ":CALCulate:METer1:LIMit:STATe OFF",
        ":DISPlay:METer1 OFF",
    ]


@pytest.mark.parametrize(
    ("argv", "match"),
    [
        (["emi-meters", "9G"], "meters"),
        (["emi-meters", "1G", "--rbw", "10k"], "resolution bandwidth"),
        (["emi-meter", "1", "on", "--dwell", "11"], "dwell"),
    ],
)
def test_the_meters_are_refused_before_the_analyzer_is_opened(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], match: str
) -> None:
    resource = FakeEmiSSA()
    with pytest.raises(ValueError, match=match):
        cli(monkeypatch, resource, *argv)
    assert resource.written == []


def test_a_setting_the_analyzer_refuses_is_an_error() -> None:
    resource = FakeEmiSSA()
    driver = opened(resource)
    resource.refused.add(":FSCan:RANGe")
    with pytest.raises(ScpiError, match="command error"):
        driver.set_scan(scan())


def test_a_start_and_a_stop_are_sent_as_they_are() -> None:
    resource = FakeEmiSSA()
    opened(resource).set_scan(
        scan(frequency=StartStop(start_hz=1e6, stop_hz=2e6), dwell_s=0.1)
    )
    assert settings(resource)[:2] == [
        ":FREQuency:STARt 1000000.0 Hz",
        ":FREQuency:STOP 2000000.0 Hz",
    ]
