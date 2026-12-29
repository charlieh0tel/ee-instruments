from collections import deque
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import pyvisa
from fake_scpi import (
    FakeManager,
    FakeResource,
    like_a_function_generator,
)

from ee_instruments import hp_4263b
from ee_instruments.calibration import CalibrationMismatch
from ee_instruments.hp_4263b import (
    COLLECT,
    EEPROM_ADDRESS,
    EEPROM_BYTES,
    EEPROM_SERIAL,
    EEPROM_STEP_PER_WORD,
    HP4263B,
    LOAD_REFERENCE_MAX_OHM,
    SETTINGS_FIELDS,
    STANDARD_PROMPTS,
    TRIGGER_INTERNAL,
    TRIGGER_QUERY,
    TRIGGER_SETUP,
    CorrectionMethod,
    MeasurementTime,
    Mode,
    Reading,
    SavedCorrection,
    Settings,
    SettingsChange,
    Standard,
    Status,
    check_load_reference,
    check_settings,
    frequencies_hz,
    max_frequency_hz_at,
    option_code,
    option_fields,
    parse_options,
    parse_order,
    parse_pair,
    parse_range,
    parse_reading,
    settings_commands,
)
from ee_instruments.scpi import ScpiError, SettingsMismatch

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


def test_open_clears_with_no_serial_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    def polled(resource: FakeResource) -> int:
        raise AssertionError("open() polled")

    monkeypatch.setattr(FakeResource, "read_stb", polled)
    _, resource = meter()
    assert resource.clears == 1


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


def test_settings_commands_of_the_settings_changed() -> None:
    settings = Settings(mode=Mode.R_X, frequency_hz=100e3, cable_length_m=1)
    assert settings_commands(settings, changed=("frequency_hz", "cable_length_m")) == [
        "CAL:CABL 1",
        "SOUR:FREQ 100000.0",
    ]


def test_settings_commands_refuses_a_name_not_a_setting() -> None:
    with pytest.raises(ValueError, match=r"not settings: \['cable'\]"):
        settings_commands(Settings(), changed=("cable",))


def test_settings_change_names_the_settings() -> None:
    assert SettingsChange.__annotations__.keys() == SETTINGS_FIELDS


def test_change_settings_leaves_the_others() -> None:
    instrument, resource = meter()
    instrument.set_settings(settings=Settings(range_ohm=10.0, frequency_hz=100e3))
    start = len(resource.written)
    instrument.change_settings(cable_length_m=1, level_v=0.5)
    assert [c for c in sent(resource, start) if "?" not in c] == [
        "CAL:CABL 1",
        "SOUR:VOLT 0.5",
    ]
    assert instrument.settings() == Settings(
        range_ohm=10.0, frequency_hz=100e3, cable_length_m=1, level_v=0.5
    )


def test_change_settings_sets_nothing_it_refuses_with_the_meters() -> None:
    instrument, resource = meter()
    instrument.set_settings(settings=Settings(frequency_hz=100e3))
    start = len(resource.written)
    with pytest.raises(ValueError, match="with a 2 m cable"):
        instrument.change_settings(cable_length_m=2)
    assert not [c for c in resource.written[start:] if "?" not in c]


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


def test_measure_sets_up_the_bus_trigger_triggers_and_leaves_it_internal() -> None:
    instrument, resource = meter()
    resource.answers[TRIGGER_QUERY] = "+0,+1.00000E-09,+1.00000E-03"
    start = len(resource.written)
    assert instrument.measure() == Reading(
        status=Status.NORMAL, primary=1e-9, secondary=1e-3
    )
    assert sent(resource, start) == [*TRIGGER_SETUP, TRIGGER_QUERY, TRIGGER_INTERNAL]


def test_measure_takes_each_reading_in_turn() -> None:
    instrument, resource = meter()
    resource.sequences[TRIGGER_QUERY] = deque(
        ["+0,+1.0E-09,+1.0E-03", "+1,+9.9E37,+9.9E37"]
    )
    start = len(resource.written)
    assert instrument.measure().status is Status.NORMAL
    assert instrument.measure().status is Status.OVERLOAD
    assert sent(resource, start) == 2 * [
        *TRIGGER_SETUP,
        TRIGGER_QUERY,
        TRIGGER_INTERNAL,
    ]


def test_measure_raises_for_an_answer_that_is_not_a_reading() -> None:
    instrument, resource = meter()
    resource.answers[TRIGGER_QUERY] = "+0,+1.0E-09"
    with pytest.raises(ValueError, match=r"\*TRG answered"):
        instrument.measure()
    assert sent(resource, 0)[-1] == TRIGGER_INTERNAL


def test_measure_settles_when_no_reading_comes() -> None:
    instrument, resource = meter()
    clears = resource.clears
    start = len(resource.written)
    with pytest.raises(TimeoutError):
        instrument.measure(timeout_s=1.0)
    assert resource.clears == clears + 1
    assert sent(resource, start) == [*TRIGGER_SETUP, TRIGGER_QUERY, TRIGGER_INTERNAL]


def test_measure_raises_an_error_the_meter_queues() -> None:
    instrument, resource = meter()
    resource.refused.add("INIT:CONT")
    start = len(resource.written)
    with pytest.raises(ScpiError):
        instrument.measure()
    assert sent(resource, start) == [*TRIGGER_SETUP, TRIGGER_INTERNAL]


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


WHEN = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
# The meter's data for each standard, at whatever frequency.
DATA = {
    "SENS:CORR:DATA? STAN1": "+1.00000E-12,+3.50000E-11",
    "SENS:CORR:DATA? STAN2": "+2.00000E-04,+2.00000E-03",
    "SENS:CORR:DATA? STAN3": "+1.25150E+01,+2.50000E-03",
}


def test_read_open_short_sets_the_frequency_back_when_data_is_not_read() -> None:
    instrument, resource = meter()
    instrument.set_settings(settings=Settings())
    resource.answers["SENS:CORR:DATA? STAN1"] = "+1.0E-12,+3.5E-11"
    resource.sequences["SENS:CORR:DATA? STAN2"] = deque(["+2.0E-04,+2.0E-03", "none"])
    with pytest.raises(ValueError, match="STAN2 answered 'none'"):
        instrument.read_open_short(frequencies_hz=[100.0, 10e3, 100e3])
    commands = [w for w in resource.written if w.startswith("SOUR:FREQ ")]
    assert commands[-3:] == ["SOUR:FREQ 100.0", "SOUR:FREQ 10000.0", "SOUR:FREQ 1000.0"]
    assert instrument.settings().frequency_hz == 1e3


def test_read_open_short_ends_at_the_frequency_given_when_one_is_refused() -> None:
    instrument, resource = meter()
    instrument.set_settings(settings=Settings())
    resource.answers.update(DATA)
    resource.refused.add("SOUR:FREQ 100000.0")
    with pytest.raises(ScpiError):
        instrument.read_open_short(frequencies_hz=[100.0, 100e3], end_hz=120.0)
    assert resource.written[-3:] == ["SOUR:FREQ 120.0", *CHECKED]


def calibrating_meter(options: str = "001,002") -> tuple[HP4263B, FakeResource]:
    instrument, resource = meter()
    instrument.set_settings(settings=Settings())
    resource.answers.update({"*OPT?": options, **DATA})
    return instrument, resource


@pytest.mark.parametrize(
    ("options", "cable_length_m", "frequencies"),
    [
        (("001", "002"), 0, [100.0, 120.0, 1e3, 10e3, 20e3, 100e3]),
        (("001",), 0, [100.0, 120.0, 1e3, 10e3, 100e3]),
        ((), 2, [100.0, 120.0, 1e3, 10e3]),
        (("002",), 2, [100.0, 120.0, 1e3, 10e3, 20e3]),
        (("002",), 4, [100.0, 120.0, 1e3]),
    ],
)
def test_frequencies_hz(
    options: tuple[str, ...], cable_length_m: int, frequencies: list[float]
) -> None:
    assert frequencies_hz(options, cable_length_m) == frequencies


@pytest.mark.parametrize(
    ("cable_length_m", "frequency_hz"), [(0, 100e3), (1, 100e3), (2, 20e3), (4, 1e3)]
)
def test_max_frequency_hz_at(cable_length_m: int, frequency_hz: float) -> None:
    assert max_frequency_hz_at(cable_length_m) == frequency_hz


@pytest.mark.parametrize("cable_length_m", [-1, 3, 5])
def test_max_frequency_hz_at_refuses_a_cable_length_the_meter_lacks(
    cable_length_m: int,
) -> None:
    with pytest.raises(ValueError, match=f"cable length {cable_length_m} m: one of"):
        max_frequency_hz_at(cable_length_m)


@pytest.mark.parametrize(
    ("answer", "options"), [("001,002", ("001", "002")), ("0", ()), ("002\n", ("002",))]
)
def test_parse_options(answer: str, options: tuple[str, ...]) -> None:
    assert parse_options(answer) == options


def test_calibrate_open_short_prompts_collects_and_reads_every_frequency() -> None:
    instrument, resource = calibrating_meter()
    prompts: list[str] = []
    start = len(resource.written)
    saved = instrument.calibrate(
        method=CorrectionMethod.OPEN_SHORT,
        prompt=prompts.append,
        when=WHEN,
        fixture="0001",
    )
    assert prompts == ["open the fixture", "short the fixture"]
    commands = sent(resource, start)
    assert commands.index("SENS:CORR:COLL STAN1") < commands.index(
        "SENS:CORR:COLL STAN2"
    )
    assert "SENS:CORR:COLL STAN3" not in commands
    assert list(saved.open) == [100.0, 120.0, 1e3, 10e3, 20e3, 100e3]
    assert saved.open[1e3] == complex(1e-12, 3.5e-11)
    assert saved.short[100e3] == complex(2e-4, 2e-3)
    assert saved.load == {}
    assert saved.load_reference_ohm is None
    assert saved.fixture == "0001"
    assert saved.options == ("001", "002")
    assert saved.when == WHEN
    settings = [command for command in commands if "?" not in command]
    assert settings[-1] == "SENS:CORR:COLL:METH REFL2"
    assert instrument.settings().frequency_hz == 1e3


def test_calibrate_load_at_each_frequency_ends_at_the_last() -> None:
    instrument, resource = calibrating_meter()
    prompts: list[str] = []
    start = len(resource.written)
    saved = instrument.calibrate(
        method=CorrectionMethod.OPEN_SHORT_LOAD,
        prompt=prompts.append,
        when=WHEN,
        load_reference_ohm=complex(12.5, 0),
        load_frequencies_hz=[100e3, 1e3],
    )
    assert prompts[-1] == "put the LOAD standard on the fixture"
    commands = sent(resource, start)
    load = commands.index("SENS:CORR:CKIT:STAN3 12.5,0.0")
    assert commands[load + 1 : load + 7] == [
        "SOUR:FREQ 100000.0",
        "SENS:CORR:COLL STAN3",
        "SENS:CORR:DATA? STAN3",
        "SOUR:FREQ 1000.0",
        "SENS:CORR:COLL STAN3",
        "SENS:CORR:DATA? STAN3",
    ]
    assert list(saved.load) == [100e3, 1e3]
    assert saved.load_reference_ohm == complex(12.5, 0)
    settings = [command for command in commands if "?" not in command]
    assert settings[-2:] == ["SOUR:FREQ 1000.0", "SENS:CORR:COLL:METH REFL3"]


class Gone(Exception):
    """The operator left."""


@pytest.mark.parametrize("error", [Gone, KeyboardInterrupt, EOFError])
def test_a_calibration_not_finished_leaves_correction_off(
    error: type[BaseException],
) -> None:
    instrument, resource = calibrating_meter()
    instrument.set_correction(on=True)

    def prompt(message: str) -> None:
        if message == "short the fixture":
            raise error

    with pytest.raises(error):
        instrument.calibrate(
            method=CorrectionMethod.OPEN_SHORT, prompt=prompt, when=WHEN
        )
    commands = [w for w in resource.written if "?" not in w]
    assert commands[-2:] == ["SENS:CORR:COLL STAN1", "SENS:CORR OFF"]
    assert instrument.correction() is False


def test_a_standard_refused_leaves_correction_off() -> None:
    instrument, resource = calibrating_meter()
    instrument.set_correction(on=True)
    resource.refused.add("SENS:CORR:COLL STAN2")
    with pytest.raises(ScpiError, match="STAN2 refused"):
        instrument.calibrate(
            method=CorrectionMethod.OPEN_SHORT, prompt=lambda message: None, when=WHEN
        )
    assert instrument.correction() is False


def test_a_calibration_stopped_before_a_standard_leaves_correction_as_it_was() -> None:
    instrument, resource = calibrating_meter()
    instrument.set_correction(on=True)

    def prompt(message: str) -> None:
        raise Gone

    with pytest.raises(Gone):
        instrument.calibrate(
            method=CorrectionMethod.OPEN_SHORT, prompt=prompt, when=WHEN
        )
    assert "SENS:CORR:COLL STAN1" not in resource.written
    assert instrument.correction() is True


@pytest.mark.parametrize("letters", ["los", "sol", "lso"])
def test_calibrate_takes_the_standards_in_order(letters: str) -> None:
    instrument, resource = calibrating_meter()
    prompts: list[str] = []
    start = len(resource.written)
    order = parse_order(letters)
    saved = instrument.calibrate(
        method=CorrectionMethod.OPEN_SHORT_LOAD,
        prompt=prompts.append,
        when=WHEN,
        load_reference_ohm=complex(12.5177, 0),
        load_frequencies_hz=[1e3],
        order=order,
    )
    assert prompts == [STANDARD_PROMPTS[standard] for standard in order]
    collected = [
        command
        for command in sent(resource, start)
        if command.startswith(f"{COLLECT} ")
    ]
    assert collected == [f"{COLLECT} {standard}" for standard in order]
    assert list(saved.load) == [1e3]


@pytest.mark.parametrize(
    ("method", "letters"),
    [
        (CorrectionMethod.OPEN_SHORT_LOAD, "os"),
        (CorrectionMethod.OPEN_SHORT_LOAD, "osll"),
        (CorrectionMethod.OPEN_SHORT, "osl"),
        (CorrectionMethod.OPEN_SHORT, "oo"),
    ],
)
def test_calibrate_refuses_an_order_of_other_standards(
    method: CorrectionMethod, letters: str
) -> None:
    instrument, resource = calibrating_meter()
    load = method is CorrectionMethod.OPEN_SHORT_LOAD
    start = len(resource.written)
    with pytest.raises(ValueError, match="once"):
        instrument.calibrate(
            method=method,
            prompt=lambda message: None,
            when=WHEN,
            load_reference_ohm=12.5 + 0j if load else None,
            load_frequencies_hz=[1e3] if load else (),
            order=parse_order(letters),
        )
    assert resource.written[start:] == []


@pytest.mark.parametrize(
    ("text", "order"),
    [
        ("los", (Standard.LOAD, Standard.OPEN, Standard.SHORT)),
        ("SO", (Standard.SHORT, Standard.OPEN)),
    ],
)
def test_parse_order(text: str, order: tuple[Standard, ...]) -> None:
    assert parse_order(text) == order


@pytest.mark.parametrize(
    ("text", "range_ohm"), [("auto", None), ("AUTO", None), ("1k", 1e3)]
)
def test_parse_range(text: str, range_ohm: float | None) -> None:
    assert parse_range(text) == range_ohm


def test_parse_order_refuses_another_letter() -> None:
    with pytest.raises(ValueError, match="letters of osl"):
        parse_order("oxs")


def test_cli_calibrate_in_order(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    out = tmp_path / "correction.json"
    run(
        monkeypatch,
        "calibrate",
        str(out),
        "--load",
        "12.5177",
        "--order",
        "los",
        stdin="\n\n\n",
    )
    assert capsys.readouterr().err.startswith(STANDARD_PROMPTS[Standard.LOAD])


@pytest.mark.parametrize(
    ("method", "reference", "frequencies", "message"),
    [
        (CorrectionMethod.OPEN_SHORT, 12.5 + 0j, (), "given for OPEN/SHORT"),
        (CorrectionMethod.OPEN_SHORT, None, (1e3,), "given for OPEN/SHORT"),
        (CorrectionMethod.OPEN_SHORT_LOAD, None, (1e3,), "needs a LOAD"),
        (CorrectionMethod.OPEN_SHORT_LOAD, 12.5 + 0j, (), "needs a LOAD"),
        (CorrectionMethod.OPEN_SHORT_LOAD, 2e9 + 0j, (1e3,), "magnitude at most"),
        (CorrectionMethod.OPEN_SHORT_LOAD, 12.5 + 0j, (50.0,), "LOAD frequency 50.0"),
        (
            CorrectionMethod.OPEN_SHORT_LOAD,
            12.5 + 0j,
            (1e3, 10e3, 1e3),
            "one given twice",
        ),
    ],
)
def test_calibrate_refuses_before_sending(
    method: CorrectionMethod,
    reference: complex | None,
    frequencies: tuple[float, ...],
    message: str,
) -> None:
    instrument, resource = calibrating_meter()
    start = len(resource.written)
    with pytest.raises(ValueError, match=message):
        instrument.calibrate(
            method=method,
            prompt=lambda message: None,
            when=WHEN,
            load_reference_ohm=reference,
            load_frequencies_hz=frequencies,
        )
    assert [w for w in resource.written[start:] if not w.endswith("?")] == []


def test_calibrate_refuses_20_khz_without_option_002() -> None:
    instrument, _ = calibrating_meter(options="001")
    with pytest.raises(ValueError, match="LOAD frequency 20000.0"):
        instrument.calibrate(
            method=CorrectionMethod.OPEN_SHORT_LOAD,
            prompt=lambda message: None,
            when=WHEN,
            load_reference_ohm=12.5 + 0j,
            load_frequencies_hz=[20e3],
        )


def saved_correction() -> SavedCorrection:
    return SavedCorrection(
        identity="HEWLETT-PACKARD,4263B,0000J00000,01.06",
        options=("001", "002"),
        when=WHEN,
        fixture="0001",
        method=CorrectionMethod.OPEN_SHORT_LOAD,
        cable_length_m=0,
        level_v=1.0,
        open={100.0: complex(-8e-10, 1.9e-9), 1e3: complex(8e-12, 2e-10)},
        short={100.0: complex(3e-5, 1.6e-4), 1e3: complex(1e-4, 1.3e-3)},
        load_reference_ohm=complex(12.5, 0),
        load={1e3: complex(12.515, 2.5e-3)},
    )


def test_a_correction_file_reads_back() -> None:
    saved = saved_correction()
    assert SavedCorrection.parse(saved.json()) == saved


def test_an_open_short_correction_file_reads_back() -> None:
    saved = SavedCorrection(
        **{
            **saved_correction().__dict__,
            "method": CorrectionMethod.OPEN_SHORT,
            "load_reference_ohm": None,
            "load": {},
            "fixture": None,
        }
    )
    assert SavedCorrection.parse(saved.json()) == saved


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (('"method": "OPEN_SHORT_LOAD"', '"method": "THRU"'), "method"),
        (('"1000.0": [', '"1kHz": ['), "not a frequency"),
        (('"cable_length_m": 0', '"cable_length_m": "0"'), "cable_length_m"),
        (('"format": "ee-instruments 4263B', '"format": "other'), "format"),
    ],
)
def test_a_correction_file_is_checked(change: tuple[str, str], message: str) -> None:
    text = saved_correction().json()
    assert change[0] in text
    with pytest.raises(ValueError, match=message):
        SavedCorrection.parse(text.replace(change[0], change[1], 1))


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"load": {}}, "OPEN_SHORT_LOAD without LOAD data"),
        ({"load_reference_ohm": None}, "OPEN_SHORT_LOAD without a LOAD reference"),
        ({"method": CorrectionMethod.OPEN_SHORT}, "OPEN_SHORT with a LOAD reference"),
        (
            {"method": CorrectionMethod.OPEN_SHORT, "load_reference_ohm": None},
            "OPEN_SHORT with LOAD data",
        ),
    ],
)
def test_a_correction_whose_method_and_load_do_not_agree_is_refused(
    changes: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        replace(saved_correction(), **changes)


@pytest.mark.parametrize(
    "change",
    [
        ('"load": {\n  "1000.0": [\n   12.515,\n   0.0025\n  ]\n }', '"load": {}'),
        ('"load_reference_ohm": [\n  12.5,\n  0.0\n ]', '"load_reference_ohm": null'),
    ],
)
def test_a_file_of_open_short_load_without_its_load_is_no_correction_file(
    change: tuple[str, str],
) -> None:
    text = saved_correction().json()
    assert change[0] in text
    with pytest.raises(ValueError, match="OPEN_SHORT_LOAD without"):
        SavedCorrection.parse(text.replace(*change))


# A correction taken on the bench: fixture 0001, OPEN/SHORT/LOAD, LOAD
# last at 1 kHz, cable length 1 m, Options 001 and 002.
RECORD = (
    Path(__file__).parents[1]
    / "cal_backups"
    / "4263B_SNSG40101818_20261219_fixture0001_correction.json"
)


def record() -> SavedCorrection:
    return SavedCorrection.parse(RECORD.read_text(encoding="ascii"))


def frequency_answer(frequency_hz: float) -> str:
    """`SOUR:FREQ?`'s answer, as the fake gives it, once set."""
    return like_a_function_generator("SOUR:FREQ", repr(frequency_hz))


def pair_answer(impedance: complex) -> str:
    """`CORRection:DATA?`'s answer, as the meter gives it."""
    return f"{impedance.real:+.5E},{impedance.imag:+.5E}"


def data_answers(points: Mapping[float, complex]) -> dict[str, str]:
    return {frequency_answer(f): pair_answer(z) for f, z in points.items()}


def holding(
    saved: SavedCorrection, *, frequency_hz: float = 1e3, method: str = "REFL3"
) -> tuple[HP4263B, FakeResource]:
    """A meter holding `saved`'s correction, at `frequency_hz` and `method`."""
    resource = FakeResource(idn=saved.identity, echo=like_a_function_generator)
    instrument = HP4263B(FakeManager(resource), RESOURCE).open()
    resource.answers.update(
        {
            "*OPT?": ",".join(saved.options),
            "CAL:CABL?": f"+{saved.cable_length_m}",
            "SOUR:FREQ?": frequency_answer(frequency_hz),
            "SENS:CORR:COLL:METH?": method,
        }
    )
    resource.depends.update(
        {
            "SENS:CORR:DATA? STAN1": ("SOUR:FREQ?", data_answers(saved.open)),
            "SENS:CORR:DATA? STAN2": ("SOUR:FREQ?", data_answers(saved.short)),
        }
    )
    if saved.load:
        last = list(saved.load.values())[-1]
        resource.answers["SENS:CORR:DATA? STAN3"] = pair_answer(last)
    return instrument, resource


def test_restore_correction_checks_the_data_and_turns_it_on() -> None:
    saved = record()
    instrument, resource = holding(saved)
    start = len(resource.written)
    method = instrument.restore_correction(saved=saved, fixture="0001")
    assert method is CorrectionMethod.OPEN_SHORT_LOAD
    commands = [c for c in sent(resource, start) if "?" not in c]
    assert commands == [
        "CAL:CABL 1",
        *(f"SOUR:FREQ {f!r}" for f in saved.open),
        "SOUR:FREQ 1000.0",
        "SENS:CORR:CKIT:STAN3 678.496,0.0",
        "SENS:CORR:COLL:METH REFL3",
        "SENS:CORR ON",
    ]


def test_restore_correction_away_from_the_load_frequency_is_open_short() -> None:
    saved = record()
    instrument, resource = holding(saved, frequency_hz=100e3, method="REFL2")
    start = len(resource.written)
    method = instrument.restore_correction(saved=saved, fixture=None)
    assert method is CorrectionMethod.OPEN_SHORT
    commands = sent(resource, start)
    assert commands[-2:] == ["SENS:CORR:COLL:METH REFL2", "SENS:CORR ON"]
    assert [c for c in commands if "FREQ " in c][-1] == "SOUR:FREQ 100000.0"


def test_restore_correction_of_open_short_reads_no_load() -> None:
    saved = replace(
        record(),
        method=CorrectionMethod.OPEN_SHORT,
        load_reference_ohm=None,
        load={},
    )
    instrument, resource = holding(saved, method="REFL2")
    start = len(resource.written)
    instrument.restore_correction(saved=saved, fixture="0001")
    commands = sent(resource, start)
    assert "SENS:CORR:DATA? STAN3" not in commands
    assert not [c for c in commands if c.startswith("SENS:CORR:CKIT")]
    assert commands[-2:] == ["SENS:CORR:COLL:METH REFL2", "SENS:CORR ON"]


@pytest.mark.parametrize("fixture", ["0002", ""])
def test_restore_correction_refuses_another_fixture_before_sending(
    fixture: str,
) -> None:
    saved = record()
    instrument, resource = holding(saved)
    start = len(resource.written)
    with pytest.raises(CalibrationMismatch, match="fixture is '0001'"):
        instrument.restore_correction(saved=saved, fixture=fixture)
    assert resource.written[start:] == []


def test_restore_correction_refuses_a_file_without_a_fixture_asked_one() -> None:
    saved = replace(record(), fixture=None)
    instrument, _ = holding(saved)
    with pytest.raises(CalibrationMismatch, match="fixture is None"):
        instrument.restore_correction(saved=saved, fixture="0001")


def test_restore_correction_refuses_other_options_before_setting() -> None:
    saved = record()
    instrument, resource = holding(saved)
    resource.answers["*OPT?"] = "001,002"
    start = len(resource.written)
    with pytest.raises(
        CalibrationMismatch, match=r"options \('001', '002'\), the file's \('001',\)"
    ):
        instrument.restore_correction(saved=saved, fixture=None)
    assert not [c for c in resource.written[start:] if "?" not in c]


def test_restore_correction_sets_the_files_cable_length_first() -> None:
    saved = record()
    instrument, resource = holding(saved)
    resource.answers["CAL:CABL?"] = "+0"
    start = len(resource.written)
    instrument.restore_correction(saved=saved, fixture="0001")
    commands = [c for c in sent(resource, start) if "?" not in c]
    assert commands[0] == "CAL:CABL 1"
    assert commands[-1] == "SENS:CORR ON"
    assert resource.answers["CAL:CABL?"] == like_a_function_generator("CAL:CABL", "1")


def test_restore_correction_refuses_a_cable_length_the_meter_lacks() -> None:
    saved = replace(record(), cable_length_m=3)
    instrument, resource = holding(saved)
    start = len(resource.written)
    with pytest.raises(ValueError, match="cable length 3 m: one of"):
        instrument.restore_correction(saved=saved, fixture=None)
    assert resource.written[start:] == []


def test_restore_correction_ends_where_a_cable_length_moved_the_frequency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    low = (100.0, 120.0, 1e3)
    four_m = replace(
        record(),
        cable_length_m=4,
        open={f: z for f, z in record().open.items() if f in low},
        short={f: z for f, z in record().short.items() if f in low},
    )
    instrument, resource = holding(four_m, frequency_hz=100e3, method="REFL2")
    write = resource._write

    def moving(message: str) -> None:
        """CAL:CABL 4 moves 100 kHz to 1 kHz, as the meter does."""
        write(message)
        if message == "CAL:CABL 4":
            resource.answers["SOUR:FREQ?"] = frequency_answer(1e3)

    monkeypatch.setattr(resource, "_write", moving)
    start = len(resource.written)
    method = instrument.restore_correction(saved=four_m, fixture=None)
    assert method is CorrectionMethod.OPEN_SHORT_LOAD
    frequencies = [c for c in sent(resource, start) if c.startswith("SOUR:FREQ ")]
    assert frequencies == [*(f"SOUR:FREQ {f!r}" for f in low), "SOUR:FREQ 1000.0"]


def test_restore_correction_refuses_another_meter() -> None:
    saved = record()
    instrument, _ = holding(replace(saved, identity="HEWLETT-PACKARD,4263B,X,01.06"))
    with pytest.raises(CalibrationMismatch, match="identity"):
        instrument.restore_correction(saved=saved, fixture=None)


def test_restore_correction_refuses_other_data_and_sets_the_method_back() -> None:
    saved = record()
    instrument, resource = holding(saved, method="REFL3")
    _, answers = resource.depends["SENS:CORR:DATA? STAN2"]
    answers[frequency_answer(10e3)] = pair_answer(0j)
    resource.answers["SENS:CORR:DATA? STAN3"] = pair_answer(12.5 + 0j)
    start = len(resource.written)
    with pytest.raises(
        CalibrationMismatch, match=r"SHORT differs at 10000.0 Hz; LOAD is \(12.5\+0j\)"
    ) as raised:
        instrument.restore_correction(saved=saved, fixture=None)
    assert "OPEN" not in str(raised.value)
    commands = sent(resource, start)
    assert commands[-1] == "SENS:CORR:COLL:METH REFL3"
    assert "SENS:CORR ON" not in commands


def test_restore_correction_refuses_a_frequency_the_file_lacks() -> None:
    saved = record()
    instrument, _ = holding(saved)
    lacking = replace(saved, open={f: z for f, z in saved.open.items() if f != 120.0})
    with pytest.raises(CalibrationMismatch, match="OPEN differs at 120.0 Hz"):
        instrument.restore_correction(saved=lacking, fixture=None)


def run(
    monkeypatch: pytest.MonkeyPatch,
    *argv: str,
    stdin: str = "",
    sequences: dict[str, deque[str]] | None = None,
) -> tuple[FakeResource, list[str]]:
    """Run the command on a fake meter; the resource and what it was sent
    after open."""
    _, opened = meter()
    resource = FakeResource(idn=opened.idn, echo=like_a_function_generator)
    instrument = HP4263B(FakeManager(resource), RESOURCE).open()
    instrument.set_settings(settings=Settings())
    instrument.set_correction_method(method=CorrectionMethod.OPEN_SHORT)
    instrument.set_correction(on=False)
    instrument.set_load_reference(impedance_ohm=1 + 0j)
    resource.answers.update(
        {"*OPT?": "001", TRIGGER_QUERY: "+0,+1.5E-09,+2.0E-03", **DATA}
    )
    resource.sequences.update(sequences or {})
    before = len(resource.written)
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(stdin))
    assert hp_4263b.main(["--resource", RESOURCE, *argv]) == 0
    return resource, resource.written[before:]


def test_cli_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "status")
    lines = capsys.readouterr().out.splitlines()
    assert lines[1:] == [
        "options: 001",
        "correction: off, OPEN_SHORT, LOAD reference (1+0j) ohm",
    ]


def settings_sent(written: list[str]) -> list[str]:
    """What of `written` sets something: no query, no common command."""
    return [c for c in written if "?" not in c and not c.startswith("*")]


def test_cli_set_sends_only_the_settings_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, sent = run(monkeypatch, "set", "--mode", "LS_Q", "--frequency", "100k")
    assert settings_sent(sent) == [
        "SENS:FUNC 'FIMPedance'",
        "CALC1:FORM LS",
        "CALC2:FORM Q",
        "SOUR:FREQ 100000.0",
    ]


@pytest.mark.parametrize(
    ("argv", "commands"),
    [
        (["--cable", "1"], ["CAL:CABL 1"]),
        (["--range", "auto"], ["SENS:FIMP:RANG:AUTO ON"]),
        (
            ["--range", "1k", "--level", "0.5"],
            [
                "SENS:FIMP:RANG:AUTO ON",
                "SOUR:VOLT 0.5",
                "SENS:FIMP:RANG:AUTO OFF",
                "SENS:FIMP:RANG 1000.0",
            ],
        ),
        (["--time", "LONG"], ["SENS:FIMP:APER 0.5"]),
        ([], []),
    ],
)
def test_cli_set_leaves_the_others(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], commands: list[str]
) -> None:
    _, sent = run(monkeypatch, "set", *argv)
    assert settings_sent(sent) == commands


def test_cli_set_checks_the_settings_given_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError, match="at most 1000.0 Hz with a 4 m cable"):
        run(monkeypatch, "set", "--frequency", "100k", "--cable", "4")


def test_cli_measure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, sent = run(monkeypatch, "measure", "--count", "2")
    assert capsys.readouterr().out.splitlines() == ["NORMAL 1.5e-09 0.002"] * 2
    assert sent[-3:] == [TRIGGER_INTERNAL, *CHECKED]


def test_cli_correction(monkeypatch: pytest.MonkeyPatch) -> None:
    _, sent = run(monkeypatch, "correction", "on")
    assert "SENS:CORR ON" in sent


def test_cli_calibrate_writes_the_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "correction.json"
    run(
        monkeypatch,
        "--fixture",
        "0001",
        "calibrate",
        str(out),
        "--load",
        "12.5",
        stdin="\n\n\n",
    )
    saved = SavedCorrection.parse(out.read_text(encoding="ascii"))
    assert saved.fixture == "0001"
    assert list(saved.load) == [1e3]
    assert list(saved.open) == [100.0, 120.0, 1e3, 10e3, 100e3]


def test_cli_calibrate_stops_without_an_operator(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "correction.json"
    with pytest.raises(EOFError):
        run(monkeypatch, "calibrate", str(out))
    assert not out.exists()


def test_cli_calibrate_asks_for_no_standard_with_a_file_it_cannot_make(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "none" / "correction.json"
    with pytest.raises(FileNotFoundError):
        run(monkeypatch, "calibrate", str(out), stdin="\n\n")
    assert "the fixture" not in capsys.readouterr().err


def test_cli_calibrate_makes_the_file_before_the_first_standard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "correction.json"
    seen: list[bool] = []

    def ask(message: str) -> None:
        seen.append(out.exists())

    monkeypatch.setattr("ee_instruments.cli.ask", ask)
    run(monkeypatch, "calibrate", str(out))
    assert seen == [True, True]
    assert SavedCorrection.parse(out.read_text(encoding="ascii")).open


def test_cli_calibrate_takes_nothing_over_a_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "correction.json"
    out.write_text("kept", encoding="ascii")
    with pytest.raises(FileExistsError):
        run(monkeypatch, "calibrate", str(out), stdin="\n\n")
    assert out.read_text(encoding="ascii") == "kept"


def test_cli_calibrate_names_the_settings_fixture(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "correction.json"
    config = tmp_path / "instruments.toml"
    config.write_text('[hp_4263b]\nfixture = "0007"\n', encoding="ascii")
    run(monkeypatch, "--config", str(config), "calibrate", str(out), stdin="\n\n")
    assert SavedCorrection.parse(out.read_text(encoding="ascii")).fixture == "0007"


def run_holding(
    monkeypatch: pytest.MonkeyPatch, saved: SavedCorrection, *argv: str
) -> list[str]:
    """Run the command on a meter holding `saved`; what it was sent after
    open."""
    instrument, resource = holding(saved)
    instrument.close()
    resource.answers[TRIGGER_QUERY] = "+0,+6.78E+02,+1.0E-03"
    before = len(resource.written)
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_4263b.main(["--resource", RESOURCE, *argv]) == 0
    return resource.written[before:]


def test_cli_cal_restore(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sent = run_holding(
        monkeypatch, record(), "--fixture", "0001", "cal-restore", str(RECORD)
    )
    assert sent[-3:] == ["SENS:CORR ON", "*OPC?", "SYST:ERR?"]
    assert capsys.readouterr().out == (
        f"{RECORD}: correction of 2026-12-20T01:43:10+00:00, fixture 0001,"
        " cable length 1 m set, checked; OPEN_SHORT_LOAD, correction on\n"
    )


def settings_naming(tmp_path: Path, calibration: Path, fixture: str = "0001") -> Path:
    config = tmp_path / "instruments.toml"
    config.write_text(
        f'[hp_4263b]\ncalibration = "{calibration}"\nfixture = "{fixture}"\n',
        encoding="ascii",
    )
    return config


def test_cli_cal_restore_takes_the_settings_file_relative_to_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "fixture.json").write_text(record().json(), encoding="ascii")
    config = settings_naming(tmp_path, Path("fixture.json"))
    sent = run_holding(monkeypatch, record(), "--config", str(config), "cal-restore")
    assert "SENS:CORR ON" in sent


def test_cli_cal_restore_refuses_another_fixture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(
        CalibrationMismatch, match="not the meter's correction"
    ) as raised:
        run_holding(
            monkeypatch, record(), "--fixture", "0002", "cal-restore", str(RECORD)
        )
    assert "fixture is '0001', not '0002'" in str(raised.value.__cause__)


@pytest.mark.parametrize("argv", [[], ["--no-calibration"]])
def test_cli_cal_restore_needs_a_file(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    with pytest.raises(ValueError, match="no calibration file"):
        run_holding(monkeypatch, record(), *argv, "cal-restore")


def test_cli_cal_restore_refuses_a_file_not_a_correction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    other = tmp_path / "other.json"
    other.write_text("{}", encoding="ascii")
    with pytest.raises(ValueError, match="not a correction file"):
        run_holding(monkeypatch, record(), "cal-restore", str(other))


def test_cli_measure_restores_the_settings_file_first(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    config = settings_naming(tmp_path, RECORD)
    sent = run_holding(monkeypatch, record(), "--config", str(config), "measure")
    assert sent.index("SENS:CORR ON") < sent.index(TRIGGER_QUERY)
    captured = capsys.readouterr()
    assert captured.out == "NORMAL 678 0.001\n"
    assert captured.err.startswith(f"{RECORD}: correction of ")


def test_cli_correction_on_restores_the_settings_file(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    config = settings_naming(tmp_path, RECORD)
    sent = run_holding(
        monkeypatch, record(), "--config", str(config), "correction", "on"
    )
    assert sent.index("CAL:CABL 1") < sent.index("SENS:CORR ON")
    assert capsys.readouterr().out.startswith(f"{RECORD}: correction of ")


@pytest.mark.parametrize(("argv", "state"), [(["--no-calibration"], "on"), ([], "off")])
def test_cli_correction_without_restoring(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, argv: list[str], state: str
) -> None:
    config = settings_naming(tmp_path, RECORD)
    sent = run_holding(
        monkeypatch, record(), "--config", str(config), *argv, "correction", state
    )
    assert not [c for c in sent if c.startswith("CAL:CABL")]
    assert f"SENS:CORR {state.upper()}" in sent


def test_cli_set_refuses_a_cable_length_not_the_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = settings_naming(tmp_path, RECORD)
    instrument, resource = holding(record())
    instrument.set_settings(settings=Settings(cable_length_m=1))
    instrument.close()
    before = len(resource.written)
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(
        CalibrationMismatch, match="cable length 0 m: .* fixture 0001, is at 1 m"
    ):
        hp_4263b.main(
            ["--resource", RESOURCE, "--config", str(config), "set", "--cable", "0"]
        )
    assert settings_sent(resource.written[before:]) == []


@pytest.mark.parametrize(
    ("argv", "commands"),
    [
        (["set", "--cable", "1"], ["CAL:CABL 1"]),
        (["set", "--level", "0.5"], ["SOUR:VOLT 0.5"]),
        (["--no-calibration", "set", "--cable", "0"], ["CAL:CABL 0"]),
    ],
)
def test_cli_set_with_a_correction_file_named(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    argv: list[str],
    commands: list[str],
) -> None:
    config = settings_naming(tmp_path, RECORD)
    _, sent = run(monkeypatch, "--config", str(config), *argv)
    assert settings_sent(sent) == commands


def test_cli_measure_with_no_calibration_restores_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = settings_naming(tmp_path, tmp_path / "missing.json")
    sent = run_holding(
        monkeypatch, record(), "--config", str(config), "--no-calibration", "measure"
    )
    assert "SENS:CORR ON" not in sent
    assert TRIGGER_QUERY in sent


def test_cli_measure_refuses_a_missing_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = settings_naming(tmp_path, tmp_path / "missing.json")
    with pytest.raises(FileNotFoundError):
        run_holding(monkeypatch, record(), "--config", str(config), "measure")


def test_cli_measure_refuses_another_fixture_in_the_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = settings_naming(tmp_path, RECORD, fixture="0002")
    with pytest.raises(CalibrationMismatch):
        run_holding(monkeypatch, record(), "--config", str(config), "measure")


def test_read_eeprom_sets_the_address_and_reads_words_high_first() -> None:
    instrument, resource = meter()
    resource.sequences[":TEST:MEM:WORD?"] = deque(["+13362", "-1", "+16896"])
    start = len(resource.written)
    assert instrument.read_eeprom(words=range(2, 5)) == bytes.fromhex("3432ffff4200")
    assert sent(resource, start) == [
        f":TEST:MEM:ADDR {EEPROM_ADDRESS + 8}",
        *[":TEST:MEM:WORD?"] * 3,
    ]


@pytest.mark.parametrize(
    "words", [range(-1, 2), range(EEPROM_BYTES // 2 + 1), range(0, 4, 2)]
)
def test_read_eeprom_refuses_outside_the_eeprom(words: range) -> None:
    instrument, resource = meter()
    start = len(resource.written)
    with pytest.raises(ValueError, match="not within"):
        instrument.read_eeprom(words=words)
    assert resource.written[start:] == []


def test_read_eeprom_refuses_an_answer_that_is_not_a_number() -> None:
    instrument, resource = meter()
    resource.answers[":TEST:MEM:WORD?"] = "x"
    with pytest.raises(ValueError, match="TEST:MEM:WORD"):
        instrument.read_eeprom(words=range(1))


def test_cli_dump_eeprom(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    image = b"4263B\x00SG40101818" + b"\xff" * (EEPROM_BYTES - 16)
    words = [
        str(int.from_bytes(image[i : i + 2], "big", signed=True))
        for i in range(0, EEPROM_BYTES, 2)
    ]
    out = tmp_path / "eeprom.bin"
    run(
        monkeypatch,
        "dump-eeprom",
        str(out),
        sequences={":TEST:MEM:WORD?": deque([*words, words[-1]])},
    )
    assert out.read_bytes() == image
    assert "serial number field: SG40101818" in capsys.readouterr().out


def test_cli_set_refuses_a_frequency_the_files_cable_length_lacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    two_m = tmp_path / "two_m.json"
    two_m.write_text(replace(record(), cable_length_m=2).json(), encoding="ascii")
    config = settings_naming(tmp_path, two_m)
    resource = FakeResource(idn="", echo=like_a_function_generator)
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(
        CalibrationMismatch,
        match=r"frequency 100000.0 Hz: .* is at 2 m, which has at most 20000.0 Hz;"
        " give --no-calibration",
    ):
        hp_4263b.main(
            [
                "--resource",
                RESOURCE,
                "--config",
                str(config),
                "set",
                "--frequency",
                "100k",
            ]
        )
    assert settings_sent(resource.written) == []


@pytest.mark.parametrize(
    ("argv", "commands"),
    [
        (["set", "--frequency", "20k"], ["SOUR:FREQ 20000.0"]),
        (["--no-calibration", "set", "--frequency", "100k"], ["SOUR:FREQ 100000.0"]),
    ],
)
def test_cli_set_a_frequency_with_a_2_m_correction_file_named(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    argv: list[str],
    commands: list[str],
) -> None:
    two_m = tmp_path / "two_m.json"
    two_m.write_text(replace(record(), cable_length_m=2).json(), encoding="ascii")
    config = settings_naming(tmp_path, two_m)
    _, sent = run(monkeypatch, "--config", str(config), *argv)
    assert settings_sent(sent) == commands


# The 4263B's EEPROM dumped after Option 002 was enabled; Option 001 was
# enabled at the factory.
EEPROM_DUMP = RECORD.parent / "4263B_SNSG40101818_20261219_eeprom.bin"
DUMP_SERIAL = "SG40101818"
# A meter without options: its option fields, offsets 0x1E-0x2D.
NO_OPTIONS_FIELDS = b"000\0" + bytes(8) + b"000\0"


def unlocker_code(serial: str) -> bytes:
    """The option code as the unlocker script computes it, line for line."""
    sn = bytes(serial, "ascii")
    yhp = b"YHP Kobe-Instrument-Division HP4263A.   "
    result = [0] * 8
    for i, c in enumerate(sn):
        u1 = (c * i) % 0x28
        for j in range(len(result)):
            u2 = u1 % 0x28
            result[j] += yhp[u2]
            u1 += 1
    return bytes((x % 0x5F) + 0x20 for x in result)


def test_option_code_is_the_one_in_the_meters_eeprom() -> None:
    assert option_code(DUMP_SERIAL) == EEPROM_DUMP.read_bytes()[0x22:0x2A]


@pytest.mark.parametrize("serial", ["MY40106994", "SG40101818", "0000J00000", ""])
def test_option_code_is_the_unlockers(serial: str) -> None:
    code = option_code(serial)
    assert code == unlocker_code(serial)
    assert len(code) == 8
    assert all(0x20 <= c < 0x7F for c in code)


def test_option_fields_enabled_are_the_meters() -> None:
    image = EEPROM_DUMP.read_bytes()
    for option in ("001", "002"):
        offset, data = option_fields(option, enabled=True, serial=DUMP_SERIAL)
        assert image[offset : offset + len(data)] == data
    assert image[0x1E:0x2E] == b"001\0" + option_code(DUMP_SERIAL) + b"002\0"


def test_option_fields_disabled_are_a_meters_without_options() -> None:
    fields = dict(
        option_fields(option, enabled=False, serial=DUMP_SERIAL)
        for option in ("001", "002")
    )
    assert fields == {0x1E: NO_OPTIONS_FIELDS[:12], 0x2A: NO_OPTIONS_FIELDS[12:]}


def test_option_fields_refuses_another_option() -> None:
    with pytest.raises(ValueError, match="option '003'"):
        option_fields("003", enabled=True, serial=DUMP_SERIAL)


class FakeEeprom(FakeResource):
    """A 4263B whose memory test commands read and write `image`, the
    EEPROM, as the firmware does: word n, bytes 2n and 2n + 1, is at
    EEPROM_ADDRESS + EEPROM_STEP_PER_WORD n, and each read or write moves
    the address on a word.  A word whose offset is in `stuck` keeps its
    value."""

    def __init__(self, image: bytes, idn: str) -> None:
        super().__init__(idn=idn, echo=like_a_function_generator)
        self.image = bytearray(image)
        self.address = EEPROM_ADDRESS
        self.stuck: set[int] = set()

    def _offset(self) -> int:
        offset = (self.address - EEPROM_ADDRESS) // EEPROM_STEP_PER_WORD * 2
        self.address += EEPROM_STEP_PER_WORD
        return offset

    def _write(self, message: str) -> None:
        header, _, value = message.partition(" ")
        if header == ":TEST:MEM:ADDR":
            self.address = int(value)
        elif header == ":TEST:MEM:WORD":
            offset = self._offset()
            if offset not in self.stuck:
                word = int(value) & 0xFFFF
                self.image[offset : offset + 2] = word.to_bytes(2, "big")
        super()._write(message)

    def _answer(self, query: str) -> str:
        if query == ":TEST:MEM:WORD?":
            offset = self._offset()
            word = int.from_bytes(self.image[offset : offset + 2], "big", signed=True)
            return f"{word:+d}"
        return super()._answer(query)


def eeprom_meter(image: bytes) -> tuple[HP4263B, FakeEeprom]:
    resource = FakeEeprom(image, idn=f"HEWLETT-PACKARD,4263B,{DUMP_SERIAL},01.06")
    return HP4263B(FakeManager(resource), RESOURCE).open(), resource


def without_options() -> bytes:
    image = bytearray(EEPROM_DUMP.read_bytes())
    image[0x1E:0x2E] = NO_OPTIONS_FIELDS
    return bytes(image)


def word_address(offset: int) -> int:
    return EEPROM_ADDRESS + offset // 2 * EEPROM_STEP_PER_WORD


def test_enable_option_002_writes_only_the_word_that_changes() -> None:
    instrument, resource = eeprom_meter(without_options())
    start = len(resource.written)
    assert instrument.set_option(option="002", enabled=True) == [0x2C]
    assert sent(resource, start) == [
        "*IDN?",
        f":TEST:MEM:ADDR {word_address(6)}",
        *[":TEST:MEM:WORD?"] * 5,
        f":TEST:MEM:ADDR {word_address(0x2A)}",
        *[":TEST:MEM:WORD?"] * 2,
        f":TEST:MEM:ADDR {word_address(0x2A)}",
        *[":TEST:MEM:WORD?"] * 2,
        f":TEST:MEM:ADDR {word_address(0x2C)}",
        f":TEST:MEM:WORD {0x3200}",
        f":TEST:MEM:ADDR {word_address(0x2A)}",
        *[":TEST:MEM:WORD?"] * 2,
    ]
    assert resource.image[0x1E:0x2E] == NO_OPTIONS_FIELDS[:12] + b"002\0"


def test_enable_option_001_writes_the_flag_and_the_serial_numbers_code() -> None:
    instrument, resource = eeprom_meter(without_options())
    written = instrument.set_option(option="001", enabled=True)
    assert written == [0x20, 0x22, 0x24, 0x26, 0x28]
    assert resource.image[0x1E:0x2E] == (
        b"001\0" + option_code(DUMP_SERIAL) + NO_OPTIONS_FIELDS[12:]
    )


def test_enable_both_options_makes_the_meters_eeprom() -> None:
    instrument, resource = eeprom_meter(without_options())
    for option in ("001", "002"):
        instrument.set_option(option=option, enabled=True)
    assert resource.image == EEPROM_DUMP.read_bytes()


def test_disable_option_001_zeroes_the_code_and_leaves_option_002() -> None:
    instrument, resource = eeprom_meter(EEPROM_DUMP.read_bytes())
    assert instrument.set_option(option="001", enabled=False) == [
        0x20,
        0x22,
        0x24,
        0x26,
        0x28,
    ]
    assert resource.image[0x1E:0x2E] == NO_OPTIONS_FIELDS[:12] + b"002\0"
    assert resource.image[:0x1E] == EEPROM_DUMP.read_bytes()[:0x1E]
    assert resource.image[0x2E:] == EEPROM_DUMP.read_bytes()[0x2E:]


def test_disable_both_options_makes_a_meter_without_options() -> None:
    instrument, resource = eeprom_meter(EEPROM_DUMP.read_bytes())
    for option in ("001", "002"):
        instrument.set_option(option=option, enabled=False)
    assert resource.image == without_options()


def test_set_option_already_so_writes_nothing() -> None:
    instrument, resource = eeprom_meter(EEPROM_DUMP.read_bytes())
    start = len(resource.written)
    assert instrument.set_option(option="002", enabled=True) == []
    assert not [c for c in sent(resource, start) if c.startswith(":TEST:MEM:WORD ")]


def test_set_option_refuses_another_option_before_sending() -> None:
    instrument, resource = eeprom_meter(EEPROM_DUMP.read_bytes())
    start = len(resource.written)
    with pytest.raises(ValueError, match="option '003'"):
        instrument.set_option(option="003", enabled=True)
    assert resource.written[start:] == []


def no_word_written(resource: FakeResource, start: int) -> bool:
    return not [c for c in resource.written[start:] if c.startswith(":TEST:MEM:WORD ")]


def test_set_option_refuses_another_firmware_before_reading() -> None:
    resource = FakeEeprom(
        without_options(), idn=f"HEWLETT-PACKARD,4263B,{DUMP_SERIAL},01.07"
    )
    instrument = HP4263B(FakeManager(resource), RESOURCE).open()
    start = len(resource.written)
    with pytest.raises(ValueError, match="firmware 01.07: .* 01.06 only"):
        instrument.set_option(option="002", enabled=True)
    assert sent(resource, start) == ["*IDN?"]


def test_set_option_refuses_an_eeprom_of_another_serial_number() -> None:
    image = bytearray(without_options())
    image[EEPROM_SERIAL] = b"SG00000000"
    instrument, resource = eeprom_meter(bytes(image))
    start = len(resource.written)
    with pytest.raises(ValueError, match=f"holds b'SG00000000', not {DUMP_SERIAL}"):
        instrument.set_option(option="002", enabled=True)
    assert no_word_written(resource, start)


@pytest.mark.parametrize(("option", "offset"), [("001", 0x1E), ("002", 0x2A)])
def test_set_option_refuses_a_flag_that_is_not_one(option: str, offset: int) -> None:
    image = bytearray(without_options())
    image[offset : offset + 4] = b"\xff" * 4
    instrument, resource = eeprom_meter(bytes(image))
    start = len(resource.written)
    with pytest.raises(ValueError, match=f"Option {option} flag holds"):
        instrument.set_option(option=option, enabled=True)
    assert no_word_written(resource, start)


def test_write_eeprom_stops_at_an_address_refused() -> None:
    instrument, resource = eeprom_meter(without_options())
    resource.refused.add(":TEST:MEM:ADDR")
    start = len(resource.written)
    with pytest.raises(ScpiError):
        instrument.write_eeprom(offset=0x40, data=b"\xff\xfe")
    assert no_word_written(resource, start)


def test_write_eeprom_refuses_a_word_read_again_otherwise() -> None:
    instrument, resource = eeprom_meter(without_options())
    resource.stuck.add(0x24)
    with pytest.raises(
        SettingsMismatch, match="EEPROM word 0x0024: expected"
    ) as raised:
        instrument.set_option(option="001", enabled=True)
    assert len(raised.value.errors) == 1


def test_write_eeprom_sends_a_word_signed_as_the_meter_answers_it() -> None:
    instrument, resource = eeprom_meter(without_options())
    start = len(resource.written)
    assert instrument.write_eeprom(offset=0x40, data=b"\xff\xfe") == [0x40]
    assert ":TEST:MEM:WORD -2" in sent(resource, start)
    assert resource.image[0x40:0x42] == b"\xff\xfe"


@pytest.mark.parametrize(
    ("offset", "data"),
    [(0x1F, b"00"), (0x1E, b"000"), (-2, b"00"), (EEPROM_BYTES - 2, b"0000")],
)
def test_write_eeprom_refuses_other_than_whole_words_within(
    offset: int, data: bytes
) -> None:
    instrument, resource = eeprom_meter(without_options())
    start = len(resource.written)
    with pytest.raises(ValueError, match="not whole words within"):
        instrument.write_eeprom(offset=offset, data=data)
    assert resource.written[start:] == []


@pytest.mark.parametrize(
    ("verb", "image", "state", "fields"),
    [
        (
            "enable-option",
            without_options(),
            "enabled",
            NO_OPTIONS_FIELDS[:12] + b"002\0",
        ),
        (
            "disable-option",
            EEPROM_DUMP.read_bytes(),
            "disabled",
            EEPROM_DUMP.read_bytes()[0x1E:0x2A] + b"000\0",
        ),
    ],
)
def test_cli_option(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    verb: str,
    image: bytes,
    state: str,
    fields: bytes,
) -> None:
    instrument, resource = eeprom_meter(image)
    instrument.close()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_4263b.main(["--resource", RESOURCE, verb, "002"]) == 0
    assert resource.image[0x1E:0x2E] == fields
    assert capsys.readouterr().out == (
        f"Option 002 {state} in the EEPROM: 1 words written, all read again as"
        " written; power-cycle the meter for it to take effect\n"
    )
