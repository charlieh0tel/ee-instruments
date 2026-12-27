import statistics
import sys
import time
import tomllib
from collections import deque
from collections.abc import Callable
from pathlib import Path

import pytest
import pyvisa
from fake_scpi import FakeManager, FakeResource, like_a_function_generator

from ee_instruments import cli, keysight_b2901a
from ee_instruments.config import Config
from ee_instruments.keysight_b2901a import (
    FETCH,
    INITIATE,
    INTEGRATIONS_ALLOWED,
    MAX_SWEEP_POINTS,
    MAX_TRIGGERS,
    MEASURE,
    MEASUREMENT_SETUP,
    NPLC_RANGE,
    RANGES,
    RESET_MEASUREMENT_RANGING,
    RESET_SOURCE_RANGING,
    RESISTANCE_RANGES_OHM,
    Action,
    AutoRangeMode,
    Function,
    Integration,
    KeysightB2901A,
    LayerSettings,
    ListSweep,
    LowTerminal,
    Measurement,
    MeasurementRanging,
    OffMode,
    OutputSettings,
    Pulse,
    Ranging,
    ResistanceMode,
    ResistanceSettings,
    Source,
    Spacing,
    Stair,
    Sweep,
    SweepDirection,
    SweepRanging,
    Triggering,
    TriggerSource,
    integration_commands,
    list_sweep_commands,
    measurement_ranging_commands,
    measurement_timeout_s,
    measurements,
    output_settings_commands,
    pulse_commands,
    resistance_commands,
    source_commands,
    source_ranging_commands,
    sweep_commands,
    triggering_commands,
)
from ee_instruments.scpi import ScpiError

RESOURCE = "TCPIP::smu::hislip0::INSTR"
# What set() sends after its commands.
CHECKED = ["*OPC?", "SYST:ERR?"]
# What a sweep that fails sends last, after a device clear, and an
# acquisition that fails.
SWEEP_STOPPED = [":ABOR", *CHECKED, ":OUTP OFF", *CHECKED]
ACQUISITION_STOPPED = [":ABOR:ACQ", *CHECKED]
# The SMU's answer for a value it has not.
NOT_A_NUMBER = "+9.910000E+37"


def smu() -> tuple[KeysightB2901A, FakeResource]:
    # It answers a keyword in its short form and a number in NR3, as the
    # function generators do.
    resource = FakeResource(
        idn="Agilent Technologies,B2901A,MY00000000,3.4.2011.5100",
        echo=like_a_function_generator,
    )
    return KeysightB2901A(FakeManager(resource), RESOURCE).open(), resource


def sent_by(resource: FakeResource) -> int:
    return len(resource.written)


def test_identity_is_idn() -> None:
    instrument, _ = smu()
    assert instrument.identity().split(",")[1] == "B2901A"


def test_a_voltage_source_is_its_fixed_mode_limit_and_level_then_the_function() -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    instrument.set_source(
        source=Source(function=Function.VOLTAGE, level=-5.0, limit=0.01)
    )
    assert resource.written[sent:] == [
        ":SOUR:VOLT:MODE FIXed",
        ":SENS:CURR:PROT 0.01",
        ":SOUR:VOLT -5.0",
        ":SOUR:FUNC:MODE VOLTage",
        *CHECKED,
    ]


def test_a_current_source_is_limited_by_a_voltage() -> None:
    source = Source(function=Function.CURRENT, level=1e-3, limit=10.0)
    assert source_commands(source) == [
        ":SOUR:CURR:MODE FIXed",
        ":SENS:VOLT:PROT 10.0",
        ":SOUR:CURR 0.001",
        ":SOUR:FUNC:MODE CURRent",
    ]


@pytest.mark.parametrize(
    ("function", "level", "limit"),
    [
        (Function.VOLTAGE, -210.0, 1e-9),
        (Function.VOLTAGE, 210.0, 3.03),
        (Function.CURRENT, -3.03, 0.02),
        (Function.CURRENT, 3.03, 210.0),
    ],
)
def test_a_range_s_ends_are_taken(
    function: Function, level: float, limit: float
) -> None:
    source_commands(Source(function=function, level=level, limit=limit))


@pytest.mark.parametrize(
    ("function", "level", "limit", "name"),
    [
        (Function.VOLTAGE, 210.1, 0.1, "level"),
        (Function.VOLTAGE, -210.1, 0.1, "level"),
        (Function.VOLTAGE, 1.0, 3.04, "limit"),
        (Function.VOLTAGE, 1.0, 0.0, "limit"),
        (Function.VOLTAGE, 1.0, -0.1, "limit"),
        (Function.CURRENT, 3.04, 1.0, "level"),
        (Function.CURRENT, -3.04, 1.0, "level"),
        (Function.CURRENT, 0.1, 210.1, "limit"),
        (Function.CURRENT, 0.1, 0.01, "limit"),
    ],
)
def test_a_value_out_of_range_raises_before_sending(
    function: Function, level: float, limit: float, name: str
) -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    with pytest.raises(ValueError, match=name):
        instrument.set_source(
            source=Source(function=function, level=level, limit=limit)
        )
    assert resource.written[sent:] == []


def test_a_refused_setting_raises() -> None:
    instrument, resource = smu()
    resource.refused.add(":SENS:CURR:PROT")
    with pytest.raises(ScpiError):
        instrument.set_source(
            source=Source(function=Function.VOLTAGE, level=1.0, limit=0.1)
        )


def test_source_reads_the_function_then_its_level_and_limit() -> None:
    instrument, resource = smu()
    resource.answers.update(
        {
            ":SOUR:FUNC:MODE?": "CURR",
            ":SOUR:CURR?": "+1.000000E-03",
            ":SENS:VOLT:PROT?": "+2.100000E+01",
        }
    )
    sent = sent_by(resource)
    assert instrument.source() == Source(
        function=Function.CURRENT, level=1e-3, limit=21.0
    )
    assert resource.written[sent:] == [
        ":SOUR:FUNC:MODE?",
        ":SOUR:CURR?",
        ":SENS:VOLT:PROT?",
    ]


def test_source_reads_what_set_source_set() -> None:
    instrument, _ = smu()
    source = Source(function=Function.VOLTAGE, level=3.3, limit=0.5)
    instrument.set_source(source=source)
    assert instrument.source() == source


def test_output_on_and_off() -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    instrument.set_output(on=True)
    assert resource.written[sent:] == [":OUTP ON", *CHECKED]
    assert instrument.output() is True
    instrument.set_output(on=False)
    assert instrument.output() is False


def test_measure_enables_the_three_functions_then_measures_once() -> None:
    instrument, resource = smu()
    resource.answers[MEASURE] = (
        "+1.000000E+00,+1.000000E-03,+1.000000E+03,+0.000000E+00"
    )
    sent = sent_by(resource)
    assert instrument.measure() == Measurement(
        voltage_v=1.0, current_a=1e-3, resistance_ohm=1e3
    )
    assert resource.written[sent:] == [*MEASUREMENT_SETUP, *CHECKED, MEASURE]


def timeouts_at(
    resource: FakeResource, sent: str, timeouts: list[float]
) -> Callable[[str], int]:
    """The resource's write; `timeouts` gets the resource's timeout, ms,
    each time `sent` is written."""
    write = resource.write

    def noting(message: str) -> int:
        if message == sent:
            timeouts.append(resource.timeout)
        return write(message)

    return noting


def test_measure_waits_the_timeout_given_then_puts_the_connection_s_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instrument, resource = smu()
    resource.answers[MEASURE] = "1.0,1e-3,1e3,0"
    before = resource.timeout
    timeouts: list[float] = []
    monkeypatch.setattr(resource, "write", timeouts_at(resource, MEASURE, timeouts))
    instrument.measure(timeout_s=46.0)
    instrument.measure()
    assert timeouts == [46000.0, before]
    assert resource.timeout == before


def test_a_measurement_not_answered_in_time_raises_after_a_device_clear() -> None:
    instrument, resource = smu()
    resource.silent.add(MEASURE)
    clears = resource.clears
    before = resource.timeout
    with pytest.raises(TimeoutError, match=MEASURE.replace("?", r"\?")):
        instrument.measure(timeout_s=0.1)
    assert resource.clears == clears + 1
    assert resource.timeout == before


@pytest.mark.parametrize(
    ("nplc", "line_frequency_hz", "integration_s"),
    [(1.0, 60, 1 / 60), (120.0, 60, 2.0), (100.0, 50, 2.0), (4e-4, 50, 8e-6)],
)
def test_the_measurement_timeout_adds_the_integrations_allowed(
    nplc: float, line_frequency_hz: int, integration_s: float
) -> None:
    timeout_s = measurement_timeout_s(nplc=nplc, line_frequency_hz=line_frequency_hz)
    assert timeout_s == pytest.approx(
        KeysightB2901A.TIMEOUT_S + INTEGRATIONS_ALLOWED * integration_s
    )


def test_measure_s_setup_is_v_i_and_r_in_the_mode_set() -> None:
    assert MEASUREMENT_SETUP == (
        ':SENS:FUNC "VOLT","CURR","RES"',
        ":FORM:ELEM:SENS VOLT,CURR,RES,STAT",
        ":FORM ASC",
    )


def test_a_value_the_smu_has_not_is_none() -> None:
    instrument, resource = smu()
    resource.answers[MEASURE] = f"+0.000000E+00,+0.000000E+00,{NOT_A_NUMBER},0"
    assert instrument.measure() == Measurement(
        voltage_v=0.0, current_a=0.0, resistance_ohm=None
    )


@pytest.mark.parametrize("answer", ["", "1.0,2.0", "1.0,2.0,3.0", "1.0,x,3.0,0"])
def test_a_measurement_that_is_not_four_numbers_raises(answer: str) -> None:
    instrument, resource = smu()
    resource.answers[MEASURE] = answer
    with pytest.raises(ValueError, match=r":MEAS\? answered"):
        instrument.measure()


@pytest.mark.parametrize(
    ("status", "limited", "overflow"),
    [
        ("0", False, False),
        # The source's type alone.
        ("+1.000000E+00", False, False),
        ("2", True, False),
        ("+4.000000E+00", True, False),
        ("8192", False, True),
        ("+8.199000E+03", True, True),
        # Over voltage, high temperature and offset compensation.
        ("16424", False, False),
    ],
)
def test_a_measurement_says_if_it_was_limited_or_beyond_its_range(
    status: str, limited: bool, overflow: bool
) -> None:
    [measurement] = measurements(f"1.0,1e-3,1e3,{status}")
    assert (measurement.limited, measurement.overflow) == (limited, overflow)


def test_measurements_are_grouped_by_point() -> None:
    answer = "0.0,0.0,9.91e37,0,1.0,1e-3,1e3,0,2.0,2e-3,1e3,0"
    assert measurements(answer, count=3) == [
        Measurement(voltage_v=0.0, current_a=0.0, resistance_ohm=None),
        Measurement(voltage_v=1.0, current_a=1e-3, resistance_ohm=1e3),
        Measurement(voltage_v=2.0, current_a=2e-3, resistance_ohm=1e3),
    ]


def test_sweep_commands_set_start_and_stop_before_points() -> None:
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=2.0, points=3, limit=0.1)
    assert sweep_commands(sweep) == [
        ":SENS:CURR:PROT 0.1",
        ":SOUR:VOLT:MODE SWEep",
        ":SOUR:SWE:SPAC LINear",
        ":SOUR:SWE:DIR UP",
        ":SOUR:SWE:STA SINGle",
        ":SOUR:SWE:RANG BEST",
        ":SOUR:VOLT:STAR 0.0",
        ":SOUR:VOLT:STOP 2.0",
        ":SOUR:VOLT:POIN 3",
        ":SOUR:FUNC:MODE VOLTage",
        ":ARM:SOUR AINT",
        ":ARM:COUN 1",
        ":TRIG:SOUR AINT",
        ":TRIG:COUN 3",
    ]


def test_a_current_sweep_is_limited_by_a_voltage() -> None:
    sweep = Sweep(
        function=Function.CURRENT, start=-1e-3, stop=1e-3, points=5, limit=5.0
    )
    commands = sweep_commands(sweep)
    assert commands[:2] + commands[6:10] == [
        ":SENS:VOLT:PROT 5.0",
        ":SOUR:CURR:MODE SWEep",
        ":SOUR:CURR:STAR -0.001",
        ":SOUR:CURR:STOP 0.001",
        ":SOUR:CURR:POIN 5",
        ":SOUR:FUNC:MODE CURRent",
    ]


def test_sweep_sets_initiates_waits_then_fetches_each_point() -> None:
    instrument, resource = smu()
    resource.answers[FETCH] = "0.0,0.0,9.91e37,0,1.0,1e-3,1e3,0,2.0,2e-3,1e3,0"
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=2.0, points=3, limit=0.1)
    sent = sent_by(resource)
    points = instrument.sweep(sweep=sweep)
    assert points[1] == Measurement(voltage_v=1.0, current_a=1e-3, resistance_ohm=1e3)
    assert len(points) == sweep.points
    assert resource.written[sent:] == [
        *sweep_commands(sweep),
        ":SENS:RES:MODE MANual",
        *MEASUREMENT_SETUP,
        *CHECKED,
        INITIATE,
        "*OPC?",
        "SYST:ERR?",
        FETCH,
    ]


def test_a_sweep_is_armed_once_whatever_triggering_left() -> None:
    instrument, resource = smu()
    resource.answers[FETCH] = "0.0,0.0,0.0,0,1.0,1e-3,1e3,0"
    for action in Action:
        instrument.set_triggering(
            action=action,
            triggering=Triggering(
                arm=LayerSettings(source=TriggerSource.BUS, count=5),
                trigger=LayerSettings(source=TriggerSource.TIMER, count=7),
            ),
        )
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=1.0, points=2, limit=0.1)
    sent = sent_by(resource)
    instrument.sweep(sweep=sweep)
    written = resource.written[sent:]
    armed = written.index(":ARM:SOUR AINT")
    assert written[armed : armed + 4] == [
        ":ARM:SOUR AINT",
        ":ARM:COUN 1",
        ":TRIG:SOUR AINT",
        ":TRIG:COUN 2",
    ]
    assert armed < written.index(INITIATE)


def test_a_sweep_that_answers_too_few_points_raises_and_is_stopped() -> None:
    instrument, resource = smu()
    resource.answers[FETCH] = "0.0,0.0,0.0,0"
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=1.0, points=2, limit=0.1)
    with pytest.raises(ValueError, match=r":FETC:ARR\? answered") as raised:
        instrument.sweep(sweep=sweep)
    assert "not 4 for each of 2" in str(raised.value.__cause__)
    assert resource.written[-len(SWEEP_STOPPED) :] == SWEEP_STOPPED


def test_a_sweep_that_queues_an_error_raises_before_fetching_and_is_stopped() -> None:
    instrument, resource = smu()
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=1.0, points=2, limit=0.1)
    resource.refused.add(INITIATE)
    sent = sent_by(resource)
    clears = resource.clears
    with pytest.raises(ScpiError, match="sweep"):
        instrument.sweep(sweep=sweep)
    assert FETCH not in resource.written[sent:]
    assert resource.clears == clears + 1
    assert resource.written[-len(SWEEP_STOPPED) :] == SWEEP_STOPPED


def test_a_sweep_whose_setting_is_refused_turns_the_output_off() -> None:
    instrument, resource = smu()
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=1.0, points=2, limit=0.1)
    resource.refused.add(":SOUR:VOLT:STOP")
    sent = sent_by(resource)
    with pytest.raises(ScpiError, match="settings refused"):
        instrument.sweep(sweep=sweep)
    assert INITIATE not in resource.written[sent:]
    assert resource.written[-len(SWEEP_STOPPED) :] == SWEEP_STOPPED


def test_a_sweep_out_of_range_is_not_stopped() -> None:
    instrument, resource = smu()
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=1.0, points=0, limit=0.1)
    sent = sent_by(resource)
    clears = resource.clears
    with pytest.raises(ValueError, match="sweep points"):
        instrument.sweep(sweep=sweep)
    assert resource.written[sent:] == []
    assert resource.clears == clears


def never_ending(
    resource: FakeResource, started: str, stopped: str
) -> Callable[[str], int]:
    """The resource's write, with nothing answering *OPC? from `started`
    until `stopped` is sent: what was started runs on until it is
    stopped."""
    write = resource.write

    def unanswered(message: str) -> int:
        if message == started:
            resource.silent.add("*OPC?")
        elif message == stopped:
            resource.silent.discard("*OPC?")
        return write(message)

    return unanswered


def test_a_sweep_not_done_in_time_raises_and_is_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instrument, resource = smu()
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=1.0, points=2, limit=0.1)
    clears = resource.clears
    monkeypatch.setattr(resource, "write", never_ending(resource, INITIATE, ":ABOR"))
    with pytest.raises(TimeoutError):
        instrument.sweep(sweep=sweep, timeout_s=0.1)
    # The timeout's own device clear, then the stop's.
    assert resource.clears == clears + 2
    assert resource.written[-len(SWEEP_STOPPED) :] == SWEEP_STOPPED


def test_a_sweep_that_cannot_be_stopped_raises_its_own_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    instrument, resource = smu()
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=1.0, points=2, limit=0.1)
    resource.answers[FETCH] = "garbage"
    resource.refused.add(":ABOR")
    with pytest.raises(ValueError, match="answered"):
        instrument.sweep(sweep=sweep)
    assert "not stopped after the failure" in caplog.text
    assert ":OUTP OFF" not in resource.written


def interrupted_after(
    resource: FakeResource, started: str, clears: list[int]
) -> Callable[[str], int]:
    """The resource's write, with Ctrl-C at the *OPC? after `started`;
    `clears` gets the resource's count of device clears then."""
    write = resource.write
    waiting = False

    def interrupting(message: str) -> int:
        nonlocal waiting
        if waiting and message == "*OPC?":
            waiting = False
            clears.append(resource.clears)
            raise KeyboardInterrupt
        waiting = waiting or message == started
        return write(message)

    return interrupting


def test_ctrl_c_stops_a_sweep_and_turns_the_output_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instrument, resource = smu()
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=1.0, points=2, limit=0.1)
    clears: list[int] = []
    monkeypatch.setattr(
        resource, "write", interrupted_after(resource, INITIATE, clears)
    )
    with pytest.raises(KeyboardInterrupt):
        instrument.sweep(sweep=sweep)
    assert resource.clears == clears[0] + 1
    assert resource.written[-len(SWEEP_STOPPED) :] == SWEEP_STOPPED


@pytest.mark.parametrize(
    ("start", "stop", "points", "limit", "name"),
    [
        (-210.1, 0.0, 2, 0.1, "start"),
        (0.0, 210.1, 2, 0.1, "stop"),
        (0.0, 1.0, 0, 0.1, "points"),
        (0.0, 1.0, MAX_SWEEP_POINTS + 1, 0.1, "points"),
        (0.0, 1.0, 2, 3.1, "limit"),
    ],
)
def test_a_sweep_out_of_range_raises_before_sending(
    start: float, stop: float, points: int, limit: float, name: str
) -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    sweep = Sweep(
        function=Function.VOLTAGE, start=start, stop=stop, points=points, limit=limit
    )
    with pytest.raises(ValueError, match=name):
        instrument.sweep(sweep=sweep)
    assert resource.written[sent:] == []


def test_a_sweep_of_most_points_is_taken() -> None:
    sweep = Sweep(
        function=Function.VOLTAGE,
        start=0.0,
        stop=1.0,
        points=MAX_SWEEP_POINTS,
        limit=0.1,
    )
    assert sweep_commands(sweep)[-1] == f":TRIG:COUN {MAX_SWEEP_POINTS}"


def test_output_settings_default_to_rst_s() -> None:
    assert output_settings_commands(OutputSettings()) == [
        ":SENS:REM OFF",
        ":OUTP:LOW GROund",
        ":OUTP:ON:AUTO ON",
        ":OUTP:OFF:AUTO OFF",
        ":OUTP:OFF:MODE NORMal",
        ":OUTP:PROT OFF",
    ]


def test_output_settings_are_sent_then_checked() -> None:
    instrument, resource = smu()
    settings = OutputSettings(
        remote_sense=True,
        low_terminal=LowTerminal.FLOATING,
        auto_on=False,
        auto_off=True,
        off_mode=OffMode.HIGH_IMPEDANCE,
        protection=True,
    )
    sent = sent_by(resource)
    instrument.set_output_settings(settings=settings)
    assert resource.written[sent:] == [
        ":SENS:REM ON",
        ":OUTP:LOW FLOat",
        ":OUTP:ON:AUTO OFF",
        ":OUTP:OFF:AUTO ON",
        ":OUTP:OFF:MODE HIZ",
        ":OUTP:PROT ON",
        *CHECKED,
    ]
    assert instrument.output_settings() == settings


def test_output_settings_read_what_the_smu_answers() -> None:
    instrument, resource = smu()
    resource.answers.update(
        {
            ":SENS:REM?": "1",
            ":OUTP:LOW?": "FLO",
            ":OUTP:ON:AUTO?": "0",
            ":OUTP:OFF:AUTO?": "1",
            ":OUTP:OFF:MODE?": "ZERO",
            ":OUTP:PROT?": "0",
        }
    )
    assert instrument.output_settings() == OutputSettings(
        remote_sense=True,
        low_terminal=LowTerminal.FLOATING,
        auto_on=False,
        auto_off=True,
        off_mode=OffMode.ZERO,
    )


def test_a_low_terminal_refused_with_the_output_on_raises() -> None:
    instrument, resource = smu()
    resource.refused.add(":OUTP:LOW")
    with pytest.raises(ScpiError):
        instrument.set_output_settings(settings=OutputSettings())


def test_auto_source_ranging_is_the_lower_limit_then_auto_on() -> None:
    assert source_ranging_commands(
        Function.VOLTAGE, RESET_SOURCE_RANGING[Function.VOLTAGE]
    ) == [":SOUR:VOLT:RANG:AUTO:LLIM 0.2", ":SOUR:VOLT:RANG:AUTO ON"]


def test_a_held_source_range_is_sent_after_the_lower_limit() -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    ranging = Ranging(range=1e-3, auto_lower_limit=1e-6)
    instrument.set_source_ranging(function=Function.CURRENT, ranging=ranging)
    assert resource.written[sent:] == [
        ":SOUR:CURR:RANG:AUTO:LLIM 1e-06",
        ":SOUR:CURR:RANG 0.001",
        *CHECKED,
    ]


def test_measurement_ranging_sends_the_mode_and_threshold_first() -> None:
    ranging = MeasurementRanging(
        range=0.2,
        auto_lower_limit=2.0,
        auto_mode=AutoRangeMode.SPEED,
        auto_threshold_percent=60.0,
    )
    assert measurement_ranging_commands(Function.VOLTAGE, ranging) == [
        ":SENS:VOLT:RANG:AUTO:MODE SPEed",
        ":SENS:VOLT:RANG:AUTO:THR 60.0",
        ":SENS:VOLT:RANG:AUTO:LLIM 2.0",
        ":SENS:VOLT:RANG 0.2",
    ]


def test_reset_measurement_ranging_is_auto_normal_at_90_percent() -> None:
    assert measurement_ranging_commands(
        Function.CURRENT, RESET_MEASUREMENT_RANGING[Function.CURRENT]
    ) == [
        ":SENS:CURR:RANG:AUTO:MODE NORMal",
        ":SENS:CURR:RANG:AUTO:THR 90.0",
        ":SENS:CURR:RANG:AUTO:LLIM 1e-06",
        ":SENS:CURR:RANG:AUTO ON",
    ]


@pytest.mark.parametrize("function", list(Function))
def test_every_range_is_taken(function: Function) -> None:
    for value in RANGES[function]:
        source_ranging_commands(function, Ranging(range=value, auto_lower_limit=value))
        measurement_ranging_commands(
            function, MeasurementRanging(range=value, auto_lower_limit=value)
        )


@pytest.mark.parametrize(
    ("function", "range_", "lower", "name"),
    [
        (Function.VOLTAGE, 1.0, 0.2, "range 1.0 V"),
        (Function.VOLTAGE, None, 210.0, "lower limit 210.0 V"),
        (Function.CURRENT, 1e-8, 1e-6, "range 1e-08 A"),
        (Function.CURRENT, 10.0, 1e-6, "range 10.0 A"),
        (Function.CURRENT, None, 2e-3, "lower limit 0.002 A"),
    ],
)
def test_a_range_not_the_smu_s_raises_before_sending(
    function: Function, range_: float | None, lower: float, name: str
) -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    with pytest.raises(ValueError, match=name):
        instrument.set_source_ranging(
            function=function, ranging=Ranging(range=range_, auto_lower_limit=lower)
        )
    with pytest.raises(ValueError, match=name):
        instrument.set_measurement_ranging(
            function=function,
            ranging=MeasurementRanging(range=range_, auto_lower_limit=lower),
        )
    assert resource.written[sent:] == []


@pytest.mark.parametrize("threshold", [10.9, 100.1])
def test_a_threshold_out_of_range_raises(threshold: float) -> None:
    ranging = MeasurementRanging(
        range=None, auto_lower_limit=0.2, auto_threshold_percent=threshold
    )
    with pytest.raises(ValueError, match="threshold"):
        measurement_ranging_commands(Function.VOLTAGE, ranging)


@pytest.mark.parametrize("threshold", [11.0, 100.0])
def test_a_threshold_s_ends_are_taken(threshold: float) -> None:
    ranging = MeasurementRanging(
        range=None, auto_lower_limit=0.2, auto_threshold_percent=threshold
    )
    measurement_ranging_commands(Function.VOLTAGE, ranging)


def test_ranging_reads_back_what_was_set() -> None:
    instrument, resource = smu()
    held = MeasurementRanging(
        range=1e-3,
        auto_lower_limit=1e-7,
        auto_mode=AutoRangeMode.RESOLUTION,
        auto_threshold_percent=50.0,
    )
    instrument.set_measurement_ranging(function=Function.CURRENT, ranging=held)
    # The held range turns auto range off.
    resource.answers[":SENS:CURR:RANG:AUTO?"] = "0"
    assert instrument.measurement_ranging(function=Function.CURRENT) == held
    auto = RESET_SOURCE_RANGING[Function.VOLTAGE]
    instrument.set_source_ranging(function=Function.VOLTAGE, ranging=auto)
    assert instrument.source_ranging(function=Function.VOLTAGE) == auto


def test_a_held_range_is_read_only_with_auto_range_off() -> None:
    instrument, resource = smu()
    resource.answers.update(
        {
            ":SOUR:VOLT:RANG:AUTO?": "0",
            ":SOUR:VOLT:RANG?": "+2.00000000E+001",
            ":SOUR:VOLT:RANG:AUTO:LLIM?": "+2.00000000E-001",
        }
    )
    assert instrument.source_ranging(function=Function.VOLTAGE) == Ranging(
        range=20.0, auto_lower_limit=0.2
    )
    resource.answers[":SOUR:VOLT:RANG:AUTO?"] = "1"
    sent = sent_by(resource)
    assert instrument.source_ranging(function=Function.VOLTAGE).range is None
    assert ":SOUR:VOLT:RANG?" not in resource.written[sent:]


def test_auto_aperture_is_the_default() -> None:
    assert integration_commands(Integration(), line_frequency_hz=60) == [
        ":SENS:VOLT:NPLC:AUTO ON"
    ]


def test_set_integration_reads_the_line_frequency_then_sends_the_cycles() -> None:
    instrument, resource = smu()
    resource.answers[":SYST:LFR?"] = "+50"
    sent = sent_by(resource)
    instrument.set_integration(integration=Integration(nplc=10.0))
    assert resource.written[sent:] == [
        ":SYST:LFR?",
        ":SENS:VOLT:NPLC 10.0",
        *CHECKED,
    ]


@pytest.mark.parametrize("line_frequency_hz", list(NPLC_RANGE))
def test_the_cycles_ends_are_taken(line_frequency_hz: int) -> None:
    for nplc in NPLC_RANGE[line_frequency_hz]:
        integration_commands(
            Integration(nplc=nplc), line_frequency_hz=line_frequency_hz
        )


@pytest.mark.parametrize(
    ("line_frequency_hz", "nplc"),
    [(50, 3.9e-4), (50, 100.1), (60, 4.7e-4), (60, 120.1)],
)
def test_cycles_out_of_the_line_s_range_raise_before_sending(
    line_frequency_hz: int, nplc: float
) -> None:
    instrument, resource = smu()
    resource.answers[":SYST:LFR?"] = f"+{line_frequency_hz}"
    sent = sent_by(resource)
    with pytest.raises(ValueError, match=f"integration at {line_frequency_hz} Hz"):
        instrument.set_integration(integration=Integration(nplc=nplc))
    assert resource.written[sent:] == [":SYST:LFR?"]


def test_a_line_frequency_without_a_range_raises() -> None:
    with pytest.raises(ValueError, match="line frequency 400 Hz"):
        integration_commands(Integration(nplc=1.0), line_frequency_hz=400)


def test_integration_reads_the_cycles_only_without_auto_aperture() -> None:
    instrument, resource = smu()
    resource.answers.update(
        {":SENS:VOLT:NPLC:AUTO?": "0", ":SENS:VOLT:NPLC?": "+1.00000000E+001"}
    )
    assert instrument.integration() == Integration(nplc=10.0)
    resource.answers[":SENS:VOLT:NPLC:AUTO?"] = "1"
    sent = sent_by(resource)
    assert instrument.integration() == Integration()
    assert resource.written[sent:] == [":SENS:VOLT:NPLC:AUTO?"]


def test_resistance_settings_default_to_rst_s() -> None:
    assert resistance_commands(ResistanceSettings()) == [
        ":SENS:RES:MODE MANual",
        ":SENS:RES:OCOM OFF",
        ":SENS:RES:RANG:AUTO:LLIM 2.0",
        ":SENS:RES:RANG:AUTO:ULIM 200000000.0",
        ":SENS:RES:RANG:AUTO:LLIM 2.0",
        ":SENS:RES:RANG:AUTO ON",
    ]


def test_resistance_limits_are_sent_so_that_they_never_cross() -> None:
    instrument, resource = smu()
    settings = ResistanceSettings(
        mode=ResistanceMode.AUTO,
        offset_compensation=True,
        auto_lower_limit_ohm=2e4,
        auto_upper_limit_ohm=2e6,
    )
    sent = sent_by(resource)
    instrument.set_resistance(settings=settings)
    assert resource.written[sent:] == [
        ":SENS:RES:MODE AUTO",
        ":SENS:RES:OCOM ON",
        ":SENS:RES:RANG:AUTO:LLIM 2.0",
        ":SENS:RES:RANG:AUTO:ULIM 2000000.0",
        ":SENS:RES:RANG:AUTO:LLIM 20000.0",
        ":SENS:RES:RANG:AUTO ON",
        *CHECKED,
    ]
    assert instrument.resistance() == settings


def test_a_held_resistance_range_is_sent_last() -> None:
    settings = ResistanceSettings(mode=ResistanceMode.AUTO, range_ohm=200.0)
    assert resistance_commands(settings)[-1] == ":SENS:RES:RANG 200.0"


def test_every_resistance_range_is_taken() -> None:
    for value in RESISTANCE_RANGES_OHM:
        resistance_commands(
            ResistanceSettings(
                range_ohm=value,
                auto_lower_limit_ohm=value,
                auto_upper_limit_ohm=value,
            )
        )


@pytest.mark.parametrize(
    ("settings", "name"),
    [
        (ResistanceSettings(range_ohm=12.5), "range 12.5 ohm"),
        (ResistanceSettings(auto_lower_limit_ohm=1.0), "lower limit 1.0 ohm"),
        (ResistanceSettings(auto_upper_limit_ohm=2e9), "upper limit 2000000000.0"),
        (
            ResistanceSettings(auto_lower_limit_ohm=2e4, auto_upper_limit_ohm=2e3),
            "above the upper",
        ),
    ],
)
def test_resistance_settings_the_smu_lacks_raise_before_sending(
    settings: ResistanceSettings, name: str
) -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    with pytest.raises(ValueError, match=name):
        instrument.set_resistance(settings=settings)
    assert resource.written[sent:] == []


def test_resistance_reads_a_held_range() -> None:
    instrument, resource = smu()
    resource.answers.update(
        {
            ":SENS:RES:MODE?": "AUTO",
            ":SENS:RES:OCOM?": "0",
            ":SENS:RES:RANG:AUTO?": "0",
            ":SENS:RES:RANG?": "+2.00000000E+002",
            ":SENS:RES:RANG:AUTO:LLIM?": "+2.00000000E+000",
            ":SENS:RES:RANG:AUTO:ULIM?": "+2.00000000E+008",
        }
    )
    assert instrument.resistance() == ResistanceSettings(
        mode=ResistanceMode.AUTO, range_ohm=200.0
    )


@pytest.mark.parametrize(
    ("function", "query"),
    [
        (Function.CURRENT, ":SENS:VOLT:PROT:TRIP?"),
        (Function.VOLTAGE, ":SENS:CURR:PROT:TRIP?"),
    ],
)
def test_limited_asks_whether_the_other_quantity_tripped(
    function: Function, query: str
) -> None:
    instrument, resource = smu()
    resource.answers[query] = "1"
    sent = sent_by(resource)
    assert instrument.limited(function=function) is True
    assert resource.written[sent:] == [query]


# What the CLI tests' SMU answers: a 12.5 ohm resistor at 1 mA.
READING = "+1.250000E-02,+1.000000E-03,+1.250000E+01,+0.0E+00"
SECOND_READING = "+1.250100E-02,+1.000000E-03,+1.250100E+01,+0.0E+00"


# The output settings the CLI tests' SMU has, *RST's, as it answers them.
OUTPUT_SETTINGS = {
    ":SENS:REM?": "0",
    ":OUTP:LOW?": "GRO",
    ":OUTP:ON:AUTO?": "1",
    ":OUTP:OFF:AUTO?": "0",
    ":OUTP:OFF:MODE?": "NORM",
    ":OUTP:PROT?": "0",
}
# What measure-resistance sends last: the output off, then its settings
# as they were.
ENDED = [":OUTP OFF", *output_settings_commands(OutputSettings())]


def command_resource() -> FakeResource:
    """A fake SMU for the command, at 60 Hz, its output settings *RST's,
    measuring the resistor, not at its limit."""
    resource = FakeResource(
        idn="Agilent Technologies,B2901A,MY00000000,3.4.2011.5100",
        echo=like_a_function_generator,
    )
    resource.answers.update(
        {":SYST:LFR?": "+60", ":SENS:VOLT:PROT:TRIP?": "0", MEASURE: READING}
        | OUTPUT_SETTINGS
    )
    return resource


def run(
    monkeypatch: pytest.MonkeyPatch,
    *argv: str,
    resource: FakeResource | None = None,
) -> tuple[FakeResource, list[str]]:
    """Run the command on a fake SMU; the resource and what it was sent
    after opening (the *CLS)."""
    resource = resource or command_resource()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    assert keysight_b2901a.main(["--resource", RESOURCE, *argv]) == 0
    assert resource.closed
    return resource, after_open(resource)


def after_open(resource: FakeResource) -> list[str]:
    written = resource.written
    return written[written.index("*CLS") + 1 :]


def settings_sent(sent: list[str]) -> list[str]:
    """`sent` without the queries set() sends after its commands."""
    return [c for c in sent if c not in CHECKED]


def test_cli_resource_defaults_to_the_settings(
    site_settings: Config,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = command_resource()
    manager = FakeManager(resource)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    assert keysight_b2901a.main(["identify"]) == 0
    assert manager.opened[0][0] == site_settings.resource(
        keysight_b2901a.CONFIG_SECTION
    )
    assert capsys.readouterr().out.split(",")[1] == "B2901A"


def test_cli_errors_prints_each_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = command_resource()
    resource.errors.append('-222,"Data out of range"')
    run(monkeypatch, "errors", resource=resource)
    assert capsys.readouterr().out == '-222,"Data out of range"\n'


def reset_smu(resource: FakeResource) -> KeysightB2901A:
    """The SMU after *RST, with a 1 V source at a 1 mA limit, open."""
    smu_ = KeysightB2901A(FakeManager(resource), RESOURCE).open()
    smu_.set_source(source=Source(function=Function.VOLTAGE, level=1.0, limit=1e-3))
    smu_.set_output(on=False)
    smu_.set_output_settings(settings=OutputSettings())
    for function in Function:
        smu_.set_source_ranging(
            function=function, ranging=RESET_SOURCE_RANGING[function]
        )
        smu_.set_measurement_ranging(
            function=function, ranging=RESET_MEASUREMENT_RANGING[function]
        )
    for action in Action:
        smu_.set_triggering(action=action, triggering=Triggering())
    smu_.set_integration(integration=Integration())
    smu_.set_resistance(settings=ResistanceSettings())
    smu_.set_triggered_level(function=Function.VOLTAGE, level=0.0)
    smu_.set_pulse(pulse=None)
    return smu_


def test_cli_status_prints_every_setting_read_back(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = command_resource()
    reset_smu(resource).close()
    resource.closed = False
    run(monkeypatch, "status", resource=resource)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "output: off"
    assert lines[1] == "source: function VOLTage, level 1.0, limit 0.001"
    assert lines[2] == "triggered level: 0 V"
    assert lines[3] == "pulse: off"
    assert lines[4].startswith("output settings: remote_sense False,")
    assert "voltage measurement ranging: range None, auto_lower_limit 0.2," in (
        "\n".join(lines)
    )
    assert "acquire trigger: source AINT, timer_s 2e-05, delay_s 0.0, count 1" in lines
    assert lines[-3] == "integration: nplc None"
    assert lines[-2].startswith("resistance: mode MANual,")
    assert lines[-1] == "line frequency: 60 Hz"


@pytest.mark.parametrize(
    ("state", "command"), [("on", ":OUTP ON"), ("off", ":OUTP OFF")]
)
def test_cli_output(monkeypatch: pytest.MonkeyPatch, state: str, command: str) -> None:
    _, sent = run(monkeypatch, "output", state)
    assert sent == [command, *CHECKED]


def test_cli_set_source_takes_si_prefixes(monkeypatch: pytest.MonkeyPatch) -> None:
    _, sent = run(monkeypatch, "set-source", "current", "--level", "1m", "--limit", "2")
    assert settings_sent(sent) == source_commands(
        Source(function=Function.CURRENT, level=1e-3, limit=2.0)
    )


def test_cli_set_source_out_of_range_sends_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = command_resource()
    with pytest.raises(ValueError, match="level"):
        run(
            monkeypatch,
            "set-source",
            "voltage",
            "--level",
            "300",
            "--limit",
            "1m",
            resource=resource,
        )
    assert after_open(resource) == []


def test_measure_resistance_defaults_to_1_ma_at_2_v_4_wire_floating(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, sent = run(monkeypatch, "measure-resistance", "--count", "1")
    setup = [
        ":OUTP OFF",
        *OUTPUT_SETTINGS,
        *output_settings_commands(
            OutputSettings(remote_sense=True, low_terminal=LowTerminal.FLOATING)
        ),
        *resistance_commands(ResistanceSettings()),
        *source_commands(Source(function=Function.CURRENT, level=1e-3, limit=2.0)),
        *measurement_ranging_commands(
            Function.VOLTAGE, RESET_MEASUREMENT_RANGING[Function.VOLTAGE]
        ),
        ":SYST:LFR?",
        ":SENS:VOLT:NPLC 1.0",
        *MEASUREMENT_SETUP,
        ":SYST:LFR?",
        ":OUTP ON",
        *MEASUREMENT_SETUP,
        MEASURE,
        ":SENS:VOLT:PROT:TRIP?",
        *ENDED,
    ]
    assert settings_sent(sent) == setup
    assert capsys.readouterr().out.splitlines() == [
        "0.0125 V 0.001 A 12.5 ohm",
        "n 1",
        "mean 12.5 ohm",
        "standard deviation none ohm",
    ]


def test_measure_resistance_two_wire_grounded_held_range(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, sent = run(
        monkeypatch,
        "measure-resistance",
        "--two-wire",
        "--grounded",
        "--current",
        "5m",
        "--limit",
        "1",
        "--voltage-range",
        "200m",
        "--offset-compensation",
        "--nplc",
        "10",
        "--count",
        "1",
    )
    sent = settings_sent(sent)
    assert ":SENS:REM OFF" in sent
    assert ":OUTP:LOW GROund" in sent
    assert ":SENS:RES:OCOM ON" in sent
    assert ":SOUR:CURR 0.005" in sent
    assert ":SENS:VOLT:PROT 1.0" in sent
    assert ":SENS:VOLT:RANG 0.2" in sent
    assert ":SENS:VOLT:NPLC 10.0" in sent


def test_measure_resistance_auto_from_2_kohm_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, sent = run(monkeypatch, "measure-resistance", "--auto", "--count", "1")
    sent = settings_sent(sent)
    resistance = resistance_commands(
        ResistanceSettings(mode=ResistanceMode.AUTO, auto_lower_limit_ohm=2e3)
    )
    start = sent.index(resistance[0])
    assert sent[start : start + len(resistance)] == resistance
    assert not any(c.startswith(":SOUR:") for c in sent)


def test_measure_resistance_help_says_lower_bounds_the_test_current(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        keysight_b2901a.main(["measure-resistance", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "1 mA at most; with the output off the SMU set 10 nA" in text


def test_measure_resistance_enables_the_resistance_before_the_output_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, sent = run(monkeypatch, "measure-resistance", "--auto", "--count", "1")
    enabled = sent.index(MEASUREMENT_SETUP[0])
    assert sent.index(":SENS:RES:MODE AUTO") < enabled < sent.index(":OUTP ON")


def test_measure_resistance_auto_with_limits_or_a_held_range(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, sent = run(
        monkeypatch,
        "measure-resistance",
        "--auto",
        "--lower",
        "20",
        "--upper",
        "20k",
        "--count",
        "1",
    )
    assert ":SENS:RES:RANG:AUTO:LLIM 20.0" in sent
    assert ":SENS:RES:RANG:AUTO:ULIM 20000.0" in sent
    _, sent = run(
        monkeypatch, "measure-resistance", "--auto", "--range", "200", "--count", "1"
    )
    assert ":SENS:RES:RANG 200.0" in sent
    assert ":SENS:RES:RANG:AUTO:ULIM 200000000.0" in sent


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--auto", "--current", "1m"], "--current: not with --auto"),
        (["--auto", "--limit", "1", "--voltage-range", "2"], "--limit, --voltage"),
        (["--range", "200"], "--range: only with --auto"),
        (["--lower", "20", "--upper", "2k"], "--lower, --upper: only with --auto"),
        (["--auto", "--range", "200", "--lower", "20"], "not with --lower"),
        (["--count", "-1"], "--count -1: negative"),
        (["--interval", "-1"], "--interval -1.0 s: negative"),
    ],
)
def test_measure_resistance_refuses_options_that_conflict_before_sending(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], message: str
) -> None:
    resource = command_resource()
    with pytest.raises(ValueError, match=message):
        run(monkeypatch, "measure-resistance", *argv, resource=resource)
    assert after_open(resource) == []


def test_measure_resistance_summarizes_the_readings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = command_resource()
    del resource.answers[MEASURE]
    resource.sequences[MEASURE] = deque([READING, SECOND_READING, READING])
    run(
        monkeypatch,
        "measure-resistance",
        "--count",
        "3",
        "--interval",
        "500m",
        resource=resource,
    )
    lines = capsys.readouterr().out.splitlines()
    assert lines[3:] == [
        "n 3",
        f"mean {statistics.fmean([12.5, 12.501, 12.5]):.9g} ohm",
        f"standard deviation {statistics.stdev([12.5, 12.501, 12.5]):.9g} ohm",
    ]


def test_measure_resistance_waits_the_interval_between_readings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slept: list[float] = []
    resource = command_resource()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    monkeypatch.setattr(time, "sleep", slept.append)
    argv = ["--resource", RESOURCE, "measure-resistance", "--count", "3"]
    assert keysight_b2901a.main([*argv, "--interval", "0.5"]) == 0
    assert slept == [0.5, 0.5]


def test_a_limited_reading_or_none_is_left_out_of_the_summary(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = command_resource()
    del resource.answers[MEASURE]
    resource.sequences[MEASURE] = deque(
        [READING, f"+2.0E+00,+1.0E-09,{NOT_A_NUMBER},0", "+2.0E+00,+1.0E-09,+2.0E+09,6"]
    )
    resource.sequences[":SENS:VOLT:PROT:TRIP?"] = deque(["0", "0", "1"])
    run(monkeypatch, "measure-resistance", "--count", "3", resource=resource)
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert lines[1] == "2 V 1e-09 A none ohm"
    assert lines[2] == "2 V 1e-09 A 2e+09 ohm limited"
    assert lines[3] == "n 1"
    assert captured.err.splitlines() == [
        "reading 2: no resistance, left out",
        "reading 3: at the limit, left out",
    ]


def interrupted_at(
    resource: FakeResource, reading: int, clears: list[int]
) -> Callable[[str], int]:
    """The resource's write, with Ctrl-C at the `reading`th MEASure?;
    `clears` gets the resource's count of device clears then."""
    write = resource.write
    readings_ = 0

    def interrupting(message: str) -> int:
        nonlocal readings_
        if message == MEASURE:
            readings_ += 1
            if readings_ == reading:
                clears.append(resource.clears)
                raise KeyboardInterrupt
        return write(message)

    return interrupting


def test_ctrl_c_clears_turns_the_output_off_then_summarizes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = command_resource()
    clears: list[int] = []
    monkeypatch.setattr(resource, "write", interrupted_at(resource, 3, clears))
    with pytest.raises(KeyboardInterrupt):
        run(monkeypatch, "measure-resistance", "--count", "5", resource=resource)
    assert resource.clears == clears[0] + 1
    assert settings_sent(after_open(resource))[-len(ENDED) :] == ENDED
    assert capsys.readouterr().out.splitlines()[-3] == "n 2"


def test_ctrl_c_ends_count_0_s_readings_normally(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = command_resource()
    monkeypatch.setattr(resource, "write", interrupted_at(resource, 4, []))
    _, sent = run(monkeypatch, "measure-resistance", "--count", "0", resource=resource)
    assert settings_sent(sent)[-len(ENDED) :] == ENDED
    assert capsys.readouterr().out.splitlines()[-3] == "n 3"


def test_an_error_turns_the_output_off(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = command_resource()
    resource.answers[MEASURE] = "garbage"
    with pytest.raises(ValueError, match="answered"):
        run(monkeypatch, "measure-resistance", resource=resource)
    sent = settings_sent(after_open(resource))
    assert sent[-len(ENDED) - 1 :] == [MEASURE, *ENDED]


def test_measure_resistance_waits_each_reading_as_long_as_nplc_needs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = command_resource()
    timeouts: list[float] = []
    monkeypatch.setattr(resource, "write", timeouts_at(resource, MEASURE, timeouts))
    run(
        monkeypatch,
        "measure-resistance",
        "--nplc",
        "120",
        "--count",
        "2",
        resource=resource,
    )
    expected_s = measurement_timeout_s(nplc=120.0, line_frequency_hz=60)
    assert timeouts == [pytest.approx(expected_s * 1000)] * 2
    assert expected_s > KeysightB2901A.TIMEOUT_S + 2.0


def test_a_reading_not_answered_in_time_clears_then_turns_the_output_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = command_resource()
    resource.silent.add(MEASURE)
    clears: list[int] = []
    write = resource.write

    def counting(message: str) -> int:
        """`clears` gets the count of device clears at each MEASure?."""
        if message == MEASURE:
            clears.append(resource.clears)
        return write(message)

    monkeypatch.setattr(resource, "write", counting)
    with pytest.raises(TimeoutError):
        run(monkeypatch, "measure-resistance", resource=resource)
    sent = settings_sent(after_open(resource))
    assert sent[-len(ENDED) - 1 :] == [MEASURE, *ENDED]
    assert resource.clears == clears[0] + 1


def test_a_refused_setting_turns_the_output_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = command_resource()
    resource.refused.add(":SENS:REM")
    with pytest.raises(ScpiError):
        run(monkeypatch, "measure-resistance", resource=resource)
    sent = settings_sent(after_open(resource))
    assert sent[-len(ENDED) :] == ENDED
    assert ":OUTP ON" not in sent


def test_measure_resistance_puts_the_output_settings_back_as_they_were(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = command_resource()
    before = {
        ":SENS:REM?": "0",
        ":OUTP:LOW?": "GRO",
        ":OUTP:ON:AUTO?": "0",
        ":OUTP:OFF:AUTO?": "1",
        ":OUTP:OFF:MODE?": "HIZ",
        ":OUTP:PROT?": "1",
    }
    resource.answers.update(before)
    _, sent = run(monkeypatch, "measure-resistance", "--count", "1", resource=resource)
    sent = settings_sent(sent)
    assert ":SENS:REM ON" in sent
    assert ":OUTP:LOW FLOat" in sent
    was = output_settings_commands(
        OutputSettings(
            remote_sense=False,
            low_terminal=LowTerminal.GROUND,
            auto_on=False,
            auto_off=True,
            off_mode=OffMode.HIGH_IMPEDANCE,
            protection=True,
        )
    )
    assert sent[-len(was) - 1 :] == [":OUTP OFF", *was]
    assert {query: resource.answers[query] for query in before} == before


def test_the_command_is_an_entry_point_that_runs_main(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    scripts = tomllib.loads(pyproject.read_text())["project"]["scripts"]
    assert scripts["keysight_b2901a"] == "ee_instruments.cli:run"
    monkeypatch.setattr(sys, "argv", ["/venv/bin/keysight_b2901a"])
    monkeypatch.setattr(keysight_b2901a, "main", lambda: 7)
    assert cli.run() == 7


def test_triggering_defaults_to_rst_s() -> None:
    assert triggering_commands(Action.ACQUIRE, Triggering()) == [
        ":ARM:ACQ:SOUR AINT",
        ":ARM:ACQ:TIM 2e-05",
        ":ARM:ACQ:DEL 0.0",
        ":TRIG:ACQ:SOUR AINT",
        ":TRIG:ACQ:TIM 2e-05",
        ":TRIG:ACQ:DEL 0.0",
        ":ARM:ACQ:COUN 1",
        ":TRIG:ACQ:COUN 1",
    ]


def test_triggering_sends_each_layer_then_the_counts() -> None:
    instrument, resource = smu()
    triggering = Triggering(
        arm=LayerSettings(source=TriggerSource.BUS, count=2),
        trigger=LayerSettings(
            source=TriggerSource.TIMER, timer_s=0.01, delay_s=1e-3, count=50000
        ),
    )
    sent = sent_by(resource)
    instrument.set_triggering(action=Action.TRANSIENT, triggering=triggering)
    assert resource.written[sent:] == [
        ":ARM:TRAN:SOUR BUS",
        ":ARM:TRAN:TIM 2e-05",
        ":ARM:TRAN:DEL 0.0",
        ":TRIG:TRAN:SOUR TIMer",
        ":TRIG:TRAN:TIM 0.01",
        ":TRIG:TRAN:DEL 0.001",
        ":ARM:TRAN:COUN 2",
        ":TRIG:TRAN:COUN 50000",
        *CHECKED,
    ]
    assert instrument.triggering(action=Action.TRANSIENT) == triggering


def test_triggering_reads_each_layer() -> None:
    instrument, resource = smu()
    resource.answers.update(
        {
            ":ARM:ACQ:SOUR?": "EXT3",
            ":ARM:ACQ:TIM?": "+2.00000000E-005",
            ":ARM:ACQ:DEL?": "+0.00000000E+000",
            ":ARM:ACQ:COUN?": "+1",
            ":TRIG:ACQ:SOUR?": "TIM",
            ":TRIG:ACQ:TIM?": "+1.00000000E-001",
            ":TRIG:ACQ:DEL?": "+2.00000000E-003",
            ":TRIG:ACQ:COUN?": "+10",
        }
    )
    assert instrument.triggering(action=Action.ACQUIRE) == Triggering(
        arm=LayerSettings(source=TriggerSource.EXTERNAL_3),
        trigger=LayerSettings(
            source=TriggerSource.TIMER, timer_s=0.1, delay_s=2e-3, count=10
        ),
    )


@pytest.mark.parametrize(
    ("layer", "name"),
    [
        (LayerSettings(count=0), "trigger count 0"),
        (LayerSettings(count=100001), "trigger count 100001"),
        (LayerSettings(timer_s=1.9e-5), "trigger timer"),
        (LayerSettings(timer_s=1.1e5), "trigger timer"),
        (LayerSettings(delay_s=-1e-3), "trigger delay"),
        (LayerSettings(delay_s=1.1e5), "trigger delay"),
    ],
)
def test_a_layer_out_of_range_raises_before_sending(
    layer: LayerSettings, name: str
) -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    with pytest.raises(ValueError, match=f"acquire {name}"):
        instrument.set_triggering(
            action=Action.ACQUIRE, triggering=Triggering(trigger=layer)
        )
    assert resource.written[sent:] == []


def test_a_layer_s_ends_are_taken() -> None:
    for count, timer_s, delay_s in ((1, 2e-5, 0.0), (MAX_TRIGGERS, 1e5, 1e5)):
        layer = LayerSettings(count=count, timer_s=timer_s, delay_s=delay_s)
        triggering_commands(Action.ACQUIRE, Triggering(trigger=layer))


def test_counts_whose_product_passes_the_most_raise() -> None:
    triggering = Triggering(
        arm=LayerSettings(count=2), trigger=LayerSettings(count=50001)
    )
    with pytest.raises(ValueError, match="arm count times trigger count 100002"):
        triggering_commands(Action.ACQUIRE, triggering)
    triggering_commands(
        Action.ACQUIRE,
        Triggering(arm=LayerSettings(count=2), trigger=LayerSettings(count=50000)),
    )


@pytest.mark.parametrize(
    ("action", "initiate", "trigger", "abort"),
    [
        (None, ":INIT", ":TRIG", ":ABOR"),
        (Action.ACQUIRE, ":INIT:ACQ", ":TRIG:ACQ", ":ABOR:ACQ"),
        (Action.TRANSIENT, ":INIT:TRAN", ":TRIG:TRAN", ":ABOR:TRAN"),
    ],
)
def test_initiate_trigger_and_abort_name_the_action(
    action: Action | None, initiate: str, trigger: str, abort: str
) -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    instrument.initiate(action=action)
    instrument.trigger(action=action)
    instrument.abort(action=action)
    assert resource.written[sent:] == [initiate, trigger, abort, *CHECKED]


def test_fetch_returns_every_measurement() -> None:
    instrument, resource = smu()
    resource.answers[FETCH] = "1.0,1e-3,1e3,0,2.0,2e-3,1e3,0"
    assert len(instrument.fetch()) == 2
    resource.answers[FETCH] = "1.0,1e-3"
    with pytest.raises(ValueError, match=r":FETC:ARR\? answered") as raised:
        instrument.fetch()
    assert "2 numbers, not 4 each" in str(raised.value.__cause__)


def test_acquire_enables_the_functions_starts_the_measurement_then_fetches() -> None:
    instrument, resource = smu()
    resource.answers[FETCH] = "1.0,1e-3,1e3,0,2.0,2e-3,1e3,0,3.0,3e-3,1e3,0"
    sent = sent_by(resource)
    points = instrument.acquire()
    assert [point.voltage_v for point in points] == [1.0, 2.0, 3.0]
    assert resource.written[sent:] == [
        *MEASUREMENT_SETUP,
        *CHECKED,
        ":INIT:ACQ",
        *CHECKED,
        FETCH,
    ]


def test_an_acquisition_that_queues_an_error_raises_before_fetching() -> None:
    instrument, resource = smu()
    resource.refused.add(":INIT:ACQ")
    sent = sent_by(resource)
    with pytest.raises(ScpiError, match="acquisition"):
        instrument.acquire()
    assert FETCH not in resource.written[sent:]
    assert resource.written[-len(ACQUISITION_STOPPED) :] == ACQUISITION_STOPPED


def test_an_acquisition_not_done_in_time_is_stopped_the_output_as_it_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instrument, resource = smu()
    monkeypatch.setattr(
        resource, "write", never_ending(resource, ":INIT:ACQ", ":ABOR:ACQ")
    )
    sent = sent_by(resource)
    with pytest.raises(TimeoutError):
        instrument.acquire(timeout_s=0.1)
    assert resource.written[-len(ACQUISITION_STOPPED) :] == ACQUISITION_STOPPED
    assert ":OUTP OFF" not in resource.written[sent:]


def test_ctrl_c_stops_an_acquisition(monkeypatch: pytest.MonkeyPatch) -> None:
    instrument, resource = smu()
    clears: list[int] = []
    monkeypatch.setattr(
        resource, "write", interrupted_after(resource, ":INIT:ACQ", clears)
    )
    with pytest.raises(KeyboardInterrupt):
        instrument.acquire()
    assert resource.clears == clears[0] + 1
    assert resource.written[-len(ACQUISITION_STOPPED) :] == ACQUISITION_STOPPED


def test_a_logarithmic_double_sweep_down_triggers_twice_the_points() -> None:
    sweep = Sweep(
        function=Function.VOLTAGE,
        start=0.1,
        stop=1.0,
        points=4,
        limit=1e-3,
        spacing=Spacing.LOGARITHMIC,
        direction=SweepDirection.DOWN,
        stair=Stair.DOUBLE,
        ranging=SweepRanging.FIXED,
    )
    commands = sweep_commands(sweep)
    assert commands[2:6] == [
        ":SOUR:SWE:SPAC LOGarithmic",
        ":SOUR:SWE:DIR DOWN",
        ":SOUR:SWE:STA DOUBle",
        ":SOUR:SWE:RANG FIXed",
    ]
    assert commands[8:] == [
        ":SOUR:VOLT:POIN 4",
        ":SOUR:FUNC:MODE VOLTage",
        ":ARM:SOUR AINT",
        ":ARM:COUN 1",
        ":TRIG:SOUR AINT",
        ":TRIG:COUN 8",
    ]
    assert sweep.count == 8


def test_a_double_sweep_fetches_twice_the_points() -> None:
    instrument, resource = smu()
    resource.answers[FETCH] = ",".join(["1.0,1e-3,1e3,0"] * 4)
    sweep = Sweep(
        function=Function.VOLTAGE,
        start=0.0,
        stop=1.0,
        points=2,
        limit=0.1,
        stair=Stair.DOUBLE,
    )
    assert len(instrument.sweep(sweep=sweep)) == 4


def test_a_double_sweep_with_a_point_short_raises() -> None:
    instrument, resource = smu()
    resource.answers[FETCH] = ",".join(["1.0,1e-3,1e3,0"] * 2)
    sweep = Sweep(
        function=Function.VOLTAGE,
        start=0.0,
        stop=1.0,
        points=2,
        limit=0.1,
        stair=Stair.DOUBLE,
    )
    with pytest.raises(ValueError, match="FETC"):
        instrument.sweep(sweep=sweep)


@pytest.mark.parametrize(
    ("start", "stop"), [(-0.1, 1.0), (0.0, 1.0), (1.0, 0.0), (1.0, -1.0)]
)
def test_a_logarithmic_sweep_through_or_from_0_raises_before_sending(
    start: float, stop: float
) -> None:
    instrument, resource = smu()
    sweep = Sweep(
        function=Function.VOLTAGE,
        start=start,
        stop=stop,
        points=3,
        limit=1e-3,
        spacing=Spacing.LOGARITHMIC,
    )
    sent = sent_by(resource)
    with pytest.raises(ValueError, match="logarithmic"):
        instrument.sweep(sweep=sweep)
    assert resource.written[sent:] == []


def test_a_negative_logarithmic_sweep_is_taken() -> None:
    commands = sweep_commands(
        Sweep(
            function=Function.CURRENT,
            start=-1e-3,
            stop=-1e-6,
            points=4,
            limit=1.0,
            spacing=Spacing.LOGARITHMIC,
        )
    )
    assert ":SOUR:SWE:SPAC LOGarithmic" in commands


def test_a_list_sweep_sends_its_levels_and_triggers_each() -> None:
    instrument, resource = smu()
    resource.answers[FETCH] = "0.2,1e-3,200.0,0,0.4,1e-3,400.0,0,0.3,1e-3,300.0,0"
    sweep = ListSweep(function=Function.VOLTAGE, levels=(0.2, 0.4, 0.3), limit=1e-3)
    sent = sent_by(resource)
    points = instrument.sweep(sweep=sweep)
    assert [point.voltage_v for point in points] == [0.2, 0.4, 0.3]
    assert resource.written[sent : sent + 8] == [
        ":SENS:CURR:PROT 0.001",
        ":SOUR:VOLT:MODE LIST",
        ":SOUR:LIST:VOLT 0.2,0.4,0.3",
        ":SOUR:FUNC:MODE VOLTage",
        ":ARM:SOUR AINT",
        ":ARM:COUN 1",
        ":TRIG:SOUR AINT",
        ":TRIG:COUN 3",
    ]


def test_a_current_list_is_limited_by_a_voltage() -> None:
    instrument, resource = smu()
    resource.answers[FETCH] = "1.0,1e-3,1e3,0"
    sent = sent_by(resource)
    instrument.sweep(
        sweep=ListSweep(function=Function.CURRENT, levels=(1e-3,), limit=2.0)
    )
    assert resource.written[sent : sent + 4] == [
        ":SENS:VOLT:PROT 2.0",
        ":SOUR:CURR:MODE LIST",
        ":SOUR:LIST:CURR 0.001",
        ":SOUR:FUNC:MODE CURRent",
    ]


@pytest.mark.parametrize(
    ("levels", "name"),
    [
        ((), "list sweep levels 0"),
        ((0.0,) * (MAX_SWEEP_POINTS + 1), "list sweep levels 2501"),
        ((0.1, 210.1), "list level"),
    ],
)
def test_a_list_out_of_range_raises_before_sending(
    levels: tuple[float, ...], name: str
) -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    with pytest.raises(ValueError, match=name):
        instrument.sweep(
            sweep=ListSweep(function=Function.VOLTAGE, levels=levels, limit=1e-3)
        )
    assert resource.written[sent:] == []


def test_a_list_of_the_most_levels_is_taken() -> None:
    sweep = ListSweep(
        function=Function.VOLTAGE, levels=(0.0,) * MAX_SWEEP_POINTS, limit=1e-3
    )
    assert list_sweep_commands(sweep)[-1] == f":TRIG:COUN {MAX_SWEEP_POINTS}"


def test_a_pulse_sends_its_delay_and_width_then_the_shape() -> None:
    instrument, resource = smu()
    pulse = Pulse(delay_s=1e-3, width_s=2e-3)
    sent = sent_by(resource)
    instrument.set_pulse(pulse=pulse)
    assert resource.written[sent:] == [
        ":SOUR:PULS:DEL 0.001",
        ":SOUR:PULS:WIDT 0.002",
        ":SOUR:FUNC:SHAP PULSe",
        *CHECKED,
    ]
    assert instrument.pulse() == pulse


def test_no_pulse_is_the_dc_source() -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    instrument.set_pulse(pulse=None)
    assert resource.written[sent:] == [":SOUR:FUNC:SHAP DC", *CHECKED]
    assert instrument.pulse() is None


@pytest.mark.parametrize(
    ("pulse", "name"),
    [
        (Pulse(width_s=4.9e-5), "pulse width"),
        (Pulse(width_s=1.1e5), "pulse width"),
        (Pulse(delay_s=-1e-3), "pulse delay"),
        (Pulse(delay_s=1e5), "pulse delay"),
    ],
)
def test_a_pulse_out_of_range_raises_before_sending(pulse: Pulse, name: str) -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    with pytest.raises(ValueError, match=name):
        instrument.set_pulse(pulse=pulse)
    assert resource.written[sent:] == []


@pytest.mark.parametrize(
    "pulse",
    [Pulse(), Pulse(delay_s=99999.9, width_s=1e5), Pulse(width_s=1.234e-3)],
)
def test_a_pulse_in_range_is_taken(pulse: Pulse) -> None:
    assert pulse_commands(pulse)[-1] == ":SOUR:FUNC:SHAP PULSe"


def test_the_triggered_level_is_checked_then_sent() -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    instrument.set_triggered_level(function=Function.CURRENT, level=0.5)
    assert resource.written[sent:] == [":SOUR:CURR:TRIG 0.5", *CHECKED]
    assert instrument.triggered_level(function=Function.CURRENT) == 0.5


def test_a_triggered_level_out_of_range_raises_before_sending() -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    with pytest.raises(ValueError, match="current triggered level"):
        instrument.set_triggered_level(function=Function.CURRENT, level=3.1)
    assert resource.written[sent:] == []


def test_cli_status_prints_a_pulse(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = command_resource()
    smu_ = reset_smu(resource)
    smu_.set_source(source=Source(function=Function.CURRENT, level=0.0, limit=2.0))
    smu_.set_triggered_level(function=Function.CURRENT, level=1e-3)
    smu_.set_pulse(pulse=Pulse(delay_s=1e-4, width_s=1e-3))
    smu_.close()
    resource.closed = False
    run(monkeypatch, "status", resource=resource)
    out = capsys.readouterr().out.splitlines()
    assert "triggered level: 0.001 A" in out
    assert "pulse: delay_s 0.0001, width_s 0.001" in out
