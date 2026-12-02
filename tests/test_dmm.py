from collections.abc import Callable
from typing import Any, TypeVar

import pytest
from fake_scpi import FakeManager, FakeResource

from ee_instruments.dmm import (
    Dmm,
    Function,
    Terminals,
    TriggerSource,
    same_function,
)
from ee_instruments.hp_34401a import HP34401A, Statistics
from ee_instruments.keithley_2015 import (
    Distortion,
    DistortionUnit,
    Fundamental,
    Keithley2015,
)
from ee_instruments.scpi import ScpiError

RESOURCE = "TCPIP::gateway::gpib0,22::INSTR"

D = TypeVar("D", bound=Dmm)


def short_forms(header: str, value: str) -> str:
    """How a SCPI meter answers: a function in its short form, quoted."""
    if header == ":SENS:FUNC":
        mnemonics = value.strip("'").split(":")
        return (
            '"'
            + ":".join("".join(c for c in m if not c.islower()) for m in mnemonics)
            + '"'
        )
    return value


def opened(
    cls: type[D], echo: Callable[[str, str], str] = short_forms
) -> tuple[D, FakeResource]:
    resource = FakeResource(echo=echo)
    return cls(FakeManager(resource), RESOURCE).open(), resource


def meter(
    echo: Callable[[str, str], str] = short_forms,
) -> tuple[Dmm, FakeResource]:
    return opened(Dmm, echo)


@pytest.mark.parametrize(
    "function, header",
    [
        (Function.DC_VOLTS, "VOLT:DC"),
        (Function.AC_CURRENT, "CURR:AC"),
        (Function.FOUR_WIRE_RESISTANCE, "FRES"),
    ],
)
def test_a_functions_header_is_its_short_form(function: Function, header: str) -> None:
    assert function.header == header


def test_configure_sets_and_verifies_a_function_auto_ranged() -> None:
    dmm, resource = meter()
    dmm.configure(Function.DC_VOLTS, nplc=10)
    assert ":SENS:FUNC 'VOLTage:DC'" in resource.written
    assert ":SENS:VOLT:DC:RANG:AUTO ON" in resource.written
    assert ":SENS:VOLT:DC:NPLC 10" in resource.written
    assert resource.written[-3:] == [
        ":SENS:FUNC?",
        ":SENS:VOLT:DC:RANG:AUTO?",
        ":SENS:VOLT:DC:NPLC?",
    ]


def test_a_given_range() -> None:
    dmm, resource = meter()
    dmm.configure(Function.RESISTANCE, range_=1e3)
    assert ":SENS:RES:RANG 1000.0" in resource.written


@pytest.mark.parametrize("function", [Function.FREQUENCY, Function.PERIOD])
def test_frequency_and_period_have_no_range(function: Function) -> None:
    dmm, resource = meter()
    dmm.configure(function)
    assert not any(
        ":RANG" in w or ":NPLC" in w or ":APER" in w for w in resource.written
    )


def test_an_aperture() -> None:
    dmm, resource = meter()
    dmm.configure(Function.PERIOD, aperture_s=0.1)
    assert ":SENS:FUNC 'PERiod'" in resource.written
    assert ":SENS:PER:APER 0.1" in resource.written
    assert resource.written[-1] == ":SENS:PER:APER?"


@pytest.mark.parametrize(
    "function, settings, match",
    [
        (Function.FREQUENCY, {"range_": 10.0}, "no range"),
        (Function.PERIOD, {"nplc": 1.0}, "NPLC"),
        (Function.DC_VOLTS, {"aperture_s": 0.1}, "no aperture"),
    ],
)
def test_a_setting_the_function_lacks_raises_before_sending(
    function: Function, settings: dict[str, float], match: str
) -> None:
    dmm, resource = meter()
    sent = len(resource.written)
    with pytest.raises(ValueError, match=match):
        dmm.configure(function, **settings)
    assert len(resource.written) == sent


def test_a_function_that_did_not_take_raises() -> None:
    dmm, _ = meter(echo=lambda header, value: '"VOLT:AC"')
    with pytest.raises(ScpiError, match="function"):
        dmm.configure(Function.DC_VOLTS)


@pytest.mark.parametrize(
    "expected, answer, matches",
    [
        ("VOLTage:DC", '"VOLT"', True),
        ("CURRent:DC", '"CURR:DC"', True),
        ("VOLTage:AC", '"VOLT"', False),
        ("VOLTage:DC", '"VOLT:AC"', False),
    ],
)
def test_a_function_may_be_read_back_without_its_dc_node(
    expected: str, answer: str, matches: bool
) -> None:
    assert same_function(expected, answer) is matches


def test_a_reading() -> None:
    dmm, resource = meter()
    resource.answers[":READ?"] = "+1.23456E+00"
    assert dmm.read_value() == pytest.approx(1.23456)


def test_triggering_by_default() -> None:
    dmm, resource = meter()
    dmm.configure_trigger()
    for command in (
        ":TRIG:SOUR IMMediate",
        ":TRIG:COUN 1",
        ":SAMP:COUN 1",
        ":TRIG:DEL:AUTO ON",
    ):
        assert command in resource.written
    assert not any(w.startswith(":TRIG:DEL ") for w in resource.written)
    assert resource.written[-1] == ":TRIG:DEL:AUTO?"


def test_triggering_with_a_delay() -> None:
    dmm, resource = meter()
    dmm.configure_trigger(TriggerSource.BUS, delay_s=0.5, count=3, samples=4)
    for command in (
        ":TRIG:SOUR BUS",
        ":TRIG:COUN 3",
        ":SAMP:COUN 4",
        ":TRIG:DEL:AUTO OFF",
        ":TRIG:DEL 0.5",
    ):
        assert command in resource.written
    # The delay is set after auto delay is turned off.
    assert resource.written.index(":TRIG:DEL 0.5") > resource.written.index(
        ":TRIG:DEL:AUTO OFF"
    )


def test_a_trigger_source_read_back_in_its_short_form() -> None:
    dmm, _ = meter(
        echo=lambda header, value: "EXT" if header == ":TRIG:SOUR" else value
    )
    dmm.configure_trigger(TriggerSource.EXTERNAL)


def test_a_count_read_back_in_scientific_form() -> None:
    dmm, _ = meter(
        echo=lambda header, value: (
            f"{float(value):+.8E}" if header in (":TRIG:COUN", ":SAMP:COUN") else value
        )
    )
    dmm.configure_trigger(count=2, samples=3)


@pytest.mark.parametrize(
    "settings, match",
    [
        ({"count": 0}, "Trigger count"),
        ({"samples": 0}, "Sample count"),
        ({"delay_s": -1.0}, "Trigger delay"),
    ],
)
def test_a_trigger_setting_out_of_range_raises_before_sending(
    settings: dict[str, Any], match: str
) -> None:
    dmm, resource = meter()
    sent = len(resource.written)
    with pytest.raises(ValueError, match=match):
        dmm.configure_trigger(**settings)
    assert len(resource.written) == sent


@pytest.mark.parametrize(
    "cls, settings",
    [
        (HP34401A, {"count": 50001}),
        (HP34401A, {"samples": 50001}),
        (HP34401A, {"delay_s": 3601.0}),
        (Keithley2015, {"count": 10000}),
        (Keithley2015, {"samples": 1025}),
        (Keithley2015, {"delay_s": 1e6}),
    ],
)
def test_a_model_refuses_a_trigger_setting_past_its_limits(
    cls: type[Dmm], settings: dict[str, Any]
) -> None:
    dmm, resource = opened(cls)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="not from"):
        dmm.configure_trigger(**settings)
    assert len(resource.written) == sent


@pytest.mark.parametrize(
    "cls, settings",
    [
        (HP34401A, {"count": 50000, "samples": 50000, "delay_s": 3600.0}),
        (Keithley2015, {"count": 9999, "samples": 1024, "delay_s": 999999.999}),
    ],
)
def test_a_model_takes_trigger_settings_at_its_limits(
    cls: type[Dmm], settings: dict[str, Any]
) -> None:
    dmm, _ = opened(cls)
    dmm.configure_trigger(**settings)


def test_keithley_2015_turns_continuous_initiation_off_first() -> None:
    k, resource = opened(Keithley2015)
    sent = len(resource.written)
    k.configure_trigger()
    assert resource.written[sent] == ":INIT:CONT OFF"
    assert ":INIT:CONT?" in resource.written


@pytest.mark.parametrize(
    "cls, header",
    [
        (Dmm, ":SENS:ZERO:AUTO"),
        (HP34401A, ":SENS:ZERO:AUTO"),
        (Keithley2015, ":SYST:AZER:STAT"),
    ],
)
@pytest.mark.parametrize("on, state", [(True, "ON"), (False, "OFF")])
def test_autozero(cls: type[Dmm], header: str, on: bool, state: str) -> None:
    dmm, resource = opened(
        cls, echo=lambda header, value: "1" if value == "ON" else "0"
    )
    dmm.set_autozero(on)
    assert f"{header} {state}" in resource.written
    assert resource.written[-1] == f"{header}?"


def test_autozero_that_did_not_take_raises() -> None:
    dmm, _ = meter(echo=lambda header, value: "1")
    with pytest.raises(ScpiError, match="autozero"):
        dmm.set_autozero(False)


@pytest.mark.parametrize(
    "cls, query, answer, terminals",
    [
        (HP34401A, ":ROUT:TERM?", "FRON", Terminals.FRONT),
        (HP34401A, ":ROUT:TERM?", "REAR", Terminals.REAR),
        (Keithley2015, ":SYST:FRSW?", "1", Terminals.FRONT),
        (Keithley2015, ":SYST:FRSW?", "0", Terminals.REAR),
    ],
)
def test_terminals(
    cls: type[Dmm], query: str, answer: str, terminals: Terminals
) -> None:
    dmm, resource = opened(cls)
    resource.answers[query] = answer
    assert dmm.terminals() is terminals


@pytest.mark.parametrize(
    "cls, query", [(HP34401A, ":ROUT:TERM?"), (Keithley2015, ":SYST:FRSW?")]
)
def test_terminals_neither_raises(cls: type[Dmm], query: str) -> None:
    dmm, resource = opened(cls)
    resource.answers[query] = "SIDE"
    with pytest.raises(ValueError, match="SIDE"):
        dmm.terminals()


def test_several_readings() -> None:
    dmm, resource = meter()
    resource.answers[":READ?"] = "+1.0E+00,-2.5E-03,+3.0E+01"
    assert dmm.read_values() == pytest.approx([1.0, -2.5e-3, 30.0])


def test_bus_triggered_readings() -> None:
    dmm, resource = meter()
    resource.answers[":FETC?"] = "+1.5E+00"
    dmm.initiate()
    dmm.trigger()
    assert dmm.fetch_values() == pytest.approx([1.5])
    assert resource.written[-3:] == [":INIT", "*TRG", ":FETC?"]


def test_keithley_2015_distortion() -> None:
    k, resource = opened(Keithley2015)
    k.configure_distortion(Distortion.SINAD, high_cutoff_hz=8000.0)
    for command in (
        ":SENS:FUNC 'DISTortion'",
        ":SENS:DIST:TYPE SINAD",
        ":UNIT:DIST DB",
        ":SENS:DIST:SFIL NONE",
        ":SENS:DIST:LCO:STAT OFF",
        ":SENS:DIST:HCO 8000.0",
        ":SENS:DIST:HCO:STAT ON",
    ):
        assert command in resource.written
    # By default the fundamental is acquired once.
    assert ":SENS:DIST:FREQ:AUTO OFF" in resource.written
    assert ":SENS:DIST:FREQ:ACQ" in resource.written


def test_keithley_2015_at_a_given_frequency_in_percent() -> None:
    k, resource = opened(Keithley2015)
    k.configure_distortion(Distortion.THD, DistortionUnit.PERCENT, fundamental=1000.0)
    assert ":SENS:DIST:FREQ 1000.0" in resource.written
    assert ":UNIT:DIST PERCent" in resource.written
    assert ":SENS:DIST:FREQ:AUTO OFF" in resource.written
    assert ":SENS:DIST:FREQ:ACQ" not in resource.written


def test_keithley_2015_acquires_the_fundamental_before_every_reading() -> None:
    k, resource = opened(Keithley2015)
    k.configure_distortion(Distortion.SINAD, fundamental=Fundamental.AUTO)
    assert ":SENS:DIST:FREQ:AUTO ON" in resource.written
    assert ":SENS:DIST:FREQ:ACQ" not in resource.written
    assert not any(c.startswith(":SENS:DIST:FREQ ") for c in resource.written)


def test_hp_34401a_takes_its_integration_times() -> None:
    dmm, resource = opened(HP34401A)
    dmm.configure(Function.DC_VOLTS, nplc=10.0)
    assert ":SENS:VOLT:DC:NPLC 10.0" in resource.written


def test_hp_34401a_refuses_an_integration_time_it_lacks() -> None:
    dmm, resource = opened(HP34401A)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="NPLC"):
        dmm.configure(Function.DC_VOLTS, nplc=5.0)
    assert len(resource.written) == sent


@pytest.mark.parametrize(
    "function", [Function.AC_VOLTS, Function.AC_CURRENT, Function.FREQUENCY]
)
def test_hp_34401a_refuses_an_integration_time_on_a_function_without_one(
    function: Function,
) -> None:
    dmm, resource = opened(HP34401A)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="no NPLC"):
        dmm.configure(function, nplc=10.0)
    assert len(resource.written) == sent


def test_hp_34401a_takes_its_apertures() -> None:
    dmm, resource = opened(HP34401A)
    dmm.configure(Function.FREQUENCY, aperture_s=1.0)
    assert ":SENS:FREQ:APER 1.0" in resource.written


def test_hp_34401a_refuses_an_aperture_it_lacks() -> None:
    dmm, resource = opened(HP34401A)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="Aperture"):
        dmm.configure(Function.FREQUENCY, aperture_s=0.5)
    assert len(resource.written) == sent


@pytest.mark.parametrize("nplc", [0.01, 10.0])
def test_keithley_2015_takes_integration_times_within_its_limits(nplc: float) -> None:
    k, resource = opened(Keithley2015)
    k.configure(Function.DC_VOLTS, nplc=nplc)
    assert f":SENS:VOLT:DC:NPLC {nplc}" in resource.written


@pytest.mark.parametrize(
    "function, settings, match",
    [
        (Function.DC_VOLTS, {"nplc": 0.005}, "NPLC"),
        (Function.DC_VOLTS, {"nplc": 20.0}, "NPLC"),
        (Function.FREQUENCY, {"aperture_s": 2.0}, "Aperture"),
    ],
)
def test_keithley_2015_refuses_a_setting_outside_its_limits(
    function: Function, settings: dict[str, float], match: str
) -> None:
    k, resource = opened(Keithley2015)
    sent = len(resource.written)
    with pytest.raises(ValueError, match=match):
        k.configure(function, **settings)
    assert len(resource.written) == sent


@pytest.mark.parametrize("on, state", [(True, "ON"), (False, "OFF")])
def test_hp_34401a_input_impedance(on: bool, state: str) -> None:
    dmm, resource = opened(
        HP34401A, echo=lambda header, value: "1" if value == "ON" else "0"
    )
    dmm.set_high_impedance(on)
    assert f":INP:IMP:AUTO {state}" in resource.written
    assert resource.written[-1] == ":INP:IMP:AUTO?"


def test_hp_34401a_starts_statistics() -> None:
    dmm, resource = opened(
        HP34401A, echo=lambda header, value: "AVER" if value == "AVERage" else "1"
    )
    dmm.start_statistics()
    assert ":CALC:FUNC AVERage" in resource.written
    assert ":CALC:STAT ON" in resource.written
    assert resource.written[-2:] == [":CALC:FUNC?", ":CALC:STAT?"]


def test_hp_34401a_statistics_that_did_not_start_raise() -> None:
    dmm, _ = opened(HP34401A, echo=lambda header, value: "NULL")
    with pytest.raises(ScpiError, match="math function"):
        dmm.start_statistics()


def test_hp_34401a_statistics() -> None:
    dmm, resource = opened(HP34401A)
    resource.answers.update(
        {
            ":CALC:AVER:MIN?": "-1.00000000E-03",
            ":CALC:AVER:MAX?": "+2.00000000E-03",
            ":CALC:AVER:AVER?": "+5.00000000E-04",
            ":CALC:AVER:COUN?": "+1.09846000E+05",
        }
    )
    assert dmm.statistics() == Statistics(
        minimum=-1e-3, maximum=2e-3, mean=5e-4, count=109846
    )


def rounding_the_delay(digits: int) -> Callable[[str, str], str]:
    """An echo that rounds a trigger delay to `digits` decimal places."""

    def echo(header: str, value: str) -> str:
        if header == ":TRIG:DEL":
            return f"{round(float(value), digits):+.8E}"
        return short_forms(header, value)

    return echo


@pytest.mark.parametrize(
    "cls, digits, delay_s",
    [(HP34401A, 6, 0.0123456), (Keithley2015, 3, 0.0126)],
)
def test_a_delay_rounded_to_the_meters_resolution_verifies(
    cls: type[Dmm], digits: int, delay_s: float
) -> None:
    dmm, _ = opened(cls, rounding_the_delay(digits))
    dmm.configure_trigger(delay_s=delay_s)


def test_a_delay_rounded_further_is_a_mismatch() -> None:
    dmm, _ = opened(HP34401A, rounding_the_delay(3))
    with pytest.raises(ScpiError, match="delay"):
        dmm.configure_trigger(delay_s=0.0123456)
