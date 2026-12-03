from typing import Any

import pytest
from fake_scpi import UNDEFINED_HEADER, FakeManager, FakeResource

from ee_instruments.hp_33120a import (
    HP33120A,
    LOAD,
    Function,
    Load,
    Output,
    OutputState,
    Unit,
)
from ee_instruments.scpi import ScpiError

RESOURCE = "TCPIP::gateway::gpib0,10::INSTR"
# What set() sends after its commands.
CHECKED = ["*OPC?", "SYST:ERR?"]
# A 1 kHz, 1 Vpp sine into 50 ohm.
SINE: dict[str, Any] = {
    "function": Function.SINE,
    "load": Load.FIFTY,
    "frequency_hz": 1e3,
    "amplitude": 1.0,
}


def generator() -> tuple[HP33120A, FakeResource]:
    resource = FakeResource(idn="HEWLETT-PACKARD,33120A,0,8.0-5.0-1.0")
    return HP33120A(FakeManager(resource), RESOURCE).open(), resource


def test_set_output_sends_load_unit_then_apply_and_reads_nothing_back() -> None:
    siggen, resource = generator()
    sent = len(resource.written)
    siggen.set_output(Output(**SINE, offset_v=-0.25))
    assert resource.written[sent:] == [
        "OUTP:LOAD 50",
        "VOLT:UNIT VPP",
        "APPL:SINusoid 1000.0,1.0,-0.25",
        *CHECKED,
    ]


def test_a_square_waves_duty_cycle_goes_after_apply() -> None:
    output = Output(**{**SINE, "function": Function.SQUARE}, duty_cycle_pct=30.0)
    assert output.commands()[-2:] == ["APPL:SQUare 1000.0,1.0,0.0", "PULS:DCYC 30.0"]


def test_noise_and_dc_take_defaults_for_what_they_ignore() -> None:
    noise = Output(function=Function.NOISE, load=Load.HIGH_IMPEDANCE, amplitude=2.0)
    assert noise.commands() == [
        "OUTP:LOAD INFinity",
        "VOLT:UNIT VPP",
        "APPL:NOISe DEF,2.0,0.0",
    ]
    level = Output(function=Function.DC, load=Load.FIFTY, offset_v=-2.5)
    assert level.commands()[-1] == "APPL:DC DEF,DEF,-2.5"


def test_an_amplitude_in_dbm() -> None:
    output = Output(**{**SINE, "amplitude": -10.0}, unit=Unit.DBM)
    assert output.commands()[1:] == ["VOLT:UNIT DBM", "APPL:SINusoid 1000.0,-10.0,0.0"]


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"frequency_hz": None}, "needs a frequency"),
        ({"frequency_hz": 0.05}, "frequency"),
        ({"frequency_hz": 15.1e6}, "frequency"),
        ({"function": Function.TRIANGLE, "frequency_hz": 100.1e3}, "frequency"),
        ({"function": Function.USER, "frequency_hz": 5.1e6}, "frequency"),
        ({"function": Function.NOISE}, "no frequency"),
        ({"amplitude": None}, "needs an amplitude"),
        ({"amplitude": 0.04}, "amplitude"),
        ({"amplitude": 10.1}, "amplitude"),
        ({"amplitude": 0.1, "load": Load.HIGH_IMPEDANCE, "offset_v": 0.3}, "offset"),
        ({"amplitude": 8.0, "offset_v": 1.5}, "offset"),
        ({"duty_cycle_pct": 50.0}, "no duty cycle"),
        ({"function": Function.SQUARE, "duty_cycle_pct": 19.0}, "duty cycle"),
        (
            {"function": Function.SQUARE, "frequency_hz": 8e6, "duty_cycle_pct": 70.0},
            "duty cycle",
        ),
        (
            {"function": Function.DC, "frequency_hz": None, "amplitude": 1.0},
            "no amplitude",
        ),
        (
            {
                "function": Function.DC,
                "frequency_hz": None,
                "amplitude": None,
                "offset_v": 5.1,
            },
            "level",
        ),
    ],
)
def test_an_output_the_generator_would_not_take_raises(
    changes: dict[str, Any], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        Output(**{**SINE, **changes})


@pytest.mark.parametrize(
    "changes",
    [
        {"frequency_hz": 0.1},
        {"frequency_hz": 15e6},
        {"amplitude": 10.0},
        {"amplitude": 20.0, "load": Load.HIGH_IMPEDANCE},
        {"amplitude": 8.0, "offset_v": -1.0},
        {"function": Function.SQUARE, "duty_cycle_pct": 80.0},
        {"function": Function.SQUARE, "frequency_hz": 8e6, "duty_cycle_pct": 60.0},
        # Left to the generator: the limit depends on the function's crest
        # factor.
        {"amplitude": 100.0, "unit": Unit.VRMS},
        {
            "function": Function.DC,
            "frequency_hz": None,
            "amplitude": None,
            "load": Load.HIGH_IMPEDANCE,
            "offset_v": 10.0,
        },
    ],
)
def test_an_output_at_its_limits_is_taken(changes: dict[str, Any]) -> None:
    Output(**{**SINE, **changes})


def test_a_refused_output_raises() -> None:
    siggen, resource = generator()
    resource.refused.add("VOLT:UNIT")
    with pytest.raises(ScpiError, match=UNDEFINED_HEADER.split(",")[1].strip('"')):
        siggen.set_output(Output(**SINE))


def test_output_reads_what_the_generator_has() -> None:
    siggen, resource = generator()
    resource.answers.update(
        {
            "FUNC:SHAP?": "SQU",
            "OUTP:LOAD?": "+9.90000000000000E+37",
            "FREQ?": "+5.000000000000E+03",
            "VOLT?": "+3.000000E+00",
            "VOLT:UNIT?": "VRMS",
            "VOLT:OFFS?": "-2.500000E+00",
            "PULS:DCYC?": "+3.00000E+01",
        }
    )
    assert siggen.output() == OutputState(
        function=Function.SQUARE,
        load=Load.HIGH_IMPEDANCE,
        frequency_hz=5e3,
        amplitude=3.0,
        unit=Unit.VRMS,
        offset_v=-2.5,
        duty_cycle_pct=30.0,
    )


@pytest.mark.parametrize(
    ("answer", "load"), [("+50", Load.FIFTY), ("+5.0E+01", Load.FIFTY)]
)
def test_a_load_of_50_ohm_reads_in_any_number_form(answer: str, load: Load) -> None:
    siggen, resource = generator()
    resource.answers["OUTP:LOAD?"] = answer
    assert siggen.get(LOAD) is load


def test_a_load_that_is_neither_raises() -> None:
    siggen, resource = generator()
    resource.answers["OUTP:LOAD?"] = "+75"
    with pytest.raises(ValueError, match="OUTP:LOAD. answered"):
        siggen.get(LOAD)


@pytest.mark.parametrize(("on", "state"), [(True, "ON"), (False, "OFF")])
def test_sync(on: bool, state: str) -> None:
    siggen, resource = generator()
    siggen.set_sync(on)
    assert f"OUTP:SYNC {state}" in resource.written
    resource.answers["OUTP:SYNC?"] = str(int(on))
    assert siggen.sync() is on
