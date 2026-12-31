import hashlib
import importlib
import re
import struct
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import pyvisa
from fake_hp_8753a import SYNTAX_ERROR, Fake8753A
from fake_scpi import FakeManager

from ee_instruments import hp_8753, hp_8753a
from ee_instruments.config import Config, ConfigError
from ee_instruments.hp_8753 import (
    ARRAY_TIMEOUT_S,
    DECIMAL,
    LEARN_TIMEOUT_S,
    MAX_LEARN_BYTES,
    PRESET_TIMEOUT_S,
    REGISTER_TIMEOUT_S,
    CwTimeSweep,
    GateShape,
    GateState,
    LimitPoint,
    LimitResult,
    LimitSegment,
    LimitState,
    LimitType,
    ListSegment,
    MarkerState,
    Memory,
    NotInstalled,
    PowerSweep,
    Search,
    TimeSpan,
    TransformMode,
    TransformState,
    Window,
    _block_payload,
    _block_points,
    _block_size,
    _check_learn_string,
    _cw_time_commands,
    _frequency_list_commands,
    _gate_commands,
    _limit_table_commands,
    _power_sweep_commands,
    _stimulus_commands,
    _transform_commands,
    comments,
    numbers,
    verdict,
)
from ee_instruments.hp_8753a import CMOS_RAM, EEPROM, HP8753A
from ee_instruments.hpgl import svg
from ee_instruments.network_analyzer import (
    ONE_PORT,
    TWO_PORT,
    AveragingState,
    Format,
    Measurement,
    Stimulus,
    StimulusState,
    Sweep,
)
from ee_instruments.scpi import InstrumentError, SettingsMismatch

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

RESOURCE = "TCPIP::gateway::gpib0,16::INSTR"
# What set() sends after its commands: the wait, then the error queue and
# the event status register.
CHECKED = ["OPC?;NOOP;", "OUTPERRO;", "ESR?;"]
# The event status register's execution error bit.
EXECUTION_BIT = 16
# An error that is not a notice.
PHASE_LOCK_LOST = '7,"PHASE LOCK LOST"'
# What open() sends.
OPENED = ["OUTPERRO;", "ESR?;", "CLES;"]
# The preset sweep, but for its span.
SWEEP: dict[str, Any] = {
    "start_hz": 1e6,
    "stop_hz": 2e6,
    "points": 201,
    "power_dbm": 0.0,
    "if_bandwidth_hz": 3000,
}
# The analyzer's settings after a preset, as its queries answer them.
PRESET_ANSWERS = {
    "LINFREQ": "1",
    "STAR": "  3.000000000000000E+05",
    "STOP": "  3.000000000000000E+09",
    "POIN": "  2.010000000000000E+02",
    "POWE": "  0.000000000000000E+00",
    "IFBW": "  3.000000000000000E+03",
    "SWET": "  1.000000000000000E-01",
    "AVERFACT": "  1.600000000000000E+01",
}


def analyzer() -> tuple[HP8753A, Fake8753A]:
    resource = Fake8753A()
    return HP8753A(FakeManager(resource), RESOURCE).open(), resource


def sent(resource: Fake8753A, since: int) -> list[str]:
    return resource.written[since:]


def test_open_clears_the_device_drains_the_errors_and_clears_the_status() -> None:
    resource = Fake8753A()
    resource.errors.append('31,"ADDRESSED TO TALK WITH NOTHING TO SAY"')
    HP8753A(FakeManager(resource), RESOURCE).open()
    assert resource.clears >= 1
    assert resource.written == ["OUTPERRO;", *OPENED]


def test_open_reads_nothing_but_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    # A read with nothing to say queues error 31 on an 8753A.
    def no_flush(self: HP8753A) -> list[str]:
        raise AssertionError("open() read for stale output")

    monkeypatch.setattr(HP8753A, "flush", no_flush)
    HP8753A(FakeManager(Fake8753A()), RESOURCE).open()


def test_open_keeps_the_errors_it_read() -> None:
    resource = Fake8753A()
    resource.errors.append(PHASE_LOCK_LOST)
    resource.errors.append('11 ,"CAUTION: SWEEP TIME INCREASED"')
    resource.status = EXECUTION_BIT
    vna = HP8753A(FakeManager(resource), RESOURCE).open()
    assert vna.errors_at_open == [PHASE_LOCK_LOST, "event status: execution error"]
    assert analyzer()[0].errors_at_open == []


def test_open_closes_the_resource_if_reading_the_errors_fails() -> None:
    resource = Fake8753A()
    resource.errors.append("NO ERRORS")
    with pytest.raises(ValueError, match="OUTPERRO answered"):
        HP8753A(FakeManager(resource), RESOURCE).open()
    assert resource.closed


def test_a_setting_is_sent_waited_for_and_checked_and_nothing_is_read_back() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.set_measurement(Measurement.S21)
    assert sent(resource, since) == ["S21;", *CHECKED]


def test_set_stimulus_sends_a_linear_sweep_its_ends_and_the_sweep_time_last() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.set_stimulus(Stimulus(**SWEEP, sweep_time_s=2.5))
    assert sent(resource, since) == [
        "LINFREQ;",
        "POIN 201;",
        "IFBW 3000;",
        "POWE 0.0;",
        "STAR 1000000.0;",
        "STOP 2000000.0;",
        "SWET 2.5;",
        *CHECKED,
    ]


def test_a_log_sweep_is_selected_after_its_ends_and_no_sweep_time_is_fastest() -> None:
    log = Stimulus(**{**SWEEP, "stop_hz": 3e9}, sweep=Sweep.LOG)
    assert _stimulus_commands(log)[-3:] == ["STOP 3000000000.0", "LOGFREQ", "SWET 0.0"]


@pytest.mark.parametrize(
    ("value", "text"),
    [(3e9, "3000000000.0"), (1e-5, "0.00001"), (-10, "-10.0"), (1e20, "1" + "0" * 20)],
)
def test_a_number_is_sent_without_an_exponent(value: float, text: str) -> None:
    assert DECIMAL.format(value) == text


@pytest.mark.parametrize("value", [float("inf"), float("nan"), True])
def test_what_is_not_a_number_is_not_sent(value: float) -> None:
    with pytest.raises(ValueError, match="not a finite number"):
        DECIMAL.format(value)


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"start_hz": 299e3}, "not within"),
        ({"stop_hz": 3.1e9}, "not within"),
        ({"points": 200}, "points"),
        ({"points": 1602}, "points"),
        ({"power_dbm": -10.1}, "power"),
        ({"power_dbm": 25.1}, "power"),
        ({"if_bandwidth_hz": 1500}, "IF bandwidth"),
        ({"sweep_time_s": 0.009}, "sweep time"),
        ({"sweep_time_s": 86401.0}, "sweep time"),
        ({"sweep": Sweep.LOG}, "less than two octaves"),
    ],
)
def test_a_stimulus_the_analyzer_would_not_take_raises_before_sending(
    changes: dict[str, Any], match: str
) -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(ValueError, match=match):
        vna.set_stimulus(Stimulus(**{**SWEEP, **changes}))
    assert sent(resource, since) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"start_hz": 300e3, "stop_hz": 3e9},
        {"points": 3},
        {"points": 1601},
        {"power_dbm": -10.0},
        {"power_dbm": 25.0},
        {"if_bandwidth_hz": 10},
        {"sweep_time_s": 0.01},
        {"sweep_time_s": 86400.0},
        {"stop_hz": 4e6, "sweep": Sweep.LOG},
    ],
)
def test_a_stimulus_at_its_limits_is_taken(changes: dict[str, Any]) -> None:
    vna, _ = analyzer()
    vna.set_stimulus(Stimulus(**{**SWEEP, **changes}))


def test_a_queued_error_raises() -> None:
    vna, resource = analyzer()
    resource.errors.append('44,"CAUTION: NO CALIBRATION CURRENTLY IN PROGRESS"')
    with pytest.raises(InstrumentError, match="settings refused.*NO CALIBRATION"):
        vna.set_correction(True)


def test_a_notice_in_the_queue_is_logged_and_no_refusal(
    caplog: pytest.LogCaptureFixture,
) -> None:
    vna, resource = analyzer()
    # As an 8753A queued them, with the space before the comma.
    resource.errors.extend(['11 ,"CAUTION: SWEEP TIME INCREASED"'] * 2)
    with caplog.at_level("WARNING"):
        vna.set_correction(False)
    assert caplog.text.count("SWEEP TIME INCREASED") == 2
    resource.errors.append('11 ,"CAUTION: SWEEP TIME INCREASED"')
    assert vna.errors() == []


def test_an_unknown_mnemonic_raises_and_its_syntax_error_is_cleared() -> None:
    vna, resource = analyzer()
    resource.unknown.add("AUTO")
    clears = resource.clears
    with pytest.raises(InstrumentError) as raised:
        vna.autoscale()
    assert raised.value.errors == [SYNTAX_ERROR, "event status: syntax error"]
    assert resource.clears == clears + 1
    # Cleared: the next setting is taken.
    vna.set_continuous(True)


def test_an_error_queue_that_never_empties_raises() -> None:
    vna, resource = analyzer()
    resource._do = lambda command: resource.output.append('5,"STUCK"')  # type: ignore[method-assign]
    with pytest.raises(InstrumentError, match="never emptied"):
        vna.errors()


def test_an_error_answer_without_a_number_raises() -> None:
    vna, resource = analyzer()
    resource.errors.append("NO ERRORS")
    with pytest.raises(ValueError, match="OUTPERRO answered 'NO ERRORS'"):
        vna.errors()


def test_event_status_error_bits_are_reported() -> None:
    vna, resource = analyzer()
    # Power on and user request are not errors.
    resource.status = 128 | 64 | 16 | 4
    assert vna.errors() == [
        "event status: query error",
        "event status: execution error",
    ]
    assert vna.errors() == []


def test_identity() -> None:
    vna, resource = analyzer()
    resource.answers["IDN"] = "HEWLETT PACKARD,8753A,0,1.00"
    assert vna.identity() == "HEWLETT PACKARD,8753A,0,1.00"
    assert resource.written[-1] == "IDN?;"


def test_preset_is_waited_for_within_its_bound() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.preset()
    assert sent(resource, since) == ["OPC?;PRES;"]
    assert resource.timeouts[-1] == PRESET_TIMEOUT_S * 1000
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_a_preset_that_does_not_finish_times_out_and_settles() -> None:
    vna, resource = analyzer()
    resource.silent.add("PRES")
    clears = resource.clears
    with pytest.raises(TimeoutError, match="OPC.;PRES"):
        vna.preset()
    assert resource.clears == clears + 1
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_stimulus_reads_what_the_analyzer_has() -> None:
    vna, resource = analyzer()
    resource.answers.update(PRESET_ANSWERS)
    assert vna.stimulus() == StimulusState(
        sweep=Sweep.LINEAR,
        start=300e3,
        stop=3e9,
        points=201,
        power_dbm=0.0,
        if_bandwidth_hz=3000,
        sweep_time_s=0.1,
    )


@pytest.mark.parametrize(
    ("measurement", "mnemonic"),
    [
        (Measurement.S11, "S11"),
        (Measurement.S22, "S22"),
        (Measurement.A_R, "AR"),
        (Measurement.B_R, "BR"),
        (Measurement.A_B, "AB"),
        (Measurement.A, "MEASA"),
        (Measurement.B, "MEASB"),
        (Measurement.R, "MEASR"),
    ],
)
def test_measurement(measurement: Measurement, mnemonic: str) -> None:
    vna, resource = analyzer()
    vna.set_measurement(measurement)
    assert f"{mnemonic};" in resource.written
    resource.answers[mnemonic] = "1"
    assert vna.measurement() is measurement


def test_no_measurement_selected_raises() -> None:
    vna, _ = analyzer()
    with pytest.raises(ValueError, match="none of S11, S21"):
        vna.measurement()


@pytest.mark.parametrize(
    ("display_format", "mnemonic"),
    [
        (Format.LOG_MAGNITUDE, "LOGM"),
        (Format.PHASE, "PHAS"),
        (Format.DELAY, "DELA"),
        (Format.SMITH, "SMIC"),
        (Format.POLAR, "POLA"),
        (Format.LINEAR_MAGNITUDE, "LINM"),
        (Format.REAL, "REAL"),
        (Format.SWR, "SWR"),
    ],
)
def test_display_format(display_format: Format, mnemonic: str) -> None:
    vna, resource = analyzer()
    vna.set_display_format(display_format)
    assert f"{mnemonic};" in resource.written
    resource.answers[mnemonic] = "1"
    assert vna.display_format() is display_format


def test_averaging_sends_the_factor_then_turns_it_on() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.set_averaging(on=True, factor=16)
    assert sent(resource, since) == ["AVERFACT 16;", "AVEROON;", *CHECKED]
    since = len(resource.written)
    vna.set_averaging(on=False)
    assert sent(resource, since) == ["AVEROOFF;", *CHECKED]
    resource.answers.update({"AVERO": "1", "AVERFACT": " 1.600000000000000E+01"})
    assert vna.averaging() == AveragingState(on=True, factor=16)


@pytest.mark.parametrize("factor", [-1, 1000])
def test_an_averaging_factor_out_of_range_raises_before_sending(factor: int) -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(ValueError, match="averaging factor"):
        vna.set_averaging(on=True, factor=factor)
    assert sent(resource, since) == []


def test_restart_averaging() -> None:
    vna, resource = analyzer()
    vna.restart_averaging()
    assert "AVERREST;" in resource.written


@pytest.mark.parametrize(("on", "command"), [(True, "CORRON;"), (False, "CORROFF;")])
def test_correction(on: bool, command: str) -> None:
    vna, resource = analyzer()
    vna.set_correction(on)
    assert command in resource.written
    resource.answers["CORR"] = str(int(on))
    assert vna.correction() is on


def test_a_switch_that_answers_neither_0_nor_1_raises() -> None:
    vna, resource = analyzer()
    resource.answers["CORR"] = "2"
    with pytest.raises(ValueError, match="CORR. answered '2'"):
        vna.correction()


@pytest.mark.parametrize(("on", "command"), [(True, "CONT;"), (False, "HOLD;")])
def test_continuous_or_hold(on: bool, command: str) -> None:
    vna, resource = analyzer()
    vna.set_continuous(on)
    assert command in resource.written
    resource.answers["CONT"] = str(int(on))
    assert vna.continuous() is on


def test_channel() -> None:
    vna, resource = analyzer()
    vna.set_channel(2)
    assert "CHAN2;" in resource.written
    with pytest.raises(ValueError, match="channel 3"):
        vna.set_channel(3)
    assert "CHAN3;" not in resource.written


def test_test_set() -> None:
    vna, resource = analyzer()
    assert vna.test_set() is False
    resource.answers["TESS"] = "1"
    assert vna.test_set() is True


def test_a_single_sweep_is_waited_for_within_the_bound_given() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.take_sweep(timeout_s=42.0)
    assert sent(resource, since) == ["OPC?;SING;", "OUTPERRO;", "ESR?;"]
    assert resource.timeouts[since] == 42000.0
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_several_sweeps_are_a_number_of_groups() -> None:
    vna, resource = analyzer()
    vna.take_sweep(timeout_s=1.0, count=16)
    assert "OPC?;NUMG 16;" in resource.written


def test_a_sweep_that_does_not_finish_times_out_and_settles() -> None:
    vna, resource = analyzer()
    resource.silent.add("SING")
    clears = resource.clears
    with pytest.raises(TimeoutError, match="SING"):
        vna.take_sweep(timeout_s=0.5)
    assert resource.clears == clears + 1
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_an_error_in_a_sweep_raises() -> None:
    vna, resource = analyzer()
    resource.errors.append('7,"PHASE LOCK LOST"')
    with pytest.raises(InstrumentError, match="sweep failed.*PHASE LOCK LOST"):
        vna.take_sweep(timeout_s=1.0)


@pytest.mark.parametrize(
    ("timeout_s", "count", "match"),
    [(1.0, 0, "fewer than 1"), (1.0, 1000, "more than 999"), (0.0, 1, "not positive")],
)
def test_a_sweep_that_cannot_be_asked_for_raises_before_sending(
    timeout_s: float, count: int, match: str
) -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(ValueError, match=match):
        vna.take_sweep(timeout_s=timeout_s, count=count)
    assert sent(resource, since) == []


def block(*values: float, size: int | None = None) -> bytes:
    """A FORM2 array of the values, its header counting their bytes or
    giving `size`."""
    packed = struct.pack(f">{len(values)}f", *values)
    return struct.pack(">2sH", b"#A", len(packed) if size is None else size) + packed


def points(resource: Fake8753A, *lines: str) -> None:
    """Give the analyzer a trace, as OUTPDATA outputs it in ASCII and in
    binary."""
    resource.answers["POIN"] = str(len(lines))
    resource.outputs["OUTPDATA"] = ["\n".join(lines)]
    resource.blocks["OUTPDATA"] = block(*numbers("\n".join(lines)))


def test_a_block_is_its_points() -> None:
    assert _block_points(block(1.0, -0.5, 0.0, 0.125)) == [1 - 0.5j, 0.125j]
    assert _block_points(block()) == []
    assert block(1.0, -0.5) == b"#A\x00\x08\x3f\x80\x00\x00\xbf\x00\x00\x00"


@pytest.mark.parametrize(
    ("malformed", "match"),
    [
        (b"", "header of 0 bytes, not 4"),
        (b"#A\x00", "header of 3 bytes, not 4"),
        (b"#B" + block(1.0, 2.0)[2:], "no b'#A'"),
        (b" 1.000000000000000E+00", "no b'#A'"),
        (block(1.0, 2.0)[:-1], "block of 7 bytes, not the 8"),
        (block(1.0, 2.0) + b"\n", "block of 9 bytes, not the 8"),
        (block(1.0, 2.0, 3.0), "block of 12 bytes: not whole points of 8"),
        (block(size=7) + bytes(7), "block of 7 bytes: not whole points of 8"),
    ],
)
def test_a_malformed_block_raises(malformed: bytes, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        _block_points(malformed)


def test_a_block_payload_is_what_follows_its_header() -> None:
    assert _block_payload(b"#A\x00\x03\x00\n\xff") == b"\x00\n\xff"
    assert _block_payload(b"#A\x00\x00") == b""
    with pytest.raises(ValueError, match="block of 2 bytes, not the 3"):
        _block_payload(b"#A\x00\x03\x00\n")


def test_a_block_header_counts_the_bytes_after_it() -> None:
    assert _block_size(b"#A\x32\x08") == 12808
    assert _block_size(b"#A\xff\xff") == 65535


def test_data_is_the_trace_read_in_binary_and_the_output_cleared() -> None:
    vna, resource = analyzer()
    points(resource, "1,-0.5", "-0.25,0", "0,0.125")
    since = len(resource.written)
    clears = resource.clears
    assert vna.data() == [1 - 0.5j, -0.25 + 0j, 0.125j]
    assert sent(resource, since) == ["POIN?;", "FORM2;OUTPDATA;"]
    assert resource.timeouts[-1] == ARRAY_TIMEOUT_S * 1000
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000
    assert resource.clears == clears + 1
    assert not resource.raw


def test_what_follows_a_block_is_not_left_to_be_read() -> None:
    vna, resource = analyzer()
    points(resource, "1,2")
    resource.blocks["OUTPDATA"] += b"\n"
    assert vna.data() == [1 + 2j]
    assert not resource.raw


def test_data_is_read_in_ascii_when_told_and_in_binary_when_not() -> None:
    vna, resource = analyzer()
    points(resource, "1,2")
    since = len(resource.written)
    assert vna.data(binary=False) == [1 + 2j]
    assert vna.data() == [1 + 2j]
    assert sent(resource, since) == [
        "POIN?;",
        "FORM4;OUTPDATA;",
        "POIN?;",
        "FORM2;OUTPDATA;",
    ]


@pytest.mark.parametrize("count", [1, 3])
def test_a_block_of_another_number_of_points_raises(count: int) -> None:
    vna, resource = analyzer()
    points(resource, "1,2", "3,4")
    resource.answers["POIN"] = str(count)
    with pytest.raises(ValueError, match=f"OUTPDATA: 2 points, not {count}"):
        vna.data()
    assert not resource.raw


def test_a_block_of_half_a_point_raises() -> None:
    vna, resource = analyzer()
    resource.answers["POIN"] = "1"
    resource.blocks["OUTPDATA"] = block(1.0, 2.0, 3.0)
    with pytest.raises(ValueError, match="not whole points"):
        vna.data()
    assert not resource.raw


def test_what_is_not_a_block_raises_and_is_cleared() -> None:
    vna, resource = analyzer()
    resource.answers["POIN"] = "1"
    resource.blocks["OUTPDATA"] = b" 1.000000000000000E+00, 2.000000000000000E+00\n"
    clears = resource.clears
    with pytest.raises(ValueError, match="FORM2;OUTPDATA: block header b' 1.0'"):
        vna.data()
    assert resource.clears == clears + 1
    assert not resource.raw
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


@pytest.mark.parametrize(
    "cut_short", [b"", b"#A", block(1.0, 2.0)[:-1], block(1.0, 2.0, size=16)]
)
def test_a_block_that_stops_coming_times_out_and_settles(cut_short: bytes) -> None:
    vna, resource = analyzer()
    resource.answers["POIN"] = "1"
    resource.blocks["OUTPDATA"] = cut_short
    clears = resource.clears
    with pytest.raises(TimeoutError, match="FORM2;OUTPDATA: block cut short"):
        vna.data()
    assert resource.clears == clears + 1
    assert not resource.raw
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_data_is_the_trace_as_ascii_pairs() -> None:
    vna, resource = analyzer()
    points(
        resource,
        "  1.000000000000000E+00, -5.000000000000000E-01",
        " -2.500000000000000E-01,  0.000000000000000E+00",
        "  0.000000000000000E+00,  1.250000000000000E-01",
    )
    since = len(resource.written)
    assert vna.data(binary=False) == [1 - 0.5j, -0.25 + 0j, 0.125j]
    assert sent(resource, since) == ["POIN?;", "FORM4;OUTPDATA;"]
    assert resource.timeouts[-1] == ARRAY_TIMEOUT_S * 1000
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_data_in_a_message_a_point_is_read_to_its_end() -> None:
    vna, resource = analyzer()
    resource.answers["POIN"] = "3"
    resource.outputs["OUTPDATA"] = ["1,2", "3,4", "5,6"]
    assert vna.data(binary=False) == [1 + 2j, 3 + 4j, 5 + 6j]
    assert not resource.output


def test_numbers_run_together_still_part() -> None:
    text = " 1.500000000000000E-01-2.000000000000000E+00 3.000000000000000E+10"
    assert numbers(text) == [0.15, -2.0, 3e10]
    assert numbers("1.5E-01002.5E+00") == [0.15, 2.5]
    assert numbers('12,"OVERLOAD ON INPUT A"') == [12]
    assert numbers("") == []


def test_more_data_than_points_raises() -> None:
    vna, resource = analyzer()
    points(resource, "1,2", "3,4")
    resource.answers["POIN"] = "1"
    with pytest.raises(ValueError, match="4 numbers, not 2"):
        vna.data(binary=False)


def test_data_that_stops_coming_times_out_and_settles() -> None:
    vna, resource = analyzer()
    points(resource, "1,2", "3,4")
    resource.answers["POIN"] = "3"
    clears = resource.clears
    with pytest.raises(TimeoutError, match="OUTPDATA: 4 of 6 numbers"):
        vna.data(binary=False)
    assert resource.clears == clears + 1
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_frequencies_of_a_linear_sweep_are_worked_out() -> None:
    vna, resource = analyzer()
    resource.answers.update({**PRESET_ANSWERS, "STAR": "1E6", "STOP": "2E6"})
    resource.answers["POIN"] = "3"
    assert vna.frequencies_hz() == [1e6, 1.5e6, 2e6]


def test_frequencies_of_a_log_sweep_are_worked_out() -> None:
    vna, resource = analyzer()
    resource.answers.update({**PRESET_ANSWERS, "LINFREQ": "0", "LOGFREQ": "1"})
    resource.answers.update({"STAR": "1E6", "STOP": "1E8", "POIN": "3"})
    assert vna.frequencies_hz() == pytest.approx([1e6, 1e7, 1e8])


def test_frequencies_of_a_list_sweep_are_the_limit_lists_stimulus_values() -> None:
    vna, resource = analyzer()
    resource.answers.update({**PRESET_ANSWERS, "LINFREQ": "0", "LISFREQ": "1"})
    resource.answers["POIN"] = "2"
    resource.outputs["OUTPLIML"] = ["1.19E+08,-1,0,0\n1.34E+08,-1,0,0"]
    assert vna.frequencies_hz() == [119e6, 134e6]


@pytest.mark.parametrize("mnemonic", ["POWS", "CWTIME"])
def test_a_sweep_at_one_frequency_has_no_frequencies(mnemonic: str) -> None:
    vna, resource = analyzer()
    resource.answers.update({**PRESET_ANSWERS, "LINFREQ": "0", mnemonic: "1"})
    with pytest.raises(ValueError, match="not a sweep over a frequency range"):
        vna.frequencies_hz()


def test_measure_each_sweeps_each_measurement_anew() -> None:
    vna, resource = analyzer()
    resource.answers["TESS"] = "1"
    points(resource, "1,2")
    since = len(resource.written)
    traces = vna.measure_each(TWO_PORT, timeout_s=5.0)
    assert traces == [[1 + 2j]] * 4
    acts = [m for m in sent(resource, since) if m not in CHECKED]
    assert acts == [
        "TESS?;",
        *(
            message
            for name in ("S11", "S21", "S12", "S22")
            for message in (f"{name};", "OPC?;SING;", "POIN?;", "FORM2;OUTPDATA;")
        ),
    ]


def test_forward_and_reverse_together_need_an_s_parameter_test_set() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(RuntimeError, match="no S-parameter test set"):
        vna.measure_each(TWO_PORT, timeout_s=5.0)
    assert sent(resource, since) == ["TESS?;"]


@pytest.mark.parametrize(
    "measurements",
    [[Measurement.S22], [Measurement.S11, Measurement.S21], [Measurement.A_R]],
)
def test_one_direction_needs_no_test_set(measurements: list[Measurement]) -> None:
    vna, resource = analyzer()
    points(resource, "1,2")
    assert len(vna.measure_each(measurements, timeout_s=5.0)) == len(measurements)


def test_a_marker_is_put_at_a_stimulus_value() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.set_marker(2, stimulus=134e6)
    assert sent(resource, since) == ["MARK2 134000000.0;", *CHECKED]


@pytest.mark.parametrize("marker", [0, 5])
def test_a_marker_there_is_not_raises_before_sending(marker: int) -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(ValueError, match="marker"):
        vna.set_marker(marker, stimulus=1e9)
    assert sent(resource, since) == []


@pytest.mark.parametrize(
    ("target", "command"), [(Search.MAXIMUM, "SEAMAX;"), (Search.MINIMUM, "SEAMIN;")]
)
def test_a_marker_search(target: Search, command: str) -> None:
    vna, resource = analyzer()
    vna.search(target)
    assert command in resource.written


def test_markers_off() -> None:
    vna, resource = analyzer()
    vna.markers_off()
    assert "MARKOFF;" in resource.written


def test_marker_reads_its_two_values_and_its_stimulus() -> None:
    vna, resource = analyzer()
    resource.outputs["OUTPMARK"] = [
        " -2.312500000000000E+01,  0.000000000000000E+00,  1.340000000000000E+08"
    ]
    assert vna.marker() == MarkerState(value=-23.125, auxiliary=0.0, stimulus=134e6)
    assert resource.written[-1] == "OUTPMARK;"


def test_plot_turns_the_softkeys_off_and_reads_the_hpgl() -> None:
    vna, resource = analyzer()
    hpgl = "IN;SP1;PA0,0;PD;PA100,100;PU;LBCH1\x03;SP0;"
    resource.outputs["OUTPPLOT"] = [hpgl]
    since = len(resource.written)
    assert vna.plot() == hpgl
    assert sent(resource, since) == ["PSOFTOFF;", *CHECKED, "OUTPPLOT;"]
    assert resource.timeouts[-1] == ARRAY_TIMEOUT_S * 1000
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_plot_with_the_softkeys() -> None:
    vna, resource = analyzer()
    resource.outputs["OUTPPLOT"] = ["PU;"]
    vna.plot(softkeys=True)
    assert "PSOFTON;" in resource.written


def test_a_plot_that_does_not_come_times_out_and_settles() -> None:
    vna, resource = analyzer()
    resource.silent.add("OUTPPLOT")
    clears = resource.clears
    with pytest.raises(TimeoutError, match="OUTPPLOT"):
        vna.plot()
    assert resource.clears == clears + 1
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def cli(
    monkeypatch: pytest.MonkeyPatch, *argv: str, resource: Fake8753A | None = None
) -> Fake8753A:
    """Run the command against a fake analyzer; returns it with only what
    the verb wrote."""
    resource = resource or Fake8753A()
    resource.answers.setdefault("IDN", "HEWLETT PACKARD,8753A,0,1.00")
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    opened = len(resource.written) + len(OPENED)
    assert hp_8753a.main(list(argv)) == 0
    resource.written = resource.written[opened:]
    return resource


def test_cli_identify(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cli(monkeypatch, "identify")
    assert capsys.readouterr().out == "HEWLETT PACKARD,8753A,0,1.00\n"


def test_cli_opens_the_analyzer_given_else_the_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, site_settings: Config
) -> None:
    resource = Fake8753A()
    resource.answers["IDN"] = "HEWLETT PACKARD,8753A,0,1.00"
    manager = FakeManager(resource)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    other = tmp_path / "other.toml"
    other.write_text('[hp_8753a]\nresource = "GPIB1::16::INSTR"\n')
    hp_8753a.main(["--resource", "GPIB0::16::INSTR", "identify"])
    hp_8753a.main(["identify"])
    hp_8753a.main(["--config", str(other), "identify"])
    hp_8753a.main(["--config", str(other), "--resource", RESOURCE, "identify"])
    assert [name for name, _ in manager.opened] == [
        "GPIB0::16::INSTR",
        site_settings.resource(hp_8753a.CONFIG_SECTION),
        "GPIB1::16::INSTR",
        RESOURCE,
    ]


def test_cli_without_the_analyzer_or_its_setting_refuses_naming_the_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    other = tmp_path / "other.toml"
    other.write_text('[hp_8560e]\nresource = "GPIB1::18::INSTR"\n')
    with pytest.raises(ConfigError, match=f"^no \\[hp_8753a\\] resource in {other}$"):
        hp_8753a.main(["--config", str(other), "identify"])


def test_cli_errors_prints_those_queued_when_opened_then_those_since(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = Fake8753A()
    resource.errors.append(PHASE_LOCK_LOST)
    original = HP8753A.open

    def open_then_queue(self: HP8753A) -> HP8753A:
        vna = original(self)
        resource.errors.append(SYNTAX_ERROR)
        return vna

    monkeypatch.setattr(HP8753A, "open", open_then_queue)
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    opening = len(resource.written)
    assert hp_8753a.main(["errors"]) == 0
    assert capsys.readouterr().out.splitlines() == [PHASE_LOCK_LOST, SYNTAX_ERROR]
    # The queue is read to its end twice, at open and by the verb.
    assert sent(resource, opening).count("OUTPERRO;") == 4


def test_cli_errors_prints_nothing_with_none_queued(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cli(monkeypatch, "errors")
    assert capsys.readouterr().out == ""


def test_cli_preset(monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli(monkeypatch, "preset").written == ["OPC?;PRES;"]


def test_cli_state_prints_the_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = Fake8753A()
    resource.answers.update({**PRESET_ANSWERS, "S11": "1", "LOGM": "1", "CONT": "1"})
    resource.answers.update({"AVERFACT": "16", "TESS": "1"})
    cli(monkeypatch, "status", resource=resource)
    stimulus = StimulusState(
        sweep=Sweep.LINEAR,
        start=300e3,
        stop=3e9,
        points=201,
        power_dbm=0.0,
        if_bandwidth_hz=3000,
        sweep_time_s=0.1,
    )
    assert capsys.readouterr().out.splitlines() == [
        str(stimulus),
        "measurement S11, format log-magnitude",
        "AveragingState(on=False, factor=16)",
        "correction off",
        "sweeping",
        "S-parameter test set: yes",
    ]


def test_cli_stimulus_by_its_ends_with_the_presets_other_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = cli(monkeypatch, "stimulus", "--start", "1e6", "--stop", "2e6")
    assert resource.written == [
        "LINFREQ;",
        "POIN 201;",
        "IFBW 3000;",
        "POWE 0.0;",
        "STAR 1000000.0;",
        "STOP 2000000.0;",
        "SWET 0.0;",
        *CHECKED,
    ]


def test_cli_stimulus_by_center_and_span(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = cli(
        monkeypatch,
        "stimulus",
        *("--center", "1e9", "--span", "1.8e9", "--points", "401", "--power", "-5"),
        *("--if-bandwidth", "300", "--sweep-time", "2", "--log"),
    )
    assert resource.written[:-3] == [
        "LINFREQ;",
        "POIN 401;",
        "IFBW 300;",
        "POWE -5.0;",
        "STAR 100000000.0;",
        "STOP 1900000000.0;",
        "LOGFREQ;",
        "SWET 2.0;",
    ]


@pytest.mark.parametrize(
    ("prefixed", "plain"),
    [
        (
            ("stimulus", "--start", "300k", "--stop", "3G", "--sweep-time", "500m"),
            ("stimulus", "--start", "300e3", "--stop", "3e9", "--sweep-time", "0.5"),
        ),
        (
            ("list-sweep", "119M", "124M:144M:3"),
            ("list-sweep", "119e6", "124e6:144e6:3"),
        ),
        (
            ("limit-table", "119M:-67:-73:flat", "1.5G:10m:-10m"),
            ("limit-table", "119e6:-67:-73:flat", "1.5e9:0.01:-0.01"),
        ),
        (("cw-time", "--cw", "1.5G"), ("cw-time", "--cw", "1.5e9")),
    ],
)
def test_cli_takes_si_prefixes(
    monkeypatch: pytest.MonkeyPatch, prefixed: tuple[str, ...], plain: tuple[str, ...]
) -> None:
    written = cli(monkeypatch, *prefixed).written
    assert written == cli(monkeypatch, *plain).written
    assert written


def test_cli_time_domain_takes_si_prefixes(monkeypatch: pytest.MonkeyPatch) -> None:
    prefixed, plain = Fake8753A(), Fake8753A()
    for resource, window, start, stop in (
        (prefixed, "1n", "-10n", "30n"),
        (plain, "1e-9", "-10e-9", "30e-9"),
    ):
        resource.answers.update({"LINFREQ": "1", "BANDPASS": "1", "WINDOW": "1E-9"})
        cli(
            monkeypatch,
            *("time-domain", "on", "--window", window),
            *("--start", start, "--stop", stop),
            resource=resource,
        )
    assert "WINDOW 0.000000001;" in prefixed.written
    assert "SPAN 0.00000004;" in prefixed.written
    assert prefixed.written == plain.written


def test_cli_power_takes_no_si_prefix(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        hp_8753a.main(["stimulus", "--start", "1M", "--stop", "2M", "--power", "10m"])
    assert "argument --power: invalid float value: '10m'" in capsys.readouterr().err


def test_cli_stimulus_needs_its_ends_or_center_and_span(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(Fake8753A())
    )
    with pytest.raises(ValueError, match="--start and --stop"):
        hp_8753a.main(["stimulus", "--start", "1e6", "--span", "1e6"])


@pytest.mark.parametrize(
    ("argv", "commands"),
    [
        (["measure", "S21"], ["S21;"]),
        (["measure", "A/R", "--format", "smith"], ["AR;", *CHECKED, "SMIC;"]),
        (["average", "16"], ["AVERFACT 16;", "AVEROON;"]),
        (["average", "off"], ["AVEROOFF;"]),
        (["correction", "on"], ["CORRON;"]),
        (["correction", "off"], ["CORROFF;"]),
        (["channel", "2"], ["CHAN2;"]),
        (["trigger", "hold"], ["HOLD;"]),
        (["trigger", "continuous"], ["CONT;"]),
        (["autoscale"], ["AUTO;"]),
        (["marker", "--off"], ["MARKOFF;"]),
    ],
)
def test_cli_settings(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], commands: list[str]
) -> None:
    assert cli(monkeypatch, *argv).written == [*commands, *CHECKED]


def test_cli_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = cli(monkeypatch, "sweep", "--count", "8", "--timeout", "5")
    assert resource.written[0] == "OPC?;NUMG 8;"
    assert 5000.0 in resource.timeouts
    assert cli(monkeypatch, "sweep").written[0] == "OPC?;SING;"


def test_cli_marker_places_searches_and_prints(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = Fake8753A()
    resource.outputs["OUTPMARK"] = ["-3.5,0,1.5E+09"]
    cli(
        monkeypatch,
        *("marker", "--marker", "3", "--at", "1e9", "--search", "min"),
        resource=resource,
    )
    assert [m for m in resource.written if m not in CHECKED] == [
        "MARK3 1000000000.0;",
        "SEAMIN;",
        "OUTPMARK;",
    ]
    assert capsys.readouterr().out == (
        "MarkerState(value=-3.5, auxiliary=0.0, stimulus=1500000000.0)\n"
    )


HPGL = "IN;SP1;PA0,0;PD;PA100,100;PU;LBCH1\x03;SP0;"


def test_cli_grab_writes_the_svg_and_the_hpgl(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = Fake8753A()
    resource.outputs["OUTPPLOT"] = [HPGL]
    files = tmp_path / "screen.svg", tmp_path / "screen.hpgl"
    cli(monkeypatch, "grab", str(files[0]), "--hpgl", str(files[1]), resource=resource)
    assert files[0].read_text() == svg(HPGL)
    assert files[1].read_text() == HPGL
    assert resource.written[0] == "PSOFTOFF;"
    assert capsys.readouterr().out == ""
    cli(monkeypatch, "grab", "--softkeys", resource=resource)
    assert resource.written[0] == "PSOFTON;"
    assert capsys.readouterr().out == svg(HPGL)


def test_cli_grab_refuses_a_plot_it_cannot_draw(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = Fake8753A()
    resource.outputs["OUTPPLOT"] = ["IN;SP1;PU;"]
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="cannot be drawn .the plot draws nothing.$"):
        cli(monkeypatch, "grab", str(tmp_path / "picture.svg"), resource=resource)
    assert list(tmp_path.iterdir()) == []


def test_the_bench_script_presets_nothing_and_changes_no_stimulus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = swept()
    resource.answers.update({"S21": "1", "LOGM": "1", "CONT": "1"})
    resource.answers["IDN"] = "HEWLETT PACKARD,8753A,0,1.00"
    resource.outputs["OUTPMARK"] = ["-20,0,1.5E6"]
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert importlib.import_module("hp_8753a").main(["bench", RESOURCE]) == 0
    commands = {message.split()[0].rstrip(";") for message in resource.written}
    assert not commands & {"PRES", "RST", "STAR", "STOP", "POIN", "LINFREQ", "CORROFF"}
    assert not commands & {"S11", "S21", "S12", "S22"}
    assert "OPC?;SING;" in resource.written
    assert resource.written[-4] == "CONT;"


def swept() -> Fake8753A:
    """An analyzer with a test set and a three-point sweep of 1 to 2 MHz."""
    resource = Fake8753A()
    resource.answers.update({**PRESET_ANSWERS, "STAR": "1E6", "STOP": "2E6"})
    resource.answers.update({"TESS": "1", "S11": "1", "LOGM": "1"})
    points(resource, "0.5,-0.25", "0.25,0", "0,0.125")
    return resource


def test_cli_touchstone_two_port_by_its_suffix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s2p"
    resource = cli(
        monkeypatch, "touchstone", str(file), "--uncorrected", resource=swept()
    )
    assert [m for m in resource.written if m in ("S11;", "S21;", "S12;", "S22;")] == [
        "S11;",
        "S21;",
        "S12;",
        "S22;",
        "S11;",
    ]
    assert resource.written.count("OPC?;SING;") == 4
    lines = file.read_text().splitlines()
    assert lines.pop(0) == "! revision: abc1234"
    assert lines[0] == "! HEWLETT PACKARD,8753A,0,1.00"
    assert re.fullmatch(r"! \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", lines[1])
    assert lines[2:6] == [
        "! linear sweep, 1000000.0 to 2000000.0 Hz, 3 points",
        "! source power 0.0 dBm, IF bandwidth 3000 Hz, sweep time 0.1 s",
        "! averaging off, error correction off",
        "! columns: frequency, then S11 S21 S12 S22, each from a sweep of its own",
    ]
    assert lines[6:] == [
        "# HZ S RI R 50.0",
        "1000000.0" + " 0.5 -0.25" * 4,
        "1500000.0" + " 0.25 0.0" * 4,
        "2000000.0" + " 0.0 0.125" * 4,
    ]


def test_cli_touchstone_one_port_of_a_measurement_averaged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s1p"
    resource = swept()
    resource.answers.update({"AVERO": "1", "AVERFACT": "8", "CORR": "1"})
    cli(
        monkeypatch,
        *("touchstone", str(file), "--measurement", "S22", "--count", "8"),
        resource=resource,
    )
    selected = [m for m in resource.written if m in ("S11;", "S22;")]
    assert selected == ["S22;", "S11;"]
    assert resource.written.count("OPC?;NUMG 8;") == 1
    lines = file.read_text().splitlines()
    assert lines[5:7] == [
        "! averaging factor 8 (8 sweeps taken), error correction on",
        "! columns: frequency, then S22, each from a sweep of its own",
    ]
    assert lines[-1] == "2000000.0 0.0 0.125"


def test_cli_touchstone_reads_in_binary_or_with_ascii_in_ascii(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s1p"
    resource = cli(
        monkeypatch, "touchstone", str(file), "--uncorrected", resource=swept()
    )
    assert "FORM2;OUTPDATA;" in resource.written
    binary = file.read_text().splitlines()[6:]
    resource = cli(
        monkeypatch,
        *("touchstone", str(file), "--ascii", "--uncorrected"),
        resource=swept(),
    )
    assert "FORM4;OUTPDATA;" in resource.written
    assert "FORM2;OUTPDATA;" not in resource.written
    assert file.read_text().splitlines()[6:] == binary


def test_cli_touchstone_ports_given_override_the_suffix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.txt"
    cli(
        monkeypatch,
        *("touchstone", str(file), "--ports", "1", "--uncorrected"),
        resource=swept(),
    )
    assert file.read_text().splitlines()[-1] == "2000000.0 0.0 0.125"


def test_cli_touchstone_refuses_another_suffix_before_opening(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    resource = swept()
    with pytest.raises(SystemExit):
        cli(monkeypatch, "touchstone", str(tmp_path / "dut.txt"), resource=resource)
    assert "not one of .s1p, .s2p; or give --ports" in capsys.readouterr().err
    assert resource.clears == 0


@pytest.mark.parametrize("measurement", ["A", "B", "R", "A/B"])
def test_cli_touchstone_refuses_one_port_of_an_input_or_a_b_before_opening(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    measurement: str,
) -> None:
    file = tmp_path / "dut.s1p"
    resource = swept()
    with pytest.raises(SystemExit):
        cli(
            monkeypatch,
            *("touchstone", str(file), "--uncorrected"),
            *("--measurement", measurement),
            resource=resource,
        )
    assert (
        f"touchstone: --measurement {measurement}: a one-port file is of one"
        " of S11, S21, S12, S22, A/R, B/R" in capsys.readouterr().err
    )
    assert resource.clears == 0
    assert resource.written == []
    assert not file.exists()


@pytest.mark.parametrize("measurement", ONE_PORT)
def test_cli_touchstone_one_port_of_an_s_parameter_or_a_ratio_to_r(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, measurement: Measurement
) -> None:
    file = tmp_path / "dut.s1p"
    resource = cli(
        monkeypatch,
        *("touchstone", str(file), "--uncorrected"),
        *("--measurement", measurement),
        resource=swept(),
    )
    assert f"{hp_8753.MEASUREMENTS[measurement]};" in resource.written
    assert f"then {measurement}, each from" in file.read_text()


def test_cli_touchstone_two_port_takes_no_account_of_the_measurement(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s2p"
    cli(
        monkeypatch,
        *("touchstone", str(file), "--measurement", "A", "--uncorrected"),
        resource=swept(),
    )
    assert "then S11 S21 S12 S22, each from" in file.read_text()


def test_cli_touchstone_refuses_a_frequency_twice_before_sweeping(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s1p"
    resource = swept()
    resource.answers.update({"LINFREQ": "0", "LISFREQ": "1", "CORR": "1"})
    resource.outputs["OUTPLIML"] = ["1E6,-1,0,0", "2E6,-1,0,0", "2E6,-1,0,0"]
    with pytest.raises(ValueError, match="frequencies not rising.*nothing swept"):
        cli(monkeypatch, "touchstone", str(file), resource=resource)
    assert "OPC?;SING;" not in resource.written
    assert not file.exists()


def test_frequencies_are_refused_with_the_transform_on() -> None:
    # The start and stop then read as times: -20 to 20 ns after a preset.
    resource = swept()
    resource.answers.update({"TIMDTRAN": "1", "STAR": "-2E-8", "STOP": "2E-8"})
    vna = HP8753A(FakeManager(resource), RESOURCE).open()
    since = len(resource.written)
    with pytest.raises(ValueError, match="the frequencies: the transform to the time"):
        vna.frequencies_hz()
    with pytest.raises(ValueError, match="the stimulus values: the transform"):
        vna.stimulus_values()
    assert sent(resource, since) == ["TIMDTRAN?;", "TIMDTRAN?;"]


def test_frequencies_are_read_once_the_transform_is_asked_about() -> None:
    resource = swept()
    vna = HP8753A(FakeManager(resource), RESOURCE).open()
    since = len(resource.written)
    assert vna.frequencies_hz() == [1e6, 1.5e6, 2e6]
    assert sent(resource, since)[0] == "TIMDTRAN?;"
    since = len(resource.written)
    assert vna.stimulus_values() == [1e6, 1.5e6, 2e6]
    assert sent(resource, since).count("TIMDTRAN?;") == 1


def test_cli_touchstone_refuses_the_transform_on_before_sweeping(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s1p"
    resource = swept()
    resource.answers.update({"TIMDTRAN": "1", "STAR": "-2E-8", "STOP": "2E-8"})
    with pytest.raises(ValueError, match="the start and stop are times"):
        cli(monkeypatch, "touchstone", str(file), "--uncorrected", resource=resource)
    assert "OPC?;SING;" not in resource.written
    assert not file.exists()


def test_cli_trace_refuses_the_transform_on(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = swept()
    resource.answers.update({"TIMDTRAN": "1", "STAR": "-2E-8", "STOP": "2E-8"})
    with pytest.raises(ValueError, match="the stimulus values: the transform"):
        cli(monkeypatch, "trace", resource=resource)
    assert "-2e-08" not in capsys.readouterr().out
    assert not any("OUTPDATA" in message for message in resource.written)


def test_cli_touchstone_leaves_the_analyzer_sweeping_if_it_was(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = swept()
    resource.answers.update({"CONT": "1", "CORR": "1"})
    cli(monkeypatch, "touchstone", str(tmp_path / "dut.s1p"), resource=resource)
    assert resource.written.index("CONT;") > resource.written.index("OPC?;SING;")
    resource = swept()
    resource.answers["CORR"] = "1"
    cli(monkeypatch, "touchstone", str(tmp_path / "dut.s1p"), resource=resource)
    assert "CONT;" not in resource.written
    assert resource.written.index("HOLD;") > resource.written.index("OPC?;SING;")


def selections(resource: Fake8753A) -> list[str]:
    """The measurements and display formats written, in order."""
    mnemonics = (*hp_8753.MEASUREMENTS.values(), *hp_8753.FORMATS.values())
    selecting = {f"{mnemonic};" for mnemonic in mnemonics}
    return [message for message in resource.written if message in selecting]


def test_cli_touchstone_puts_back_the_measurement_and_format_it_found(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = swept()
    resource.answers.update({"S11": "0", "S21": "1", "LOGM": "0", "PHAS": "1"})
    cli(
        monkeypatch,
        *("touchstone", str(tmp_path / "dut.s2p"), "--uncorrected"),
        resource=resource,
    )
    assert selections(resource) == ["S11;", "S21;", "S12;", "S22;", "S21;", "PHAS;"]
    written = resource.written
    assert written.index("PHAS;") < written.index("HOLD;")
    assert len(written) - written[::-1].index("OPC?;SING;") < written.index("PHAS;")


def test_cli_touchstone_puts_back_the_measurement_and_format_when_it_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s2p"
    resource = swept()
    resource.answers.update({"S11": "0", "S22": "1", "LOGM": "0", "SMIC": "1"})
    # Correction is on for S11 alone, so S21 is refused after S11's sweep.
    resource.calibrations = {"S11": "CALIFUL2"}
    with pytest.raises(hp_8753.Uncorrected, match="error correction is off for S21"):
        cli(monkeypatch, "touchstone", str(file), resource=resource)
    assert resource.written.count("OPC?;SING;") == 1
    assert selections(resource) == ["S11;", "S21;", "S22;", "SMIC;"]
    assert resource.written.index("SMIC;") < resource.written.index("HOLD;")
    assert not file.exists()


def test_cli_touchstone_does_not_put_back_a_measurement_it_cannot_name(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    resource = swept()
    resource.answers.update({"S11": "0", "CORR": "1"})
    cli(
        monkeypatch,
        *("touchstone", str(tmp_path / "dut.s1p"), "--measurement", "S22"),
        resource=resource,
    )
    assert selections(resource) == ["S22;", "LOGM;"]
    assert "none of S11, S21" in caplog.text
    assert "the measurement is not put back" in caplog.text


def test_measure_columns_leaves_the_last_measurement_selected() -> None:
    resource = swept()
    vna = HP8753A(FakeManager(resource), RESOURCE).open()
    since = len(resource.written)
    vna.measure_columns(TWO_PORT, timeout_s=1.0, uncorrected=True)
    resource.written = sent(resource, since)
    assert selections(resource) == ["S11;", "S21;", "S12;", "S22;"]
    assert "HOLD;" not in resource.written


def test_cli_touchstone_says_how_many_sweeps_an_average_is_of(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s1p"
    resource = swept()
    resource.answers.update({"AVERO": "1", "AVERFACT": "16", "CORR": "1"})
    cli(monkeypatch, "touchstone", str(file), resource=resource)
    assert (
        "! averaging factor 16 (1 sweep taken), error correction on"
        in file.read_text().splitlines()
    )


def test_cli_touchstone_refuses_uncorrected_data_before_sweeping(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s1p"
    resource = swept()
    with pytest.raises(
        hp_8753.Uncorrected, match="error correction is off.*--uncorrected"
    ):
        cli(monkeypatch, "touchstone", str(file), resource=resource)
    assert "OPC?;SING;" not in resource.written
    assert not file.exists()


def test_cli_touchstone_with_correction_on_needs_no_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s1p"
    resource = swept()
    resource.answers["CORR"] = "1"
    cli(monkeypatch, "touchstone", str(file), resource=resource)
    assert "! averaging off, error correction on" in file.read_text().splitlines()


def test_cli_touchstone_two_port_needs_a_two_port_calibration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s2p"
    resource = swept()
    resource.calibrations = {"S11": "CALIS111"}
    with pytest.raises(
        hp_8753.Uncorrected, match="s11-1-port calibration is not of S11, S21"
    ):
        cli(monkeypatch, "touchstone", str(file), resource=resource)
    assert "OPC?;SING;" not in resource.written
    assert not file.exists()


def test_cli_touchstone_two_port_with_a_two_port_calibration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s2p"
    resource = swept()
    resource.calibrations = dict.fromkeys(("S11", "S21", "S12", "S22"), "CALIFUL2")
    cli(monkeypatch, "touchstone", str(file), resource=resource)
    assert resource.written.count("OPC?;SING;") == 4
    assert "! averaging off, error correction on" in file.read_text().splitlines()


def test_cli_touchstone_one_port_needs_its_own_measurement_corrected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s1p"
    resource = swept()
    resource.calibrations = {"S11": "CALIS111"}
    with pytest.raises(
        hp_8753.Uncorrected, match="correction is off for S21.*--uncorrected"
    ):
        cli(
            monkeypatch,
            *("touchstone", str(file), "--measurement", "S21"),
            resource=resource,
        )
    assert "OPC?;SING;" not in resource.written
    assert not file.exists()


def test_cli_touchstone_uncorrected_says_which_columns_were_corrected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "dut.s2p"
    resource = swept()
    resource.calibrations = {"S11": "CALIS111"}
    cli(monkeypatch, "touchstone", str(file), "--uncorrected", resource=resource)
    assert (
        "! averaging off, error correction S11 on, S21 off, S12 off, S22 off"
        in file.read_text().splitlines()
    )


def test_measure_columns_reads_correction_once_each_measurement_is_selected() -> None:
    resource = swept()
    resource.calibrations = dict.fromkeys(("S11", "S21"), "CALIONE2")
    vna = HP8753A(FakeManager(resource), RESOURCE).open()
    since = len(resource.written)
    forward = [Measurement.S11, Measurement.S21]
    columns = vna.measure_columns(forward, timeout_s=5.0, binary=False)
    assert [(c.measurement, c.corrected) for c in columns] == [
        (Measurement.S11, True),
        (Measurement.S21, True),
    ]
    assert columns[0].points == [0.5 - 0.25j, 0.25 + 0j, 0.125j]
    written = sent(resource, since)
    assert written.index("S21;") < written.index("CORR?;", written.index("S21;"))
    with pytest.raises(hp_8753.Uncorrected, match="off for S12"):
        vna.measure_columns([Measurement.S12], timeout_s=5.0)
    assert not vna.measure_columns([Measurement.S12], timeout_s=5.0, uncorrected=True)[
        0
    ].corrected


def test_comments_say_what_the_data_were_taken_with() -> None:
    lines = comments(
        identity="HEWLETT PACKARD,8753A,0,1.00",
        when=datetime(2026, 12, 2, 20, 30, tzinfo=UTC),
        stimulus=StimulusState(
            sweep=Sweep.LOG,
            start=300e3,
            stop=3e9,
            points=401,
            power_dbm=-10.0,
            if_bandwidth_hz=100,
            sweep_time_s=4.5,
        ),
        measurements=[Measurement.S21],
        averaging=AveragingState(on=True, factor=4),
        sweeps=2,
        correction=[True],
    )
    assert lines == [
        "HEWLETT PACKARD,8753A,0,1.00",
        "2026-12-02T20:30:00+00:00",
        "log sweep, 300000.0 to 3000000000.0 Hz, 401 points",
        "source power -10.0 dBm, IF bandwidth 100 Hz, sweep time 4.5 s",
        "averaging factor 4 (2 sweeps taken), error correction on",
        "columns: frequency, then S21, each from a sweep of its own",
    ]


# What counts a table's segments, and what empties one that answers 1.
LIST_COUNTED = ["EDITLIST;", "SEDI 30;", "SEDI?;"]
LIMITS_COUNTED = ["EDITLIML;", "SEDI 15;", "SEDI?;"]
EMPTIED = ["SEDI 1;", "SDEL;"]
# The list of the manual's example (p. 11-18).
SEGMENTS = [
    ListSegment.cw(119e6),
    ListSegment(start_hz=124e6, stop_hz=144e6, points=3),
    ListSegment.cw(149e6),
]
LIST_COMMANDS = [
    *("SADD", "CWFREQ 119000000.0", "SDON"),
    *("SADD", "STAR 124000000.0", "STOP 144000000.0", "POIN 3", "SDON"),
    *("SADD", "CWFREQ 149000000.0", "SDON"),
    "EDITDONE",
    "LISFREQ",
]


def test_a_frequency_list_is_edited_segment_by_segment_then_selected() -> None:
    assert _frequency_list_commands(SEGMENTS) == LIST_COMMANDS


def test_set_frequency_list_sends_waits_and_checks() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.set_frequency_list(SEGMENTS)
    assert sent(resource, since) == [
        *LIST_COUNTED,
        *EMPTIED,
        *(f"{c};" for c in LIST_COMMANDS),
        *CHECKED,
        "POIN?;",
    ]


@pytest.mark.parametrize(
    ("table", "most"), [("EDITLIST", 30), ("EDITLIML", 15)], ids=["list", "limits"]
)
@pytest.mark.parametrize(
    ("segments", "deletions"), [(0, 1), (1, 1), (2, 2), (3, 3)], ids=str
)
def test_a_tables_segments_are_counted_and_all_deleted(
    table: str, most: int, segments: int, deletions: int
) -> None:
    vna, resource = analyzer()
    resource.tables[table] = [[f"LEFT {n}"] for n in range(segments)]
    since = len(resource.written)
    if table == "EDITLIST":
        vna.set_frequency_list([ListSegment.cw(2e6)])
        left = [["CWFREQ 2000000.0"]]
    else:
        vna.set_limit_table([])
        left = []
    assert sent(resource, since)[: 3 + 2 * deletions] == [
        f"{table};",
        f"SEDI {most};",
        "SEDI?;",
        *("SEDI 1;", "SDEL;") * deletions,
    ]
    assert sent(resource, since)[3 + 2 * deletions] != "SEDI 1;"
    assert resource.tables[table] == left


def test_a_full_table_is_counted_and_emptied() -> None:
    vna, resource = analyzer()
    resource.tables["EDITLIML"] = [[f"LEFT {n}"] for n in range(15)]
    since = len(resource.written)
    vna.set_limit_table([])
    assert sent(resource, since).count("SDEL;") == 15
    assert resource.tables["EDITLIML"] == []


def test_a_count_that_is_not_a_number_raises_before_anything_is_deleted() -> None:
    vna, resource = analyzer()
    resource.answers["SEDI"] = "?"
    since = len(resource.written)
    with pytest.raises(ValueError, match="SEDI\\? answered"):
        vna.set_limit_table([])
    assert "SDEL;" not in sent(resource, since)


def test_a_frequency_list_with_segments_left_in_it_raises() -> None:
    vna, resource = analyzer()
    # The analyzer has six points after the edit: segments were left.
    resource.effects["LISFREQ"] = {"POIN": "6"}
    with pytest.raises(SettingsMismatch, match="POIN: expected 1, read 6"):
        vna.set_frequency_list([ListSegment.cw(1e6)])


def test_cli_tables_take_no_count(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for verb, segment in (("list-sweep", "1e6"), ("limit-table", "1e6:1:-1")):
        resource = Fake8753A()
        with pytest.raises(SystemExit):
            cli(monkeypatch, verb, segment, "--existing", "0", resource=resource)
        assert "unrecognized arguments: --existing" in capsys.readouterr().err
        assert resource.written == []


def test_a_segment_by_center_and_span_or_by_step() -> None:
    wanted = ListSegment(start_hz=1e6, stop_hz=3e6, points=5)
    assert ListSegment.centered(center_hz=2e6, span_hz=2e6, points=5) == wanted
    assert ListSegment.stepped(start_hz=1e6, stop_hz=3e6, step_hz=0.5e6) == wanted
    assert ListSegment.stepped(start_hz=1e6, stop_hz=1e6, step_hz=1.0).points == 1


@pytest.mark.parametrize(
    ("segment", "match"),
    [
        ({"start_hz": 2e6, "stop_hz": 1e6, "points": 3}, "above stop"),
        ({"start_hz": 1e6, "stop_hz": 2e6, "points": 0}, "fewer than 1"),
        ({"start_hz": 1e6, "stop_hz": 2e6, "points": 1}, "1 points from"),
        ({"start_hz": 1e6, "stop_hz": 1e6, "points": 2}, "2 points from"),
    ],
)
def test_a_segment_that_is_not_one_raises(segment: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        ListSegment(**segment)


@pytest.mark.parametrize(
    ("step_hz", "match"), [(0.3e6, "not a whole number"), (0.0, "not positive")]
)
def test_a_step_that_does_not_fit_raises(step_hz: float, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        ListSegment.stepped(start_hz=1e6, stop_hz=2e6, step_hz=step_hz)


@pytest.mark.parametrize(
    ("segments", "match"),
    [
        ([], "segments 0 not from 1 to 30"),
        ([ListSegment.cw(1e6)] * 31, "segments 31 not from 1 to 30"),
        ([ListSegment.cw(299e3)], "not within"),
        ([ListSegment(start_hz=1e6, stop_hz=3.1e9, points=2)], "not within"),
        ([ListSegment(start_hz=1e6, stop_hz=2e6, points=1633)], "1633 points"),
        ([ListSegment(start_hz=1e6, stop_hz=2e6, points=817)] * 2, "1634 points"),
    ],
)
def test_a_frequency_list_the_analyzer_would_not_take_raises_before_sending(
    segments: list[ListSegment], match: str
) -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(ValueError, match=match):
        vna.set_frequency_list(segments)
    assert sent(resource, since) == []


def test_a_frequency_list_at_its_limits_is_taken() -> None:
    vna, resource = analyzer()
    vna.set_frequency_list([ListSegment.cw(300e3)] * 30)
    assert len(resource.tables["EDITLIST"]) == 30
    vna.set_frequency_list(
        [
            ListSegment(start_hz=300e3, stop_hz=3e9, points=1631),
            ListSegment.cw(3e9),
        ]
    )
    assert len(resource.tables["EDITLIST"]) == 2


def test_frequencies_of_a_list_set_here_are_read_from_the_analyzer() -> None:
    vna, resource = analyzer()
    vna.set_frequency_list(SEGMENTS)
    resource.answers.update({**PRESET_ANSWERS, "LINFREQ": "0", "LISFREQ": "1"})
    resource.answers["POIN"] = "5"
    resource.outputs["OUTPLIML"] = [
        "\n".join(f"{hz:E},-1,0,0" for hz in (119e6, 124e6, 134e6, 144e6, 149e6))
    ]
    assert vna.frequencies_hz() == [119e6, 124e6, 134e6, 144e6, 149e6]


def test_cli_list_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = cli(monkeypatch, "list-sweep", "119e6", "124e6:144e6:3", "149e6")
    assert resource.written == [
        *LIST_COUNTED,
        *EMPTIED,
        *(f"{c};" for c in LIST_COMMANDS),
        *CHECKED,
        "POIN?;",
    ]


@pytest.mark.parametrize("segment", ["1e6:2e6", "2e6:1e6:3", "1e6:2e6:x", "hz"])
def test_cli_list_sweep_refuses_a_segment_it_cannot_read(
    monkeypatch: pytest.MonkeyPatch, segment: str
) -> None:
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(Fake8753A())
    )
    with pytest.raises(SystemExit):
        hp_8753a.main(["list-sweep", segment])


POWER_SWEEP: dict[str, Any] = {
    "cw_hz": 1e9,
    "start_dbm": -10.0,
    "stop_dbm": 5.0,
    "points": 51,
    "if_bandwidth_hz": 300,
}
CW_TIME: dict[str, Any] = {
    "cw_hz": 1e9,
    "power_dbm": -5.0,
    "points": 101,
    "if_bandwidth_hz": 1000,
}


def test_a_power_sweep_is_selected_before_its_frequency_and_its_powers() -> None:
    assert _power_sweep_commands(PowerSweep(**POWER_SWEEP, sweep_time_s=2.0)) == [
        "POWS",
        "CWFREQ 1000000000.0",
        "POIN 51",
        "IFBW 300",
        "STAR -10.0",
        "STOP 5.0",
        "SWET 2.0",
    ]


def test_a_cw_time_sweep_is_selected_before_its_frequency() -> None:
    assert _cw_time_commands(CwTimeSweep(**CW_TIME)) == [
        "CWTIME",
        "CWFREQ 1000000000.0",
        "POIN 101",
        "IFBW 1000",
        "POWE -5.0",
        "SWET 0.0",
    ]


def test_set_power_sweep_and_set_cw_time_sweep_send_wait_and_check() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.set_power_sweep(PowerSweep(**POWER_SWEEP))
    commands = _power_sweep_commands(PowerSweep(**POWER_SWEEP))
    assert sent(resource, since) == [f"{c};" for c in commands] + CHECKED
    since = len(resource.written)
    vna.set_cw_time_sweep(CwTimeSweep(**CW_TIME, sweep_time_s=60.0))
    assert sent(resource, since)[0] == "CWTIME;"
    assert sent(resource, since)[-4:] == ["SWET 60.0;", *CHECKED]


def test_a_power_sweep_that_does_not_go_up_is_not_one() -> None:
    with pytest.raises(ValueError, match="not below stop"):
        PowerSweep(**{**POWER_SWEEP, "start_dbm": 5.0})


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"cw_hz": 299e3}, "CW frequency"),
        ({"cw_hz": 3.1e9}, "CW frequency"),
        ({"start_dbm": -10.1}, "power"),
        ({"stop_dbm": 25.1}, "power"),
        ({"points": 100}, "points"),
        ({"if_bandwidth_hz": 200}, "IF bandwidth"),
        ({"sweep_time_s": 0.009}, "sweep time"),
        ({"sweep_time_s": 86401.0}, "sweep time"),
    ],
)
def test_a_power_sweep_the_analyzer_would_not_take_raises_before_sending(
    changes: dict[str, Any], match: str
) -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(ValueError, match=match):
        vna.set_power_sweep(PowerSweep(**{**POWER_SWEEP, **changes}))
    assert sent(resource, since) == []


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"cw_hz": 0.0}, "CW frequency"),
        ({"power_dbm": -10.1}, "power"),
        ({"power_dbm": 25.1}, "power"),
        ({"points": 2}, "points"),
        ({"if_bandwidth_hz": 0}, "IF bandwidth"),
        ({"sweep_time_s": 86401.0}, "sweep time"),
    ],
)
def test_a_cw_time_sweep_the_analyzer_would_not_take_raises_before_sending(
    changes: dict[str, Any], match: str
) -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(ValueError, match=match):
        vna.set_cw_time_sweep(CwTimeSweep(**{**CW_TIME, **changes}))
    assert sent(resource, since) == []


def test_sweeps_at_one_frequency_at_their_limits_are_taken() -> None:
    vna, _ = analyzer()
    limits = {"cw_hz": 300e3, "start_dbm": -10.0, "stop_dbm": 25.0}
    vna.set_power_sweep(PowerSweep(**{**POWER_SWEEP, **limits}))
    vna.set_cw_time_sweep(
        CwTimeSweep(**{**CW_TIME, "cw_hz": 3e9, "power_dbm": 25.0}, sweep_time_s=0.01)
    )
    vna.set_cw_time_sweep(CwTimeSweep(**CW_TIME, sweep_time_s=86400.0))


def test_cw_frequency() -> None:
    vna, resource = analyzer()
    resource.answers["CWFREQ"] = "  1.000000000000000E+09"
    assert vna.cw_frequency_hz() == 1e9


def one_frequency(mnemonic: str, start: str, stop: str) -> Fake8753A:
    """An analyzer in a three-point sweep at one frequency."""
    resource = Fake8753A()
    resource.answers.update({**PRESET_ANSWERS, "LINFREQ": "0", mnemonic: "1"})
    resource.answers.update({"STAR": start, "STOP": stop})
    points(resource, "0.5,-0.25", "0.25,0", "0,0.125")
    return resource


@pytest.mark.parametrize(
    ("mnemonic", "start", "stop", "values"),
    [
        ("POWS", "-1.0E+01", "5.0E+00", [-10.0, -2.5, 5.0]),
        ("CWTIME", "0.0E+00", "2.0E+00", [0.0, 1.0, 2.0]),
    ],
)
def test_stimulus_values_of_a_sweep_at_one_frequency_are_not_frequencies(
    mnemonic: str, start: str, stop: str, values: list[float]
) -> None:
    resource = one_frequency(mnemonic, start, stop)
    vna = HP8753A(FakeManager(resource), RESOURCE).open()
    assert vna.stimulus_values() == values
    with pytest.raises(ValueError, match="not a sweep over a frequency range"):
        vna.frequencies_hz()


def test_stimulus_values_of_a_frequency_sweep_are_its_frequencies() -> None:
    vna, resource = analyzer()
    resource.answers.update({**PRESET_ANSWERS, "STAR": "1E6", "STOP": "2E6"})
    resource.answers["POIN"] = "3"
    assert vna.stimulus_values() == [1e6, 1.5e6, 2e6]
    resource.answers.update({"LINFREQ": "0", "LISFREQ": "1", "POIN": "2"})
    resource.outputs["OUTPLIML"] = ["1.19E+08,-1,0,0\n1.34E+08,-1,0,0"]
    assert vna.stimulus_values() == [119e6, 134e6]


def test_cli_power_sweep_with_the_presets_other_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = cli(
        monkeypatch, "power-sweep", "--cw", "1e9", "--start", "-10", "--stop", "5"
    )
    assert resource.written == [
        "POWS;",
        "CWFREQ 1000000000.0;",
        "POIN 201;",
        "IFBW 3000;",
        "STAR -10.0;",
        "STOP 5.0;",
        "SWET 0.0;",
        *CHECKED,
    ]


def test_cli_cw_time(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = cli(
        monkeypatch,
        *("cw-time", "--cw", "5e8", "--power", "-5", "--points", "401"),
        *("--if-bandwidth", "100", "--sweep-time", "30"),
    )
    assert resource.written == [
        "CWTIME;",
        "CWFREQ 500000000.0;",
        "POIN 401;",
        "IFBW 100;",
        "POWE -5.0;",
        "SWET 30.0;",
        *CHECKED,
    ]


@pytest.mark.parametrize(
    ("mnemonic", "start", "stop", "lines"),
    [
        (
            "POWS",
            "-10",
            "5",
            ["# stimulus (dBm), real, imaginary", "-10.0 0.5 -0.25", "-2.5 0.25 0.0"],
        ),
        (
            "CWTIME",
            "0",
            "2",
            ["# stimulus (s), real, imaginary", "0.0 0.5 -0.25", "1.0 0.25 0.0"],
        ),
        (
            "LINFREQ",
            "1E6",
            "2E6",
            [
                "# stimulus (Hz), real, imaginary",
                "1000000.0 0.5 -0.25",
                "1500000.0 0.25 0.0",
            ],
        ),
    ],
)
def test_cli_trace_prints_each_points_stimulus_value_in_the_sweeps_unit(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mnemonic: str,
    start: str,
    stop: str,
    lines: list[str],
) -> None:
    cli(monkeypatch, "trace", resource=one_frequency(mnemonic, start, stop))
    assert capsys.readouterr().out.splitlines()[:3] == lines


@pytest.mark.parametrize("mnemonic", ["POWS", "CWTIME"])
def test_cli_touchstone_refuses_a_sweep_at_one_frequency_before_sweeping(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mnemonic: str
) -> None:
    resource = one_frequency(mnemonic, "0", "2")
    file = tmp_path / "dut.s1p"
    with pytest.raises(ValueError, match="not a sweep over a frequency range"):
        cli(monkeypatch, "touchstone", str(file), "--uncorrected", resource=resource)
    assert "OPC?;SING;" not in resource.written
    assert not file.exists()


def test_the_channel_is_what_was_last_set_here_and_not_known_on_open() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    assert vna.channel() is None
    assert sent(resource, since) == []
    vna.set_channel(2)
    assert vna.channel() == 2
    vna.preset()
    assert vna.channel() == 1


def test_a_channel_that_was_refused_is_not_known() -> None:
    vna, resource = analyzer()
    vna.set_channel(1)
    resource.errors.append(SYNTAX_ERROR)
    with pytest.raises(InstrumentError):
        vna.set_channel(2)
    assert vna.channel() is None
    vna.set_channel(1)
    with pytest.raises(ValueError, match="channel 3"):
        vna.set_channel(3)
    assert vna.channel() == 1


def test_a_preset_that_does_not_finish_leaves_the_channel_not_known() -> None:
    vna, resource = analyzer()
    vna.set_channel(2)
    resource.silent.add("PRES")
    with pytest.raises(TimeoutError):
        vna.preset()
    assert vna.channel() is None


def test_the_channel_is_each_analyzers_own() -> None:
    vna, _ = analyzer()
    other, _ = analyzer()
    vna.set_channel(2)
    assert other.channel() is None


@pytest.mark.parametrize(("register", "command"), [(1, "SAVE1"), (5, "SAVE5")])
def test_a_register_is_saved_and_waited_for_within_its_bound(
    register: int, command: str
) -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.save_register(register)
    assert sent(resource, since) == [f"OPC?;{command};", "OUTPERRO;", "ESR?;"]
    assert resource.timeouts[since] == REGISTER_TIMEOUT_S * 1000
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_a_recall_is_waited_for_and_leaves_the_channel_not_known() -> None:
    vna, resource = analyzer()
    vna.set_channel(2)
    since = len(resource.written)
    vna.recall_register(3)
    assert sent(resource, since) == ["OPC?;RECA3;", "OUTPERRO;", "ESR?;"]
    assert resource.timeouts[since] == REGISTER_TIMEOUT_S * 1000
    assert vna.channel() is None


@pytest.mark.parametrize("register", [0, 6])
def test_a_register_there_is_not_raises_before_sending(register: int) -> None:
    vna, resource = analyzer()
    vna.set_channel(2)
    since = len(resource.written)
    with pytest.raises(ValueError, match="register"):
        vna.save_register(register)
    with pytest.raises(ValueError, match="register"):
        vna.recall_register(register)
    assert sent(resource, since) == []
    assert vna.channel() == 2


def test_a_register_command_that_does_not_finish_times_out_and_settles() -> None:
    vna, resource = analyzer()
    resource.silent.update({"SAVE1", "RECA1"})
    clears = resource.clears
    with pytest.raises(TimeoutError, match="SAVE1"):
        vna.save_register(1)
    with pytest.raises(TimeoutError, match="RECA1"):
        vna.recall_register(1)
    assert resource.clears == clears + 2
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_an_error_in_a_save_or_a_recall_raises() -> None:
    vna, resource = analyzer()
    resource.errors.append('60,"NOT ENOUGH SPACE FOR INSTRUMENT STATE"')
    with pytest.raises(InstrumentError, match="save failed.*NOT ENOUGH SPACE"):
        vna.save_register(1)
    resource.errors.append('61,"NOTHING SAVED THERE"')
    with pytest.raises(InstrumentError, match="recall failed.*NOTHING SAVED"):
        vna.recall_register(1)


def test_cli_save_register_and_recall_register(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert cli(monkeypatch, "save-register", "2").written[0] == "OPC?;SAVE2;"
    assert cli(monkeypatch, "recall-register", "5").written[0] == "OPC?;RECA5;"
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(Fake8753A())
    )
    with pytest.raises(SystemExit):
        hp_8753a.main(["save-register", "6"])


def learned(size: int = 6, *, counted: int | None = None) -> bytes:
    """A learn string of `size` bytes after a header that counts them, or
    `counted`."""
    payload = bytes(n % 256 for n in range(size))
    return struct.pack(">2sH", b"#A", size if counted is None else counted) + payload


# What restore_learn_string() sends before the block.
RESTORE = "FORM1;INPULEAS;"
# Blocks that are not learn strings, and what is said of each.
NOT_LEARNED = [
    (b"", "block header of 0 bytes"),
    (b"#A\x00", "block header of 3 bytes"),
    (b"#B" + learned()[2:], "no b'#A'"),
    (learned()[:-1], "block of 5 bytes, not the 6"),
    (learned() + b"\n", "block of 7 bytes, not the 6"),
    (learned(0), "learn string 0 bytes not from 1 to 3000"),
    (learned(MAX_LEARN_BYTES + 1), "learn string 3001 bytes not from 1 to 3000"),
]


@pytest.mark.parametrize("size", [1, MAX_LEARN_BYTES])
def test_a_learn_string_of_a_length_it_can_have_is_taken(size: int) -> None:
    _check_learn_string(learned(size))


@pytest.mark.parametrize(("malformed", "match"), NOT_LEARNED)
def test_what_is_not_a_learn_string_raises(malformed: bytes, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        _check_learn_string(malformed)


@pytest.mark.parametrize("form", ["FORM1", "FORM2", "FORM4"])
def test_the_learn_string_is_read_header_and_all_in_any_format(form: str) -> None:
    vna, resource = analyzer()
    resource.form = form
    resource.blocks["OUTPLEAS"] = learned() + b"\n"
    since, clears = len(resource.written), resource.clears
    assert vna.learn_string() == learned() == b"#A\x00\x06\x00\x01\x02\x03\x04\x05"
    assert sent(resource, since) == ["OUTPLEAS;"]
    assert resource.clears == clears + 1
    assert not resource.raw
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


@pytest.mark.parametrize("cut_short", [b"", b"#A", learned()[:-1]])
def test_a_learn_string_that_stops_coming_times_out_and_settles(
    cut_short: bytes,
) -> None:
    vna, resource = analyzer()
    resource.blocks["OUTPLEAS"] = cut_short
    clears = resource.clears
    with pytest.raises(TimeoutError, match="OUTPLEAS: block cut short"):
        vna.learn_string()
    assert resource.clears == clears + 1
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


@pytest.mark.parametrize(
    ("block", "match"),
    [
        (b"1234", "OUTPLEAS: block header b'1234'"),
        (learned(MAX_LEARN_BYTES + 1), "OUTPLEAS: learn string 3001 bytes"),
        (learned(0), "OUTPLEAS: learn string 0 bytes"),
    ],
)
def test_a_learn_string_read_that_is_not_one_raises_and_is_cleared(
    block: bytes, match: str
) -> None:
    vna, resource = analyzer()
    resource.blocks["OUTPLEAS"] = block
    clears = resource.clears
    with pytest.raises(ValueError, match=match):
        vna.learn_string()
    assert resource.clears == clears + 1
    assert not resource.raw


def test_a_learn_string_is_sent_as_read_waited_for_and_checked() -> None:
    vna, resource = analyzer()
    vna.set_channel(2)
    since = len(resource.written)
    vna.restore_learn_string(learned())
    assert sent(resource, since) == [RESTORE, *CHECKED]
    assert resource.received == [learned()]
    assert resource.timeouts[since + 1] == LEARN_TIMEOUT_S * 1000
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000
    assert vna.channel() is None


def test_a_learn_string_read_is_the_one_restored() -> None:
    vna, resource = analyzer()
    resource.blocks["OUTPLEAS"] = learned(MAX_LEARN_BYTES)
    vna.restore_learn_string(vna.learn_string(), timeout_s=5)
    assert resource.received == [learned(MAX_LEARN_BYTES)]
    assert resource.timeouts[-3] == 5000


@pytest.mark.parametrize(("malformed", "match"), NOT_LEARNED)
def test_what_is_not_a_learn_string_raises_before_sending(
    malformed: bytes, match: str
) -> None:
    vna, resource = analyzer()
    vna.set_channel(2)
    since = len(resource.written)
    with pytest.raises(ValueError, match=match):
        vna.restore_learn_string(malformed)
    assert sent(resource, since) == []
    assert resource.received == []
    assert vna.channel() == 2


@pytest.mark.parametrize("timeout_s", [0.0, -1.0, float("nan")])
def test_a_learn_string_timeout_that_is_not_positive_raises_before_sending(
    timeout_s: float,
) -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(ValueError, match="timeout"):
        vna.restore_learn_string(learned(), timeout_s=timeout_s)
    assert sent(resource, since) == []
    assert resource.received == []


def test_a_learn_string_not_taken_in_time_times_out_and_settles() -> None:
    vna, resource = analyzer()
    vna.set_channel(2)
    resource.silent.add("NOOP")
    since, clears = len(resource.written), resource.clears
    with pytest.raises(TimeoutError, match="NOOP"):
        vna.restore_learn_string(learned(), timeout_s=2)
    assert sent(resource, since) == [RESTORE, "OPC?;NOOP;"]
    assert resource.timeouts[since + 1] == 2000
    assert resource.clears == clears + 1
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000
    assert vna.channel() is None


def test_an_error_after_a_learn_string_raises_and_the_channel_is_not_known() -> None:
    vna, resource = analyzer()
    vna.set_channel(1)
    resource.unknown.add("INPULEAS")
    with pytest.raises(InstrumentError, match="learn string refused.*SYNTAX ERROR"):
        vna.restore_learn_string(learned())
    assert vna.channel() is None


def test_cli_dump_state_writes_the_learn_string_as_read(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    resource = Fake8753A()
    resource.blocks["OUTPLEAS"] = learned()
    file = tmp_path / "state.bin"
    assert cli(monkeypatch, "dump-state", str(file), resource=resource).written == [
        "OUTPLEAS;"
    ]
    assert file.read_bytes() == learned()
    assert capsys.readouterr().out == f"learn string of 10 bytes written to {file}\n"


def test_cli_restore_state_sends_the_file_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    file = tmp_path / "state.bin"
    file.write_bytes(learned())
    resource = cli(monkeypatch, "restore-state", str(file), "--timeout", "7")
    assert resource.written == [RESTORE, *CHECKED]
    assert resource.received == [learned()]
    assert resource.timeouts[-3] == 7000
    assert capsys.readouterr().out == f"learn string of 10 bytes restored from {file}\n"


def test_cli_restore_state_refuses_a_malformed_file_before_sending(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    file = tmp_path / "state.bin"
    file.write_bytes(learned()[:-1])
    resource = Fake8753A()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match="block of 5 bytes, not the 6"):
        hp_8753a.main(["restore-state", str(file)])
    assert resource.written == OPENED
    assert resource.received == []
    assert capsys.readouterr().out == ""


# The start of the manual's example table (p. 11-20), and a point to end it.
LIMITS = [
    LimitSegment.about(stimulus=119e6, middle=-70.0, delta=3.0, type=LimitType.FLAT),
    LimitSegment(stimulus=123e6, upper=-67.0, lower=-73.0),
    LimitSegment(stimulus=129e6, upper=-21.0, lower=-25.0, type=LimitType.POINT),
]
LIMIT_COMMANDS = [
    *("SADD", "LIMTFL", "LIMS 119000000.0", "LIMU -67.0", "LIML -73.0", "SDON"),
    *("SADD", "LIMTSL", "LIMS 123000000.0", "LIMU -67.0", "LIML -73.0", "SDON"),
    *("SADD", "LIMTSP", "LIMS 129000000.0", "LIMU -21.0", "LIML -25.0", "SDON"),
    "EDITDONE",
]
LIMIT_LIST = [
    " 1.190000000000000E+08, 1.000000000000000E+00,-6.7E+01,-7.3E+01",
    " 1.240000000000000E+08, 0.000000000000000E+00,-6.7E+01,-7.3E+01",
    " 1.340000000000000E+08,-1.000000000000000E+00, 0.0E+00, 0.0E+00",
]
LIMIT_POINTS = [
    LimitPoint(stimulus=119e6, result=LimitResult.PASS, upper=-67.0, lower=-73.0),
    LimitPoint(stimulus=124e6, result=LimitResult.FAIL, upper=-67.0, lower=-73.0),
    LimitPoint(stimulus=134e6, result=LimitResult.UNTESTED, upper=0.0, lower=0.0),
]


def test_a_limit_table_is_edited_segment_by_segment() -> None:
    assert _limit_table_commands(LIMITS) == LIMIT_COMMANDS


def test_no_limit_segments_only_end_the_editing() -> None:
    assert _limit_table_commands([]) == ["EDITDONE"]


def test_set_limit_table_sends_waits_and_checks() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.set_limit_table(LIMITS)
    assert sent(resource, since) == [
        *LIMITS_COUNTED,
        *EMPTIED,
        *(f"{c};" for c in LIMIT_COMMANDS),
        *CHECKED,
    ]
    vna.set_limit_table(LIMITS[:1])
    assert resource.tables["EDITLIML"] == [LIMIT_COMMANDS[1:5]]


def test_a_limit_segment_with_its_upper_limit_below_its_lower_is_not_one() -> None:
    with pytest.raises(ValueError, match="upper limit -3.0 below lower 3.0"):
        LimitSegment(stimulus=1e9, upper=-3.0, lower=3.0)
    with pytest.raises(ValueError, match="below lower"):
        LimitSegment.about(stimulus=1e9, middle=0.0, delta=-1.0)
    assert LimitSegment(stimulus=1e9, upper=1.0, lower=1.0).type is LimitType.SLOPING


@pytest.mark.parametrize(
    ("segments", "match"),
    [
        (
            [LimitSegment(stimulus=hz, upper=1.0, lower=0.0) for hz in range(16)],
            "16 segments",
        ),
        ([LimitSegment(stimulus=1e9, upper=500.1, lower=0.0)], "not within"),
        ([LimitSegment(stimulus=1e9, upper=0.0, lower=-500.1)], "not within"),
        ([LimitSegment(stimulus=1e9, upper=1.0, lower=0.0)] * 2, "more than one"),
    ],
)
def test_a_limit_table_the_analyzer_would_not_take_raises_before_sending(
    segments: list[LimitSegment], match: str
) -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(ValueError, match=match):
        vna.set_limit_table(segments)
    assert sent(resource, since) == []


def test_a_limit_table_at_its_limits_is_taken() -> None:
    vna, resource = analyzer()
    segments = [
        LimitSegment(stimulus=hz, upper=500.0, lower=-500.0) for hz in range(15)
    ]
    vna.set_limit_table(segments)
    assert len(resource.tables["EDITLIML"]) == 15


def test_a_stimulus_value_that_is_not_a_number_raises_before_sending() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(ValueError, match="not a finite number"):
        vna.set_limit_table([LimitSegment(stimulus=float("nan"), upper=1.0, lower=0.0)])
    assert sent(resource, since) == []


@pytest.mark.parametrize(("on", "state"), [(True, "ON"), (False, "OFF")])
def test_limit_lines_and_limit_test(on: bool, state: str) -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.set_limit_lines(on)
    vna.set_limit_test(on)
    assert sent(resource, since) == [
        f"LIMILINE{state};",
        *CHECKED,
        f"LIMITEST{state};",
        *CHECKED,
    ]
    resource.answers.update({"LIMILINE": str(int(on)), "LIMITEST": str(int(not on))})
    assert vna.limits() == LimitState(lines=on, test=not on)


def test_limit_results_are_each_points_four_numbers() -> None:
    vna, resource = analyzer()
    resource.answers["POIN"] = "3"
    resource.outputs["OUTPLIML"] = ["\n".join(LIMIT_LIST)]
    since = len(resource.written)
    assert vna.limit_results() == LIMIT_POINTS
    assert sent(resource, since) == ["POIN?;", "OUTPLIML;"]
    assert resource.timeouts[-1] == ARRAY_TIMEOUT_S * 1000


def test_a_limit_result_that_is_not_one_raises() -> None:
    vna, resource = analyzer()
    resource.answers["POIN"] = "1"
    resource.outputs["OUTPLIML"] = ["1E9,2,0,0"]
    with pytest.raises(ValueError, match="limit result 2.0"):
        vna.limit_results()
    resource.outputs["OUTPLIML"] = ["1E9,0.5,0,0"]
    with pytest.raises(ValueError, match="limit result 0.5"):
        vna.limit_results()


def test_limit_results_that_stop_coming_time_out_and_settle() -> None:
    vna, resource = analyzer()
    resource.answers["POIN"] = "4"
    resource.outputs["OUTPLIML"] = LIMIT_LIST
    clears = resource.clears
    with pytest.raises(TimeoutError, match="OUTPLIML: 12 of 16 numbers"):
        vna.limit_results()
    assert resource.clears == clears + 1


def test_the_limit_at_the_marker() -> None:
    vna, resource = analyzer()
    resource.outputs["OUTPLIMM"] = [LIMIT_LIST[1]]
    assert vna.limit_at_marker() == LIMIT_POINTS[1]
    assert resource.written[-1] == "OUTPLIMM;"


@pytest.mark.parametrize(
    ("status", "failed"), [(0, False), (8, True), (16, True), (24, True), (231, False)]
)
def test_limit_failed_is_either_channels_bit_of_event_status_register_b(
    status: int, failed: bool
) -> None:
    vna, resource = analyzer()
    resource.answers["ESB"] = str(status)
    assert vna.limit_failed() is failed
    assert resource.written[-1] == "ESB?;"


@pytest.mark.parametrize(
    ("results", "overall"),
    [
        ([], LimitResult.UNTESTED),
        ([LimitResult.UNTESTED], LimitResult.UNTESTED),
        ([LimitResult.UNTESTED, LimitResult.PASS], LimitResult.PASS),
        ([LimitResult.PASS, LimitResult.FAIL, LimitResult.UNTESTED], LimitResult.FAIL),
    ],
)
def test_the_verdict_is_fail_if_any_point_failed(
    results: list[LimitResult], overall: LimitResult
) -> None:
    points = [
        LimitPoint(stimulus=1e9, result=result, upper=1.0, lower=0.0)
        for result in results
    ]
    assert verdict(points) is overall


def test_cli_limit_table(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = cli(
        monkeypatch,
        *("limit-table", "119e6:-67:-73:flat", "123e6:-67:-73"),
        "129e6:-21:-25:point",
    )
    assert resource.written == [
        *LIMITS_COUNTED,
        *EMPTIED,
        *(f"{c};" for c in LIMIT_COMMANDS),
        *CHECKED,
    ]
    resource = Fake8753A()
    resource.tables["EDITLIML"] = [["LIMTFL"], ["LIMTSL"], ["LIMTSP"]]
    cli(monkeypatch, "limit-table", resource=resource)
    assert resource.written == [
        *LIMITS_COUNTED,
        *("SEDI 1;", "SDEL;") * 3,
        "EDITDONE;",
        *CHECKED,
    ]
    resource = cli(monkeypatch, "limit-table", "--", "-10:1:-1")
    assert "LIMS -10.0;" in resource.written


@pytest.mark.parametrize(
    "segment", ["1e9:1", "1e9:1:0:flat:x", "1e9:0:1", "1e9:1:0:wavy", "hz:1:0"]
)
def test_cli_limit_table_refuses_a_segment_it_cannot_read(
    monkeypatch: pytest.MonkeyPatch, segment: str
) -> None:
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(Fake8753A())
    )
    with pytest.raises(SystemExit):
        hp_8753a.main(["limit-table", segment])


@pytest.mark.parametrize(
    ("argv", "command"),
    [
        (["limit-lines", "on"], "LIMILINEON;"),
        (["limit-lines", "off"], "LIMILINEOFF;"),
        (["limit-test", "on"], "LIMITESTON;"),
        (["limit-test", "off"], "LIMITESTOFF;"),
    ],
)
def test_cli_limit_lines_and_limit_test(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], command: str
) -> None:
    assert cli(monkeypatch, *argv).written == [command, *CHECKED]


def limited() -> Fake8753A:
    """An analyzer testing a three-point trace against limits."""
    resource = Fake8753A()
    resource.answers.update({"POIN": "3", "LIMITEST": "1"})
    resource.outputs["OUTPLIML"] = ["\n".join(LIMIT_LIST)]
    return resource


def test_cli_limit_results_prints_the_verdict_and_each_point(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cli(monkeypatch, "limit-results", resource=limited())
    assert capsys.readouterr().out.splitlines() == [
        "limit lines off, limit test on: fail",
        "119000000.0 pass -67.0 -73.0",
        "124000000.0 fail -67.0 -73.0",
        "134000000.0 untested 0.0 0.0",
    ]


def test_cli_limit_results_failures_only(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cli(monkeypatch, "limit-results", "--failures", resource=limited())
    assert capsys.readouterr().out.splitlines() == [
        "limit lines off, limit test on: fail",
        "124000000.0 fail -67.0 -73.0",
    ]


# The time domain, Option 010.

# What an analyzer without Option 010 queues for one of its functions.
# The manual gives no error numbers; these are made up, not 0.
NOT_INSTALLED = '99 ,"CAUTION: OPTIONAL FUNCTION; NOT INSTALLED"'
GATE_NOT_ALLOWED = '98 ,"CAUTION: TRANSFORM, GATE NOT ALLOWED"'
# The preset's time-domain display, -20 to 20 ns (table A-1).
PRESET_TIME = TimeSpan.between(start_s=-20e-9, stop_s=20e-9)
# The preset's gate, -10 to 10 ns and normal (table A-1), as read.
GATE_ANSWERS = {"GATECENT": "0", "GATESPAN": "2E-08", "GATSNORM": "1"}


def test_a_time_span_by_its_ends_is_its_center_and_span() -> None:
    assert TimeSpan(center_s=0.0, span_s=40e-9) == PRESET_TIME
    assert TimeSpan.between(start_s=10e-9, stop_s=0.0).span_s == -10e-9


def test_the_mode_and_window_come_before_the_transform_and_the_span_after() -> None:
    assert _transform_commands(
        on=True, mode=TransformMode.LOW_PASS_STEP, span=PRESET_TIME, window=1e-9
    ) == ["LOWPSTEP", "WINDOW 0.000000001", "TIMDTRANON", "CENT 0.0", "SPAN 0.00000004"]
    assert _transform_commands(
        on=False, mode=None, span=None, window=Window.MAXIMUM
    ) == ["WINDMAXI", "TIMDTRANOFF"]
    assert _transform_commands(on=True, mode=None, span=None, window=None) == [
        "TIMDTRANON"
    ]


@pytest.mark.parametrize(
    ("mode", "mnemonic"),
    [
        (TransformMode.BANDPASS, "BANDPASS"),
        (TransformMode.LOW_PASS_IMPULSE, "LOWPIMPU"),
        (TransformMode.LOW_PASS_STEP, "LOWPSTEP"),
    ],
)
def test_each_transform_mode(mode: TransformMode, mnemonic: str) -> None:
    sent = _transform_commands(on=False, mode=mode, span=None, window=None)
    assert sent == [mnemonic, "TIMDTRANOFF"]


@pytest.mark.parametrize(
    ("window", "mnemonic"),
    [
        (Window.MINIMUM, "WINDMINI"),
        (Window.NORMAL, "WINDNORM"),
        (Window.MAXIMUM, "WINDMAXI"),
    ],
)
def test_each_window(window: Window, mnemonic: str) -> None:
    sent = _transform_commands(on=False, mode=None, span=None, window=window)
    assert sent == [mnemonic, "TIMDTRANOFF"]


def linear() -> tuple[HP8753A, Fake8753A]:
    """An analyzer in a linear frequency sweep."""
    vna, resource = analyzer()
    resource.answers["LINFREQ"] = "1"
    return vna, resource


def test_set_transform_reads_the_sweep_then_sends_waits_and_checks() -> None:
    vna, resource = linear()
    since = len(resource.written)
    vna.set_transform(on=True, mode=TransformMode.BANDPASS, span=PRESET_TIME)
    assert sent(resource, since) == [
        "LINFREQ?;",
        "BANDPASS;",
        "TIMDTRANON;",
        "CENT 0.0;",
        "SPAN 0.00000004;",
        *CHECKED,
    ]


def test_the_transform_off_reads_no_sweep() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.set_transform(on=False)
    assert sent(resource, since) == ["TIMDTRANOFF;", *CHECKED]


@pytest.mark.parametrize("mnemonic", ["LOGFREQ", "LISFREQ", "POWS", "CWTIME"])
def test_the_transform_on_in_another_sweep_raises_before_a_setting_is_sent(
    mnemonic: str,
) -> None:
    vna, resource = analyzer()
    resource.answers[mnemonic] = "1"
    since = len(resource.written)
    with pytest.raises(ValueError, match="the transform in a .* sweep: not linear"):
        vna.set_transform(on=True)
    assert all(command.endswith("?;") for command in sent(resource, since))


@pytest.mark.parametrize(
    ("settings", "match"),
    [
        ({"on": False, "span": PRESET_TIME}, "for the transform on"),
        ({"on": True, "span": TimeSpan(center_s=0.0, span_s=0.0)}, "not positive"),
        ({"on": True, "span": TimeSpan(center_s=0.0, span_s=-1e-9)}, "not positive"),
        ({"on": True, "window": 0.0}, "not positive"),
        ({"on": True, "window": -1e-9}, "not positive"),
        ({"on": True, "window": float("nan")}, "not positive"),
        (
            {"on": True, "span": TimeSpan(center_s=float("inf"), span_s=1e-9)},
            "not a finite number",
        ),
    ],
)
def test_a_transform_the_analyzer_would_not_take_raises_before_sending(
    settings: dict[str, Any], match: str
) -> None:
    vna, resource = linear()
    since = len(resource.written)
    with pytest.raises(ValueError, match=match):
        vna.set_transform(**settings)
    assert sent(resource, since) == []


def test_without_option_010_a_setter_raises_not_installed() -> None:
    vna, resource = linear()
    resource.refused["TIMDTRAN"] = NOT_INSTALLED
    with pytest.raises(NotInstalled, match="Option 010") as raised:
        vna.set_transform(on=True)
    assert raised.value.errors == [NOT_INSTALLED]
    assert isinstance(raised.value, InstrumentError)
    resource.refused = {"GATEO": NOT_INSTALLED}
    with pytest.raises(NotInstalled):
        vna.set_gate(on=False)
    resource.refused = {"SETF": NOT_INSTALLED}
    with pytest.raises(NotInstalled):
        vna.set_low_pass_frequencies()


def test_another_refusal_is_not_not_installed() -> None:
    vna, resource = linear()
    resource.refused["TIMDTRAN"] = GATE_NOT_ALLOWED
    with pytest.raises(InstrumentError, match="GATE NOT ALLOWED") as raised:
        vna.set_transform(on=True)
    assert not isinstance(raised.value, NotInstalled)


def test_transform_is_whether_it_is_on_the_mode_and_the_window_width() -> None:
    vna, resource = analyzer()
    resource.answers.update(
        {"TIMDTRAN": "1", "LOWPSTEP": "1", "WINDOW": "  1.480000000000000E-09"}
    )
    assert vna.transform() == TransformState(
        on=True, mode=TransformMode.LOW_PASS_STEP, window_s=1.48e-9
    )


def test_transform_with_no_mode_selected_raises() -> None:
    vna, resource = analyzer()
    resource.answers["WINDOW"] = "1E-9"
    with pytest.raises(ValueError, match="none of BANDPASS, LOWPIMPU, LOWPSTEP"):
        vna.transform()


def test_set_low_pass_frequencies_is_setf() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.set_low_pass_frequencies()
    assert sent(resource, since) == ["SETF;", *CHECKED]


def test_the_gates_shape_and_span_come_before_it_is_turned_on() -> None:
    gate = TimeSpan.between(start_s=-10e-9, stop_s=10e-9)
    assert _gate_commands(on=True, span=gate, shape=GateShape.WIDE) == [
        "GATSWIDE",
        "GATECENT 0.0",
        "GATESPAN 0.00000002",
        "GATEOON",
    ]
    assert _gate_commands(on=False, span=None, shape=None) == ["GATEOOFF"]


@pytest.mark.parametrize(
    ("shape", "mnemonic"),
    [
        (GateShape.MINIMUM, "GATSMINI"),
        (GateShape.NORMAL, "GATSNORM"),
        (GateShape.WIDE, "GATSWIDE"),
        (GateShape.MAXIMUM, "GATSMAXI"),
    ],
)
def test_each_gate_shape(shape: GateShape, mnemonic: str) -> None:
    assert _gate_commands(on=False, span=None, shape=shape) == [mnemonic, "GATEOOFF"]


def test_a_negative_gate_span_is_taken_and_one_of_zero_is_not() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    vna.set_gate(on=True, span=TimeSpan(center_s=5e-9, span_s=-2e-9))
    assert sent(resource, since) == [
        "GATECENT 0.000000005;",
        "GATESPAN -0.000000002;",
        "GATEOON;",
        *CHECKED,
    ]
    since = len(resource.written)
    with pytest.raises(ValueError, match="gate span of 0"):
        vna.set_gate(on=True, span=TimeSpan(center_s=5e-9, span_s=0.0))
    with pytest.raises(ValueError, match="not a finite number"):
        vna.set_gate(on=True, span=TimeSpan(center_s=float("nan"), span_s=1e-9))
    assert sent(resource, since) == []


def test_gate_reads_what_the_analyzer_has() -> None:
    vna, resource = analyzer()
    resource.answers.update(
        {
            "GATEO": "1",
            "GATECENT": "  5.000000000000000E-09",
            "GATESPAN": " -2.000000000000000E-09",
            "GATSMAXI": "1",
        }
    )
    assert vna.gate() == GateState(
        on=True,
        span=TimeSpan(center_s=5e-9, span_s=-2e-9),
        shape=GateShape.MAXIMUM,
    )


def test_cli_time_domain(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = Fake8753A()
    resource.answers.update({"LINFREQ": "1", "BANDPASS": "1", "WINDOW": "6.4E-10"})
    cli(
        monkeypatch,
        *("time-domain", "on", "--mode", "bandpass", "--window", "normal"),
        *("--start", "0", "--stop", "4e-8"),
        resource=resource,
    )
    assert resource.written == [
        "LINFREQ?;",
        "BANDPASS;",
        "WINDNORM;",
        "TIMDTRANON;",
        "CENT 0.00000002;",
        "SPAN 0.00000004;",
        *CHECKED,
        "TIMDTRAN?;",
        "BANDPASS?;",
        "WINDOW?;",
    ]
    expected = TransformState(on=False, mode=TransformMode.BANDPASS, window_s=6.4e-10)
    assert capsys.readouterr().out == f"{expected}\n"


def test_cli_time_domain_off_with_a_window_in_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = Fake8753A()
    resource.answers.update({"BANDPASS": "1", "WINDOW": "1E-9"})
    cli(monkeypatch, "time-domain", "off", "--window", "1e-9", resource=resource)
    assert resource.written[:3] == ["WINDOW 0.000000001;", "TIMDTRANOFF;", CHECKED[0]]


def test_cli_time_domain_alone_only_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = Fake8753A()
    resource.answers.update({"BANDPASS": "1", "WINDOW": "1E-9"})
    cli(monkeypatch, "time-domain", resource=resource)
    assert resource.written == ["TIMDTRAN?;", "BANDPASS?;", "WINDOW?;"]


@pytest.mark.parametrize(
    "argv",
    [
        ["time-domain", "--mode", "bandpass"],
        ["time-domain", "--start", "0", "--stop", "1e-9"],
        ["time-domain", "on", "--start", "0"],
        ["gate", "--shape", "wide"],
        ["gate", "on", "--center", "0"],
    ],
)
def test_cli_time_domain_and_gate_refuse_settings_they_cannot_make(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    resource = Fake8753A()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match="give"):
        hp_8753a.main(argv)
    assert resource.written == OPENED


@pytest.mark.parametrize("window", ["wide", "1e-9s"])
def test_cli_time_domain_refuses_a_window_it_cannot_read(
    monkeypatch: pytest.MonkeyPatch, window: str
) -> None:
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(Fake8753A())
    )
    with pytest.raises(SystemExit):
        hp_8753a.main(["time-domain", "on", "--window", window])


def test_cli_gate(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = Fake8753A()
    resource.answers.update({**GATE_ANSWERS, "GATEO": "1"})
    cli(
        monkeypatch,
        *("gate", "on", "--shape", "normal", "--center", "0", "--span", "2e-8"),
        resource=resource,
    )
    assert resource.written == [
        "GATSNORM;",
        "GATECENT 0.0;",
        "GATESPAN 0.00000002;",
        "GATEOON;",
        *CHECKED,
        "GATEO?;",
        "GATECENT?;",
        "GATESPAN?;",
        "GATSMINI?;",
        "GATSNORM?;",
    ]
    expected = GateState(
        on=True, span=TimeSpan(center_s=0.0, span_s=2e-8), shape=GateShape.NORMAL
    )
    assert capsys.readouterr().out == f"{expected}\n"


def test_cli_gate_by_its_ends_negative_if_they_are_reversed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = Fake8753A()
    resource.answers.update(GATE_ANSWERS)
    cli(monkeypatch, "gate", "off", "--start", "1e-8", "--stop", "0", resource=resource)
    assert resource.written[:3] == [
        "GATECENT 0.000000005;",
        "GATESPAN -0.00000001;",
        "GATEOOFF;",
    ]


def test_cli_low_pass_frequencies(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = Fake8753A()
    resource.answers.update(PRESET_ANSWERS)
    cli(monkeypatch, "low-pass-frequencies", resource=resource)
    assert resource.written[:4] == ["SETF;", *CHECKED]


# What reading the errors sends.
ERRORS_READ = ["OUTPERRO;", "ESR?;"]
# The first bus address of each memory.
EEPROM_START = 0xA0000
RAM_START = 0x60000
# A made-up serial number, as the EEPROM's last ten bytes hold one.
SERIAL = b"0000A00000"
# What an EEPROM address reads above its byte, which is no part of it.
ABOVE_THE_BYTE = 0xAB00
# A queued error that is not a notice, as PEEL might queue one.
REFUSED = '99,"NOT ALLOWED"'


def peek(address: int) -> str:
    """What reading the word at a bus address sends."""
    return f"PEEL {address};PEEK;OUTPACTI;"


def eeprom_image(serial: bytes = SERIAL) -> bytes:
    """An EEPROM's 2048 bytes, ending in a serial number field."""
    size = len(EEPROM.addresses)
    return bytes((7 * n + 3) % 256 for n in range(size - len(serial))) + serial


def ram_image() -> bytes:
    """A CMOS RAM's 16384 bytes."""
    return bytes((5 * n + 1) % 256 for n in range(2 * len(CMOS_RAM.addresses)))


def holding(memory: Memory, image: bytes) -> Fake8753A:
    """A fake analyzer whose memory holds an image of it."""
    resource = Fake8753A()
    for index, address in enumerate(memory.addresses):
        if memory.word_bytes == 1:
            resource.memory[address] = ABOVE_THE_BYTE | image[index]
        else:
            resource.memory[address] = int.from_bytes(
                image[2 * index : 2 * index + 2], "big"
            )
    return resource


def opened(resource: Fake8753A) -> HP8753A:
    return HP8753A(FakeManager(resource), RESOURCE).open()


# What read_memory() sends around the words it reads, with the fake's
# sweep held when found: the sweep read and held, then put back.
HELD = ["CONT?;", "HOLD;", *CHECKED]
PUT_BACK = ["HOLD;", *CHECKED]


def within_hold(resource: Fake8753A, since: int) -> list[str]:
    """What was sent between the sweep's hold and its putting back."""
    messages = sent(resource, since)
    assert messages[: len(HELD)] == HELD
    assert messages[-len(PUT_BACK) :] == PUT_BACK
    return messages[len(HELD) : -len(PUT_BACK)]


def last_peek(resource: Fake8753A) -> str:
    return [m for m in resource.written if m.startswith("PEEL")][-1]


def test_read_memory_refuses_a_memory_that_is_not_readable_before_sending() -> None:
    vna, resource = analyzer()
    other = Memory(name="other", addresses=range(0x70000, 0x70004, 2), word_bytes=2)
    since = len(resource.written)
    with pytest.raises(ValueError, match="other at 0x70000: not one of EEPROM, CMOS"):
        vna.read_memory(other)
    assert sent(resource, since) == []


def test_read_memory_reads_an_eeprom_byte_a_message_and_checks_twice() -> None:
    vna, resource = analyzer()
    resource.memory.update(
        {
            EEPROM_START: ABOVE_THE_BYTE | 0x12,
            EEPROM_START + 2: ABOVE_THE_BYTE | 0x80,
            EEPROM_START + 4: ABOVE_THE_BYTE | 0xFF,
        }
    )
    since = len(resource.written)
    assert vna.read_memory(EEPROM, words=range(3)) == bytes([0x12, 0x80, 0xFF])
    assert within_hold(resource, since) == [
        "PEEL 655360;PEEK;OUTPACTI;",
        *ERRORS_READ,
        "PEEL 655362;PEEK;OUTPACTI;",
        "PEEL 655364;PEEK;OUTPACTI;",
        *ERRORS_READ,
    ]
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_read_memory_reads_a_ram_word_high_byte_first_though_negative() -> None:
    vna, resource = analyzer()
    resource.memory.update({RAM_START: 0x1234, RAM_START + 2: 0x8001})
    since = len(resource.written)
    assert vna.read_memory(CMOS_RAM, words=range(2)) == bytes([0x12, 0x34, 0x80, 0x01])
    assert resource.active == "  -3.276700000000000E+04"
    assert within_hold(resource, since) == [
        "PEEL 393216;PEEK;OUTPACTI;",
        *ERRORS_READ,
        "PEEL 393218;PEEK;OUTPACTI;",
        *ERRORS_READ,
    ]


def test_read_memory_of_one_word_reads_the_errors_once() -> None:
    vna, resource = analyzer()
    resource.memory[RAM_START] = 0x00FF
    since = len(resource.written)
    assert vna.read_memory(CMOS_RAM, words=range(1)) == bytes([0x00, 0xFF])
    assert within_hold(resource, since) == [peek(RAM_START), *ERRORS_READ]


def test_read_memory_reads_a_part_by_its_words() -> None:
    vna = opened(resource := holding(EEPROM, eeprom_image()))
    since = len(resource.written)
    assert vna.read_memory(EEPROM, words=range(2038, 2048)) == SERIAL
    assert within_hold(resource, since)[0] == peek(EEPROM_START + 2 * 2038)
    assert within_hold(resource, since)[-3] == peek(EEPROM_START + 2 * 2047)


def test_read_memory_reads_a_whole_memory_when_given_no_words() -> None:
    image = ram_image()
    vna = opened(resource := holding(CMOS_RAM, image))
    since = len(resource.written)
    assert vna.read_memory(CMOS_RAM) == image
    peeks = [m for m in within_hold(resource, since) if m.startswith("PEEL")]
    assert peeks == [peek(address) for address in range(0x60000, 0x64000, 2)]


@pytest.mark.parametrize(
    ("memory", "answer", "read"),
    [
        (EEPROM, "  -1.000000000000000E+00", b"\xff"),
        (EEPROM, "  -1.280000000000000E+02", b"\x80"),
        (EEPROM, "   2.000000000000000E+02", b"\xc8"),
        (EEPROM, "   4.660000000000000E+03", b"\x34"),
        (CMOS_RAM, "  -1.000000000000000E+00", b"\xff\xff"),
        (CMOS_RAM, "  -3.276800000000000E+04", b"\x80\x00"),
        (CMOS_RAM, "   6.553500000000000E+04", b"\xff\xff"),
        (CMOS_RAM, "   0.000000000000000E+00", b"\x00\x00"),
    ],
)
def test_read_memory_masks_what_is_answered(
    memory: Memory, answer: str, read: bytes
) -> None:
    vna, resource = analyzer()
    resource.peeked[memory.addresses[0]] = answer
    assert vna.read_memory(memory, words=range(1)) == read


@pytest.mark.parametrize(
    ("memory", "words"),
    [
        (Memory(name="ROM", addresses=range(0, 16, 2), word_bytes=2), None),
        (
            Memory(name="EEPROM", addresses=range(0xA0000, 0xA2000, 2), word_bytes=1),
            None,
        ),
        (
            Memory(name="EEPROM", addresses=range(0xA0000, 0xA1000, 2), word_bytes=2),
            None,
        ),
        (
            Memory(name="CMOS RAM", addresses=range(0x5FFFE, 0x64000, 2), word_bytes=2),
            None,
        ),
        (EEPROM, range(-1, 2)),
        (EEPROM, range(2047, 2049)),
        (EEPROM, range(2048, 2050)),
        (EEPROM, range(0)),
        (EEPROM, range(0, 4, 2)),
        (EEPROM, range(3, 0, -1)),
        (CMOS_RAM, range(8192, 8193)),
        (CMOS_RAM, range(8193)),
    ],
)
def test_read_memory_refuses_what_is_outside_the_two_memories_before_sending(
    memory: Memory, words: range | None
) -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(ValueError, match="not one of EEPROM, CMOS RAM|not within 0 to"):
        vna.read_memory(memory, words=words)
    assert sent(resource, since) == []


def test_read_memory_raises_an_error_peel_queues_after_the_first_word() -> None:
    vna = opened(resource := holding(EEPROM, eeprom_image()))
    resource.refused["PEEL"] = REFUSED
    since = len(resource.written)
    with pytest.raises(InstrumentError, match="memory read failed.*NOT ALLOWED"):
        vna.read_memory(EEPROM)
    assert within_hold(resource, since) == [
        peek(EEPROM_START),
        "OUTPERRO;",
        "OUTPERRO;",
        "ESR?;",
    ]


def test_read_memory_raises_an_error_queued_by_a_later_word_at_the_end() -> None:
    vna = opened(resource := holding(EEPROM, eeprom_image()))
    resource.refused[f"PEEL {EEPROM_START + 4}"] = REFUSED
    since = len(resource.written)
    with pytest.raises(InstrumentError, match="memory read failed.*NOT ALLOWED"):
        vna.read_memory(EEPROM, words=range(4))
    assert within_hold(resource, since)[-4:] == [
        peek(EEPROM_START + 6),
        "OUTPERRO;",
        "OUTPERRO;",
        "ESR?;",
    ]


@pytest.mark.parametrize(
    "answer",
    [
        "",
        "PEEK",
        "   1.500000000000000E+00",
        "   6.553600000000000E+04",
        "  -3.276900000000000E+04",
        "   1.000000000000000E+00   2.000000000000000E+00",
        "1,2",
        "NAN",
    ],
)
def test_read_memory_raises_for_an_answer_that_is_not_a_word(answer: str) -> None:
    vna, resource = analyzer()
    resource.memory[EEPROM_START] = 0
    resource.peeked[EEPROM_START + 2] = answer
    with pytest.raises(ValueError, match="OUTPACTI at 0xa0002 answered") as raised:
        vna.read_memory(EEPROM, words=range(3))
    assert repr(answer.strip()) in str(raised.value)
    assert last_peek(resource) == peek(EEPROM_START + 2)


def test_read_memory_with_no_answer_times_out_settles_and_reads_again() -> None:
    vna, resource = analyzer()
    resource.memory[RAM_START] = 0x1234
    resource.silent.add("OUTPACTI")
    clears = resource.clears
    with pytest.raises(TimeoutError, match="PEEL 393216;PEEK;OUTPACTI") as raised:
        vna.read_memory(CMOS_RAM, words=range(1))
    assert raised.value.__notes__ == ["reading CMOS RAM at 0x60000"]
    assert resource.clears == clears + 1
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000
    assert last_peek(resource) == peek(RAM_START)
    resource.silent.clear()
    assert vna.read_memory(CMOS_RAM, words=range(1)) == bytes([0x12, 0x34])


def test_read_memory_logs_how_far_it_is(caplog: pytest.LogCaptureFixture) -> None:
    vna = opened(holding(CMOS_RAM, ram_image()))
    with caplog.at_level("INFO", logger=hp_8753.__name__):
        vna.read_memory(CMOS_RAM, words=range(600))
    assert [record.getMessage() for record in caplog.records] == [
        f"{RESOURCE}: CMOS RAM: 256 of 600 words read",
        f"{RESOURCE}: CMOS RAM: 512 of 600 words read",
    ]


def test_read_memory_sends_nothing_that_writes_and_the_fake_takes_no_poke() -> None:
    vna = opened(resource := holding(EEPROM, eeprom_image()))
    since = len(resource.written)
    vna.read_memory(EEPROM)
    commands = {
        command.split()[0]
        for message in within_hold(resource, since)
        for command in message.split(";")
        if command
    }
    assert commands == {"PEEL", "PEEK", "OUTPACTI", "OUTPERRO", "ESR?"}
    with pytest.raises(AssertionError, match="POKE"):
        resource.write("POKE 1;")


def test_cli_dump_ram_writes_the_words_high_byte_first(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    image = ram_image()
    file = tmp_path / "ram.bin"
    resource = cli(
        monkeypatch,
        "dump-ram",
        str(file),
        resource=holding(CMOS_RAM, image),
    )
    assert file.read_bytes() == image
    assert len(image) == 16384
    assert resource.written[:3] == ["CONT?;", "HOLD;", CHECKED[0]]
    assert peek(RAM_START) in resource.written
    assert not any("POKE" in message for message in resource.written)
    printed = capsys.readouterr()
    assert printed.out.splitlines() == [
        f"CMOS RAM of 16384 bytes written to {file}",
        f"SHA-256 {hashlib.sha256(image).hexdigest()}",
    ]
    assert printed.err.splitlines()[-1] == "CMOS RAM: 8192 of 8192 words"


@pytest.mark.parametrize(("sweeping", "restored"), [("1", "CONT;"), ("0", "HOLD;")])
def test_cli_dump_holds_the_sweep_and_leaves_it_as_found_though_the_read_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, sweeping: str, restored: str
) -> None:
    resource = holding(EEPROM, eeprom_image())
    resource.answers["CONT"] = sweeping
    resource.peeked[EEPROM_START + 2] = "?"
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match="0xa0002"):
        hp_8753a.main(["dump-eeprom", str(tmp_path / "eeprom.bin")])
    commands = [m for m in resource.written if m in ("HOLD;", "CONT;")]
    assert commands == ["HOLD;", restored]
    held = resource.written.index("HOLD;")
    assert all("PEEL" not in message for message in resource.written[:held])


def test_cli_dump_eeprom_writes_the_file_and_prints_its_hash_and_serial(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    image = eeprom_image()
    file = tmp_path / "eeprom.bin"
    resource = cli(
        monkeypatch, "dump-eeprom", str(file), resource=holding(EEPROM, image)
    )
    assert file.read_bytes() == image
    assert [m for m in resource.written if m.startswith("PEEL")] == [
        peek(address) for address in range(0xA0000, 0xA1000, 2)
    ]
    printed = capsys.readouterr()
    assert printed.out.splitlines() == [
        f"EEPROM of 2048 bytes written to {file}",
        f"SHA-256 {hashlib.sha256(image).hexdigest()}",
        "serial number field: 0000A00000",
    ]
    assert printed.err.splitlines() == [
        "EEPROM: 1024 of 2048 words",
        "EEPROM: 2048 of 2048 words",
    ]


@pytest.mark.parametrize(
    ("field", "shown"),
    [
        (b"\xff" * 10, "ff" * 10),
        (b"0000A0000\x00", "30303030413030303000"),
        (b"0000A0000\n", "3030303041303030300a"),
    ],
)
def test_cli_dump_eeprom_says_when_the_serial_field_is_not_printable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    field: bytes,
    shown: str,
) -> None:
    image = eeprom_image(field)
    file = tmp_path / "eeprom.bin"
    cli(monkeypatch, "dump-eeprom", str(file), resource=holding(EEPROM, image))
    assert file.read_bytes() == image
    assert capsys.readouterr().out.splitlines()[2] == (
        f"serial number field is not 10 printable ASCII characters ({shown}):"
        " the read may be wrong"
    )


def test_cli_dump_that_fails_writes_no_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = holding(EEPROM, eeprom_image())
    resource.peeked[EEPROM_START + 2 * 1500] = "?"
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    file = tmp_path / "eeprom.bin"
    with pytest.raises(ValueError, match="0xa0bb8"):
        hp_8753a.main(["dump-eeprom", str(file)])
    assert not file.exists()
