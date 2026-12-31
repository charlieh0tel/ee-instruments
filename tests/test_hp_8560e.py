import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
import pyvisa
from fake_hp_8560e import RESOURCE, UNRECOGNIZED, Fake8560E, analyzer
from fake_scpi import FakeManager
from pyvisa.constants import StatusCode

from ee_instruments import hp_8560e, noise_marker, phase_noise
from ee_instruments.hp_8560e import (
    ATTENUATION_DB,
    CALIBRATION_QUERIES,
    CARD_TIMEOUT_S,
    DETECTOR,
    DIAGNOSTIC_QUERIES,
    HP8560E,
    MARKER_AMPLITUDE,
    PROGRAM_ROM,
    ROM_CHUNK,
    STATE_QUERIES,
    TERMINATOR,
    TRACE_A,
    TRACE_POINTS,
    Catalog,
    Entry,
    Function,
    InsufficientMemory,
    Leveling,
    NoModule,
    _calibration_commands,
    card_files,
    check_function,
    commands,
    definition,
    parse_catalog,
    parse_date,
    read_function,
    read_functions,
)
from ee_instruments.hp_8560e_flatness import CONFIGURATION_MEMORY
from ee_instruments.scpi import InstrumentError, ScpiError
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
from ee_instruments.units import MS_PER_S

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

# What set() sends after its commands.
CHECKED = ["DONE?;", "ERR?;"]
# What take_sweep() sends, its bound the sweep time's.
SWEPT = ["ST?;", "SNGLS;", "TS;", *CHECKED]
# The calibrator's 300 MHz, 20 MHz wide, everything else left to the
# analyzer.
SWEEP: dict[str, Any] = {
    "frequency": CenterSpan(center_hz=300e6, span_hz=20e6),
    "reference_level_dBm": 0.0,
    "detector": Detector.NORMAL,
}
# What the commands for SWEEP's other settings are.
COUPLED = ["AT AUTO;", "RL 0.0DBM;", "RB AUTO;", "VB AUTO;", "ST AUTO;", "DET NRM;"]


def test_open_asks_the_model_and_reads_the_errors_without_a_device_clear() -> None:
    spectrum, resource = analyzer()
    # A device clear would preset the analyzer.
    assert not resource.clears
    assert resource.written == ["ID?;", "ERR?;"]
    assert spectrum.drained == []


@pytest.mark.parametrize("stalls", [False, True])
def test_open_reads_the_answers_left_waiting_from_before(
    stalls: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """As a read_memory() that was killed leaves them: the first query
    would be answered with a byte, and every one after with the answer to
    the one before."""
    resource = Fake8560E()
    resource.stalls = stalls
    resource.answers["SER?"] = "3517A01898"
    resource.output.extend(["255", "17"])
    with caplog.at_level(logging.WARNING):
        spectrum = HP8560E(FakeManager(resource), RESOURCE).open()
    assert spectrum.drained == ["255", "17", resource.idn]
    assert "read 3 answers left waiting from before" in caplog.text
    assert not resource.clears
    assert not resource.output
    assert resource.timeout == spectrum.TIMEOUT_S * MS_PER_S
    assert spectrum.identity() == resource.idn
    assert spectrum.serial_number() == "3517A01898"
    assert spectrum.hardware_errors() == []


def test_open_refuses_an_analyzer_whose_answers_stay_out_of_step() -> None:
    resource = Fake8560E()
    resource.idn = "17"
    with pytest.raises(InstrumentError, match="answers out of step"):
        HP8560E(FakeManager(resource), RESOURCE).open()
    assert resource.closed
    assert not resource.clears


@pytest.mark.parametrize("model", ["HP8560E,002,007,UK6", "HP8563EC", "8565E"])
def test_open_takes_the_family_s_model_numbers(model: str) -> None:
    resource = Fake8560E()
    resource.idn = model
    assert HP8560E(FakeManager(resource), RESOURCE).open().drained == []


def test_cli_drain_prints_what_opening_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = Fake8560E()
    resource.output.extend(["255", "17"])
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_8560e.main(["drain"]) == 0
    assert capsys.readouterr().out.splitlines() == ["255", "17", resource.idn]
    assert not resource.output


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


@pytest.mark.parametrize(
    ("attenuation_dB", "attenuation"),
    [(40, "AT 40DB;"), (0, "AT 0DB;"), (None, "AT AUTO;")],
)
def test_the_attenuation_goes_before_the_reference_level(
    attenuation_dB: int | None, attenuation: str
) -> None:
    # Sent after, the attenuation leaves the reference level where the
    # attenuation before it kept it.
    sent = commands(Sweep(**{**SWEEP, "attenuation_dB": attenuation_dB}))
    assert sent.index(attenuation) < sent.index("RL 0.0DBM;")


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
        "AT 0DB;",
        "RL -27.5DBM;",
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
    assert spectrum.find_peak().unit is unit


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


class FailingSweep(Fake8560E):
    """Raises `error`, once, as `at` is written or, for `READ`, as its
    answer to `DONE?` is read, which then stays waiting."""

    READ = "read"

    def __init__(self, at: str, error: BaseException) -> None:
        super().__init__()
        self.at = at
        self.error: BaseException | None = error

    def _fail(self) -> None:
        if self.error is not None:
            error, self.error = self.error, None
            raise error

    def _write(self, message: str) -> None:
        super()._write(message)
        if message == self.at:
            self._fail()

    def read(self) -> str:
        if self.at == self.READ and self.written[-1] == "DONE?;":
            self._fail()
        return super().read()


@pytest.mark.parametrize("at", ["SNGLS;", "TS;", "DONE?;", FailingSweep.READ])
@pytest.mark.parametrize(
    "error",
    [
        KeyboardInterrupt(),
        SystemExit(1),
        TimeoutError("late"),
        ConnectionResetError("gone"),
        pyvisa.errors.VisaIOError(StatusCode.error_connection_lost),
        ValueError("garbled"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_a_sweep_not_finished_is_ended_by_a_device_clear(
    at: str, error: BaseException
) -> None:
    resource = FailingSweep(at, error)
    spectrum = HP8560E(FakeManager(resource), RESOURCE).open()
    saved, clears = resource.timeout, resource.clears
    with pytest.raises(type(error)):
        spectrum.take_sweep(timeout_s=120.0)
    assert resource.clears == clears + 1
    assert resource.timeout == saved
    assert resource.written[-1] == "ERR?;"
    # Nothing waits, so the next query gets its own answer.
    assert not resource.output
    assert spectrum.identity() == resource.idn


@pytest.mark.parametrize("error", [KeyboardInterrupt(), TimeoutError("late")])
def test_a_device_clear_that_fails_does_not_hide_why_the_sweep_ended(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: BaseException,
) -> None:
    resource = FailingSweep(FailingSweep.READ, error)
    spectrum = HP8560E(FakeManager(resource), RESOURCE).open()

    def clear() -> None:
        raise pyvisa.errors.VisaIOError(StatusCode.error_connection_lost)

    monkeypatch.setattr(resource, "clear", clear)
    with pytest.raises(type(error)):
        spectrum.take_sweep(timeout_s=1.0)
    assert "not recovered after a failure" in caplog.text


def test_open_failing_at_the_error_list_closes_the_resource() -> None:
    resource = Fake8560E()
    resource.persistent = ["not a code"]
    with pytest.raises(ValueError, match="not a code"):
        HP8560E(FakeManager(resource), RESOURCE).open()
    assert resource.closed


def test_peak_searches_then_reads_the_marker() -> None:
    spectrum, resource = analyzer()
    resource.answers.update({"MKF?": "300010000", "MKA?": "-10.17", "AUNITS?": "DBM"})
    sent = len(resource.written)
    assert spectrum.find_peak() == MarkerState(
        frequency_hz=300.01e6, amplitude=-10.17, unit=AmplitudeUnit.DBM
    )
    assert resource.written[sent:] == [
        "MKPK HI;",
        *CHECKED,
        "MKF?;",
        "MKA?;",
        "AUNITS?;",
        "ID?;",
        "NORMLIZE?;",
    ]


def test_read_marker_places_it_then_reads_it() -> None:
    spectrum, resource = analyzer()
    resource.answers.update({"MKF?": "300001500", "MKA?": "-71.33", "AUNITS?": "DBM"})
    sent = len(resource.written)
    assert spectrum.read_marker(frequency_hz=300.0015e6) == MarkerState(
        frequency_hz=300.0015e6, amplitude=-71.33, unit=AmplitudeUnit.DBM
    )
    assert resource.written[sent:] == [
        "MKN 300001500.0HZ;",
        *CHECKED,
        "MKF?;",
        "MKA?;",
        "AUNITS?;",
        "ID?;",
        "NORMLIZE?;",
    ]


def test_read_noise_marker_turns_it_on_reads_it_and_turns_it_off() -> None:
    spectrum, resource = analyzer()
    resource.answers.update({"MKF?": "300001500", "MKA?": "-98.5", "AUNITS?": "DBM"})
    sent = len(resource.written)
    assert spectrum.read_noise_marker(frequency_hz=300.0015e6) == MarkerState(
        frequency_hz=300.0015e6, amplitude=-98.5, unit=AmplitudeUnit.DBM
    )
    assert resource.written[sent:] == [
        "MKN 300001500.0HZ;",
        "MKNOISE ON;",
        *CHECKED,
        "MKF?;",
        "MKA?;",
        "AUNITS?;",
        "ID?;",
        "NORMLIZE?;",
        "MKNOISE OFF;",
        *CHECKED,
    ]


def test_the_noise_marker_is_turned_off_though_its_reading_fails() -> None:
    spectrum, resource = analyzer()
    resource.answers.update({"MKF?": "300001500", "MKA?": "#A", "AUNITS?": "DBM"})
    with pytest.raises(ValueError, match="MKA.; answered"):
        spectrum.read_noise_marker(frequency_hz=300.0015e6)
    assert resource.written[-3:] == ["MKNOISE OFF;", *CHECKED]


def test_the_noise_marker_averaged_sweeps_before_each_reading() -> None:
    spectrum, resource = analyzer()
    resource.answers.update({"MKF?": "300001500", "AUNITS?": "DBM", "ST?": "0.05"})
    resource.marker_readings.extend(["-98", "-100", "-105"])
    sent = len(resource.written)
    average = noise_marker.average(spectrum, frequency_hz=300.0015e6, count=3)
    assert average.mean.amplitude == pytest.approx(-101.0)
    assert average.standard_deviation_dB == pytest.approx(13**0.5)
    # What each reading sends; the first also asks for the options, once.
    placed = [*SWEPT, "MKN 300001500.0HZ;", "MKNOISE ON;", *CHECKED]
    read = ["MKF?;", "MKA?;", "AUNITS?;"]
    done = ["NORMLIZE?;", "MKNOISE OFF;", *CHECKED]
    assert resource.written[sent:] == [
        *placed,
        *read,
        "ID?;",
        *done,
        *[*placed, *read, *done] * 2,
    ]


def test_an_average_failing_midway_leaves_the_noise_marker_off() -> None:
    spectrum, resource = analyzer()
    resource.answers.update({"MKF?": "300001500", "AUNITS?": "DBM", "ST?": "0.05"})
    resource.marker_readings.extend(["-98", "#A", "-105"])
    with pytest.raises(ValueError, match="MKA.; answered"):
        noise_marker.average(spectrum, frequency_hz=300.0015e6, count=3)
    assert resource.written[-3:] == ["MKNOISE OFF;", *CHECKED]
    assert resource.written.count("TS;") == 2


@pytest.mark.parametrize("frequency_hz", [-1.0, 2.9e9 + 1])
def test_a_marker_outside_the_analyzers_frequencies_raises_before_sending(
    frequency_hz: float,
) -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    for read in (spectrum.read_marker, spectrum.read_noise_marker):
        with pytest.raises(ValueError, match="marker .* Hz not from 0.0 to"):
            read(frequency_hz=frequency_hz)
    assert len(resource.written) == sent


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
        "ID?;",
        "NORMLIZE?;",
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


def test_a_hardware_error_there_at_open_is_logged_once_and_does_not_raise(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """As an 8560E with a dead battery answers: 718 at every ERR?."""
    with caplog.at_level(logging.WARNING):
        spectrum, resource = analyzer("718")
        spectrum.set_sweep(Sweep(**SWEEP))
        spectrum.take_sweep(timeout_s=1.0)
        resource.refused.add("RB")
        with pytest.raises(InstrumentError, match="settings refused: 112$"):
            spectrum.set_sweep(Sweep(**SWEEP, resolution_bandwidth_hz=1e3))
    assert [r.getMessage() for r in caplog.records] == [
        f"{RESOURCE}: hardware error 718, there when opened"
    ]
    assert spectrum.hardware_errors() == [718]


def test_error_codes_are_all_those_listed_and_reading_clears_them() -> None:
    spectrum, resource = analyzer("718")
    resource.errors.append(UNRECOGNIZED)
    assert spectrum.error_codes() == [718, 112]
    assert spectrum.error_codes() == [718]
    resource.persistent.clear()
    assert spectrum.error_codes() == []


def test_a_hardware_error_appearing_during_a_sweep_raises() -> None:
    """ERR 300, YTO UNLK: the sweep's data is not to be trusted."""
    spectrum, resource = analyzer("718")
    resource.persistent.append("300")
    with pytest.raises(InstrumentError, match="sweep failed: 300 "):
        spectrum.take_sweep(timeout_s=1.0)
    # It persists, and so does the refusal.
    with pytest.raises(InstrumentError, match="sweep failed: 300 "):
        spectrum.take_sweep(timeout_s=1.0)
    assert spectrum.hardware_errors() == [718, 300]


def test_a_user_error_after_a_command_raises() -> None:
    """ERR 902, BAD NORM: a command refused, though not a programming
    error."""
    spectrum, resource = analyzer()
    resource.errors.append("902")
    with pytest.raises(
        InstrumentError, match="settings refused: 902 .a hardware or user error.$"
    ):
        spectrum.set("NORMLIZE ON;")


def test_a_programming_error_left_from_before_is_not_the_baseline() -> None:
    resource = Fake8560E()
    resource.errors.append(UNRECOGNIZED)
    spectrum = HP8560E(FakeManager(resource), RESOURCE).open()
    resource.errors.append(UNRECOGNIZED)
    with pytest.raises(InstrumentError, match="112"):
        spectrum.set("XYZZY 1;")


def test_plot_asks_once_and_reads_the_hpgl() -> None:
    spectrum, resource = analyzer()
    saved = resource.timeout
    assert spectrum.plot() == resource.plot
    assert resource.written[-1].startswith("PLOT ")
    assert resource.timeout == saved


def test_a_plot_that_does_not_come_raises_and_clears_the_device() -> None:
    spectrum, resource = analyzer()
    resource.silent.add("PLOT 250,279,10250,7479")
    clears = resource.clears
    with pytest.raises(TimeoutError):
        spectrum.plot()
    assert resource.clears == clears + 1


def every_query_answered(resource: Fake8560E) -> None:
    """Each of dump_state()'s queries answers its own text."""
    for query in (*CALIBRATION_QUERIES, *DIAGNOSTIC_QUERIES, *STATE_QUERIES):
        resource.answers[query] = f"answer to {query}"


def test_dump_state_asks_the_calibration_first_and_keeps_each_answer() -> None:
    spectrum, resource = analyzer()
    every_query_answered(resource)
    dumped = spectrum.dump_state()
    assert list(dumped)[:5] == ["ID?", "SER?", "REV?", "ERR?", "RLCAL?"]
    assert dumped["RLCAL?"] == "answer to RLCAL?"
    assert dumped["FDIAG LO,?"] == "answer to FDIAG LO,?"
    assert len(dumped) == len(CALIBRATION_QUERIES) + len(DIAGNOSTIC_QUERIES) + len(
        STATE_QUERIES
    )


def test_dump_state_stops_at_a_query_not_answered(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The device clear after it presets: the answers after would be the
    preset state's, not the state's."""
    spectrum, resource = analyzer()
    every_query_answered(resource)
    resource.silent.add("PSDAC?")
    with caplog.at_level(logging.WARNING):
        dumped = spectrum.dump_state()
    assert resource.clears == 1
    assert list(dumped)[-2:] == ["FREF?", "PSDAC?"]
    assert dumped["PSDAC?"] is None
    assert "CF?;" not in resource.written
    assert "PSDAC? not answered; the analyzer is preset" in caplog.text


def cli(monkeypatch: pytest.MonkeyPatch, *argv: str) -> Fake8560E:
    """Run the command against a fake analyzer that has swept."""
    resource = Fake8560E()
    every_query_answered(resource)
    resource.answers.update(
        {
            "MKF?": "3.00000000E8",
            "MKA?": "-10.67",
            "AUNITS?": "DBM",
            "ST?": "0.05",
            "FA?": "2.995E8",
            "FB?": "3.005E8",
            "TRA?": ",".join(["-50.00"] * 601),
            "NORMLIZE?": "0",
        }
    )
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_8560e.main(list(argv)) == 0
    return resource


def test_cli_errors_prints_the_errors_left_from_before(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Opening reads them, and reading clears them."""
    resource = Fake8560E()
    resource.persistent = ["718"]
    resource.errors.append(UNRECOGNIZED)
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_8560e.main(["errors"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "718 (a hardware or user error)",
        "112",
    ]


def test_cli_identify(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = cli(monkeypatch, "identify")
    assert capsys.readouterr().out.splitlines()[0] == resource.idn
    # No device clear: it would preset the analyzer.
    assert not resource.clears


def test_cli_sweep_sets_takes_and_prints_the_peak(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = cli(
        monkeypatch, "sweep", "--center", "300e6", "--span", "1e6", "--timeout", "5"
    )
    assert "CF 300000000.0HZ;" in resource.written
    assert resource.written.index("TS;") < resource.written.index("MKPK HI;")
    assert capsys.readouterr().out == "300000000.0 Hz -10.67 dBm\n"


def test_cli_marker_prints_the_trace_or_the_noise_at_a_frequency(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = cli(monkeypatch, "marker", "300M")
    assert "MKN 300000000.0HZ;" in resource.written
    assert "MKNOISE ON;" not in resource.written
    assert capsys.readouterr().out == "300000000.0 Hz -10.67 dBm\n"
    resource = cli(monkeypatch, "marker", "300e6", "--noise")
    at = resource.written.index("MKN 300000000.0HZ;")
    assert resource.written[at + 1] == "MKNOISE ON;"
    assert "MKNOISE OFF;" in resource.written
    assert "TS;" not in resource.written
    assert capsys.readouterr().out == "300000000.0 Hz -10.67 dBm/Hz\n"
    resource = cli(monkeypatch, "marker", "300e6", "--noise", "--count", "2")
    assert resource.written.count("TS;") == 2
    assert capsys.readouterr().out.splitlines() == [
        "300000000.0 Hz -10.67 dBm/Hz",
        "count 2",
        "standard deviation 0.00 dB",
    ]


def test_cli_sweep_takes_si_prefixes(monkeypatch: pytest.MonkeyPatch) -> None:
    prefixed, plain = (
        cli(monkeypatch, "sweep", *arguments).written
        for arguments in (
            ("--center", "300M", "--span", "1M", "--rbw", "10k", "--timeout", "500m"),
            ("--center", "300e6", "--span", "1e6", "--rbw", "1e4", "--timeout", "0.5"),
        )
    )
    assert "CF 300000000.0HZ;" in prefixed
    assert prefixed == plain


def test_cli_sweep_refuses_a_unit_and_a_prefix_on_dbm(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for option, value in (("--center", "300MHz"), ("--reference-level", "10m")):
        with pytest.raises(SystemExit):
            cli(monkeypatch, "sweep", "--span", "1M", option, value)
        assert f"argument {option}: invalid" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("detector", "sent"),
    [("positive-peak", "DET POS;"), ("negative-peak", "DET NEG;")],
)
def test_cli_sweep_takes_a_detector_hyphenated(
    monkeypatch: pytest.MonkeyPatch, detector: str, sent: str
) -> None:
    frequencies = ["--center", "300e6", "--span", "1e6", "--timeout", "5"]
    assert (
        sent in cli(monkeypatch, "sweep", *frequencies, "--detector", detector).written
    )
    with pytest.raises(SystemExit):
        cli(
            monkeypatch, "sweep", *frequencies, "--detector", detector.replace("-", " ")
        )


def test_no_detector_has_a_blank_or_an_underscore() -> None:
    assert not [d for d in Detector if " " in d or "_" in d]


@pytest.mark.parametrize(
    "arguments",
    [["--center", "300e6"], ["--start", "1e6", "--span", "1e6"], []],
)
def test_cli_sweep_needs_one_pair_of_frequencies(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str]
) -> None:
    with pytest.raises(ValueError, match="--center and --span"):
        cli(monkeypatch, "sweep", *arguments)


def test_cli_sweep_outside_the_limits_is_refused_before_opening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = Fake8560E()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match="not within"):
        hp_8560e.main(["sweep", "--center", "3G", "--span", "1M"])
    with pytest.raises(ValueError, match="marker"):
        hp_8560e.main(["marker", "3G"])
    assert resource.written == []


def test_cli_trace_writes_csv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cli(monkeypatch, "trace", str(tmp_path / "trace.csv"))
    lines = (tmp_path / "trace.csv").read_text().splitlines()
    assert lines[0] == "frequency_hz,amplitude_dBm"
    assert len(lines) == 602
    assert lines[1].endswith(",-50.0")


def test_cli_dumpstate_writes_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cli(monkeypatch, "dump-state", str(tmp_path / "dump.json"))
    dumped = json.loads((tmp_path / "dump.json").read_text())
    assert next(iter(dumped.items())) == ("revision", "abc1234")
    assert dumped["RLCAL?"] == "answer to RLCAL?"


def test_cli_grab_writes_the_svg_and_the_hpgl(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = cli(
        monkeypatch, "grab", str(tmp_path / "s.svg"), "--hpgl", str(tmp_path / "s.hpgl")
    )
    assert (tmp_path / "s.hpgl").read_text() == resource.plot
    assert "<svg" in (tmp_path / "s.svg").read_text()


# A dump's calibration values, of the analyzer whose serial number SERIAL is.
SERIAL = "3517A01898"
DUMPED = {
    "SER?": SERIAL,
    "RLCAL?": "-25",
    "SRCCRSTK?": "32",
    "SRCFINTK?": "128",
    "CNVLOSS?": "3.0000E1",
}
# Each number written anew, not as the dump has it.
RESTORED_HEADERS = {"RLCAL", "SRCCRSTK", "SRCFINTK", "CNVLOSS"}
RESTORE = ["RLCAL -25;", "SRCCRSTK 32;", "SRCFINTK 128;", "CNVLOSS 30.0DB;"]


def test_restore_state_sets_the_dumps_values() -> None:
    spectrum, resource = analyzer()
    resource.answers["SER?"] = SERIAL
    sent = len(resource.written)
    spectrum.restore_state(DUMPED)
    assert resource.written[sent:] == ["ID?;", "SER?;", *RESTORE, *CHECKED]


def test_restore_state_refuses_another_analyzers_dump() -> None:
    spectrum, resource = analyzer()
    resource.answers["SER?"] = "3424A00001"
    with pytest.raises(ValueError, match="not this analyzer's, 3424A00001"):
        spectrum.restore_state(DUMPED)
    assert not any(w.startswith("RLCAL ") for w in resource.written)


def test_restore_state_refuses_a_dump_lacking_a_value() -> None:
    spectrum, resource = analyzer()
    resource.answers["SER?"] = SERIAL
    with pytest.raises(ValueError, match="no SRCFINTK"):
        spectrum.restore_state({**DUMPED, "SRCFINTK?": None})
    assert not any(w.startswith("RLCAL ") for w in resource.written)


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        # A write to the configuration memory, hidden in a value.
        ({"RLCAL?": "1;ZSETADDR 16715776;ZRDWR 0"}, "RLCAL is not a number"),
        ({"CNVLOSS?": "30DB;ZRDWR 0"}, "CNVLOSS is not a number"),
        ({"SRCCRSTK?": ["32"]}, "SRCCRSTK is not a number"),
        ({"SRCCRSTK?": True}, "SRCCRSTK is not a number"),
        ({"SRCFINTK?": "nan"}, "SRCFINTK"),
        ({"RLCAL?": "529"}, "not from -528 to 528"),
        ({"SRCCRSTK?": "-1"}, "not from 0 to 255"),
        ({"SRCFINTK?": "256"}, "not from 0 to 255"),
        ({"CNVLOSS?": "0"}, "not from 15 to 60"),
        ({"RLCAL?": "1.5"}, "not a whole number"),
    ],
)
def test_restore_state_refuses_a_value_that_is_no_number_in_range(
    changes: dict[str, object], match: str
) -> None:
    spectrum, resource = analyzer()
    resource.answers["SER?"] = SERIAL
    sent = len(resource.written)
    with pytest.raises(ValueError, match=match):
        spectrum.restore_state({**DUMPED, **changes})
    assert len(resource.written) == sent


def test_cli_restorestate_never_sends_a_crafted_files_memory_write(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dump.json"
    crafted = {**DUMPED, "SER?": "answer to SER?", "SRCFINTK?": "128;ZRDWR 0"}
    file.write_text(json.dumps(crafted))
    resource = Fake8560E()
    every_query_answered(resource)
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match="SRCFINTK is not a number"):
        hp_8560e.main(["restore-state", str(file)])
    assert not any("ZRDWR" in w or "ZSETADDR" in w for w in resource.written)
    assert not any(w.split(" ")[0] in RESTORED_HEADERS for w in resource.written)


def test_a_number_in_a_dump_is_written_anew() -> None:
    dumped = {**DUMPED, "RLCAL?": " -2.5E1 ", "CNVLOSS?": 30}
    assert _calibration_commands(dumped, {"002"}) == RESTORE


def test_restore_state_passes_over_what_the_analyzer_has_no_option_for() -> None:
    """SRCCRSTK and SRCFINTK are Option 002's, the tracking generator's."""
    resource = Fake8560E()
    resource.idn = "HP8560E,007"
    resource.answers["SER?"] = SERIAL
    spectrum = HP8560E(FakeManager(resource), RESOURCE).open()
    sent = len(resource.written)
    lacking = {k: v for k, v in DUMPED.items() if not k.startswith("SRC")}
    spectrum.restore_state(lacking)
    assert resource.written[sent:] == [
        "ID?;",
        "SER?;",
        "RLCAL -25;",
        "CNVLOSS 30.0DB;",
        *CHECKED,
    ]


def test_cli_restorestate_says_what_it_passes_over(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    file = tmp_path / "dump.json"
    file.write_text(json.dumps({**DUMPED, "SER?": "answer to SER?"}))
    resource = Fake8560E()
    resource.idn = "HP8560E,007"
    every_query_answered(resource)
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_8560e.main(["restore-state", str(file)]) == 0
    out = capsys.readouterr().out
    assert "SRCCRSTK: passed over, the analyzer has no Option 002" in out
    assert not any(w.startswith("SRC") for w in resource.written)
    assert "RLCAL -25;" in resource.written


def test_cli_restorestate_prints_each_value_and_sets_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    file = tmp_path / "dump.json"
    dumped = {"revision": "abc1234", **DUMPED, "SER?": "answer to SER?"}
    file.write_text(json.dumps(dumped))
    resource = cli(monkeypatch, "restore-state", str(file))
    assert "RLCAL: has answer to RLCAL?, dump -25" in capsys.readouterr().out
    assert "RLCAL -25;" in resource.written


def with_memory(resource: Fake8560E) -> bytes:
    """Fill the configuration memory with a pattern; returns it."""
    image = bytes(address % 251 for address in CONFIGURATION_MEMORY)
    resource.memory = dict(zip(CONFIGURATION_MEMORY, image, strict=True))
    return image


def test_read_memory_reads_eight_bytes_a_message_and_every_answer() -> None:
    spectrum, resource = analyzer()
    image = with_memory(resource)
    sent = len(resource.written)
    assert spectrum.read_memory(range(0xFF1000, 0xFF100B)) == image[0x1000:0x100B]
    assert resource.written[sent:] == [
        "ZSETADDR 16715776;",
        *CHECKED,
        "ZRDWR?;" * 8,
        "ZRDWR?;" * 3,
        "ERR?;",
    ]
    # No answer is left waiting: the analyzer would take no command.
    assert not resource.output


@pytest.mark.parametrize(
    "addresses",
    [
        range(0x17FFF0, 0x180001),
        range(0x180000, 0x180010),
        range(0xFEFFFF, 0xFF0010),
        range(0xFF1FF0, 0xFF2001),
        range(0),
    ],
)
def test_read_memory_refuses_addresses_outside_the_rom_and_configuration(
    addresses: range,
) -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    with pytest.raises(ValueError, match="addresses must be within"):
        spectrum.read_memory(addresses)
    assert len(resource.written) == sent


def test_read_memory_never_sends_the_write_form() -> None:
    spectrum, resource = analyzer()
    with_memory(resource)
    spectrum.read_memory(CONFIGURATION_MEMORY)
    assert not any(
        w.replace("ZRDWR?;", "").startswith("ZRDWR") for w in resource.written
    )


def test_cli_dumpcal_writes_the_configuration_memory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = Fake8560E()
    image = with_memory(resource)
    manager = FakeManager(resource)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    assert hp_8560e.main(["dump-cal", str(tmp_path / "cal.bin")]) == 0
    assert (tmp_path / "cal.bin").read_bytes() == image


def test_read_memory_reads_the_program_rom() -> None:
    spectrum, resource = analyzer()
    resource.memory = {address: address % 7 for address in range(16)}
    assert spectrum.read_memory(range(16)) == bytes(a % 7 for a in range(16))


def test_cli_dumprom_resumes_a_file_already_there(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = Fake8560E()
    image = bytes(address % 253 for address in PROGRAM_ROM)
    resource.memory = dict(zip(PROGRAM_ROM, image, strict=True))
    manager = FakeManager(resource)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    file = tmp_path / "rom.bin"
    # All but the last chunk and a half, as a dump cut short left it.
    done = len(PROGRAM_ROM) - ROM_CHUNK - ROM_CHUNK // 2
    file.write_bytes(image[:done])
    assert hp_8560e.main(["dump-rom", str(file)]) == 0
    assert file.read_bytes() == image
    assert f"ZSETADDR {done};" in resource.written
    assert "ZSETADDR 0;" not in resource.written


def failing_read(resource: Fake8560E, at: int, fail: Callable[[], str]) -> None:
    """Make the resource's read number `at` call `fail` in its place."""
    read, reads = resource.read, 0

    def failing() -> str:
        nonlocal reads
        reads += 1
        return fail() if reads == at else read()

    resource.read = failing  # type: ignore[method-assign]


def interrupt() -> str:
    raise KeyboardInterrupt


def test_read_memory_interrupted_reads_the_answers_still_waiting() -> None:
    spectrum, resource = analyzer()
    resource.memory = dict.fromkeys(range(16), 0)
    saved = resource.timeout
    failing_read(resource, 3, interrupt)
    with pytest.raises(KeyboardInterrupt):
        spectrum.read_memory(range(16))
    assert not resource.output
    # No device clear: it would preset.
    assert not resource.clears
    assert resource.timeout == saved


def test_read_memory_interrupted_in_a_read_that_took_its_answer() -> None:
    """pyvisa-py drops the reply to a call that was interrupted, so one
    answer fewer waits than was asked for."""
    spectrum, resource = analyzer()
    resource.memory = dict.fromkeys(range(16), 0)

    def taken_then_interrupted() -> str:
        resource.output.popleft()
        raise KeyboardInterrupt

    failing_read(resource, 3, taken_then_interrupted)
    with pytest.raises(KeyboardInterrupt):
        spectrum.read_memory(range(16))
    assert not resource.output
    assert not resource.clears


def test_read_memory_reads_the_answers_waiting_after_one_that_is_no_number() -> None:
    spectrum, resource = analyzer()
    resource.memory = dict.fromkeys(range(16), 0)

    def garbled() -> str:
        resource.output.popleft()
        return "\n"

    failing_read(resource, 3, garbled)
    with pytest.raises(ValueError, match="invalid literal"):
        spectrum.read_memory(range(16))
    assert not resource.output
    assert not resource.clears


def test_read_memory_interrupted_stays_so_where_the_answers_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    spectrum, resource = analyzer()
    failures: list[BaseException] = [
        pyvisa.errors.VisaIOError(StatusCode.error_connection_lost),
        KeyboardInterrupt(),
    ]
    resource.memory = dict.fromkeys(range(16), 0)

    def read() -> str:
        raise failures.pop()

    # The setting before the reads is sent and waited for as it is.
    monkeypatch.setattr(spectrum, "set", lambda *commands: None)
    monkeypatch.setattr(resource, "read", read)
    with pytest.raises(KeyboardInterrupt):
        spectrum.read_memory(range(16))
    assert not failures
    assert "not recovered after a failure" in caplog.text


def test_drain_reads_what_waits_and_restores_the_timeout() -> None:
    spectrum, resource = analyzer()
    resource.output.extend(["255", "17"])
    saved = resource.timeout
    assert spectrum.drain() == ["255", "17"]
    assert spectrum.drain() == []
    assert resource.timeout == saved
    assert not resource.clears


def test_dump_state_leaves_out_the_queries_that_change_or_fail() -> None:
    """MBIAS? selects the external mixer's band; PWRBW? lists an error."""
    assert "MBIAS?" not in STATE_QUERIES
    assert "PWRBW?" not in STATE_QUERIES


# The module's RAM (85620-90041, p. 4-6).
MODULE_BYTES = 131072
# What every method for the module sends first.
SELECTED = ["MSDEV MEM;", *CHECKED]


class FakeModule(Fake8560E):
    """An 8560E with a mass memory module: MSDEV is taken; CATALOG? answers
    what is stored and the bytes free, in one message or, with
    `split_catalog`, in two, or `catalog_answers` if there are any; MEM?
    answers the bytes free.  FUNCDEF stores a function's text in place of
    one of the same name, or lists the error `fails` has for its name, or
    806 if it does not fit.  DISPOSE deletes what is stored under a name,
    of the kind given if one is, or lists 810; DISPOSE ALL deletes
    everything.  SETDATE and SETTIME set `date` and `time`; TIMEDATE?
    answers the date as a number.  MSDEV CARD selects the card, which
    CATALOG? then lists, or lists 851 if there is none.  CARDSTORE copies
    a function or limit line to the card, its name cut to 9 characters,
    or lists 851 for no card, 852 for a write-protected one, the error
    `card_fails` has for the file or 808 for one the module has not.
    CARDLOAD copies a file from the card to the module, or lists 851 for
    no card, the error `card_fails` has or 855 for a file not there."""

    def __init__(self) -> None:
        super().__init__()
        # Name -> (kind, text) of each thing stored.
        self.stored: dict[str, tuple[str, str]] = {}
        # The memory card, None for none: each file's name and kind as
        # CATALOG? lists them (NAME.DLP, NAME.LIM) -> its text.
        self.card: dict[str, str] | None = {}
        # Bytes free on the card.
        self.card_free = 32768
        # The card's write-protect switch is set.
        self.protected = False
        # A card file's name -> the error copying it lists.
        self.card_fails: dict[str, str] = {}
        # What MSDEV selected, MEM or CARD.
        self.device = "MEM"
        self.split_catalog = False
        self.catalog_answers: list[str] = []
        # A function's name -> the error its definition lists.
        self.fails: dict[str, str] = {}
        # The clock, as MMDDYY and HHMMSS.
        self.date = "010100"
        # SETDATE lists a syntax error.
        self.fails_date = False
        self.time = "000000"

    @property
    def free(self) -> int:
        return MODULE_BYTES - sum(len(text) for _, text in self.stored.values())

    def _write(self, message: str) -> None:
        command = message.removesuffix(TERMINATOR)
        if command in self.silent or not self._module(command):
            super()._write(message)
        else:
            self.written.append(message)

    def _card_store(self, file: str) -> None:
        name, _, suffix = file.partition(".")
        kind = "LIM" if suffix == "LMT" else suffix
        if self.card is None:
            self.errors.append("851")
        elif self.protected:
            self.errors.append("852")
        elif file in self.card_fails:
            self.errors.append(self.card_fails[file])
        elif self.stored.get(name, ("", ""))[0] != kind:
            self.errors.append("808")
        else:
            self.card[f"{name[:9]}.{kind}"] = self.stored[name][1]

    def _card_load(self, file: str) -> None:
        name, _, suffix = file.partition(".")
        kind = "LIM" if suffix == "LMT" else suffix
        if self.card is None:
            self.errors.append("851")
        elif file in self.card_fails:
            self.errors.append(self.card_fails[file])
        elif f"{name}.{kind}" not in self.card:
            self.errors.append("855")
        else:
            self.stored[name] = (kind, self.card[f"{name}.{kind}"])

    def _module(self, command: str) -> bool:
        """Do a command of the module's; False for any other."""
        if command in ("MSDEV MEM", "MSDEV CARD"):
            self.device = command.removeprefix("MSDEV ")
        elif command.startswith("CARDSTORE %"):
            self._card_store(command.removeprefix("CARDSTORE %").removesuffix("%"))
        elif command.startswith("CARDLOAD %"):
            self._card_load(command.removeprefix("CARDLOAD %").removesuffix("%"))
        elif command == "CATALOG?" and self.device == "CARD":
            if self.card is None:
                self.errors.append("851")
            files = self.card or {}
            listing = ",".join(f"{file} {len(text)}" for file, text in files.items())
            self.output.append(f"{listing}\nBYTES FREE {self.card_free}")
        elif command == "CATALOG?":
            listing = ",".join(
                f"{name}.{kind} {len(text)}"
                for name, (kind, text) in self.stored.items()
            )
            free = f"BYTES FREE {self.free}"
            if self.catalog_answers:
                self.output.extend(self.catalog_answers)
            elif self.split_catalog:
                self.output.extend([listing, free])
            else:
                self.output.append(f"{listing}\n{free}")
        elif command == "MEM?":
            self.output.append(str(self.free))
        elif command.startswith("FUNCDEF "):
            name, delimited = command.removeprefix("FUNCDEF ").split(",", 1)
            delimiter, text = delimited[0], delimited[1:-1]
            assert delimited[-1] == delimiter
            assert delimiter not in text
            if name in self.fails:
                self.errors.append(self.fails[name])
            elif len(text) > self.free:
                self.errors.append("806")
            else:
                self.stored[name] = ("DLP", text)
        elif command.startswith("SETDATE "):
            if self.fails_date:
                self.errors.append("857")
            else:
                self.date = command.removeprefix("SETDATE ")
        elif command.startswith("SETTIME "):
            self.time = command.removeprefix("SETTIME ")
        elif command == "TIMEDATE?":
            self.output.append(str(int(self.date)))
        elif command == "DISPOSE ALL":
            self.stored.clear()
        elif command.startswith("DISPOSE "):
            name, kind = command.removeprefix("DISPOSE "), ""
            if name.endswith((".TRC", ".VAR", ".DLP", ".LIM")):
                name, _, kind = name.rpartition(".")
            if name in self.stored and kind in ("", self.stored[name][0]):
                del self.stored[name]
            else:
                self.errors.append("810")
        else:
            return False
        return True


def with_module(*persistent: str) -> tuple[HP8560E, FakeModule]:
    """An analyzer with a module, opened; nothing written is kept."""
    resource = FakeModule()
    resource.persistent = list(persistent)
    spectrum = HP8560E(FakeManager(resource), RESOURCE).open()
    resource.written.clear()
    return spectrum, resource


def without_module() -> tuple[HP8560E, Fake8560E]:
    """An analyzer that lists an unrecognized command for MSDEV, opened;
    nothing written is kept."""
    spectrum, resource = analyzer()
    resource.refused.add("MSDEV")
    resource.written.clear()
    return spectrum, resource


def fail_once(
    monkeypatch: pytest.MonkeyPatch,
    resource: Fake8560E,
    *,
    message: str,
    reading: bool,
    error: BaseException,
) -> None:
    """Make the resource raise `error`, once: as `message` is written, or
    as an answer to it is read, which then stays waiting."""
    write, read = resource._write, resource.read
    failures = [error]

    def failing_write(written: str) -> None:
        write(written)
        if not reading and written == message and failures:
            raise failures.pop()

    def failing_answer() -> str:
        if reading and resource.written[-1] == message and failures:
            raise failures.pop()
        return read()

    monkeypatch.setattr(resource, "_write", failing_write)
    monkeypatch.setattr(resource, "read", failing_answer)


# What is recovered from, by its device clear, and the message it fails at.
RECOVERED: list[tuple[Callable[[HP8560E], object], str]] = [
    (HP8560E.plot, "PLOT 250,279,10250,7479;"),
    (HP8560E.module_fitted, "MSDEV MEM;"),
    (HP8560E.module_fitted, "DONE?;"),
    (HP8560E.module_fitted, "ERR?;"),
    (HP8560E.catalog, "CATALOG?;"),
    (lambda spectrum: spectrum.catalog(card=True), "CATALOG?;"),
    (HP8560E.free_memory, "MEM?;"),
    (HP8560E.read_date, "TIMEDATE?;"),
    (
        lambda spectrum: spectrum._send_slowly("FOO;", timeout_s=9.0, what="FOO"),
        "DONE?;",
    ),
]


@pytest.mark.parametrize(
    ("call", "message", "reading"),
    [
        (call, message, reading)
        for call, message in RECOVERED
        # MSDEV has no answer to read.
        for reading in ((False,) if message == "MSDEV MEM;" else (False, True))
    ],
)
@pytest.mark.parametrize(
    "error",
    [
        KeyboardInterrupt(),
        TimeoutError("late"),
        pyvisa.errors.VisaIOError(StatusCode.error_connection_lost),
        ValueError("garbled"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_what_is_not_answered_is_ended_by_one_device_clear(
    monkeypatch: pytest.MonkeyPatch,
    call: Callable[[HP8560E], object],
    message: str,
    reading: bool,
    error: BaseException,
) -> None:
    spectrum, resource = with_module()
    saved, clears = resource.timeout, resource.clears
    fail_once(monkeypatch, resource, message=message, reading=reading, error=error)
    with pytest.raises(type(error)):
        call(spectrum)
    assert resource.clears == clears + 1
    assert resource.timeout == saved
    # Nothing waits, so the next query gets its own answer.
    assert not resource.output
    assert spectrum.identity() == resource.idn


def test_a_catalog_interrupted_between_its_messages_is_cleared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spectrum, resource = with_module()
    resource.split_catalog = True
    read = resource.read

    def interrupted() -> str:
        if len(resource.output) == 1 and resource.written[-1] == "CATALOG?;":
            raise KeyboardInterrupt
        return read()

    monkeypatch.setattr(resource, "read", interrupted)
    with pytest.raises(KeyboardInterrupt):
        spectrum.catalog()
    assert resource.clears == 1
    assert not resource.output


def test_a_module_that_is_not_there_is_no_reason_to_clear() -> None:
    spectrum, resource = without_module()
    assert not spectrum.module_fitted()
    assert not resource.clears


def test_parse_catalog_reads_each_kind_and_the_bytes_free() -> None:
    answer = (
        "ANALYZER.DLP 966,D_DATA.VAR 8, TRACE.961225101522.TRC 1234,"
        "B CDMA.LIM 40\nBYTES FREE 103886\n"
    )
    assert parse_catalog(answer) == Catalog(
        entries=(
            Entry(name="ANALYZER", kind="DLP", size=966),
            Entry(name="D_DATA", kind="VAR", size=8),
            Entry(name="TRACE.961225101522", kind="TRC", size=1234),
            Entry(name="B CDMA", kind="LIM", size=40),
        ),
        free=103886,
    )


def test_parse_catalog_keeps_a_control_character_that_starts_a_name() -> None:
    assert parse_catalog("\x1fIF.DLP 12\nBYTES FREE 5").entries == (
        Entry(name="\x1fIF", kind="DLP", size=12),
    )


def test_an_empty_catalog_has_no_entries() -> None:
    assert parse_catalog("\nBYTES FREE 131072") == Catalog(entries=(), free=131072)
    assert parse_catalog("\nBYTES FREE 131072\n") == Catalog(entries=(), free=131072)
    assert parse_catalog("BYTES FREE 131072") == Catalog(entries=(), free=131072)


@pytest.mark.parametrize(
    "answer",
    ["A.DLP 12", "A.DLP 12\nBYTES 5", "A.DLP\nBYTES FREE 5", "A 12\nBYTES FREE 5", ""],
)
def test_an_answer_that_is_no_catalog_raises(answer: str) -> None:
    with pytest.raises(ValueError):
        parse_catalog(answer)


@pytest.mark.parametrize("split", [False, True])
def test_catalog_selects_the_modules_memory_then_asks(split: bool) -> None:
    spectrum, resource = with_module()
    resource.split_catalog = split
    resource.stored = {"PH_MEAS": ("DLP", "TS;"), "PH_FMIN": ("VAR", "12345678")}
    assert spectrum.catalog() == Catalog(
        entries=(
            Entry(name="PH_MEAS", kind="DLP", size=3),
            Entry(name="PH_FMIN", kind="VAR", size=8),
        ),
        free=MODULE_BYTES - 11,
    )
    assert resource.written == [*SELECTED, "CATALOG?;"]
    assert not resource.output


def test_free_memory_is_mem() -> None:
    spectrum, resource = with_module()
    resource.stored = {"A": ("DLP", "IP;")}
    assert spectrum.free_memory() == MODULE_BYTES - 3
    assert resource.written == [*SELECTED, "MEM?;"]


def test_module_fitted_is_whether_msdev_is_taken() -> None:
    assert with_module()[0].module_fitted()
    spectrum, resource = without_module()
    assert not spectrum.module_fitted()
    assert resource.written == SELECTED


@pytest.mark.parametrize("method", ["catalog", "free_memory"])
def test_without_a_module_no_query_of_the_modules_is_sent(method: str) -> None:
    """It would not be answered, and the device clear after would preset."""
    spectrum, resource = without_module()
    with pytest.raises(NoModule, match="no mass memory module: 112"):
        getattr(spectrum, method)()
    assert resource.written == SELECTED
    assert not resource.clears


def test_another_error_for_msdev_is_not_no_module() -> None:
    spectrum, resource = with_module()
    resource.errors.append("804")
    with pytest.raises(InstrumentError, match="MSDEV MEM; failed: 804") as raised:
        spectrum.catalog()
    assert not isinstance(raised.value, NoModule)
    assert resource.written == SELECTED


def test_a_catalog_not_answered_raises_and_clears_the_device() -> None:
    spectrum, resource = with_module()
    resource.silent.add("CATALOG?")
    with pytest.raises(TimeoutError):
        spectrum.catalog()
    assert resource.clears == 1


def test_a_catalog_answer_that_is_none_raises() -> None:
    spectrum, resource = with_module()
    resource.catalog_answers = ["A.DLP 3", "what"]
    with pytest.raises(ValueError, match="no bytes free"):
        spectrum.catalog()


def module_cli(
    monkeypatch: pytest.MonkeyPatch, resource: Fake8560E, *argv: str
) -> None:
    """Run the command against a fake analyzer."""
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_8560e.main(list(argv)) == 0


def test_cli_catalog_prints_each_entry_and_the_bytes_free(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeModule()
    resource.stored = {"PH_MEAS": ("DLP", "TS;"), "PH_FMIN": ("VAR", "12345678")}
    module_cli(monkeypatch, resource, "catalog")
    assert capsys.readouterr().out.splitlines() == [
        "PH_MEAS DLP 3",
        "PH_FMIN VAR 8",
        f"{MODULE_BYTES - 11} bytes free",
    ]
    assert not resource.clears


def test_cli_catalog_without_a_module_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = Fake8560E()
    resource.refused.add("MSDEV")
    with pytest.raises(NoModule):
        module_cli(monkeypatch, resource, "catalog")
    assert "CATALOG?;" not in resource.written


# What a method for the card sends first.
CARD_SELECTED = ["MSDEV CARD;", *CHECKED]


def test_parse_catalog_reads_a_trace_on_the_card_with_its_title_and_stamp() -> None:
    answer = "BOX.DLP 120,CAL_OUT.TRC :CAL OUT:961225101522: 1234,UPPER.LIM 40\n"
    assert parse_catalog(f"{answer}BYTES FREE 30000").entries == (
        Entry(name="BOX", kind="DLP", size=120),
        Entry(
            name="CAL_OUT",
            kind="TRC",
            size=1234,
            title="CAL OUT",
            stamp="961225101522",
        ),
        Entry(name="UPPER", kind="LIM", size=40),
    )


def test_catalog_of_the_card_selects_it_lists_it_and_reads_the_errors() -> None:
    spectrum, resource = with_module()
    resource.stored = {"PH_MEAS": ("DLP", "TS;")}
    resource.card = {"BOX.DLP": "IP;CLRDSP;"}
    assert spectrum.catalog(card=True) == Catalog(
        entries=(Entry(name="BOX", kind="DLP", size=10),), free=32768
    )
    assert resource.written == [*CARD_SELECTED, "CATALOG?;", "ERR?;"]
    # The card stays selected.
    assert resource.device == "CARD"


def test_catalog_of_no_card_raises_with_the_cards_error() -> None:
    spectrum, resource = with_module()
    resource.card = None
    with pytest.raises(
        InstrumentError,
        match=r"CATALOG\?; of the memory card failed: 851 \(memory card not inserted\)",
    ):
        spectrum.catalog(card=True)


def test_catalog_of_the_card_without_a_module_asks_nothing() -> None:
    spectrum, resource = without_module()
    with pytest.raises(NoModule):
        spectrum.catalog(card=True)
    assert resource.written == CARD_SELECTED


def test_the_cards_errors_say_what_they_are() -> None:
    spectrum, resource = with_module()
    resource.errors += ["852", "806"]
    assert spectrum.errors() == [
        "852 (ROM or write-protected card)",
        "806 (a hardware or user error)",
    ]


def test_cli_catalog_card_prints_a_traces_title_and_stamp(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeModule()
    resource.card = {"BOX.DLP": "IP;", "CAL_OUT.TRC :CAL OUT:961225101522:": "x" * 9}
    module_cli(monkeypatch, resource, "catalog", "--card")
    assert capsys.readouterr().out.splitlines() == [
        "BOX DLP 3",
        "CAL_OUT TRC 9 CAL OUT 961225101522",
        "32768 bytes free",
    ]


def test_card_files_are_dlp_and_lmt() -> None:
    assert card_files(["PH_MEAS.DLP", "UPPER.LIM", "LOWER.LMT", "A" * 9 + ".DLP"]) == [
        "PH_MEAS.DLP",
        "UPPER.LMT",
        "LOWER.LMT",
        "A" * 9 + ".DLP",
    ]


@pytest.mark.parametrize(
    "name",
    [
        "zoom.DLP",
        "ZOOM",
        "ZOOM.VAR",
        "ZOOM.TRC",
        "A B.DLP",
        "A%.DLP",
        "A" * 17 + ".DLP",
    ],
)
def test_card_files_refuses_what_is_no_name(name: str) -> None:
    with pytest.raises(ValueError, match="not NAME.DLP or NAME.LIM"):
        card_files([name])


def test_card_files_refuses_a_file_given_twice() -> None:
    with pytest.raises(ValueError, match="given more than once: A.LMT"):
        card_files(["A.LIM", "B.DLP", "A.LMT"])


@pytest.mark.parametrize(
    ("names", "alike"),
    [
        (
            ["PH_MEASURE1.DLP", "PH_MEASURE2.DLP"],
            "PH_MEASURE1.DLP, PH_MEASURE2.DLP as PH_MEASUR.DLP",
        ),
        (["PH_MEASUR.DLP", "PH_MEASURE.DLP"], "PH_MEASUR.DLP, PH_MEASURE.DLP as"),
    ],
)
def test_card_files_refuses_names_alike_in_their_first_9(
    names: list[str], alike: str
) -> None:
    with pytest.raises(ValueError, match=f"one file on the card: {alike}"):
        card_files(names)


def test_card_files_refuses_a_name_the_card_would_cut() -> None:
    with pytest.raises(ValueError, match="longer than 9 characters.*: PH_MEASURE.DLP"):
        card_files(["A.DLP", "PH_MEASURE.DLP", "PH_MEASURE.LIM"])


def test_card_store_copies_each_name_in_order() -> None:
    spectrum, resource = with_module()
    resource.stored = {"PH_MEAS": ("DLP", "TS;"), "UPPER": ("LIM", "LIMIT")}
    assert spectrum.card_store(names=["PH_MEAS.DLP", "UPPER.LIM"]) == [
        "PH_MEAS.DLP",
        "UPPER.LMT",
    ]
    assert resource.written == [
        *SELECTED,
        "CARDSTORE %PH_MEAS.DLP%;",
        *CHECKED,
        "CARDSTORE %UPPER.LMT%;",
        *CHECKED,
    ]
    assert resource.card == {"PH_MEAS.DLP": "TS;", "UPPER.LIM": "LIMIT"}


def test_card_store_refuses_a_name_cut_or_alike_before_sending() -> None:
    spectrum, resource = with_module()
    resource.stored = {"PH_MEASURE1": ("DLP", "TS;"), "PH_MEASURE2": ("DLP", "IP;")}
    with pytest.raises(ValueError, match="longer than 9"):
        spectrum.card_store(names=["PH_MEASURE1.DLP"])
    with pytest.raises(ValueError, match="one file on the card"):
        spectrum.card_store(names=["PH_MEASURE1.DLP", "PH_MEASURE2.DLP"])
    assert resource.written == []
    assert resource.card == {}


def test_card_store_without_names_copies_every_function_and_limit_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    spectrum, resource = with_module()
    resource.stored = {
        "PH_MEAS": ("DLP", "TS;"),
        "PH_FMIN": ("VAR", "12345678"),
        "TRACE.961225101522": ("TRC", "x" * 12),
        "UPPER": ("LIM", "LIMIT"),
        "\x1fIF": ("DLP", "IP;"),
        "B CDMA": ("LIM", "LIMIT"),
    }
    with caplog.at_level(logging.WARNING):
        assert spectrum.card_store() == ["PH_MEAS.DLP", "UPPER.LMT"]
    assert resource.written == [
        *SELECTED,
        "CATALOG?;",
        *SELECTED,
        "CARDSTORE %PH_MEAS.DLP%;",
        *CHECKED,
        "CARDSTORE %UPPER.LMT%;",
        *CHECKED,
    ]
    assert "'\\x1fIF.DLP' not copied" in caplog.text
    assert "'B CDMA.LIM' not copied" in caplog.text


def test_card_store_without_names_refuses_a_long_name_before_copying() -> None:
    spectrum, resource = with_module()
    resource.stored = {"A": ("DLP", "TS;"), "PH_MEASURE": ("DLP", "IP;")}
    with pytest.raises(ValueError, match="longer than 9.*: PH_MEASURE.DLP"):
        spectrum.card_store()
    assert resource.written == [*SELECTED, "CATALOG?;"]


def test_card_store_without_a_module_copies_nothing() -> None:
    spectrum, resource = without_module()
    with pytest.raises(NoModule):
        spectrum.card_store(names=["A.DLP"])
    assert resource.written == SELECTED


@pytest.mark.parametrize(
    ("card", "protected", "error"),
    [
        (None, False, r"851 \(memory card not inserted\)"),
        ({}, True, r"852 \(ROM or write-protected card\)"),
    ],
)
def test_card_store_to_no_card_or_a_protected_one_raises_with_its_error(
    card: dict[str, str] | None, protected: bool, error: str
) -> None:
    spectrum, resource = with_module()
    resource.stored = {"A": ("DLP", "TS;"), "B": ("DLP", "IP;")}
    resource.card, resource.protected = card, protected
    with pytest.raises(
        InstrumentError,
        match=rf"CARDSTORE A.DLP refused, after 0 of 2 files were copied: {error}",
    ):
        spectrum.card_store(names=["A.DLP", "B.DLP"])
    assert "CARDSTORE %B.DLP%;" not in resource.written


def test_card_store_stops_at_the_first_error_and_names_the_file() -> None:
    spectrum, resource = with_module()
    resource.stored = dict.fromkeys("ABC", ("DLP", "IP;"))
    resource.card_fails = {"B.DLP": "854"}
    with pytest.raises(
        InstrumentError,
        match=r"CARDSTORE B.DLP refused, after 1 of 3 files were copied: 854",
    ):
        spectrum.card_store()
    assert resource.card == {"A.DLP": "IP;"}
    assert "CARDSTORE %C.DLP%;" not in resource.written


def test_card_store_refuses_to_start_after_a_module_error_at_open() -> None:
    spectrum, resource = with_module("852")
    with pytest.raises(InstrumentError, match="module error was listed.*: 852"):
        spectrum.card_store(names=["A.DLP"])
    assert resource.written == SELECTED


def test_a_copy_not_done_in_time_raises_and_clears_the_device() -> None:
    spectrum, resource = with_module()
    resource.silent.add("DONE?")
    with pytest.raises(TimeoutError, match="CARDSTORE A.DLP not done in 60 s"):
        spectrum._send_slowly(
            "CARDSTORE %A.DLP%;", timeout_s=CARD_TIMEOUT_S, what="CARDSTORE A.DLP"
        )
    assert resource.clears == 1
    assert resource.done_timeouts[-1] == 60.0 * MS_PER_S
    assert resource.timeout == HP8560E.TIMEOUT_S * MS_PER_S


def test_cli_cardstore_copies_everything_or_the_names_given(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeModule()
    resource.stored = {"PH_MEAS": ("DLP", "TS;"), "UPPER": ("LIM", "LIMIT")}
    module_cli(monkeypatch, resource, "card-store")
    assert capsys.readouterr().out == "PH_MEAS.DLP\nUPPER.LMT\n"
    assert resource.card == {"PH_MEAS.DLP": "TS;", "UPPER.LIM": "LIMIT"}
    resource.card = {}
    module_cli(monkeypatch, resource, "card-store", "UPPER.LIM")
    assert capsys.readouterr().out == "UPPER.LMT\n"
    assert resource.card == {"UPPER.LIM": "LIMIT"}


def test_cli_cardstore_refuses_a_long_name_before_the_analyzer_is_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeModule()
    with pytest.raises(ValueError, match="longer than 9"):
        module_cli(monkeypatch, resource, "card-store", "PH_MEASURE.DLP")
    assert resource.written == []


def test_card_load_copies_each_file_in_order() -> None:
    spectrum, resource = with_module()
    resource.card = {"BOX.DLP": "IP;", "UPPER.LIM": "LIMIT"}
    spectrum.card_load(files=["UPPER.LIM", "BOX.DLP"])
    assert resource.written == [
        *SELECTED,
        "CARDLOAD %UPPER.LMT%;",
        *CHECKED,
        "CARDLOAD %BOX.DLP%;",
        *CHECKED,
    ]
    assert resource.stored == {"UPPER": ("LIM", "LIMIT"), "BOX": ("DLP", "IP;")}


@pytest.mark.parametrize(
    ("files", "refused"),
    [
        (["BOX.TRC"], "not NAME.DLP"),
        (["box.DLP"], "not NAME.DLP"),
        (["PH_MEASURE.DLP"], "longer than 9"),
        (["BOX.DLP", "BOX.DLP"], "given more than once"),
    ],
)
def test_card_load_refuses_what_is_no_card_file_before_sending(
    files: list[str], refused: str
) -> None:
    spectrum, resource = with_module()
    with pytest.raises(ValueError, match=refused):
        spectrum.card_load(files=files)
    assert resource.written == []


def test_card_load_without_a_module_copies_nothing() -> None:
    spectrum, resource = without_module()
    with pytest.raises(NoModule):
        spectrum.card_load(files=["BOX.DLP"])
    assert resource.written == SELECTED


def test_card_load_from_no_card_raises_with_its_error() -> None:
    spectrum, resource = with_module()
    resource.card = None
    with pytest.raises(
        InstrumentError,
        match=r"CARDLOAD BOX.DLP refused, after 0 of 1 files were copied: 851",
    ):
        spectrum.card_load(files=["BOX.DLP"])


def test_card_load_stops_at_a_file_not_on_the_card_and_names_it() -> None:
    spectrum, resource = with_module()
    resource.card = {"A.DLP": "IP;", "C.DLP": "TS;"}
    with pytest.raises(
        InstrumentError,
        match=r"CARDLOAD B.DLP refused, after 1 of 3 files were copied: 855"
        r" \(memory card file not found\)",
    ):
        spectrum.card_load(files=["A.DLP", "B.DLP", "C.DLP"])
    assert resource.stored == {"A": ("DLP", "IP;")}
    assert "CARDLOAD %C.DLP%;" not in resource.written


def test_card_load_refuses_to_start_after_a_module_error_at_open() -> None:
    spectrum, resource = with_module("855")
    with pytest.raises(InstrumentError, match="module error was listed.*: 855"):
        spectrum.card_load(files=["A.DLP"])
    assert resource.written == SELECTED


def test_cli_cardload_copies_the_files_and_refuses_one_before_opening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeModule()
    resource.card = {"BOX.DLP": "IP;"}
    module_cli(monkeypatch, resource, "card-load", "BOX.DLP")
    assert resource.stored == {"BOX": ("DLP", "IP;")}
    resource.written.clear()
    with pytest.raises(ValueError, match="not NAME.DLP"):
        module_cli(monkeypatch, resource, "card-load", "BOX")
    assert resource.written == []


ZOOM = Function(name="ZOOM", text="IP;CF 300MHZ;SP 10MHZ;")
# What load_functions() sends before the first function.
MEMORY_ASKED = [*SELECTED, "MEM?;"]


def test_a_definition_is_the_text_between_at_signs() -> None:
    """85620-90041, example 4-2."""
    assert definition(ZOOM) == "FUNCDEF ZOOM,@IP;CF 300MHZ;SP 10MHZ;@;"


def test_a_definition_keeps_the_text_as_it_is() -> None:
    text = " IP;\r\n  TEXT %a b%;\r\n"
    assert definition(Function(name="A_1", text=text)) == f"FUNCDEF A_1,@{text}@;"


@pytest.mark.parametrize(
    ("text", "delimiter"),
    [("OUTPUT 18,K,@A;", "$"), ("TEXT @$%!\"&'/\\;", ":")],
)
def test_a_text_is_delimited_by_what_it_has_not_got(text: str, delimiter: str) -> None:
    command = definition(Function(name="A", text=text))
    assert command == f"FUNCDEF A,{delimiter}{text}{delimiter};"


@pytest.mark.parametrize(
    ("name", "text", "message"),
    [
        ("zoom", "IP;", "not a function's name"),
        ("", "IP;", "not a function's name"),
        ("A" * 17, "IP;", "not a function's name"),
        ("A.B", "IP;", "not a function's name"),
        ("A,@IP;@;DISPOSE ALL", "IP;", "not a function's name"),
        ("A", "", "no text"),
        ("A", "IP;\x00", "not sent"),
        ("A", "IP;\tTS;", "not sent"),
        ("A", "TEXT %\xe9%;", "not sent"),
        ("A", "TEXT @$%!\"&'/\\:;", "every delimiter"),
        ("A", ")IP;", "statement 1 starts with"),
        ("A", "IP;)TS;", "statement 2 starts with"),
        ("A", "IP;\r\n )TS;", "statement 2 starts with"),
        ("A", "IP;,)", "statement 2 starts with"),
        ("A", "TEXT %a;)%;", "statement 2 starts with"),
        ("A", "ZSETADDR 0;ZRDWR 0;", "ZRDWR, which changes"),
        ("A", "IF A,GT,B THEN zrdwr 1;ENDIF;", "zrdwr, which changes"),
        ("A", "IP;ZET;", "ZET, which changes"),
        ("A", "ZENTID 8560E;", "ZENTID, which changes"),
        ("A", "TEXT %ZENTSER 1%;", "ZENTSER, which changes"),
    ],
)
def test_a_function_that_is_not_sent_is_refused(
    name: str, text: str, message: str
) -> None:
    function = Function(name=name, text=text)
    with pytest.raises(ValueError, match=message):
        check_function(function)
    with pytest.raises(ValueError, match=message):
        definition(function)
    spectrum, resource = with_module()
    with pytest.raises(ValueError, match=message):
        spectrum.load_functions([ZOOM, function])
    assert resource.written == []


@pytest.mark.parametrize("text", ["IP;(A);", "TEXT %a)%;", "IF A,GT,(B) THEN;", ";"])
def test_a_parenthesis_that_starts_no_statement_is_sent(text: str) -> None:
    check_function(Function(name="A", text=text))


@pytest.mark.parametrize("text", ["ZSETADDR 0;ZRDWR?;", "ZRDWR ?;", "ZETA;", "XZET;"])
def test_a_memory_read_or_a_longer_name_is_sent(text: str) -> None:
    check_function(Function(name="A", text=text))


def test_a_functions_file_is_its_name_and_its_text_byte_for_byte(
    tmp_path: Path,
) -> None:
    file = tmp_path / "PH_MEAS.dlp"
    file.write_bytes(b"IP;\r\nTS;")
    assert read_function(file) == Function(name="PH_MEAS", text="IP;\r\nTS;")


def test_a_file_that_is_not_ascii_raises(tmp_path: Path) -> None:
    file = tmp_path / "A.dlp"
    file.write_bytes(b"IP;\xff")
    with pytest.raises(ValueError, match="not ASCII"):
        read_function(file)


def test_read_functions_takes_files_and_a_directorys_in_name_order(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "utilities"
    directory.mkdir()
    (directory / "SP_B.dlp").write_bytes(b"TS;")
    (directory / "PH_A.dlp").write_bytes(b"IP;")
    (directory / "notes.txt").write_bytes(b")")
    alone = tmp_path / "ZOOM.dlp"
    alone.write_bytes(ZOOM.text.encode("ascii"))
    assert read_functions([alone, directory]) == [
        ZOOM,
        Function(name="PH_A", text="IP;"),
        Function(name="SP_B", text="TS;"),
    ]


def test_read_functions_refuses_no_file_a_name_twice_and_an_unsafe_text(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="no .dlp file"):
        read_functions([tmp_path])
    (tmp_path / "A.dlp").write_bytes(b"IP;")
    with pytest.raises(ValueError, match="given more than once: A"):
        read_functions([tmp_path, tmp_path / "A.dlp"])
    (tmp_path / "B.dlp").write_bytes(b"IP;)")
    with pytest.raises(ValueError, match="B: statement 2"):
        read_functions([tmp_path])


def test_load_functions_checks_the_memory_then_defines_each_and_checks() -> None:
    spectrum, resource = with_module()
    other = Function(name="PH_MEAS", text="TS;\r\nMKPK HI;")
    spectrum.load_functions([ZOOM, other])
    assert resource.written == [
        *MEMORY_ASKED,
        definition(ZOOM),
        *CHECKED,
        definition(other),
        *CHECKED,
    ]
    assert resource.stored == {
        "ZOOM": ("DLP", ZOOM.text),
        "PH_MEAS": ("DLP", other.text),
    }
    # Selecting the memory waits the usual time; each definition longer.
    assert resource.done_timeouts == [
        HP8560E.TIMEOUT_S * MS_PER_S,
        *[hp_8560e.DEFINE_TIMEOUT_S * MS_PER_S] * 2,
    ]
    assert resource.timeout == HP8560E.TIMEOUT_S * MS_PER_S


def test_load_functions_without_a_module_defines_nothing() -> None:
    spectrum, resource = without_module()
    with pytest.raises(NoModule):
        spectrum.load_functions([ZOOM])
    assert resource.written == SELECTED


def test_load_functions_refuses_more_bytes_than_are_free() -> None:
    spectrum, resource = with_module()
    resource.stored = {"BIG": ("VAR", "x" * (MODULE_BYTES - len(ZOOM.text) + 1))}
    with pytest.raises(InsufficientMemory, match="1 functions of 22 bytes, and 21"):
        spectrum.load_functions([ZOOM])
    assert resource.written == MEMORY_ASKED


def test_load_functions_takes_what_just_fits() -> None:
    spectrum, resource = with_module()
    resource.stored = {"BIG": ("VAR", "x" * (MODULE_BYTES - len(ZOOM.text)))}
    spectrum.load_functions([ZOOM])
    assert resource.free == 0


def test_load_functions_stops_at_the_first_error_and_names_the_function() -> None:
    spectrum, resource = with_module()
    resource.fails = {"B": "857"}
    functions = [Function(name=name, text="IP;") for name in "ABC"]
    with pytest.raises(
        InstrumentError,
        match=r"FUNCDEF B refused, after 1 of 3 functions were defined: 857",
    ):
        spectrum.load_functions(functions)
    assert list(resource.stored) == ["A"]
    assert definition(functions[2]) not in resource.written


def test_load_functions_refuses_to_start_after_a_module_error_at_open() -> None:
    """errors() passes over it, so the same error for a function would not
    be seen."""
    spectrum, resource = with_module("857")
    with pytest.raises(InstrumentError, match="module error was listed.*: 857"):
        spectrum.load_functions([ZOOM])
    assert resource.written == []


def test_a_hardware_error_at_open_does_not_stop_a_load() -> None:
    spectrum, resource = with_module("718")
    spectrum.load_functions([ZOOM])
    assert "ZOOM" in resource.stored


def test_a_definition_not_done_in_time_raises_and_clears_the_device() -> None:
    spectrum, resource = with_module()
    spectrum.free_memory()
    resource.silent.add("DONE?")
    with pytest.raises(TimeoutError, match="FUNCDEF ZOOM not done in 120 s"):
        spectrum._define(ZOOM)
    assert resource.clears == 1
    assert resource.timeout == HP8560E.TIMEOUT_S * MS_PER_S


def test_cli_loaddlp_stores_each_files_bytes_as_they_are(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    texts = {"PH_SETUP": b"VARDEF PH_FMIN,0;\r\nTS;", "SP_A": b" IP; "}
    for name, text in texts.items():
        (tmp_path / f"{name}.dlp").write_bytes(text)
    resource = FakeModule()
    module_cli(monkeypatch, resource, "load-dlp", str(tmp_path))
    assert capsys.readouterr().out == "2 functions defined\n"
    assert {
        name: text.encode("ascii") for name, (_, text) in resource.stored.items()
    } == texts
    assert not resource.clears


def test_cli_loaddlp_refuses_a_file_before_the_analyzer_is_opened(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "A.dlp").write_bytes(b"IP;")
    (tmp_path / "B.dlp").write_bytes(b")IP;")
    resource = FakeModule()
    with pytest.raises(ValueError, match="B: statement 1"):
        module_cli(monkeypatch, resource, "load-dlp", str(tmp_path))
    assert resource.written == []


@pytest.mark.parametrize("name", ["ZOOM", "ZOOM.DLP"])
def test_dispose_deletes_what_is_stored_under_a_name(name: str) -> None:
    spectrum, resource = with_module()
    resource.stored = {"ZOOM": ("DLP", ZOOM.text), "KEPT": ("VAR", "12345678")}
    spectrum.dispose(name=name)
    assert resource.written == [*SELECTED, f"DISPOSE {name};", *CHECKED]
    assert list(resource.stored) == ["KEPT"]


def test_dispose_of_what_the_module_has_not_raises_with_the_error() -> None:
    spectrum, resource = with_module()
    resource.stored = {"ZOOM": ("DLP", ZOOM.text)}
    with pytest.raises(InstrumentError, match=r"DISPOSE ZOOM\.VAR; refused: 810"):
        spectrum.dispose(name="ZOOM.VAR")
    assert "ZOOM" in resource.stored


def test_dispose_takes_a_trace_with_its_time_stamp() -> None:
    spectrum, resource = with_module()
    resource.stored = {"TRACE.961225101522": ("TRC", "x" * 1234)}
    spectrum.dispose(name="TRACE.961225101522.TRC")
    assert "DISPOSE TRACE.961225101522.TRC;" in resource.written
    assert resource.stored == {}


@pytest.mark.parametrize(
    "name",
    ["ALL", "ONEOS", "", "zoom", "A B", "A;DISPOSE ALL", "A" * 17, "A.EXE", "A."],
)
def test_dispose_refuses_what_is_no_name_before_sending(name: str) -> None:
    spectrum, resource = with_module()
    with pytest.raises(ValueError, match="not a name to dispose of"):
        spectrum.dispose(name=name)
    assert resource.written == []


def test_dispose_all_deletes_everything() -> None:
    spectrum, resource = with_module()
    resource.stored = {"ZOOM": ("DLP", ZOOM.text), "N": ("VAR", "12345678")}
    spectrum.dispose_all()
    assert resource.written == [*SELECTED, "DISPOSE ALL;", *CHECKED]
    assert resource.stored == {}


@pytest.mark.parametrize("method", ["dispose", "dispose_all"])
def test_nothing_is_disposed_of_without_a_module_or_after_a_module_error(
    method: str,
) -> None:
    arguments = {"name": "ZOOM"} if method == "dispose" else {}
    spectrum, resource = without_module()
    with pytest.raises(NoModule):
        getattr(spectrum, method)(**arguments)
    assert resource.written == SELECTED
    spectrum, stored = with_module("810")
    stored.stored = {"ZOOM": ("DLP", ZOOM.text)}
    with pytest.raises(InstrumentError, match="module error was listed.*: 810"):
        getattr(spectrum, method)(**arguments)
    assert stored.written == SELECTED
    assert "ZOOM" in stored.stored


def test_cli_dispose_and_dispose_all(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = FakeModule()
    resource.stored = {
        "ZOOM": ("DLP", ZOOM.text),
        "N": ("VAR", "12345678"),
        "M": ("VAR", "12345678"),
    }
    module_cli(monkeypatch, resource, "dispose", "N.VAR")
    assert list(resource.stored) == ["ZOOM", "M"]
    module_cli(monkeypatch, resource, "dispose-all")
    assert resource.stored == {}
    assert not resource.clears


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("120826", date(2026, 12, 8)),
        ("91288", date(2088, 9, 12)),
        ("10100", date(2000, 1, 1)),
        ("022928", date(2028, 2, 29)),
        (" 123199\n", date(2099, 12, 31)),
    ],
)
def test_a_date_is_mmddyy_of_a_year_from_2000(answer: str, expected: date) -> None:
    assert parse_date(answer) == expected


@pytest.mark.parametrize(
    "answer", ["", "ON", "1208026", "130126", "023026", "022927", "-10126", "1.2E5"]
)
def test_an_answer_that_is_no_date_raises(answer: str) -> None:
    with pytest.raises(ValueError, match="not a date as MMDDYY"):
        parse_date(answer)


def test_set_clock_sends_the_date_then_the_time_each_checked() -> None:
    spectrum, resource = with_module()
    spectrum.set_clock(when=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC))
    assert resource.written == [
        *SELECTED,
        "SETDATE 010226;",
        *CHECKED,
        "SETTIME 030405;",
        *CHECKED,
    ]
    assert (resource.date, resource.time) == ("010226", "030405")


def test_set_clock_sends_a_time_after_noon_in_24_hours() -> None:
    spectrum, resource = with_module()
    spectrum.set_clock(when=datetime(2099, 12, 31, 23, 59, 59, tzinfo=UTC))
    assert (resource.date, resource.time) == ("123199", "235959")


@pytest.mark.parametrize("year", [1999, 2100])
def test_set_clock_refuses_a_year_two_digits_do_not_say(year: int) -> None:
    spectrum, resource = with_module()
    with pytest.raises(ValueError, match=f"year {year} not from 2000 to 2099"):
        spectrum.set_clock(when=datetime(year, 6, 1, tzinfo=UTC))
    assert resource.written == []


def test_a_refused_date_raises_and_the_time_is_not_sent() -> None:
    spectrum, resource = with_module()
    resource.fails_date = True
    with pytest.raises(InstrumentError, match="SETDATE 010226; refused: 857"):
        spectrum.set_clock(when=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC))
    assert not any(command.startswith("SETTIME") for command in resource.written)


def test_read_date_is_the_date_set() -> None:
    spectrum, resource = with_module()
    spectrum.set_clock(when=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC))
    resource.written.clear()
    assert spectrum.read_date() == date(2026, 1, 2)
    assert resource.written == [*SELECTED, "TIMEDATE?;"]


def test_a_date_answer_that_is_none_raises() -> None:
    spectrum, resource = with_module()
    resource.date = "139999"
    with pytest.raises(ValueError, match="TIMEDATE\\?; not a date"):
        spectrum.read_date()


def test_the_clock_is_not_touched_without_a_module() -> None:
    spectrum, resource = without_module()
    with pytest.raises(NoModule):
        spectrum.read_date()
    with pytest.raises(NoModule):
        spectrum.set_clock(when=datetime(2026, 1, 2, tzinfo=UTC))
    assert resource.written == [*SELECTED, *SELECTED]
    assert not resource.clears


def test_cli_setclock_takes_a_time_and_date_prints_the_date(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeModule()
    module_cli(monkeypatch, resource, "set-clock", "2026-12-08T14:30:59")
    assert (resource.date, resource.time) == ("120826", "143059")
    module_cli(monkeypatch, resource, "date")
    assert capsys.readouterr().out == "2026-12-08\n"
    assert not resource.clears


def test_cli_setclock_is_the_computers_time_unless_told(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeModule()
    before = datetime.now().astimezone().replace(microsecond=0)
    module_cli(monkeypatch, resource, "set-clock")
    after = datetime.now().astimezone()
    sent = datetime.strptime(resource.date + resource.time, "%m%d%y%H%M%S").replace(
        tzinfo=before.tzinfo
    )
    assert before <= sent <= after


# The functions of HP's 85671A and 85672A utilities, a file each.
UTILITIES = (
    Path(__file__).parents[1]
    / "third_party/hp/Phase_Noise_and_Spur_Measurement_Utilities_Firmware_EPROM_A/dlp"
)


def test_every_function_of_the_utilities_is_sent_and_they_fit_the_module() -> None:
    functions = read_functions([UTILITIES])
    assert len(functions) == 278
    for function in functions:
        text = (UTILITIES / f"{function.name}.dlp").read_bytes().decode("ascii")
        assert definition(function) == f"FUNCDEF {function.name},@{text}@;"
    assert sum(len(function.text) for function in functions) < MODULE_BYTES


@pytest.mark.parametrize(
    ("reference_level_dBm", "attenuation_dB", "refused"),
    [(-10.0, 0, False), (-9.9, 0, True), (0.0, 10, False), (10.0, 10, True)],
)
def test_a_reference_level_the_attenuation_does_not_allow_is_refused(
    reference_level_dBm: float, attenuation_dB: int, refused: bool
) -> None:
    """The analyzer would take it and lower it, unsaid."""
    spectrum, resource = analyzer()
    sweep = Sweep(
        frequency=CenterSpan(center_hz=1e9, span_hz=1e6),
        reference_level_dBm=reference_level_dBm,
        detector=Detector.SAMPLE,
        attenuation_dB=attenuation_dB,
    )
    if refused:
        with pytest.raises(ValueError, match="the highest at"):
            spectrum.check_sweep(sweep)
    else:
        spectrum.check_sweep(sweep)
    # Coupled, the analyzer sets an attenuation that allows it.
    spectrum.check_sweep(
        Sweep(
            frequency=CenterSpan(center_hz=1e9, span_hz=1e6),
            reference_level_dBm=30.0,
            detector=Detector.SAMPLE,
        )
    )


# An 8560E's answers without Option 002.
NO_OPTION_002 = "HP8560E,007"
# The tracking generator's and the normalization's settings after a preset,
# as the 8560E tried on answered them.
SOURCE_ANSWERS = {
    "SRCPWR?": "-10.00",
    "SRCPOFS?": "0",
    "SRCPSWP?": "10.00",
    "NORMLIZE?": "0",
    "NRL?": "0",
    "NRPOS?": "10.00",
}
# A trace in measurement units, all of it below the analyzer's limit.
LOW_TRACE = ",".join(["609"] * 601)
# What status reads of the sweep.
SWEEP_ANSWERS = {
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


def without_option_002() -> tuple[HP8560E, Fake8560E]:
    resource = Fake8560E()
    resource.idn = NO_OPTION_002
    return HP8560E(FakeManager(resource), RESOURCE).open(), resource


def test_the_tracking_generator_is_option_002() -> None:
    assert analyzer()[0].has_tracking_generator()
    assert not without_option_002()[0].has_tracking_generator()


@pytest.mark.parametrize(
    "act",
    [
        lambda spectrum: spectrum.set_tracking_generator(on=True),
        lambda spectrum: spectrum.set_tracking_generator(on=False),
        lambda spectrum: spectrum.set_tracking_generator_level(level_dBm=0.0),
        lambda spectrum: spectrum.tracking_generator(),
        lambda spectrum: spectrum.set_tracking_generator_offset(offset_dB=1.0),
        lambda spectrum: spectrum.tracking_generator_offset(),
        lambda spectrum: spectrum.set_power_sweep(on=False),
        lambda spectrum: spectrum.set_power_sweep_range(range_dB=5.0),
        lambda spectrum: spectrum.power_sweep_range(),
        lambda spectrum: spectrum.set_leveling(leveling=Leveling.INTERNAL),
        lambda spectrum: spectrum.peak_tracking(),
    ],
)
def test_without_option_002_nothing_of_the_tracking_generator_is_sent(
    act: Callable[[HP8560E], object],
) -> None:
    spectrum, resource = without_option_002()
    sent = len(resource.written)
    with pytest.raises(NoTrackingGenerator, match="no tracking generator"):
        act(spectrum)
    assert resource.written[sent:] == ["ID?;"]


def test_the_tracking_generator_is_turned_on_and_off() -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    spectrum.set_tracking_generator(on=True)
    spectrum.set_tracking_generator(on=False)
    assert resource.written[sent:] == [
        "ID?;",
        "SRCPWR ON;",
        *CHECKED,
        "ID?;",
        "SRCPWR OFF;",
        *CHECKED,
    ]


@pytest.mark.parametrize(
    ("level_dBm", "command"),
    [(-10.0, "SRCPWR -10.0DBM;"), (2.8, "SRCPWR 2.8DBM;"), (-0.05, "SRCPWR -0.05DBM;")],
)
def test_the_tracking_generator_s_level_is_set(level_dBm: float, command: str) -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    spectrum.set_tracking_generator_level(level_dBm=level_dBm)
    assert resource.written[sent:] == ["ID?;", command, *CHECKED]


@pytest.mark.parametrize("level_dBm", [-10.05, 2.85])
def test_a_tracking_generator_level_out_of_range_sends_nothing(
    level_dBm: float,
) -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    with pytest.raises(ValueError, match="not from -10.0 to 2.8"):
        spectrum.set_tracking_generator_level(level_dBm=level_dBm)
    assert resource.written[sent:] == []


def test_a_tracking_generator_command_refused_raises() -> None:
    spectrum, resource = analyzer()
    resource.refused.add("SRCPWR")
    with pytest.raises(InstrumentError, match="settings refused"):
        spectrum.set_tracking_generator(on=True)


def test_the_tracking_generator_s_level_is_read_and_its_state_is_not() -> None:
    """SRCPWR? answers the level, on or off."""
    spectrum, resource = analyzer()
    resource.answers.update(SOURCE_ANSWERS)
    sent = len(resource.written)
    assert spectrum.tracking_generator() == TrackingGeneratorState(
        on=None, level_dBm=-10.0
    )
    assert resource.written[sent:] == ["ID?;", "SRCPWR?;"]


def test_the_tracking_generator_s_offset_is_set_and_read() -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    spectrum.set_tracking_generator_offset(offset_dB=-3.5)
    assert resource.written[sent:] == ["ID?;", "SRCPOFS -3.5DB;", *CHECKED]
    resource.answers["SRCPOFS?"] = "-3.50"
    assert spectrum.tracking_generator_offset() == -3.5
    for offset_dB in (-100.5, 100.5):
        with pytest.raises(ValueError, match="tracking generator offset"):
            spectrum.set_tracking_generator_offset(offset_dB=offset_dB)


def test_the_power_sweep_is_turned_on_and_off_and_its_range_set() -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    spectrum.set_power_sweep_range(range_dB=12.75)
    spectrum.set_power_sweep(on=True)
    spectrum.set_power_sweep(on=False)
    assert resource.written[sent:] == [
        "ID?;",
        "SRCPSWP 12.75DB;",
        *CHECKED,
        "ID?;",
        "SRCPSWP ON;",
        *CHECKED,
        "ID?;",
        "SRCPSWP OFF;",
        *CHECKED,
    ]
    resource.answers["SRCPSWP?"] = "12.75"
    assert spectrum.power_sweep_range() == 12.75
    sent = len(resource.written)
    for range_dB in (-0.05, 12.8):
        with pytest.raises(ValueError, match="power sweep range"):
            spectrum.set_power_sweep_range(range_dB=range_dB)
    assert resource.written[sent:] == []


@pytest.mark.parametrize(
    ("leveling", "command"),
    [(Leveling.INTERNAL, "SRCALC INT;"), (Leveling.EXTERNAL, "SRCALC EXT;")],
)
def test_the_leveling_is_set_and_never_asked(leveling: Leveling, command: str) -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    spectrum.set_leveling(leveling=leveling)
    assert resource.written[sent:] == ["ID?;", command, *CHECKED]


def peaking_analyzer(**answers: str) -> tuple[HP8560E, Fake8560E]:
    """An analyzer whose sweep the tracking peak is checked against."""
    spectrum, resource = analyzer()
    resource.answers.update(
        {**SWEEP_ANSWERS, **{f"{header}?": value for header, value in answers.items()}}
    )
    return spectrum, resource


def test_the_tracking_peak_is_waited_for_longer() -> None:
    spectrum, resource = peaking_analyzer()
    sent = len(resource.written)
    spectrum.peak_tracking()
    assert resource.written[sent:] == ["ID?;", "FB?;", "ST?;", "SRCTKPK;", *CHECKED]
    assert resource.done_timeouts == [hp_8560e.TRACKING_PEAK_TIMEOUT_S * MS_PER_S]
    assert resource.timeout == HP8560E.TIMEOUT_S * MS_PER_S


@pytest.mark.parametrize(
    ("answers", "match"),
    [
        ({"FB": "2.900000001E+9"}, "stop frequency"),
        ({"ST": "30.00E-3"}, "sweep time 0.03 s, not above 0.03"),
        ({"ST": "50.00E-6", "RB": "300"}, "sweep time"),
    ],
)
def test_a_tracking_peak_the_analyzer_would_refuse_is_not_sent(
    answers: dict[str, str], match: str
) -> None:
    spectrum, resource = peaking_analyzer(**answers)
    with pytest.raises(ValueError, match=match):
        spectrum.peak_tracking()
    assert "SRCTKPK;" not in resource.written


@pytest.mark.parametrize(
    ("answers", "idn"),
    [
        ({"FB": "2.9E+9"}, "HP8560E,002"),
        ({"ST": "31.00E-3"}, "HP8560E,002"),
        ({"ST": "30.00E-3", "RB": "100"}, "HP8560E,002"),
        ({"ST": "50.00E-6"}, "HP8560E,002,007"),
    ],
)
def test_a_tracking_peak_the_analyzer_would_take_is_sent(
    answers: dict[str, str], idn: str
) -> None:
    spectrum, resource = peaking_analyzer(**answers)
    resource.idn = idn
    spectrum.peak_tracking()
    assert "SRCTKPK;" in resource.written


def test_a_tracking_peak_not_done_in_time_raises_and_clears_the_device() -> None:
    spectrum, resource = peaking_analyzer()
    resource.silent.add("DONE?")
    with pytest.raises(TimeoutError, match="SRCTKPK not done in 60 s"):
        spectrum.peak_tracking()
    assert resource.clears == 1


def test_a_tracking_peak_that_lists_an_error_raises() -> None:
    spectrum, resource = peaking_analyzer()
    resource.persistent = ["900"]
    with pytest.raises(InstrumentError, match="SRCTKPK refused"):
        spectrum.peak_tracking()


def test_the_thru_is_stored_and_normalization_set_without_the_option() -> None:
    """Each its command and no more, whatever the state."""
    spectrum, resource = without_option_002()
    sent = len(resource.written)
    spectrum.store_thru()
    for on in (True, True, False):
        spectrum.set_normalization(on=on)
    assert resource.written[sent:] == [
        "STORETHRU;",
        *CHECKED,
        *["NORMLIZE ON;", *CHECKED] * 2,
        "NORMLIZE OFF;",
        *CHECKED,
    ]


def test_the_trace_held_follows_normalization_at_the_next_sweep() -> None:
    spectrum, resource = analyzer()
    resource.answers["ST?"] = "0.05"
    for on in (True, False):
        spectrum.set_normalization(on=on)
        assert resource.trace_normalized is not on
        spectrum.take_sweep()
        assert resource.trace_normalized is on


def test_the_normalized_reference_is_its_position_then_its_level() -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    spectrum.set_normalized_reference(level_dB=-10.0, position=5.0)
    spectrum.set_normalized_reference(level_dB=100.0)
    spectrum.set_normalized_reference(position=0.0)
    spectrum.set_normalized_reference()
    assert resource.written[sent:] == [
        "NRPOS 5.0;",
        "NRL -10.0DB;",
        *CHECKED,
        "NRL 100.0DB;",
        *CHECKED,
        "NRPOS 0.0;",
        *CHECKED,
    ]


@pytest.mark.parametrize(
    "reference",
    [
        {"level_dB": 100.5},
        {"level_dB": -100.5},
        {"position": 10.5},
        {"position": -0.5},
        {"level_dB": 0.0, "position": 11.0},
    ],
)
def test_a_normalized_reference_out_of_range_sends_nothing(
    reference: dict[str, float],
) -> None:
    spectrum, resource = analyzer()
    sent = len(resource.written)
    with pytest.raises(ValueError, match="normalized reference"):
        spectrum.set_normalized_reference(**reference)
    assert resource.written[sent:] == []


def test_the_normalization_is_read() -> None:
    spectrum, resource = analyzer()
    resource.answers.update({**SOURCE_ANSWERS, "NORMLIZE?": "1", "NRL?": "-10"})
    assert spectrum.normalization() == Normalization(
        on=True, reference_level_dB=-10.0, reference_position=10.0
    )


def source_cli(
    monkeypatch: pytest.MonkeyPatch, *argv: str, idn: str | None = None
) -> tuple[Fake8560E, int]:
    """Run the command against a fake analyzer; the fake, and how many
    messages opening wrote."""
    resource = Fake8560E()
    if idn is not None:
        resource.idn = idn
    resource.answers.update({**SWEEP_ANSWERS, **SOURCE_ANSWERS, "TRA?": LOW_TRACE})
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_8560e.main(list(argv)) == 0
    return resource, resource.written.index("ERR?;") + 1


@pytest.mark.parametrize(
    ("argv", "commands"),
    [
        (("on",), ["SRCPWR ON;"]),
        (("off",), ["SRCPWR OFF;"]),
        (("on", "--level", "-5"), ["SRCPWR -5.0DBM;", "SRCPWR ON;"]),
        (("off", "--level", "2.8"), ["SRCPWR OFF;", "SRCPWR 2.8DBM;"]),
    ],
)
def test_cli_tracking_generator_sets_the_level_before_on_and_after_off(
    monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...], commands: list[str]
) -> None:
    resource, opened = source_cli(monkeypatch, "tracking-generator", *argv)
    sent = [m for m in resource.written[opened:] if m.startswith("SRC")]
    assert sent == commands


def test_cli_tracking_generator_refuses_a_level_before_opening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = FakeManager(Fake8560E())
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    with pytest.raises(ValueError, match="tracking generator level 3.0 dBm"):
        hp_8560e.main(["tracking-generator", "on", "--level", "3"])
    assert manager.opened == []


def test_a_normalized_trace_and_marker_are_in_dB() -> None:
    spectrum, resource = analyzer()
    resource.answers.update(
        {
            "MKF?": "300000000",
            "MKA?": "0.0",
            "AUNITS?": "DBM",
            "FA?": "2.995E8",
            "FB?": "3.005E8",
            "TRA?": ",".join(["0.00"] * 601),
            "NORMLIZE?": "1",
        }
    )
    assert spectrum.find_peak().unit is AmplitudeUnit.DB
    assert spectrum.read_marker(frequency_hz=300e6).unit is AmplitudeUnit.DB
    assert spectrum.trace().unit is AmplitudeUnit.DB
    # Option 002 is looked for once.
    assert resource.written.count("ID?;") == 2
    resource.answers["NORMLIZE?"] = "0"
    assert spectrum.find_peak().unit is AmplitudeUnit.DBM


def test_normalization_is_not_asked_without_option_002() -> None:
    resource = Fake8560E()
    resource.idn = NO_OPTION_002
    resource.answers.update({"MKF?": "300000000", "MKA?": "-10.0", "AUNITS?": "DBM"})
    resource.silent.add("NORMLIZE?")
    spectrum = HP8560E(FakeManager(resource), RESOURCE).open()
    assert spectrum.find_peak().unit is AmplitudeUnit.DBM
    assert spectrum.find_peak().unit is AmplitudeUnit.DBM
    assert "NORMLIZE?;" not in resource.written
    assert resource.written.count("ID?;") == 2


def test_a_normalized_band_is_refused_by_the_mixer_level_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """phase_noise.check_band() takes only a trace in dBm."""
    spectrum, resource = analyzer()
    monkeypatch.setattr(phase_noise, "take", lambda analyzer, sweep: None)
    resource.answers.update(
        {
            "AUNITS?": "DBM",
            "FA?": "0",
            "FB?": "2.9E9",
            "TRA?": ",".join(["0.00"] * 601),
            "NORMLIZE?": "1",
        }
    )
    with pytest.raises(ValueError, match="the analyzer reads in dB, not dBm"):
        phase_noise.check_band(spectrum, 0)


def test_cli_tracking_generator_is_refused_without_option_002(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = Fake8560E()
    resource.idn = NO_OPTION_002
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(NoTrackingGenerator):
        hp_8560e.main(["tracking-generator", "on", "--level", "-5"])
    assert not [m for m in resource.written if m.startswith("SRC")]


@pytest.mark.parametrize(
    ("argv", "commands"),
    [
        (("tracking-peak",), ["SRCTKPK;"]),
        (("power-sweep", "on"), ["SRCPSWP ON;"]),
        (("power-sweep", "on", "--range", "5"), ["SRCPSWP 5.0DB;", "SRCPSWP ON;"]),
        (("power-sweep", "off", "--range", "5"), ["SRCPSWP OFF;", "SRCPSWP 5.0DB;"]),
        (("power-offset", "-3"), ["SRCPOFS -3.0DB;"]),
        (("leveling", "external"), ["SRCALC EXT;"]),
        (("leveling", "internal"), ["SRCALC INT;"]),
        (("store-thru",), ["STORETHRU;", "SNGLS;", "TS;"]),
        (("normalize", "on"), ["NORMLIZE ON;", "SNGLS;", "TS;", "TDF M;"]),
        (
            (
                "normalize",
                "on",
                "--reference-level",
                "-10",
                "--reference-position",
                "5",
            ),
            [
                "NRPOS 5.0;",
                "NRL -10.0DB;",
                "NORMLIZE ON;",
                "SNGLS;",
                "TS;",
                "TDF M;",
            ],
        ),
        (
            ("normalize", "off", "--reference-position", "10"),
            # Off already: nothing to change.
            ["NRPOS 10.0;"],
        ),
    ],
)
def test_cli_tracking_generator_s_other_verbs(
    monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...], commands: list[str]
) -> None:
    resource, opened = source_cli(monkeypatch, *argv)
    sent = resource.written[opened:]
    assert [message for message in sent if not message.endswith("?;")] == commands


@pytest.mark.parametrize(
    ("highest", "at_limit"),
    [(0, False), (600, False), (609, False), (610, True)],
)
def test_a_normalized_trace_at_the_limit_is_read_in_measurement_units(
    highest: int, at_limit: bool
) -> None:
    spectrum, resource = analyzer()
    resource.answers["TRA?"] = ",".join(["0"] * 300 + [str(highest)] + ["0"] * 300)
    sent = len(resource.written)
    assert spectrum.normalized_trace_at_limit() is at_limit
    assert resource.written[sent:] == ["TDF M;", *CHECKED, "TRA?;"]


def test_cli_normalize_warns_of_a_trace_at_the_limit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = Fake8560E()
    resource.answers.update({**SWEEP_ANSWERS, **SOURCE_ANSWERS})
    resource.answers["NORMLIZE?"] = "1"
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    argv = ["normalize", "on", "--reference-level"]
    resource.answers["TRA?"] = ",".join(["610"] * 601)
    assert hp_8560e.main([*argv, "-7"]) == 0
    assert capsys.readouterr().err.startswith("warning: the normalized trace")
    resource.answers["TRA?"] = LOW_TRACE
    assert hp_8560e.main([*argv, "5"]) == 0
    assert capsys.readouterr().err == ""
    sent = [message for message in resource.written if not message.endswith("?;")]
    sweep = ["SNGLS;", "TS;", "TDF M;"]
    assert sent == ["NRL -7.0DB;", *sweep, "NRL 5.0DB;", *sweep]


def test_cli_normalize_off_sweeps_before_the_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = Fake8560E()
    resource.answers.update(SOURCE_ANSWERS)
    resource.answers.update({"ST?": "0.05", "NORMLIZE?": "1"})
    resource.trace_normalized = True
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_8560e.main(["normalize", "off", "--reference-position", "10"]) == 0
    sent = [message for message in resource.written if not message.endswith("?;")]
    assert sent == ["NORMLIZE OFF;", "SNGLS;", "TS;", "NRPOS 10.0;"]
    assert not resource.trace_normalized


@pytest.mark.parametrize(
    "argv",
    [
        ("power-sweep", "on", "--range", "13"),
        ("power-offset", "101"),
        ("normalize", "off", "--reference-level", "101"),
        ("normalize", "on", "--reference-position", "11"),
    ],
)
def test_cli_refuses_a_range_or_a_reference_before_opening(
    monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...]
) -> None:
    manager = FakeManager(Fake8560E())
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    with pytest.raises(ValueError, match="not from"):
        hp_8560e.main(list(argv))
    assert manager.opened == []


def test_cli_status_prints_the_tracking_generator_and_the_normalization(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source_cli(monkeypatch, "status")
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "start_hz: 290000000.0"
    assert lines[9:] == [
        "tracking_generator_on: no query",
        "tracking_generator_level_dBm: -10.0",
        "tracking_generator_offset_dB: 0.0",
        "power_sweep_range_dB: 10.0",
        "normalization_on: False",
        "normalization_reference_level_dB: 0.0",
        "normalization_reference_position: 10.0",
    ]


def test_cli_status_without_option_002_is_the_sweep_alone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource, opened = source_cli(monkeypatch, "status", idn=NO_OPTION_002)
    assert len(capsys.readouterr().out.splitlines()) == 9
    asked = resource.written[opened:]
    assert not [m for m in asked if m.startswith(("SRC", "NORM", "NR"))]
