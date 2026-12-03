import logging
from typing import Any

import pytest
from fake_scpi import FakeManager, FakeResource

from ee_instruments.hp_8560e import (
    ATTENUATION_DB,
    DETECTOR,
    HP8560E,
    MARKER_AMPLITUDE,
    TERMINATOR,
    TRACE_A,
    TRACE_POINTS,
    commands,
)
from ee_instruments.scpi import MS_PER_S, InstrumentError, ScpiError
from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    CenterSpan,
    Detector,
    Marker,
    StartStop,
    Sweep,
    SweepState,
)

RESOURCE = "TCPIP::gateway::gpib0,18::INSTR"
# What set() sends after its commands.
CHECKED = ["DONE?;", "ERR?;"]
# ERR 112, "??CMD??", unrecognized command (user's guide, chapter 9).
UNRECOGNIZED = "112"
# The calibrator's 300 MHz, 20 MHz wide, everything else left to the
# analyzer.
SWEEP: dict[str, Any] = {
    "frequency": CenterSpan(center_hz=300e6, span_hz=20e6),
    "reference_level_dBm": 0.0,
    "detector": Detector.NORMAL,
}
# What the commands for SWEEP's other settings are.
COUPLED = ["RL 0.0DBM;", "AT AUTO;", "RB AUTO;", "VB AUTO;", "ST AUTO;", "DET NRM;"]


class Fake8560E(FakeResource):
    """An 8560E: every message ends with the terminator; ERR? answers the
    error codes and clears them, 0 for none; DONE? answers 1; a header in
    `refused` lists an unrecognized command, after those in `persistent`."""

    def __init__(self) -> None:
        super().__init__(idn="HP8560E,002,H03")
        # The resource's timeout, ms, when each DONE? was written.
        self.done_timeouts: list[float] = []
        # Hardware error codes listed at every ERR?.
        self.persistent: list[str] = []

    def _write(self, message: str) -> None:
        self.written.append(message)
        assert message.endswith(TERMINATOR)
        command = message.removesuffix(TERMINATOR)
        if command == "DONE?":
            self.done_timeouts.append(self.timeout)
        if command in self.silent:
            return
        if command.endswith("?"):
            self.output.append(self._answer(command))
        elif " " in command:
            header, value = command.split(" ", 1)
            if header in self.refused:
                self.errors.append(UNRECOGNIZED)
            else:
                self.answers[f"{header}?"] = value

    def _answer(self, query: str) -> str:
        if query == "ERR?":
            answer = ",".join([*self.persistent, *self.errors]) or "0"
            self.errors.clear()
            return answer
        if query == "DONE?":
            return "1"
        if query == "ID?":
            return self.idn
        return self.answers[query]


def analyzer() -> tuple[HP8560E, Fake8560E]:
    resource = Fake8560E()
    return HP8560E(FakeManager(resource), RESOURCE).open(), resource


def test_open_reads_the_errors_without_a_device_clear() -> None:
    _, resource = analyzer()
    # A device clear would preset the analyzer.
    assert not resource.clears
    assert resource.written == ["ERR?;"]


def test_set_sweep_sends_center_then_span_and_reads_nothing_back() -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    spectrum.set_sweep(Sweep(**SWEEP))
    assert resource.written[sent:] == [
        "CF 300000000.0HZ;",
        "SP 20000000.0HZ;",
        *COUPLED,
        *CHECKED,
    ]


def test_a_start_and_stop_go_as_start_and_stop() -> None:
    sweep = Sweep(**{**SWEEP, "frequency": StartStop(start_hz=88e6, stop_hz=108e6)})
    assert commands(sweep) == ["FA 88000000.0HZ;", "FB 108000000.0HZ;", *COUPLED]


def test_settings_given_go_with_their_units() -> None:
    sweep = Sweep(
        frequency=CenterSpan(center_hz=1e9, span_hz=0.0),
        reference_level_dBm=-27.5,
        detector=Detector.SAMPLE,
        attenuation_dB=0,
        resolution_bandwidth_hz=300e3,
        video_bandwidth_hz=3e6,
        sweep_time_s=50e-6,
    )
    assert commands(sweep) == [
        "CF 1000000000.0HZ;",
        "SP 0.0HZ;",
        "RL -27.5DBM;",
        "AT 0DB;",
        "RB 300000HZ;",
        "VB 3000000HZ;",
        # The exponent's E in upper case.
        "ST 5E-05S;",
        "DET SMP;",
    ]


@pytest.mark.parametrize(
    ("detector", "mnemonic"),
    [
        (Detector.NORMAL, "NRM"),
        (Detector.POSITIVE_PEAK, "POS"),
        (Detector.NEGATIVE_PEAK, "NEG"),
        (Detector.SAMPLE, "SMP"),
    ],
)
def test_each_detector_has_its_mnemonic(detector: Detector, mnemonic: str) -> None:
    assert DETECTOR.command(detector) == f"DET {mnemonic};"
    spectrum, resource = analyzer()
    resource.answers["DET?"] = mnemonic
    assert spectrum.get(DETECTOR) is detector


def test_no_command_is_longer_than_the_input_buffer() -> None:
    sweep = Sweep(
        frequency=StartStop(start_hz=2899999999.9999995, stop_hz=2.9e9),
        reference_level_dBm=-119.99999999999999,
        detector=Detector.POSITIVE_PEAK,
        sweep_time_s=1999.9999999999998,
    )
    assert max(len(command) for command in commands(sweep)) <= 64


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"frequency": CenterSpan(center_hz=2.9e9, span_hz=1e6)}, "not within"),
        ({"frequency": StartStop(start_hz=-1.0, stop_hz=1e6)}, "not within"),
        ({"frequency": CenterSpan(center_hz=300e6, span_hz=99.0)}, "span"),
        ({"reference_level_dBm": -120.1}, "reference level"),
        ({"reference_level_dBm": 30.1}, "reference level"),
        ({"attenuation_dB": 5}, "attenuation"),
        ({"attenuation_dB": 80}, "attenuation"),
        ({"resolution_bandwidth_hz": 3e6}, "resolution bandwidth"),
        ({"resolution_bandwidth_hz": 2e3}, "resolution bandwidth"),
        ({"video_bandwidth_hz": 2e6}, "video bandwidth"),
        ({"sweep_time_s": 0.049}, "sweep time"),
        ({"sweep_time_s": 2000.1}, "sweep time"),
        (
            {
                "frequency": CenterSpan(center_hz=300e6, span_hz=0.0),
                "sweep_time_s": 6000.1,
            },
            "sweep time",
        ),
    ],
)
def test_a_sweep_the_analyzer_would_not_take_raises_before_sending(
    changes: dict[str, Any], match: str
) -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    with pytest.raises(ValueError, match=match):
        spectrum.set_sweep(Sweep(**{**SWEEP, **changes}))
    assert len(resource.written) == sent


@pytest.mark.parametrize(
    "changes",
    [
        # The preset state: the full span.
        {"frequency": CenterSpan(center_hz=1.45e9, span_hz=2.9e9)},
        {"frequency": StartStop(start_hz=0.0, stop_hz=2.9e9)},
        {"frequency": CenterSpan(center_hz=300e6, span_hz=100.0)},
        {"reference_level_dBm": -120.0},
        {"reference_level_dBm": 30.0},
        {"attenuation_dB": 70},
        {"resolution_bandwidth_hz": 1.0, "video_bandwidth_hz": 1.0},
        {"resolution_bandwidth_hz": 2e6, "video_bandwidth_hz": 3e6},
        {"sweep_time_s": 0.05},
        {"sweep_time_s": 2000.0},
        {
            "frequency": CenterSpan(center_hz=300e6, span_hz=0.0),
            "sweep_time_s": 50e-6,
        },
    ],
)
def test_a_sweep_at_its_limits_is_taken(changes: dict[str, Any]) -> None:
    spectrum, _ = analyzer()
    spectrum.set_sweep(Sweep(**{**SWEEP, **changes}))


def test_a_refused_setting_raises_with_its_error_code() -> None:
    spectrum, resource = analyzer()
    resource.refused.add("RB")
    with pytest.raises(InstrumentError, match=UNRECOGNIZED) as raised:
        spectrum.set_sweep(Sweep(**SWEEP))
    assert raised.value.errors == [UNRECOGNIZED]
    # Its language is not SCPI.
    assert not isinstance(raised.value, ScpiError)


def test_errors_reads_every_code_and_leaves_none() -> None:
    spectrum, resource = analyzer()
    resource.errors.extend(["112", "116"])
    assert spectrum.errors() == ["112", "116"]
    assert spectrum.errors() == []


def test_sweep_reads_what_the_analyzer_has() -> None:
    spectrum, resource = analyzer()
    resource.answers.update(
        {
            "FA?": "290000000",
            "FB?": "3.1E+8",
            "RL?": "-10.00",
            "AUNITS?": "DBM",
            "DET?": "POS",
            "AT?": "10",
            "RB?": "300000",
            "VB?": "1.0E+6",
            "ST?": "50.00E-3",
        }
    )
    state = spectrum.sweep()
    assert state == SweepState(
        start_hz=290e6,
        stop_hz=310e6,
        reference_level=-10.0,
        unit=AmplitudeUnit.DBM,
        detector=Detector.POSITIVE_PEAK,
        attenuation_dB=10.0,
        resolution_bandwidth_hz=300e3,
        video_bandwidth_hz=1e6,
        sweep_time_s=0.05,
    )
    assert (state.center_hz, state.span_hz) == (300e6, 20e6)


@pytest.mark.parametrize(
    ("answer", "unit"),
    [
        ("DBM", AmplitudeUnit.DBM),
        ("DBMV", AmplitudeUnit.DBMV),
        ("DBUV", AmplitudeUnit.DBUV),
        ("V", AmplitudeUnit.VOLT),
        ("W", AmplitudeUnit.WATT),
    ],
)
def test_a_marker_is_in_the_analyzers_amplitude_unit(
    answer: str, unit: AmplitudeUnit
) -> None:
    spectrum, resource = analyzer()
    resource.answers.update({"MKF?": "3.0E+8", "MKA?": "-10.17", "AUNITS?": answer})
    assert spectrum.peak().unit is unit


def test_an_answer_that_is_no_detector_raises() -> None:
    spectrum, resource = analyzer()
    resource.answers["DET?"] = "AVG"
    with pytest.raises(ValueError, match="DET.; answered 'AVG'"):
        spectrum.get(DETECTOR)


@pytest.mark.parametrize("value", [10.5, float("nan"), float("inf")])
def test_an_attenuation_that_is_no_whole_number_makes_no_command(
    value: float,
) -> None:
    with pytest.raises(ValueError):
        ATTENUATION_DB.command(value)


def test_take_sweep_is_a_single_sweep_waited_for_its_time_and_a_margin() -> None:
    spectrum, resource = analyzer()
    resource.answers["ST?"] = "20"
    saved = resource.timeout
    sent = len(resource.written)
    spectrum.take_sweep()
    assert resource.written[sent:] == ["ST?;", "SNGLS;", "TS;", *CHECKED]
    assert resource.done_timeouts == [(20 + HP8560E.TIMEOUT_S) * MS_PER_S]
    assert resource.timeout == saved


def test_take_sweep_waits_as_long_as_it_is_told() -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    spectrum.take_sweep(timeout_s=120.0)
    assert resource.written[sent:] == ["SNGLS;", "TS;", *CHECKED]
    assert resource.done_timeouts == [120.0 * MS_PER_S]


def test_a_sweep_that_lists_an_error_raises() -> None:
    spectrum, resource = analyzer()
    resource.errors.append("106")
    with pytest.raises(InstrumentError, match="sweep failed.*106"):
        spectrum.take_sweep(timeout_s=1.0)


def test_a_sweep_not_done_in_time_raises_and_clears_the_device() -> None:
    spectrum, resource = analyzer()
    resource.silent.add("DONE?")
    # As through an E5810A: the first device clear after the timeout fails.
    resource.stalls = True
    saved, clears = resource.timeout, resource.clears
    with pytest.raises(TimeoutError, match="DONE"):
        spectrum.take_sweep(timeout_s=1.0)
    assert resource.clears == clears + 1
    assert resource.timeout == saved
    # The errors the clear left are read, and the analyzer answers again.
    assert resource.written[-1] == "ERR?;"
    resource.silent.clear()
    spectrum.take_sweep(timeout_s=1.0)


def test_peak_searches_then_reads_the_marker() -> None:
    spectrum, resource = analyzer()
    resource.answers.update({"MKF?": "300010000", "MKA?": "-10.17", "AUNITS?": "DBM"})
    sent = len(resource.written)
    assert spectrum.peak() == Marker(
        frequency_hz=300.01e6, amplitude=-10.17, unit=AmplitudeUnit.DBM
    )
    assert resource.written[sent:] == [
        "MKPK HI;",
        *CHECKED,
        "MKF?;",
        "MKA?;",
        "AUNITS?;",
    ]


def test_trace_is_read_in_the_amplitude_unit_with_its_frequencies() -> None:
    spectrum, resource = analyzer()
    points = [-90.0 + 0.1 * i for i in range(TRACE_POINTS)]
    resource.answers.update(
        {
            "FA?": "290000000",
            "FB?": "310000000",
            "TRA?": ",".join(f"{point:.2f}" for point in points),
            "AUNITS?": "DBM",
        }
    )
    sent = len(resource.written)
    trace = spectrum.trace()
    assert resource.written[sent:] == [
        "TDF P;",
        *CHECKED,
        "FA?;",
        "FB?;",
        "TRA?;",
        "AUNITS?;",
    ]
    assert trace.unit is AmplitudeUnit.DBM
    assert trace.amplitudes == pytest.approx(points)
    frequencies = trace.frequencies_hz
    assert len(frequencies) == TRACE_POINTS
    assert (frequencies[0], frequencies[300], frequencies[-1]) == (290e6, 300e6, 310e6)


@pytest.mark.parametrize("points", [TRACE_POINTS - 1, TRACE_POINTS + 1])
def test_a_trace_of_another_length_raises(points: int) -> None:
    spectrum, resource = analyzer()
    resource.answers.update(
        {"FA?": "0", "FB?": "2.9E+9", "TRA?": ",".join(["-50.0"] * points)}
    )
    with pytest.raises(ValueError, match="TRA.; answered"):
        spectrum.trace()


def test_a_trace_point_that_is_no_number_raises() -> None:
    spectrum, resource = analyzer()
    resource.answers.update(
        {"FA?": "0", "FB?": "2.9E+9", "TRA?": ",".join(["-50.0"] * 600 + ["#A"])}
    )
    with pytest.raises(ValueError, match="TRA.; answered"):
        spectrum.trace()


def test_the_marker_amplitude_and_the_trace_only_read() -> None:
    with pytest.raises(ValueError, match="read only"):
        MARKER_AMPLITUDE.command(-10.0)
    with pytest.raises(ValueError, match="read only"):
        TRACE_A.command((0.0,))


def test_preset_is_waited_for() -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    spectrum.preset()
    assert resource.written[sent:] == ["IP;", "DONE?;"]


def test_identity_serial_number_and_firmware_revision() -> None:
    spectrum, resource = analyzer()
    resource.answers.update({"SER?": "3424A01234", "REV?": "941028"})
    assert spectrum.identity() == "HP8560E,002,H03"
    assert spectrum.serial_number() == "3424A01234"
    assert spectrum.firmware_revision() == "941028"


def test_a_hardware_error_is_logged_once_and_does_not_raise(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """As an 8560E with a dead battery answers: 718 at every ERR?."""
    spectrum, resource = analyzer()
    resource.persistent = ["718"]
    with caplog.at_level(logging.WARNING):
        spectrum.set_sweep(Sweep(**SWEEP))
        spectrum.set_sweep(Sweep(**SWEEP))
        resource.refused.add("RB")
        with pytest.raises(InstrumentError, match="settings refused: 112$"):
            spectrum.set_sweep(Sweep(**SWEEP, resolution_bandwidth_hz=1e3))
    assert [r.getMessage() for r in caplog.records] == [
        f"{RESOURCE}: hardware error 718"
    ]
    assert spectrum.hardware_errors() == [718]
