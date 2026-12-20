import pytest
from fake_scpi import FakeManager, FakeResource, like_a_function_generator

from ee_instruments.keysight_b2901a import (
    FETCH,
    INITIATE,
    MAX_SWEEP_POINTS,
    MEASURE,
    MEASUREMENT_SETUP,
    NPLC_RANGE,
    RANGES,
    RESET_MEASUREMENT_RANGING,
    RESET_SOURCE_RANGING,
    RESISTANCE_RANGES_OHM,
    AutoRangeMode,
    Function,
    Integration,
    KeysightB2901A,
    LowTerminal,
    Measurement,
    MeasurementRanging,
    OffMode,
    OutputSettings,
    Ranging,
    ResistanceMode,
    ResistanceSettings,
    Source,
    Sweep,
    integration_commands,
    measurement_ranging_commands,
    measurements,
    output_settings_commands,
    resistance_commands,
    source_commands,
    source_ranging_commands,
    sweep_commands,
)
from ee_instruments.scpi import ScpiError

RESOURCE = "TCPIP::smu::hislip0::INSTR"
# What set() sends after its commands.
CHECKED = ["*OPC?", "SYST:ERR?"]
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


def test_a_voltage_source_is_its_function_fixed_mode_limit_then_level() -> None:
    instrument, resource = smu()
    sent = sent_by(resource)
    instrument.set_source(
        source=Source(function=Function.VOLTAGE, level=-5.0, limit=0.01)
    )
    assert resource.written[sent:] == [
        ":SOUR:FUNC:MODE VOLTage",
        ":SOUR:VOLT:MODE FIXed",
        ":SENS:CURR:PROT 0.01",
        ":SOUR:VOLT -5.0",
        *CHECKED,
    ]


def test_a_current_source_is_limited_by_a_voltage() -> None:
    source = Source(function=Function.CURRENT, level=1e-3, limit=10.0)
    assert source_commands(source) == [
        ":SOUR:FUNC:MODE CURRent",
        ":SOUR:CURR:MODE FIXed",
        ":SENS:VOLT:PROT 10.0",
        ":SOUR:CURR 0.001",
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
    resource.answers[MEASURE] = "+1.000000E+00,+1.000000E-03,+1.000000E+03"
    sent = sent_by(resource)
    assert instrument.measure() == Measurement(
        voltage_v=1.0, current_a=1e-3, resistance_ohm=1e3
    )
    assert resource.written[sent:] == [*MEASUREMENT_SETUP, *CHECKED, MEASURE]


def test_measure_s_setup_is_v_i_and_r_in_the_mode_set() -> None:
    assert MEASUREMENT_SETUP == (
        ':SENS:FUNC "VOLT","CURR","RES"',
        ":FORM:ELEM:SENS VOLT,CURR,RES",
        ":FORM ASC",
    )


def test_a_value_the_smu_has_not_is_none() -> None:
    instrument, resource = smu()
    resource.answers[MEASURE] = f"+0.000000E+00,+0.000000E+00,{NOT_A_NUMBER}"
    assert instrument.measure() == Measurement(
        voltage_v=0.0, current_a=0.0, resistance_ohm=None
    )


@pytest.mark.parametrize("answer", ["", "1.0,2.0", "1.0,2.0,3.0,4.0", "1.0,x,3.0"])
def test_a_measurement_that_is_not_three_numbers_raises(answer: str) -> None:
    instrument, resource = smu()
    resource.answers[MEASURE] = answer
    with pytest.raises(ValueError, match=r":MEAS\? answered"):
        instrument.measure()


def test_measurements_are_grouped_by_point() -> None:
    answer = "0.0,0.0,9.91e37,1.0,1e-3,1e3,2.0,2e-3,1e3"
    assert measurements(answer, count=3) == [
        Measurement(voltage_v=0.0, current_a=0.0, resistance_ohm=None),
        Measurement(voltage_v=1.0, current_a=1e-3, resistance_ohm=1e3),
        Measurement(voltage_v=2.0, current_a=2e-3, resistance_ohm=1e3),
    ]


def test_sweep_commands_set_start_and_stop_before_points() -> None:
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=2.0, points=3, limit=0.1)
    assert sweep_commands(sweep) == [
        ":SOUR:FUNC:MODE VOLTage",
        ":SENS:CURR:PROT 0.1",
        ":SOUR:VOLT:MODE SWEep",
        ":SOUR:VOLT:STAR 0.0",
        ":SOUR:VOLT:STOP 2.0",
        ":SOUR:VOLT:POIN 3",
        ":TRIG:SOUR AINT",
        ":TRIG:COUN 3",
    ]


def test_a_current_sweep_is_limited_by_a_voltage() -> None:
    sweep = Sweep(
        function=Function.CURRENT, start=-1e-3, stop=1e-3, points=5, limit=5.0
    )
    assert sweep_commands(sweep)[:6] == [
        ":SOUR:FUNC:MODE CURRent",
        ":SENS:VOLT:PROT 5.0",
        ":SOUR:CURR:MODE SWEep",
        ":SOUR:CURR:STAR -0.001",
        ":SOUR:CURR:STOP 0.001",
        ":SOUR:CURR:POIN 5",
    ]


def test_sweep_sets_initiates_waits_then_fetches_each_point() -> None:
    instrument, resource = smu()
    resource.answers[FETCH] = "0.0,0.0,9.91e37,1.0,1e-3,1e3,2.0,2e-3,1e3"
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


def test_a_sweep_that_answers_too_few_points_raises() -> None:
    instrument, resource = smu()
    resource.answers[FETCH] = "0.0,0.0,0.0"
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=1.0, points=2, limit=0.1)
    with pytest.raises(ValueError, match=r":FETC:ARR\? answered") as raised:
        instrument.sweep(sweep=sweep)
    assert "not 3 for each of 2" in str(raised.value.__cause__)


def test_a_sweep_that_queues_an_error_raises_before_fetching() -> None:
    instrument, resource = smu()
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=1.0, points=2, limit=0.1)
    resource.refused.add(INITIATE)
    sent = sent_by(resource)
    with pytest.raises(ScpiError, match="sweep"):
        instrument.sweep(sweep=sweep)
    assert FETCH not in resource.written[sent:]


def test_a_sweep_not_done_in_time_raises_after_a_device_clear(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instrument, resource = smu()
    sweep = Sweep(function=Function.VOLTAGE, start=0.0, stop=1.0, points=2, limit=0.1)
    clears = resource.clears
    write = resource.write

    def unanswered_after_init(message: str) -> int:
        """The sweep never ends: nothing answers *OPC? once it starts."""
        if message == INITIATE:
            resource.silent.add("*OPC?")
        return write(message)

    monkeypatch.setattr(resource, "write", unanswered_after_init)
    with pytest.raises(TimeoutError):
        instrument.sweep(sweep=sweep, timeout_s=0.1)
    assert resource.clears > clears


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
