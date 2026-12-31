import logging
import time
from pathlib import Path
from typing import Any

import pytest
import pyvisa
from fake_scpi import FakeManager
from fake_siglent_ssa3000x import IDN, RESOURCE, FakeSSA, analyzer

from ee_instruments import noise_marker, siglent_ssa3000x
from ee_instruments.scpi import ScpiError
from ee_instruments.siglent_ssa3000x import (
    DETECTORS,
    MARKER_HZ,
    TRACE_DATA,
    TRACE_POINTS,
    AverageType,
    Settings,
    SiglentSSA3000X,
    TraceDetector,
    commands,
    parse_trace,
)
from ee_instruments.siglent_ssa3000x_base import (
    MODELS,
    POLL_S,
    WIDEST_MODEL,
    TraceMode,
)
from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    CenterSpan,
    Detector,
    MarkerState,
    Normalization,
    NoTrackingGenerator,
    StartStop,
    Sweep,
    SweepState,
    TrackingGeneratorState,
)

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

# What set() sends after its commands.
CHECKED = ["*ESR?"]
# What waiting for one sweep sends.
SWEPT = ["*ESR?", ":INITiate:IMMediate", "*OPC", "*ESR?", "*ESR?"]
# What puts marker 1 on trace 1 as a normal marker reading frequency.
MARKER_SETUP = [
    ":CALCulate:MARKer1:STATe ON",
    ":CALCulate:MARKer1:MODE POSition",
    ":CALCulate:MARKer1:TRACe 1",
    ":CALCulate:MARKer1:FUNCtion OFF",
    ":CALCulate:MARKer1:X:READout FREQuency",
]
# What the marker's place is read by before it is placed.
MARKER_SPAN = [":FREQuency:STOP?", ":FREQuency:STARt?"]
MARKER_X = ":CALCulate:MARKer1:X"
MARKER_READ = [
    ":CALCulate:MARKer1:X?",
    ":CALCulate:MARKer1:Y?",
    ":UNIT:POWer?",
    ":CALCulate:NTData?",
]
# 100 MHz, 1 MHz wide, everything else left to the analyzer.
SWEEP: dict[str, Any] = {
    "frequency": CenterSpan(center_hz=100e6, span_hz=1e6),
    "reference_level_dBm": 0.0,
    "detector": Detector.NORMAL,
}


class Clock:
    """A clock that sleeping advances, in place of the time module's."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 0.0
        # Each sleep's length, in order.
        self.slept: list[float] = []
        monkeypatch.setattr(time, "monotonic", lambda: self.now)
        monkeypatch.setattr(time, "sleep", self.sleep)

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_every_models_limits_are_within_the_widest_models() -> None:
    assert all(limits.within(MODELS[WIDEST_MODEL]) for limits in MODELS.values())
    assert not MODELS[WIDEST_MODEL].within(MODELS["SSA3021X Plus"])


def test_the_limits_are_the_data_sheets() -> None:
    assert {name: limits.frequency_range_hz[1] for name, limits in MODELS.items()} == {
        "SSA3015X Plus": 1.5e9,
        "SSA3021X Plus": 2.1e9,
        "SSA3032X Plus": 3.2e9,
        "SSA3075X Plus": 7.5e9,
    }
    owned, widest = MODELS["SSA3021X Plus"], MODELS[WIDEST_MODEL]
    assert owned.resolution_bandwidths_hz[:3] == (1.0, 3.0, 10.0)
    assert owned.resolution_bandwidths_hz[-2:] == (300e3, 1e6)
    assert owned.video_bandwidths_hz[-2:] == (1e6, 3e6)
    assert widest.resolution_bandwidths_hz[-1] == 3e6
    assert widest.video_bandwidths_hz[-1] == 10e6
    assert owned.attenuations_dB == tuple(range(51))
    assert MODELS["SSA3015X Plus"].attenuations_dB == tuple(range(31))
    assert MODELS["SSA3015X Plus"].reference_level_range_dBm == (-200.0, 20.0)
    assert owned.sweep_time_range_s == (1e-3, 2100.0)


def test_the_class_has_the_widest_models_limits() -> None:
    widest = MODELS[WIDEST_MODEL]
    assert widest.frequency_range_hz == SiglentSSA3000X.FREQUENCY_RANGE_HZ
    assert widest.video_bandwidths_hz == SiglentSSA3000X.VIDEO_BANDWIDTHS_HZ
    assert tuple(Detector) == SiglentSSA3000X.DETECTORS


def test_open_clears_reads_the_status_register_and_identifies() -> None:
    resource = FakeSSA()
    resource.errors.append("left from before")
    spectrum = SiglentSSA3000X(FakeManager(resource), RESOURCE).open()
    assert resource.clears
    assert resource.written == ["*ESR?", "*CLS", "*IDN?", ":INSTrument?"]
    assert spectrum.errors_at_open == ["command error (*ESR? bit 5)"]
    assert spectrum.model == "SSA3021X Plus"


def test_an_opened_analyzer_has_its_models_limits() -> None:
    spectrum, _ = analyzer()
    assert spectrum.FREQUENCY_RANGE_HZ == (0.0, 2.1e9)
    assert spectrum.SWEEP_TIME_RANGE_S == (1e-3, 2100.0)
    assert spectrum.ZERO_SPAN_SWEEP_TIME_RANGE_S == (1e-3, 2100.0)
    assert spectrum.RESOLUTION_BANDWIDTHS_HZ[-1] == 1e6
    assert spectrum.VIDEO_BANDWIDTHS_HZ[-1] == 3e6
    assert SiglentSSA3000X.FREQUENCY_RANGE_HZ == (0.0, 7.5e9)


def test_a_model_not_in_the_table_keeps_the_widest_limits_and_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        spectrum, _ = analyzer("Siglent Technologies,SVA1032X,SVA0000,3.2")
    assert spectrum.model == "SVA1032X"
    assert spectrum.FREQUENCY_RANGE_HZ == (0.0, 7.5e9)
    assert "model 'SVA1032X' is not one of" in caplog.text


def test_an_identity_of_other_fields_fails_the_open_and_closes() -> None:
    resource = FakeSSA("no identity")
    with pytest.raises(ValueError, match="not an identity"):
        SiglentSSA3000X(FakeManager(resource), RESOURCE).open()
    assert resource.closed


@pytest.mark.parametrize(
    ("register", "errors"),
    [
        ("0", []),
        ("1", []),
        ("+32", ["command error (*ESR? bit 5)"]),
        (
            "60",
            [
                "query error (*ESR? bit 2)",
                "device dependent error (*ESR? bit 3)",
                "execution error (*ESR? bit 4)",
                "command error (*ESR? bit 5)",
            ],
        ),
        ("128", []),
    ],
)
def test_errors_are_the_error_bits_of_the_status_register(
    monkeypatch: pytest.MonkeyPatch, register: str, errors: list[str]
) -> None:
    spectrum, resource = analyzer()
    monkeypatch.setattr(resource, "_answer", lambda query: register)
    assert spectrum.errors() == errors
    assert resource.written == ["*ESR?"]


def test_a_status_register_that_is_no_number_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spectrum, resource = analyzer()
    monkeypatch.setattr(resource, "_answer", lambda query: "none")
    with pytest.raises(ValueError, match=r"\*ESR\? answered 'none'"):
        spectrum.errors()


def test_set_sweep_sends_center_then_span_and_reads_nothing_back() -> None:
    spectrum, resource = analyzer()
    spectrum.set_sweep(Sweep(**SWEEP))
    assert resource.written == [
        ":POWer:GAIN?",
        ":FREQuency:CENTer 100000000.0 Hz",
        ":FREQuency:SPAN 1000000.0 Hz",
        ":POWer:ATTenuation:AUTO ON",
        ":DISPlay:WINDow:TRACe:Y:RLEVel 0.0 DBM",
        ":BWIDth:AUTO ON",
        ":BWIDth:VIDeo:AUTO ON",
        ":SWEep:TIME:AUTO ON",
        ":DETector:TRACe1 NORMal",
        *CHECKED,
    ]


def test_set_sweep_uncouples_each_setting_given_then_sets_it() -> None:
    spectrum, resource = analyzer()
    spectrum.set_sweep(
        Sweep(
            frequency=StartStop(start_hz=88e6, stop_hz=108e6),
            reference_level_dBm=-20.0,
            detector=Detector.SAMPLE,
            attenuation_dB=10,
            resolution_bandwidth_hz=10e3,
            video_bandwidth_hz=3e3,
            sweep_time_s=0.5,
            division_dB=5,
        )
    )
    assert resource.written == [
        ":POWer:GAIN?",
        ":FREQuency:STARt 88000000.0 Hz",
        ":FREQuency:STOP 108000000.0 Hz",
        ":POWer:ATTenuation:AUTO OFF",
        ":POWer:ATTenuation 10",
        ":DISPlay:WINDow:TRACe:Y:RLEVel -20.0 DBM",
        ":BWIDth:AUTO OFF",
        ":BWIDth 10000.0 Hz",
        ":BWIDth:VIDeo:AUTO OFF",
        ":BWIDth:VIDeo 3000.0 Hz",
        ":SWEep:TIME:AUTO OFF",
        ":SWEep:TIME 0.5 s",
        ":DETector:TRACe1 SAMPle",
        ":DISPlay:WINDow:TRACe:Y:PDIVision 5.0 dB",
        *CHECKED,
    ]


def test_zero_span_is_a_span_of_zero() -> None:
    sent = commands(
        Sweep(**{**SWEEP, "frequency": CenterSpan(center_hz=100e6, span_hz=0.0)})
    )
    assert sent[:2] == [":FREQuency:CENTer 100000000.0 Hz", ":FREQuency:SPAN 0.0 Hz"]


@pytest.mark.parametrize(
    ("detector", "keyword"),
    [
        (Detector.NORMAL, "NORMal"),
        (Detector.POSITIVE_PEAK, "POSitive"),
        (Detector.NEGATIVE_PEAK, "NEGative"),
        (Detector.SAMPLE, "SAMPle"),
        (Detector.AVERAGE, "AVERage"),
        (Detector.QUASI_PEAK, "QUASi"),
    ],
)
def test_each_detector_has_its_keyword(detector: Detector, keyword: str) -> None:
    assert commands(Sweep(**{**SWEEP, "detector": detector}))[-1] == (
        f":DETector:TRACe1 {keyword}"
    )
    assert set(DETECTORS) == set(Detector)
    assert set(DETECTORS.values()) == set(TraceDetector)


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"frequency": CenterSpan(center_hz=2.1e9, span_hz=1e6)}, "not within"),
        ({"frequency": StartStop(start_hz=1e9, stop_hz=3.2e9)}, "not within"),
        ({"frequency": CenterSpan(center_hz=100e6, span_hz=99.0)}, "span"),
        ({"reference_level_dBm": 30.5}, "reference level"),
        ({"reference_level_dBm": -200.5}, "reference level"),
        ({"attenuation_dB": 51}, "attenuation"),
        ({"attenuation_dB": -1}, "attenuation"),
        ({"resolution_bandwidth_hz": 3e6}, "resolution bandwidth"),
        ({"resolution_bandwidth_hz": 2e3}, "resolution bandwidth"),
        ({"video_bandwidth_hz": 10e6}, "video bandwidth"),
        ({"sweep_time_s": 0.9e-3}, "sweep time"),
        ({"sweep_time_s": 2100.5}, "sweep time"),
        ({"division_dB": 11}, "log scale"),
    ],
)
def test_a_sweep_outside_the_models_limits_raises_before_sending(
    changes: dict[str, Any], match: str
) -> None:
    spectrum, resource = analyzer()
    with pytest.raises(ValueError, match=match):
        spectrum.set_sweep(Sweep(**{**SWEEP, **changes}))
    assert resource.written == []


@pytest.mark.parametrize(
    "changes",
    [
        {"frequency": StartStop(start_hz=0.0, stop_hz=2.1e9)},
        {"frequency": CenterSpan(center_hz=2.1e9, span_hz=0.0)},
        {"reference_level_dBm": 30.0},
        {"reference_level_dBm": -200.0},
        {"attenuation_dB": 50},
        {"attenuation_dB": 0, "reference_level_dBm": -20.0},
        {"resolution_bandwidth_hz": 1.0, "video_bandwidth_hz": 3e6},
        {"sweep_time_s": 1e-3},
        {"sweep_time_s": 2100.0},
        {"division_dB": 1},
        {"division_dB": 10},
    ],
)
def test_a_sweep_at_the_models_limits_is_taken(changes: dict[str, Any]) -> None:
    spectrum, resource = analyzer()
    spectrum.set_sweep(Sweep(**{**SWEEP, **changes}))
    assert resource.written[-1:] == CHECKED


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"frequency": CenterSpan(center_hz=7.5e9, span_hz=1e6)}, "not within"),
        ({"attenuation_dB": 51}, "attenuation"),
        ({"resolution_bandwidth_hz": 10e6}, "resolution bandwidth"),
        ({"sweep_time_s": 7501.0}, "sweep time"),
    ],
)
def test_an_analyzer_not_opened_refuses_what_no_model_takes(
    changes: dict[str, Any], match: str
) -> None:
    spectrum = SiglentSSA3000X(FakeManager(FakeSSA()), RESOURCE)
    with pytest.raises(ValueError, match=match):
        spectrum.check_sweep(Sweep(**{**SWEEP, **changes}))
    # What the widest model takes passes until the model is known.
    spectrum.check_sweep(
        Sweep(**{**SWEEP, "frequency": CenterSpan(center_hz=7e9, span_hz=1e6)})
    )


@pytest.mark.parametrize(
    ("attenuation_dB", "preamplifier", "highest"),
    [
        (0, False, -20.0),
        (10, False, -10.0),
        (50, False, 30.0),
        (None, False, 30.0),
        (0, True, -40.0),
        (30, True, -10.0),
        (50, True, 10.0),
        (None, True, 10.0),
    ],
)
def test_the_highest_reference_level_is_by_the_attenuation_and_the_preamplifier(
    attenuation_dB: int | None, preamplifier: bool, highest: float
) -> None:
    """Each as an SSA3021X Plus set a level asked for above it."""
    spectrum, resource = analyzer()
    resource.answers[":POWer:GAIN?"] = str(int(preamplifier))
    assert (
        spectrum.max_reference_level_dBm(attenuation_dB, preamplifier=preamplifier)
        == highest
    )
    changes = {"attenuation_dB": attenuation_dB}
    resource.written.clear()
    # At 30 dBm the model's range refuses first.
    with pytest.raises(ValueError, match="reference level"):
        spectrum.set_sweep(
            Sweep(**{**SWEEP, **changes, "reference_level_dBm": highest + 0.5})
        )
    assert [sent for sent in resource.written if sent != ":POWer:GAIN?"] == []
    spectrum.set_sweep(Sweep(**{**SWEEP, **changes, "reference_level_dBm": highest}))
    assert float(resource.answers[":DISPlay:WINDow:TRACe:Y:RLEVel?"]) == highest


def test_the_refusal_names_the_attenuation_and_the_preamplifier() -> None:
    spectrum, resource = analyzer()
    resource.answers[":POWer:GAIN?"] = "1"
    with pytest.raises(
        ValueError,
        match="reference level -30 dBm above -40, the highest at 0 dB of"
        " attenuation with the preamplifier on",
    ):
        spectrum.set_sweep(
            Sweep(**{**SWEEP, "attenuation_dB": 0, "reference_level_dBm": -30.0})
        )
    with pytest.raises(
        ValueError, match="above 10, the highest at the most attenuation"
    ):
        spectrum.set_sweep(Sweep(**{**SWEEP, "reference_level_dBm": 20.0}))


def test_a_level_too_high_with_the_preamplifier_off_is_refused_unopened() -> None:
    spectrum = SiglentSSA3000X(FakeManager(FakeSSA()), RESOURCE)
    with pytest.raises(ValueError, match="above -20, the highest at 0 dB"):
        spectrum.check_sweep(Sweep(**{**SWEEP, "attenuation_dB": 0}))
    # What only the preamplifier, not yet read, could refuse passes.
    spectrum.check_sweep(Sweep(**{**SWEEP, "reference_level_dBm": 20.0}))


def test_the_fake_sets_a_level_too_high_to_the_highest_as_the_analyzer_did() -> None:
    spectrum, resource = analyzer()
    level = ":DISPlay:WINDow:TRACe:Y:RLEVel"
    spectrum.set(
        ":POWer:ATTenuation:AUTO OFF", ":POWer:ATTenuation 0", f"{level} 0.0 DBM"
    )
    assert float(resource.answers[f"{level}?"]) == -20.0
    assert spectrum.errors() == []
    spectrum.set_preamplifier(on=True)
    assert float(resource.answers[f"{level}?"]) == -40.0
    assert spectrum.errors() == []


def test_the_fake_raises_a_coupled_attenuation_with_the_preamplifier() -> None:
    spectrum, resource = analyzer()
    spectrum.set_preamplifier(on=True)
    assert resource.answers[":POWer:ATTenuation?"] == "40"
    spectrum.set_preamplifier(on=False)
    assert resource.answers[":POWer:ATTenuation?"] == "20"
    assert float(resource.answers[":DISPlay:WINDow:TRACe:Y:RLEVel?"]) == 0.0


def test_a_setting_refused_raises() -> None:
    spectrum, resource = analyzer()
    resource.refused.add(":BWIDth:AUTO")
    with pytest.raises(ScpiError, match=r"command error \(\*ESR\? bit 5\)"):
        spectrum.set_sweep(Sweep(**SWEEP))


def test_sweep_reads_what_the_analyzer_has() -> None:
    spectrum, resource = analyzer()
    resource.answers.update(
        {":FREQuency:STARt?": "88000000", ":FREQuency:STOP?": "1.08E+08"}
    )
    assert spectrum.sweep() == SweepState(
        start_hz=88e6,
        stop_hz=108e6,
        reference_level=0.0,
        unit=AmplitudeUnit.DBM,
        detector=Detector.POSITIVE_PEAK,
        attenuation_dB=20,
        resolution_bandwidth_hz=1e6,
        video_bandwidth_hz=1e6,
        sweep_time_s=0.312416,
    )
    assert "*OPC" not in resource.written


@pytest.mark.parametrize(
    ("answer", "detector"),
    [
        ("NORMAL", Detector.NORMAL),
        ("NORM", Detector.NORMAL),
        ("norm", Detector.NORMAL),
        ("AVERage", Detector.AVERAGE),
        ("QUAS", Detector.QUASI_PEAK),
        ("NEGATIVE", Detector.NEGATIVE_PEAK),
    ],
)
def test_a_detector_is_read_in_its_long_or_short_form(
    answer: str, detector: Detector
) -> None:
    spectrum, resource = analyzer()
    resource.answers[":DETector:TRACe1?"] = answer
    assert spectrum.sweep().detector is detector


def test_an_answer_that_is_no_detector_raises() -> None:
    spectrum, resource = analyzer()
    resource.answers[":DETector:TRACe1?"] = "RMS"
    with pytest.raises(ValueError, match=r":DETector:TRACe1\? answered 'RMS'"):
        spectrum.sweep()


@pytest.mark.parametrize(
    ("answer", "unit"),
    [
        ("DBM", AmplitudeUnit.DBM),
        ("DBMV", AmplitudeUnit.DBMV),
        ("dbuv", AmplitudeUnit.DBUV),
        ("DBUA", AmplitudeUnit.DBUA),
        ("V", AmplitudeUnit.VOLT),
        ("W", AmplitudeUnit.WATT),
    ],
)
def test_amplitudes_are_in_the_analyzers_unit(answer: str, unit: AmplitudeUnit) -> None:
    spectrum, resource = analyzer()
    resource.answers[":UNIT:POWer?"] = answer
    assert spectrum.sweep().unit is unit
    assert spectrum.find_peak().unit is unit
    assert spectrum.trace().unit is unit


def test_settings_read_the_sweep_and_the_rest() -> None:
    spectrum, resource = analyzer()
    resource.answers.update(
        {
            ":POWer:ATTenuation:AUTO?": "0",
            ":POWer:GAIN?": "1",
            ":INITiate:CONTinuous?": "0",
            ":SWEep:COUNt?": "10",
            ":TRACe1:MODE?": "MAXH",
            ":AVERage:TYPE?": "POW",
            ":AVERage:TRACe1:COUNt?": "100",
            ":DISPlay:WINDow:TRACe:Y:PDIVision?": "5.0",
        }
    )
    settings = spectrum.settings()
    assert settings == Settings(
        sweep=spectrum.sweep(),
        attenuation_auto=False,
        resolution_bandwidth_auto=True,
        video_bandwidth_auto=True,
        sweep_time_auto=True,
        preamplifier=True,
        division_dB=5.0,
        continuous=False,
        sweep_count=10,
        trace_mode=TraceMode.MAX_HOLD,
        average_type=AverageType.POWER,
        average_count=100,
    )
    assert not [sent for sent in resource.written if not sent.endswith("?")]


@pytest.mark.parametrize(("on", "sent"), [(True, "ON"), (False, "OFF")])
def test_the_preamplifier_is_set_and_nothing_read_back(on: bool, sent: str) -> None:
    spectrum, resource = analyzer()
    spectrum.set_preamplifier(on=on)
    assert resource.written == [f":POWer:GAIN {sent}", *CHECKED]
    assert spectrum.settings().preamplifier is on


def test_a_preamplifier_refused_raises() -> None:
    spectrum, resource = analyzer()
    resource.refused.add(":POWer:GAIN")
    with pytest.raises(ScpiError, match="settings refused"):
        spectrum.set_preamplifier(on=True)


def test_reset_and_preset_are_waited_for() -> None:
    spectrum, resource = analyzer()
    spectrum.reset()
    assert resource.written == ["*ESR?", "*RST", "*OPC", "*ESR?", "*ESR?"]
    resource.written.clear()
    spectrum.preset()
    assert resource.written == ["*ESR?", "SYST:PRES", "*OPC", "*ESR?", "*ESR?"]


def test_a_reset_refused_raises() -> None:
    spectrum, resource = analyzer()
    resource.refused.add("*RST")
    with pytest.raises(ScpiError, match="reset refused"):
        spectrum.reset()


def test_take_sweep_is_a_single_sweep_waited_for_its_time_and_a_margin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spectrum, resource = analyzer()
    resource.answers.update({":SWEep:TIME?": "2.0", ":SWEep:COUNt?": "3"})
    spectrum.take_sweep()
    assert resource.written == [
        ":SWEep:TIME?",
        ":SWEep:COUNt?",
        ":INITiate:CONTinuous OFF",
        *SWEPT,
    ]
    Clock(monkeypatch)
    resource.polls_until_done = 1000
    with pytest.raises(TimeoutError, match=r"not done in 16 s$"):
        spectrum.take_sweep()


def test_take_sweep_reads_the_register_until_the_sweep_is_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spectrum, resource = analyzer()
    clock = Clock(monkeypatch)
    resource.polls_until_done = 2
    spectrum.take_sweep(timeout_s=5.0)
    assert ":SWEep:TIME?" not in resource.written
    assert clock.slept == [POLL_S, POLL_S]


def test_a_completion_left_from_before_does_not_end_a_sweep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spectrum, resource = analyzer()
    clock = Clock(monkeypatch)
    resource.register = 1
    resource.polls_until_done = 1
    spectrum.take_sweep(timeout_s=5.0)
    assert clock.slept == [POLL_S]


def test_an_error_met_while_waiting_is_raised_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spectrum, resource = analyzer()
    Clock(monkeypatch)
    resource.polls_until_done = 2
    resource.refused.add(":INITiate:IMMediate")
    with pytest.raises(ScpiError, match=r"sweep failed: command error"):
        spectrum.take_sweep(timeout_s=5.0)
    assert spectrum.errors() == []


def test_a_sweep_never_done_raises_and_clears_the_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spectrum, resource = analyzer()
    clock = Clock(monkeypatch)
    resource.polls_until_done = 100
    clears = resource.clears
    with pytest.raises(TimeoutError, match=r"not done in 1 s$"):
        spectrum.take_sweep(timeout_s=1.0)
    assert clock.now <= 1.0
    assert resource.clears == clears + 1
    # The *OPC pending is forgotten.
    assert resource.written[-1] == "*CLS"
    assert resource.polls_left is None


def test_a_sweep_waiting_for_a_trigger_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spectrum, resource = analyzer()
    Clock(monkeypatch)
    resource.answers[":TRIGger:SOURce?"] = "EXT"
    with pytest.raises(TimeoutError, match="waits for a trigger, its source being EXT"):
        spectrum.take_sweep(timeout_s=1.0)
    resource.silent.add(":TRIGger:SOURce?")
    with pytest.raises(TimeoutError, match=r"not done in 1 s$"):
        spectrum.take_sweep(timeout_s=1.0)


def test_a_sweep_that_shows_an_error_raises() -> None:
    spectrum, resource = analyzer()
    resource.refused.add(":INITiate:IMMediate")
    with pytest.raises(ScpiError, match="sweep failed"):
        spectrum.take_sweep(timeout_s=0.5)


def test_a_setting_is_not_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    spectrum, resource = analyzer()
    clock = Clock(monkeypatch)
    resource.answers[":TRIGger:SOURce?"] = "VID"
    spectrum.set_sweep(Sweep(**SWEEP))
    assert "*OPC" not in resource.written
    assert clock.slept == []
    with pytest.raises(TimeoutError, match="VID"):
        spectrum.wait()
    assert clock.now <= spectrum.TIMEOUT_S


def test_peak_searches_for_the_maximum_then_reads_the_marker() -> None:
    spectrum, resource = analyzer()
    assert spectrum.find_peak() == MarkerState(
        frequency_hz=300e6, amplitude=-10.67, unit=AmplitudeUnit.DBM
    )
    assert resource.written == [
        *MARKER_SETUP,
        ":CALCulate:MARKer:PEAK:SEARch:MODE MAXimum",
        ":CALCulate:MARKer1:MAXimum",
        *CHECKED,
        *MARKER_READ,
    ]


def test_read_marker_reads_where_it_is_places_it_then_reads_it() -> None:
    spectrum, resource = analyzer()
    marker = spectrum.read_marker(frequency_hz=150e6)
    assert marker.frequency_hz == 150e6
    assert resource.written == [
        *MARKER_SETUP,
        *CHECKED,
        *MARKER_SPAN,
        ":CALCulate:MARKer1:X?",
        ":CALCulate:MARKer1:X 150000000.0 Hz",
        *CHECKED,
        *MARKER_READ,
    ]


def test_a_marker_already_at_the_frequency_is_not_placed_again() -> None:
    """The analyzer sets the execution error bit for its own frequency."""
    spectrum, resource = analyzer()
    spectrum.read_marker(frequency_hz=150e6)
    resource.written.clear()
    assert spectrum.read_marker(frequency_hz=150e6).frequency_hz == 150e6
    assert not [sent for sent in resource.written if sent.startswith(MARKER_X + " ")]
    assert resource.register == 0


def test_the_fake_marker_refuses_its_own_frequency_as_the_analyzer_did() -> None:
    spectrum, resource = analyzer()
    spectrum.set(MARKER_HZ.command(98e6))
    with pytest.raises(ScpiError, match=r"execution error \(\*ESR\? bit 4\)"):
        spectrum.set(MARKER_HZ.command(98e6))
    spectrum.set(MARKER_HZ.command(99e6))


def test_a_marker_within_half_a_trace_point_is_not_placed_again() -> None:
    """A marker that goes to the nearest trace point is there already for
    any frequency nearer that point than another: 2.8 MHz apart."""
    spectrum, resource = analyzer()
    resource.snaps = True
    assert spectrum.read_marker(frequency_hz=150e6).frequency_hz == 151.2e6
    resource.written.clear()
    for frequency_hz in (150e6, 151.2e6, 152.5e6, 149.9e6):
        assert spectrum.read_marker(frequency_hz=frequency_hz).frequency_hz == 151.2e6
    assert not [sent for sent in resource.written if sent.startswith(MARKER_X + " ")]
    assert spectrum.read_marker(frequency_hz=153e6).frequency_hz == 154e6
    assert spectrum.read_marker(frequency_hz=149.7e6).frequency_hz == 148.4e6


def test_a_marker_in_zero_span_is_placed_unless_it_is_there() -> None:
    spectrum, resource = analyzer()
    resource.answers.update(
        {":FREQuency:STARt?": "100000000", ":FREQuency:STOP?": "100000000"}
    )
    spectrum.read_marker(frequency_hz=100e6)
    spectrum.read_marker(frequency_hz=100e6)
    placed = [sent for sent in resource.written if sent.startswith(MARKER_X + " ")]
    assert placed == [":CALCulate:MARKer1:X 100000000.0 Hz"]


def test_read_noise_marker_sweeps_with_it_on_and_restores_the_detector() -> None:
    spectrum, resource = analyzer()
    resource.answers[":DETector:TRACe1?"] = "SAMP"
    resource.noise_readings.append("-134.44")
    marker = spectrum.read_noise_marker(frequency_hz=150e6)
    assert (marker.frequency_hz, marker.amplitude) == (150e6, -134.44)
    assert resource.written == [
        ":DETector:TRACe1?",
        *MARKER_SETUP,
        *CHECKED,
        *MARKER_SPAN,
        ":CALCulate:MARKer1:X?",
        ":CALCulate:MARKer1:X 150000000.0 Hz",
        *CHECKED,
        ":CALCulate:MARKer1:FUNCtion NOISe",
        *CHECKED,
        ":SWEep:TIME?",
        ":SWEep:COUNt?",
        ":INITiate:CONTinuous OFF",
        *SWEPT,
        *MARKER_READ,
        ":CALCulate:MARKer1:FUNCtion OFF",
        ":DETector:TRACe1 SAMPle",
        *CHECKED,
    ]
    assert resource.answers[":DETector:TRACe1?"] == "SAMPle"


def test_the_noise_marker_reads_the_sweep_taken_with_it_on() -> None:
    """Before that sweep the marker reads the old trace, -10.67."""
    spectrum, resource = analyzer()
    resource.noise_readings.extend(["-134.44", "-131.75"])
    assert spectrum.read_noise_marker(frequency_hz=150e6).amplitude == -134.44
    assert spectrum.read_noise_marker(frequency_hz=150e6).amplitude == -131.75


@pytest.mark.parametrize(
    "refused",
    [
        ":CALCulate:MARKer1:STATe",
        ":CALCulate:MARKer1:X",
        ":CALCulate:MARKer1:FUNCtion NOISe",
        ":INITiate:IMMediate",
    ],
)
def test_the_noise_marker_is_turned_off_and_the_detector_restored_whatever_fails(
    refused: str,
) -> None:
    spectrum, resource = analyzer()
    resource.refused.add(refused)
    with pytest.raises(ScpiError):
        spectrum.read_noise_marker(frequency_hz=150e6)
    assert resource.written[-3:] == [
        ":CALCulate:MARKer1:FUNCtion OFF",
        ":DETector:TRACe1 POSitive",
        *CHECKED,
    ]


def test_the_noise_marker_is_turned_off_though_its_reading_fails() -> None:
    spectrum, resource = analyzer()
    resource.answers[":CALCulate:MARKer1:Y?"] = "----"
    with pytest.raises(ValueError):
        spectrum.read_noise_marker(frequency_hz=150e6)
    assert resource.written[-3:] == [
        ":CALCulate:MARKer1:FUNCtion OFF",
        ":DETector:TRACe1 POSitive",
        *CHECKED,
    ]


def test_the_noise_marker_averaged_takes_one_sweep_a_reading() -> None:
    spectrum, resource = analyzer()
    resource.noise_readings.extend(["-140", "-142", "-147"])
    average = noise_marker.average(spectrum, frequency_hz=150e6, count=3)
    assert average.mean == MarkerState(
        frequency_hz=150e6, amplitude=-143.0, unit=AmplitudeUnit.DBM
    )
    assert average.standard_deviation_dB == pytest.approx(13**0.5)
    averaged = list(resource.written)
    # The same as so many single readings, with no sweep between.
    single, resource = analyzer()
    for _ in range(3):
        single.read_noise_marker(frequency_hz=150e6)
    assert averaged == resource.written
    assert averaged.count(":INITiate:IMMediate") == 3


def test_an_average_failing_midway_leaves_the_marker_off_and_the_detector() -> None:
    spectrum, resource = analyzer()
    resource.noise_readings.extend(["-140", "----", "-147"])
    with pytest.raises(ValueError):
        noise_marker.average(spectrum, frequency_hz=150e6, count=3)
    assert resource.written.count(":INITiate:IMMediate") == 2
    assert resource.written[-3:] == [
        ":CALCulate:MARKer1:FUNCtion OFF",
        ":DETector:TRACe1 POSitive",
        *CHECKED,
    ]


@pytest.mark.parametrize("frequency_hz", [-1.0, 2.2e9, float("nan")])
def test_a_marker_outside_the_models_frequencies_raises_before_sending(
    frequency_hz: float,
) -> None:
    spectrum, resource = analyzer()
    for read in (spectrum.read_marker, spectrum.read_noise_marker):
        with pytest.raises(ValueError, match="marker"):
            read(frequency_hz=frequency_hz)
    assert resource.written == []


def test_trace_is_read_as_ascii_in_the_amplitude_unit_with_its_frequencies() -> None:
    spectrum, resource = analyzer()
    resource.answers.update(
        {":FREQuency:STARt?": "1000000", ":FREQuency:STOP?": "76000000"}
    )
    resource.answers[TRACE_DATA] = ",".join(str(-i / 10) for i in range(TRACE_POINTS))
    trace = spectrum.trace()
    assert resource.written[:3] == [":FORMat ASCii", *CHECKED, ":TRACe:DATA? 1"]
    assert trace.amplitudes[:3] == (0.0, -0.1, -0.2)
    assert len(trace.amplitudes) == TRACE_POINTS
    assert trace.frequencies_hz[:2] == (1e6, 1.1e6)
    assert trace.frequencies_hz[-1] == 76e6
    assert trace.unit is AmplitudeUnit.DBM


def test_a_comma_after_the_last_point_is_passed_over() -> None:
    points = ",".join(["-50.5"] * TRACE_POINTS)
    assert parse_trace(points + ",") == parse_trace(points) == (-50.5,) * TRACE_POINTS
    assert parse_trace(f" {points},\n") == (-50.5,) * TRACE_POINTS


@pytest.mark.parametrize("points", [0, 1, TRACE_POINTS - 1, TRACE_POINTS + 1])
def test_a_trace_of_another_length_raises(points: int) -> None:
    spectrum, resource = analyzer()
    resource.answers[TRACE_DATA] = ",".join(["-50.0"] * points) or "-50.0,,"
    with pytest.raises(ValueError, match=r":TRACe:DATA\? 1: "):
        spectrum.trace()


def test_a_trace_point_that_is_no_number_raises() -> None:
    with pytest.raises(ValueError):
        parse_trace(",".join(["-50.0"] * (TRACE_POINTS - 1) + ["x"]))
    with pytest.raises(ValueError):
        parse_trace(",,".join(["-50.0"] * TRACE_POINTS))


def test_nothing_is_sent_that_the_guide_does_not_give() -> None:
    """Every header the driver's verbs send, held to the list read from the
    programming guide, PG0703P_E02B."""
    spectrum, resource = analyzer()
    spectrum.set_sweep(
        Sweep(
            **{
                **SWEEP,
                "attenuation_dB": 20,
                "resolution_bandwidth_hz": 1e3,
                "video_bandwidth_hz": 1e3,
                "sweep_time_s": 1.0,
                "division_dB": 10,
            }
        )
    )
    spectrum.set_sweep(
        Sweep(**{**SWEEP, "frequency": StartStop(start_hz=1, stop_hz=2e6)})
    )
    spectrum.take_sweep()
    spectrum.find_peak()
    spectrum.read_noise_marker(frequency_hz=1e6)
    spectrum.trace()
    spectrum.settings()
    spectrum.set_tracking_generator_level(level_dBm=-10.0)
    spectrum.set_tracking_generator(on=True)
    spectrum.tracking_generator()
    spectrum.set_tracking_generator_offset(offset_dB=1.0)
    spectrum.tracking_generator_offset()
    spectrum.store_thru()
    spectrum.set_normalization(on=True)
    spectrum.set_normalized_reference(level_dB=0.0, position=50.0)
    spectrum.normalization()
    spectrum.reset()
    spectrum.preset()
    spectrum.identity()
    headers = {sent.split(" ")[0].removesuffix("?") for sent in resource.written}
    assert headers == {
        "*ESR",
        "*IDN",
        "*OPC",
        "*RST",
        ":AVERage:TRACe1:COUNt",
        ":AVERage:TYPE",
        ":BWIDth",
        ":BWIDth:AUTO",
        ":BWIDth:VIDeo",
        ":BWIDth:VIDeo:AUTO",
        ":CALCulate:MARKer1:FUNCtion",
        ":CALCulate:MARKer1:MAXimum",
        ":CALCulate:MARKer1:MODE",
        ":CALCulate:MARKer1:STATe",
        ":CALCulate:MARKer1:TRACe",
        ":CALCulate:MARKer1:X",
        ":CALCulate:MARKer1:X:READout",
        ":CALCulate:MARKer1:Y",
        ":CALCulate:MARKer:PEAK:SEARch:MODE",
        ":CALCulate:NTData",
        ":DETector:TRACe1",
        ":DISPlay:WINDow:TRACe:Y:NRLevel",
        ":DISPlay:WINDow:TRACe:Y:NRPosition",
        ":DISPlay:WINDow:TRACe:Y:PDIVision",
        ":DISPlay:WINDow:TRACe:Y:RLEVel",
        ":FORMat",
        ":FREQuency:CENTer",
        ":FREQuency:SPAN",
        ":FREQuency:STARt",
        ":FREQuency:STOP",
        ":INITiate:CONTinuous",
        ":INITiate:IMMediate",
        ":OUTPut",
        ":POWer:ATTenuation",
        ":POWer:ATTenuation:AUTO",
        ":POWer:GAIN",
        ":SOURce:CORRection:OFFSet",
        ":SOURce:POWer",
        ":SWEep:COUNt",
        ":SWEep:TIME",
        ":SWEep:TIME:AUTO",
        ":TRACe1:MODE",
        ":TRACe:COPY:REF",
        ":TRACe:DATA",
        ":UNIT:POWer",
        "SYST:PRES",
    }


def test_a_normalized_trace_and_marker_are_in_dB() -> None:
    spectrum, resource = analyzer()
    resource.answers[":CALCulate:NTData?"] = "1"
    assert spectrum.find_peak().unit is AmplitudeUnit.DB
    assert spectrum.read_marker(frequency_hz=150e6).unit is AmplitudeUnit.DB
    assert spectrum.trace().unit is AmplitudeUnit.DB
    # The reference level stays in the amplitude unit.
    assert spectrum.sweep().unit is AmplitudeUnit.DBM


def test_a_model_not_in_the_table_is_not_asked_whether_it_normalizes() -> None:
    spectrum, resource = analyzer("Siglent Technologies,SVA1032X,SVA0000,3.2")
    assert spectrum.find_peak().unit is AmplitudeUnit.DBM
    assert ":CALCulate:NTData?" not in resource.written


def test_the_tracking_generator_is_set_and_read() -> None:
    spectrum, resource = analyzer()
    assert spectrum.has_tracking_generator()
    spectrum.set_tracking_generator_level(level_dBm=-10.0)
    spectrum.set_tracking_generator(on=True)
    assert spectrum.tracking_generator() == TrackingGeneratorState(
        on=True, level_dBm=-10.0
    )
    spectrum.set_tracking_generator(on=False)
    assert resource.written == [
        ":SOURce:POWer -10.0",
        *CHECKED,
        ":OUTPut ON",
        *CHECKED,
        ":OUTPut?",
        ":SOURce:POWer?",
        ":OUTPut OFF",
        *CHECKED,
    ]


@pytest.mark.parametrize("level_dBm", [-20.5, 0.5, float("nan")])
def test_a_level_outside_the_models_range_sends_nothing(level_dBm: float) -> None:
    spectrum, resource = analyzer()
    with pytest.raises(ValueError, match="tracking generator level"):
        spectrum.set_tracking_generator_level(level_dBm=level_dBm)
    assert resource.written == []


def test_the_level_range_is_the_models() -> None:
    assert analyzer()[0].TRACKING_GENERATOR_LEVEL_RANGE_DBM == (-20.0, 0.0)
    assert SiglentSSA3000X.TRACKING_GENERATOR_LEVEL_RANGE_DBM == (-40.0, 0.0)
    wide, resource = analyzer(IDN.replace("SSA3021X Plus", "SSA3075X Plus"))
    wide.set_tracking_generator_level(level_dBm=-40.0)
    assert resource.written[0] == ":SOURce:POWer -40.0"


def test_a_model_not_in_the_table_has_no_tracking_generator() -> None:
    spectrum, resource = analyzer("Siglent Technologies,SVA1032X,SVA0000,3.2")
    assert not spectrum.has_tracking_generator()
    for act in (
        lambda: spectrum.set_tracking_generator(on=False),
        lambda: spectrum.set_tracking_generator_level(level_dBm=-10.0),
        lambda: spectrum.set_tracking_generator_offset(offset_dB=0.0),
        spectrum.tracking_generator,
        spectrum.tracking_generator_offset,
    ):
        with pytest.raises(NoTrackingGenerator):
            act()
    assert resource.written == []


def test_the_tracking_generators_offset_is_set_and_read() -> None:
    spectrum, resource = analyzer()
    spectrum.set_tracking_generator_offset(offset_dB=-3.5)
    assert spectrum.tracking_generator_offset() == -3.5
    assert resource.written == [
        ":SOURce:CORRection:OFFSet -3.5",
        *CHECKED,
        ":SOURce:CORRection:OFFSet?",
    ]
    with pytest.raises(ValueError, match="tracking generator offset"):
        spectrum.set_tracking_generator_offset(offset_dB=200.5)


def test_the_thru_is_stored_and_normalization_set_and_read() -> None:
    spectrum, resource = analyzer()
    spectrum.store_thru()
    spectrum.set_normalized_reference(level_dB=-10.0, position=50.0)
    spectrum.set_normalization(on=True)
    assert spectrum.normalization() == Normalization(
        on=True, reference_level_dB=-10.0, reference_position=50.0
    )
    assert [sent for sent in resource.written if not sent.endswith("?")] == [
        ":TRACe:COPY:REF",
        ":DISPlay:WINDow:TRACe:Y:NRPosition 50",
        ":DISPlay:WINDow:TRACe:Y:NRLevel -10.0",
        ":CALCulate:NTData ON",
    ]


@pytest.mark.parametrize("before", ["0", "1"])
@pytest.mark.parametrize("on", [True, False])
def test_normalization_is_set_and_no_more_whatever_its_state(
    before: str, on: bool
) -> None:
    """The trace held stays as it was taken; the unit follows at once."""
    spectrum, resource = analyzer()
    resource.answers[":CALCulate:NTData?"] = before
    resource.trace_normalized = before == "1"
    spectrum.set_normalization(on=on)
    assert resource.written == [
        f":CALCulate:NTData {'ON' if on else 'OFF'}",
        *CHECKED,
    ]
    assert resource.trace_normalized is (before == "1")
    unit = AmplitudeUnit.DB if on else AmplitudeUnit.DBM
    assert spectrum.read_marker(frequency_hz=150e6).unit is unit


@pytest.mark.parametrize(
    ("reference", "match"),
    [
        ({"level_dB": 200.5}, "normalized reference level"),
        ({"position": 101.0}, "normalized reference position 101.0 percent"),
        ({"position": 50.5}, "not a whole number"),
    ],
)
def test_a_normalized_reference_out_of_range_sends_nothing(
    reference: dict[str, float], match: str
) -> None:
    spectrum, resource = analyzer()
    with pytest.raises(ValueError, match=match):
        spectrum.set_normalized_reference(**reference)
    assert resource.written == []


@pytest.mark.parametrize(
    ("argv", "commands"),
    [
        (("tracking-generator", "on"), [":OUTPut ON"]),
        (
            ("tracking-generator", "on", "--level", "-10"),
            [":SOURce:POWer -10.0", ":OUTPut ON"],
        ),
        (
            ("tracking-generator", "off", "--level", "-20"),
            [":OUTPut OFF", ":SOURce:POWer -20.0"],
        ),
        (("power-offset", "-3"), [":SOURce:CORRection:OFFSet -3.0"]),
        (
            ("store-thru",),
            [
                ":TRACe:COPY:REF",
                ":INITiate:CONTinuous OFF",
                ":INITiate:IMMediate",
            ],
        ),
        (
            ("normalize", "on", "--reference-level", "5", "--reference-position", "50"),
            [
                ":DISPlay:WINDow:TRACe:Y:NRPosition 50",
                ":DISPlay:WINDow:TRACe:Y:NRLevel 5.0",
                ":CALCulate:NTData ON",
                ":INITiate:CONTinuous OFF",
                ":INITiate:IMMediate",
            ],
        ),
        # Off already: nothing to change.
        (("normalize", "off"), []),
    ],
)
def test_cli_tracking_generator_and_normalization_verbs(
    monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...], commands: list[str]
) -> None:
    written = cli(monkeypatch, *argv).written
    assert [sent for sent in written if sent[0] != "*" and sent[-1] != "?"] == commands


def normalized(monkeypatch: pytest.MonkeyPatch) -> FakeSSA:
    """A fake analyzer for the command, its normalization on."""
    resource = FakeSSA()
    resource.answers[":CALCulate:NTData?"] = "1"
    resource.trace_normalized = True
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    return resource


def test_cli_normalize_off_sweeps_before_the_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = normalized(monkeypatch)
    argv = ["normalize", "off", "--reference-position", "50"]
    assert siglent_ssa3000x.main(argv) == 0
    sent = [m for m in resource.written if m[0] != "*" and m[-1] != "?"]
    assert sent == [
        ":CALCulate:NTData OFF",
        ":INITiate:CONTinuous OFF",
        ":INITiate:IMMediate",
        ":DISPlay:WINDow:TRACe:Y:NRPosition 50",
    ]
    assert not resource.trace_normalized


def test_cli_normalize_on_does_not_warn(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = normalized(monkeypatch)
    assert siglent_ssa3000x.main(["normalize", "on", "--reference-level", "-10"]) == 0
    assert capsys.readouterr().err == ""
    assert not [m for m in resource.written if m.startswith(":TRACe")]


def test_cli_normalize_raises_if_its_sweep_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = normalized(monkeypatch)
    resource.refused.add(":INITiate:IMMediate")
    with pytest.raises(ScpiError, match="sweep failed"):
        siglent_ssa3000x.main(["normalize", "off"])


@pytest.mark.parametrize(
    ("argv", "match"),
    [
        (("tracking-generator", "on", "--level", "1"), "tracking generator level"),
        (("tracking-generator", "on", "--level", "-41"), "tracking generator level"),
        (("power-offset", "201"), "tracking generator offset"),
        (("normalize", "on", "--reference-position", "101"), "reference position"),
        (("normalize", "on", "--reference-position", "0.5"), "whole number"),
    ],
)
def test_cli_refuses_a_level_an_offset_or_a_reference_before_opening(
    monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...], match: str
) -> None:
    manager = FakeManager(FakeSSA())
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    with pytest.raises(ValueError, match=match):
        siglent_ssa3000x.main(list(argv))
    assert manager.opened == []


def test_cli_refuses_a_level_the_model_found_has_not_before_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeSSA()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match="tracking generator level -30.0 dBm"):
        siglent_ssa3000x.main(["tracking-generator", "on", "--level", "-30"])
    assert resource.written == ["*ESR?", "*CLS", "*IDN?", ":INSTrument?"]


def cli(monkeypatch: pytest.MonkeyPatch, *argv: str) -> FakeSSA:
    """Run the command against a fake analyzer."""
    resource = FakeSSA()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert siglent_ssa3000x.main(list(argv)) == 0
    return resource


def test_cli_identify(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cli(monkeypatch, "identify")
    assert capsys.readouterr().out == IDN + "\n"


def test_cli_errors_prints_those_at_open_and_since_each_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeSSA()
    resource.errors.append("left from before")
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert siglent_ssa3000x.main(["errors"]) == 0
    assert capsys.readouterr().out == "command error (*ESR? bit 5)\n"
    assert siglent_ssa3000x.main(["errors"]) == 0
    assert capsys.readouterr().out == ""


def test_cli_status_prints_the_settings_read_back(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = cli(monkeypatch, "status")
    assert capsys.readouterr().out.splitlines() == [
        "start: 0 Hz",
        "stop: 2.1e+09 Hz",
        "center: 1.05e+09 Hz",
        "span: 2.1e+09 Hz",
        "reference level: 0 dBm",
        "attenuation: 20 dB (auto)",
        "preamplifier: off",
        "resolution bandwidth: 1e+06 Hz (auto)",
        "video bandwidth: 1e+06 Hz (auto)",
        "sweep time: 0.312416 s (auto)",
        "sweep: continuous",
        "sweep count: 1",
        "points: 751 (the data sheet's; no query reads them)",
        "detector: positive-peak",
        "trace mode: write",
        "average type: log-power",
        "average count: 1",
        "scale: 10 dB/div",
        "unit: dBm",
        "tracking_generator_on: False",
        "tracking_generator_level_dBm: -20.0",
        "tracking_generator_offset_dB: 0.0",
        "normalization_on: False",
        "normalization_reference_level_dB: 0.0",
        "normalization_reference_position: 100.0",
    ]
    assert not [
        sent for sent in resource.written if sent.startswith(":") and " " in sent
    ]


def test_cli_status_says_what_is_manual_on_and_single(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeSSA()
    resource.answers.update(
        {
            ":SWEep:TIME:AUTO?": "0",
            ":POWer:GAIN?": "1",
            ":INITiate:CONTinuous?": "0",
            ":TRACe1:MODE?": "MINH",
        }
    )
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert siglent_ssa3000x.main(["status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "sweep time: 0.312416 s (manual)" in lines
    assert "preamplifier: on" in lines
    assert "sweep: single" in lines
    assert "trace mode: min-hold" in lines


@pytest.mark.parametrize(("state", "sent"), [("on", "ON"), ("off", "OFF")])
def test_cli_preamp_turns_the_preamplifier_on_or_off(
    monkeypatch: pytest.MonkeyPatch, state: str, sent: str
) -> None:
    written = cli(monkeypatch, "preamp", state).written
    assert written[-2:] == [f":POWer:GAIN {sent}", *CHECKED]


def test_cli_preamp_needs_on_or_off(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for argv in (["preamp"], ["preamp", "auto"]):
        with pytest.raises(SystemExit):
            siglent_ssa3000x.main(argv)
    assert "invalid choice: 'auto'" in capsys.readouterr().err


def test_cli_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "*RST" in cli(monkeypatch, "reset").written


def test_cli_preset(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "SYST:PRES" in cli(monkeypatch, "preset").written


def test_cli_sweep_sets_takes_and_prints_the_peak(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = cli(
        monkeypatch, "sweep", "--center", "300M", "--span", "1M", "--rbw", "10k"
    )
    written = resource.written
    assert ":FREQuency:CENTer 300000000.0 Hz" in written
    assert ":BWIDth 10000.0 Hz" in written
    assert written.index(":INITiate:IMMediate") < written.index(
        ":CALCulate:MARKer1:MAXimum"
    )
    assert capsys.readouterr().out == "300000000.0 Hz -10.67 dBm\n"


def test_cli_marker_prints_the_trace_or_the_noise_at_a_frequency(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = cli(monkeypatch, "marker", "150M")
    assert ":CALCulate:MARKer1:FUNCtion NOISe" not in resource.written
    assert capsys.readouterr().out == "150000000.0 Hz -10.67 dBm\n"
    resource = cli(monkeypatch, "marker", "150M", "--noise")
    assert ":CALCulate:MARKer1:FUNCtion NOISe" in resource.written
    assert capsys.readouterr().out == "150000000.0 Hz -10.67 dBm/Hz\n"
    resource = cli(monkeypatch, "marker", "150M", "--noise", "--count", "2")
    assert resource.written.count(":INITiate:IMMediate") == 2
    assert capsys.readouterr().out.splitlines() == [
        "150000000.0 Hz -10.67 dBm/Hz",
        "count 2",
        "standard deviation 0.00 dB",
    ]


def test_cli_peak_prints_the_highest_point(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cli(monkeypatch, "peak")
    assert capsys.readouterr().out == "300000000.0 Hz -10.67 dBm\n"


def test_cli_trace_writes_csv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cli(monkeypatch, "trace", str(tmp_path / "trace.csv"))
    lines = (tmp_path / "trace.csv").read_text().splitlines()
    assert lines[0] == "frequency_hz,amplitude_dBm"
    assert len(lines) == TRACE_POINTS + 1
    assert lines[1] == "0.0,-50.0"
    assert lines[-1] == "2100000000.0,-50.0"


@pytest.mark.parametrize(
    ("argv", "match"),
    [
        (["sweep", "--center", "8G", "--span", "1M"], "not within"),
        (["sweep", "--center", "1G", "--span", "1M", "--attenuation", "60"], "atten"),
        (["sweep", "--center", "1G"], "--center and --span"),
        (
            ["sweep", "--center", "1G", "--span", "1M", "--attenuation", "0"],
            "above -20, the highest at 0 dB of attenuation",
        ),
        (["marker", "8G"], "marker"),
    ],
)
def test_cli_refuses_what_no_model_takes_before_opening(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], match: str
) -> None:
    resource = FakeSSA()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match=match):
        siglent_ssa3000x.main(argv)
    assert resource.written == []


@pytest.mark.parametrize(
    ("argv", "match"),
    [
        (["sweep", "--center", "3G", "--span", "1M"], "not within"),
        (["sweep", "--center", "1G", "--span", "1M", "--rbw", "3M"], "resolution"),
        (["marker", "3G"], "marker"),
    ],
)
def test_cli_refuses_what_the_model_found_does_not_take_before_setting(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], match: str
) -> None:
    resource = FakeSSA()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match=match):
        siglent_ssa3000x.main(argv)
    assert resource.written == ["*ESR?", "*CLS", "*IDN?", ":INSTrument?"]
    assert resource.closed
