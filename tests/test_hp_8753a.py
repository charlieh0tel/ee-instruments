from typing import Any

import pytest
from fake_hp_8753a import SYNTAX_ERROR, Fake8753A
from fake_scpi import FakeManager

from ee_instruments.hp_8753a import (
    ARRAY_TIMEOUT_S,
    DECIMAL,
    HP8753A,
    PRESET_WAIT_S,
    MarkerState,
    Search,
    numbers,
    stimulus_commands,
)
from ee_instruments.network_analyzer import (
    TWO_PORT,
    AveragingState,
    Format,
    Measurement,
    Stimulus,
    StimulusState,
    Sweep,
)
from ee_instruments.scpi import ScpiError

RESOURCE = "TCPIP::gateway::gpib0,16::INSTR"
# What set() sends after its commands: the wait, then the error queue and
# the event status register.
CHECKED = ["OPC?;NOOP;", "OUTPERRO;", "ESR?;"]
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
    assert resource.written == ["OUTPERRO;", "OUTPERRO;", "ESR?;", "CLES;"]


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
    assert stimulus_commands(log)[-3:] == ["STOP 3000000000.0", "LOGFREQ", "SWET 0.0"]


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
    with pytest.raises(ScpiError, match="settings refused.*NO CALIBRATION"):
        vna.set_correction(True)


def test_an_unknown_mnemonic_raises_and_its_syntax_error_is_cleared() -> None:
    vna, resource = analyzer()
    resource.unknown.add("AUTO")
    clears = resource.clears
    with pytest.raises(ScpiError) as raised:
        vna.autoscale()
    assert raised.value.errors == [SYNTAX_ERROR, "event status: syntax error"]
    assert resource.clears == clears + 1
    # Cleared: the next setting is taken.
    vna.set_continuous(True)


def test_an_error_queue_that_never_empties_raises() -> None:
    vna, resource = analyzer()
    resource._do = lambda command: resource.output.append('5,"STUCK"')  # type: ignore[method-assign]
    with pytest.raises(ScpiError, match="never emptied"):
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
    assert resource.timeouts[-1] == PRESET_WAIT_S * 1000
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
    vna.sweep(wait_s=42.0)
    assert sent(resource, since) == ["OPC?;SING;", "OUTPERRO;", "ESR?;"]
    assert resource.timeouts[since] == 42000.0
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_several_sweeps_are_a_number_of_groups() -> None:
    vna, resource = analyzer()
    vna.sweep(wait_s=1.0, count=16)
    assert "OPC?;NUMG 16;" in resource.written


def test_a_sweep_that_does_not_finish_times_out_and_settles() -> None:
    vna, resource = analyzer()
    resource.silent.add("SING")
    clears = resource.clears
    with pytest.raises(TimeoutError, match="SING"):
        vna.sweep(wait_s=0.5)
    assert resource.clears == clears + 1
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_an_error_in_a_sweep_raises() -> None:
    vna, resource = analyzer()
    resource.errors.append('7,"PHASE LOCK LOST"')
    with pytest.raises(ScpiError, match="sweep failed.*PHASE LOCK LOST"):
        vna.sweep(wait_s=1.0)


@pytest.mark.parametrize(
    ("wait_s", "count", "match"),
    [(1.0, 0, "fewer than 1"), (1.0, 1000, "more than 999"), (0.0, 1, "not positive")],
)
def test_a_sweep_that_cannot_be_asked_for_raises_before_sending(
    wait_s: float, count: int, match: str
) -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(ValueError, match=match):
        vna.sweep(wait_s=wait_s, count=count)
    assert sent(resource, since) == []


def points(resource: Fake8753A, *lines: str) -> None:
    """Give the analyzer a trace, as OUTPDATA outputs it."""
    resource.answers["POIN"] = str(len(lines))
    resource.outputs["OUTPDATA"] = ["\n".join(lines)]


def test_data_is_the_trace_as_ascii_pairs() -> None:
    vna, resource = analyzer()
    points(
        resource,
        "  1.000000000000000E+00, -5.000000000000000E-01",
        " -2.500000000000000E-01,  0.000000000000000E+00",
        "  0.000000000000000E+00,  1.250000000000000E-01",
    )
    since = len(resource.written)
    assert vna.data() == [1 - 0.5j, -0.25 + 0j, 0.125j]
    assert sent(resource, since) == ["POIN?;", "FORM4;OUTPDATA;"]
    assert resource.timeouts[-1] == ARRAY_TIMEOUT_S * 1000
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_data_in_a_message_a_point_is_read_to_its_end() -> None:
    vna, resource = analyzer()
    resource.answers["POIN"] = "3"
    resource.outputs["OUTPDATA"] = ["1,2", "3,4", "5,6"]
    assert vna.data() == [1 + 2j, 3 + 4j, 5 + 6j]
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
        vna.data()


def test_data_that_stops_coming_times_out_and_settles() -> None:
    vna, resource = analyzer()
    points(resource, "1,2", "3,4")
    resource.answers["POIN"] = "3"
    clears = resource.clears
    with pytest.raises(TimeoutError, match="OUTPDATA: 4 of 6 numbers"):
        vna.data()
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
    traces = vna.measure_each(TWO_PORT, wait_s=5.0)
    assert traces == [[1 + 2j]] * 4
    acts = [m for m in sent(resource, since) if m not in CHECKED]
    assert acts == [
        "TESS?;",
        *(
            message
            for name in ("S11", "S21", "S12", "S22")
            for message in (f"{name};", "OPC?;SING;", "POIN?;", "FORM4;OUTPDATA;")
        ),
    ]


def test_forward_and_reverse_together_need_an_s_parameter_test_set() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(RuntimeError, match="no S-parameter test set"):
        vna.measure_each(TWO_PORT, wait_s=5.0)
    assert sent(resource, since) == ["TESS?;"]


@pytest.mark.parametrize(
    "measurements",
    [[Measurement.S22], [Measurement.S11, Measurement.S21], [Measurement.A_R]],
)
def test_one_direction_needs_no_test_set(measurements: list[Measurement]) -> None:
    vna, resource = analyzer()
    points(resource, "1,2")
    assert len(vna.measure_each(measurements, wait_s=5.0)) == len(measurements)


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
