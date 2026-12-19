from collections import deque

import pytest
from fake_scpi import (
    FakeManager,
    FakeResource,
    like_a_function_generator,
)

from ee_instruments.hp_4263b import (
    COLLECT,
    HP4263B,
    LOAD_REFERENCE_MAX_OHM,
    TRIGGER_QUERY,
    TRIGGER_SETUP,
    CorrectionMethod,
    MeasurementTime,
    Mode,
    Reading,
    Settings,
    Standard,
    Status,
    check_load_reference,
    check_settings,
    parse_pair,
    parse_reading,
    settings_commands,
)
from ee_instruments.scpi import ScpiError

RESOURCE = "TCPIP::gateway::gpib0,17::INSTR"
# What set() sends after its commands.
CHECKED = ["*OPC?", "SYST:ERR?"]


def meter() -> tuple[HP4263B, FakeResource]:
    resource = FakeResource(
        idn="HEWLETT-PACKARD,4263B,0000J00000,01.06", echo=like_a_function_generator
    )
    return HP4263B(FakeManager(resource), RESOURCE).open(), resource


def sent(resource: FakeResource, start: int) -> list[str]:
    """What was written from `start`, without the checks set() adds."""
    return [w for w in resource.written[start:] if w not in CHECKED]


def test_settings_commands_auto_range() -> None:
    assert settings_commands(Settings(mode=Mode.CS_RS, frequency_hz=100.0)) == [
        "SENS:FIMP:RANG:AUTO ON",
        "CAL:CABL 0",
        "SENS:FUNC 'FIMPedance'",
        "CALC1:FORM CS",
        "CALC2:FORM REAL",
        "SOUR:FREQ 100.0",
        "SOUR:VOLT 1.0",
        "SENS:FIMP:APER 0.065",
    ]


def test_settings_commands_hold_the_range_last() -> None:
    commands = settings_commands(
        Settings(
            mode=Mode.Z_THETA,
            frequency_hz=10e3,
            level_v=0.5,
            range_ohm=1e3,
            measurement_time=MeasurementTime.LONG,
        )
    )
    assert commands == [
        "SENS:FIMP:RANG:AUTO ON",
        "CAL:CABL 0",
        "SENS:FUNC 'FIMPedance'",
        "CALC1:FORM MLINear",
        "CALC2:FORM PHASe",
        "SOUR:FREQ 10000.0",
        "SOUR:VOLT 0.5",
        "SENS:FIMP:APER 0.5",
        "SENS:FIMP:RANG:AUTO OFF",
        "SENS:FIMP:RANG 1000.0",
    ]


@pytest.mark.parametrize("mode", list(Mode))
def test_each_mode_puts_the_function_before_the_formats(mode: Mode) -> None:
    commands = settings_commands(Settings(mode=mode))
    assert commands[2].startswith("SENS:FUNC '")
    assert commands[3].startswith("CALC1:FORM ")
    assert commands[4].startswith("CALC2:FORM ")


def test_the_defaults_are_the_reset_state() -> None:
    assert Settings() == Settings(
        mode=Mode.CP_D,
        frequency_hz=1e3,
        level_v=1.0,
        range_ohm=None,
        measurement_time=MeasurementTime.MEDIUM,
        cable_length_m=0,
    )


@pytest.mark.parametrize(
    "settings",
    [
        Settings(cable_length_m=1, frequency_hz=100e3),
        Settings(cable_length_m=2, frequency_hz=20e3),
        Settings(cable_length_m=4, frequency_hz=1e3),
        Settings(frequency_hz=100.0, level_v=0.02),
        Settings(frequency_hz=120.0, level_v=1.0),
        Settings(frequency_hz=20e3, level_v=0.315, range_ohm=0.1),
        Settings(frequency_hz=100e3, level_v=0.255, range_ohm=10e3),
        Settings(frequency_hz=10e3, range_ohm=1e6),
    ],
)
def test_check_settings_takes(settings: Settings) -> None:
    check_settings(settings)


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        (Settings(frequency_hz=50.0), "frequency 50.0 Hz"),
        (Settings(frequency_hz=1001.0), "frequency 1001.0 Hz"),
        (Settings(level_v=0.015), "level 0.015 V not from"),
        (Settings(level_v=1.005), "level 1.005 V not from"),
        (Settings(level_v=0.0201), "not in 0.005 V steps"),
        (Settings(range_ohm=50.0), "range 50.0 ohm: one of"),
        (Settings(level_v=0.31, range_ohm=0.1), "at least 0.315 V"),
        (Settings(frequency_hz=100e3, range_ohm=100e3), "not available at"),
        (Settings(frequency_hz=100e3, range_ohm=1e6), "not available at"),
        (Settings(cable_length_m=3), "cable length 3 m: one of"),
        (Settings(cable_length_m=2, frequency_hz=100e3), "with a 2 m cable"),
        (Settings(cable_length_m=4, frequency_hz=10e3), "with a 4 m cable"),
    ],
)
def test_check_settings_refuses(settings: Settings, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        check_settings(settings)


def test_set_settings_sends_and_checks() -> None:
    instrument, resource = meter()
    start = len(resource.written)
    settings = Settings(mode=Mode.LS_Q, frequency_hz=100e3, level_v=0.1)
    instrument.set_settings(settings=settings)
    assert sent(resource, start) == settings_commands(settings)
    assert resource.written[-2:] == CHECKED


def test_set_settings_sends_nothing_it_refuses() -> None:
    instrument, resource = meter()
    start = len(resource.written)
    with pytest.raises(ValueError):
        instrument.set_settings(settings=Settings(frequency_hz=50.0))
    assert resource.written[start:] == []


def test_set_settings_raises_an_error_the_meter_queues() -> None:
    instrument, resource = meter()
    resource.refused.add("SOUR:FREQ")
    with pytest.raises(ScpiError, match="Undefined header"):
        instrument.set_settings(settings=Settings(frequency_hz=20e3))
    assert resource.errors == deque()


@pytest.mark.parametrize(
    "settings",
    [
        Settings(),
        Settings(
            mode=Mode.G_B,
            frequency_hz=120.0,
            level_v=0.5,
            range_ohm=0.1,
            measurement_time=MeasurementTime.SHORT,
            cable_length_m=2,
        ),
        *(Settings(mode=mode) for mode in Mode),
    ],
)
def test_settings_reads_what_was_set(settings: Settings) -> None:
    instrument, _ = meter()
    instrument.set_settings(settings=settings)
    assert instrument.settings() == settings


def test_settings_reads_the_meters_answers() -> None:
    instrument, resource = meter()
    resource.answers.update(
        {
            "SENS:FUNC?": '"FADM"',
            "CALC1:FORM?": "CP",
            "CALC2:FORM?": "D",
            "SOUR:FREQ?": "+1.00000E+03",
            "SOUR:VOLT?": "+1.00000E+00",
            "SENS:FIMP:RANG:AUTO?": "0",
            "SENS:FIMP:RANG?": "+1.00000E+05",
            "SENS:FIMP:APER?": "+6.50000E-02",
            "CAL:CABL?": "+1",
        }
    )
    assert instrument.settings() == Settings(range_ohm=100e3, cable_length_m=1)


def test_settings_refuses_a_mode_it_lacks() -> None:
    instrument, resource = meter()
    resource.answers.update(
        {"SENS:FUNC?": '"FIMP"', "CALC1:FORM?": "CP", "CALC2:FORM?": "D"}
    )
    with pytest.raises(ValueError, match="no mode"):
        instrument.settings()


def test_settings_refuses_an_unknown_measurement_time() -> None:
    instrument, resource = meter()
    instrument.set_settings(settings=Settings())
    resource.answers["SENS:FIMP:APER?"] = "+1.00000E-01"
    with pytest.raises(ValueError, match="SENS:FIMP:APER"):
        instrument.settings()


@pytest.mark.parametrize(
    ("answer", "reading"),
    [
        (
            "+0,+1.23456E-09,+2.50000E-03",
            Reading(status=Status.NORMAL, primary=1.23456e-9, secondary=2.5e-3),
        ),
        (
            "+1,+9.9E37,+9.9E37",
            Reading(status=Status.OVERLOAD, primary=9.9e37, secondary=9.9e37),
        ),
        (
            "2,+1.0E+00,-9.0E+01,+8,+8",
            Reading(status=Status.NO_CONTACT, primary=1.0, secondary=-90.0),
        ),
    ],
)
def test_parse_reading(answer: str, reading: Reading) -> None:
    assert parse_reading(answer) == reading


@pytest.mark.parametrize(
    "answer", ["+0,+1.0", "+0,+1.0,+2.0,+1", "+3,+1.0,+2.0", "+0.5,+1.0,+2.0", "x"]
)
def test_parse_reading_refuses(answer: str) -> None:
    with pytest.raises(ValueError):
        parse_reading(answer)


def test_measure_sets_up_the_bus_trigger_and_triggers() -> None:
    instrument, resource = meter()
    resource.answers[TRIGGER_QUERY] = "+0,+1.00000E-09,+1.00000E-03"
    start = len(resource.written)
    assert instrument.measure() == Reading(
        status=Status.NORMAL, primary=1e-9, secondary=1e-3
    )
    assert sent(resource, start) == [*TRIGGER_SETUP, TRIGGER_QUERY]


def test_measure_takes_each_reading_in_turn() -> None:
    instrument, resource = meter()
    resource.sequences[TRIGGER_QUERY] = deque(
        ["+0,+1.0E-09,+1.0E-03", "+1,+9.9E37,+9.9E37"]
    )
    assert instrument.measure().status is Status.NORMAL
    assert instrument.measure().status is Status.OVERLOAD


def test_measure_raises_for_an_answer_that_is_not_a_reading() -> None:
    instrument, resource = meter()
    resource.answers[TRIGGER_QUERY] = "+0,+1.0E-09"
    with pytest.raises(ValueError, match=r"\*TRG answered"):
        instrument.measure()


def test_measure_settles_when_no_reading_comes() -> None:
    instrument, resource = meter()
    clears = resource.clears
    with pytest.raises(TimeoutError):
        instrument.measure(timeout_s=1.0)
    assert resource.clears == clears + 1


def test_measure_raises_an_error_the_meter_queues() -> None:
    instrument, resource = meter()
    resource.refused.add("TRIG:SOUR")
    with pytest.raises(ScpiError):
        instrument.measure()
    assert TRIGGER_QUERY not in resource.written


@pytest.mark.parametrize("method", list(CorrectionMethod))
def test_correction_method_reads_what_was_set(method: CorrectionMethod) -> None:
    instrument, resource = meter()
    start = len(resource.written)
    instrument.set_correction_method(method=method)
    assert sent(resource, start) == [f"SENS:CORR:COLL:METH {method}"]
    assert instrument.correction_method() is method


def test_correction_method_reads_the_meters_answer() -> None:
    instrument, resource = meter()
    resource.answers["SENS:CORR:COLL:METH?"] = "REFL3"
    assert instrument.correction_method() is CorrectionMethod.OPEN_SHORT_LOAD


@pytest.mark.parametrize("on", [True, False])
def test_correction_reads_what_was_set(on: bool) -> None:
    instrument, resource = meter()
    start = len(resource.written)
    instrument.set_correction(on=on)
    assert sent(resource, start) == [f"SENS:CORR {'ON' if on else 'OFF'}"]
    assert instrument.correction() is on


def test_load_reference_sends_resistance_then_reactance() -> None:
    instrument, resource = meter()
    start = len(resource.written)
    instrument.set_load_reference(impedance_ohm=complex(100.0, -1e3))
    assert sent(resource, start) == ["SENS:CORR:CKIT:STAN3 100.0,-1000.0"]


def test_load_reference_reads_the_meters_answer() -> None:
    instrument, resource = meter()
    resource.answers["SENS:CORR:CKIT:STAN3?"] = "-5.00000E+01,-1.00000E+03"
    assert instrument.load_reference() == complex(-50.0, -1e3)


@pytest.mark.parametrize(
    "impedance_ohm",
    [0j, complex(LOAD_REFERENCE_MAX_OHM, -LOAD_REFERENCE_MAX_OHM), complex(1.0, 0)],
)
def test_check_load_reference_takes(impedance_ohm: complex) -> None:
    check_load_reference(impedance_ohm)


@pytest.mark.parametrize(
    ("impedance_ohm", "message"),
    [
        (complex(2e9, 0), "resistance 2000000000.0 ohm"),
        (complex(0, -2e9), "reactance -2000000000.0 ohm"),
    ],
)
def test_check_load_reference_refuses(impedance_ohm: complex, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        check_load_reference(impedance_ohm)


def test_set_load_reference_sends_nothing_it_refuses() -> None:
    instrument, resource = meter()
    start = len(resource.written)
    with pytest.raises(ValueError):
        instrument.set_load_reference(impedance_ohm=complex(2e9, 0))
    assert resource.written[start:] == []


@pytest.mark.parametrize("standard", list(Standard))
def test_collect_measures_the_standard_and_waits(standard: Standard) -> None:
    instrument, resource = meter()
    start = len(resource.written)
    instrument.collect(standard=standard)
    assert resource.written[start:] == [f"{COLLECT} {standard}", *CHECKED]


def test_collect_raises_an_error_the_meter_queues() -> None:
    instrument, resource = meter()
    resource.refused.add(COLLECT)
    with pytest.raises(ScpiError, match="SENS:CORR:COLL STAN1 refused"):
        instrument.collect(standard=Standard.OPEN)


def test_collect_settles_when_it_is_not_done() -> None:
    instrument, resource = meter()
    # The standard is never measured: nothing answers *OPC?.
    resource.silent.add("*OPC?")
    clears = resource.clears
    with pytest.raises(TimeoutError):
        instrument.collect(standard=Standard.SHORT, timeout_s=1.0)
    assert resource.clears == clears + 1


def test_correction_data_reads_the_standards_numbers() -> None:
    instrument, resource = meter()
    resource.answers["SENS:CORR:DATA? STAN2"] = "+1.50000E-03,+2.00000E-04"
    assert instrument.correction_data(standard=Standard.SHORT) == complex(1.5e-3, 2e-4)


def test_correction_data_refuses_an_answer_that_is_not_two_numbers() -> None:
    instrument, resource = meter()
    resource.answers["SENS:CORR:DATA? STAN1"] = "+1.0E+00"
    with pytest.raises(ValueError, match=r"SENS:CORR:DATA\? STAN1 answered"):
        instrument.correction_data(standard=Standard.OPEN)


@pytest.mark.parametrize("answer", ["1", "1,2,3", "x,1"])
def test_parse_pair_refuses(answer: str) -> None:
    with pytest.raises(ValueError):
        parse_pair(answer)
