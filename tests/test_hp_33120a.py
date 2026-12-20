from typing import Any

import pytest
import pyvisa
from fake_scpi import (
    HIGH_IMPEDANCE_ANSWER,
    UNDEFINED_HEADER,
    FakeManager,
    FakeResource,
    like_a_function_generator,
    short_form,
)

from ee_instruments import hp_33120a
from ee_instruments.function_generator import (
    Function,
    Load,
    Unit,
    Waveform,
    WaveformState,
)
from ee_instruments.hp_33120a import (
    BYTE_ORDER,
    HP33120A,
    LOAD,
    VOLATILE,
    arbitrary_message,
    commands,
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


# What output() asks when no burst is on.
OUTPUT_ASKED = ["BM:STAT?"]
# The answers of a generator whose output is not held off, and of one whose
# is.
NOT_HELD = {"BM:STAT?": "0", "TRIG:SOUR?": "IMM"}
HELD = {"BM:STAT?": "1", "TRIG:SOUR?": "BUS"}
# The queries APPLy's frequency, amplitude and offset answer, in its order.
APPLIED = ("FREQ?", "VOLT?", "VOLT:OFFS?")


class Generator(FakeResource):
    """A 33120A: APPLy sets the function and, where given, the frequency,
    amplitude and offset the queries then answer."""

    def _write(self, message: str) -> None:
        super()._write(message)
        if not message.startswith("APPL:"):
            return
        function, values = message.removeprefix("APPL:").split(" ", 1)
        self.answers["FUNC:SHAP?"] = short_form(function)
        for query, value in zip(APPLIED, values.split(","), strict=True):
            if value != "DEF":
                self.answers[query] = like_a_function_generator(query, value)


def generator() -> tuple[HP33120A, Generator]:
    resource = Generator(
        idn="HEWLETT-PACKARD,33120A,0,8.0-5.0-1.0", echo=like_a_function_generator
    )
    resource.answers.update(NOT_HELD)
    return HP33120A(FakeManager(resource), RESOURCE).open(), resource


def test_set_waveform_sends_load_unit_then_apply_and_reads_nothing_back() -> None:
    siggen, resource = generator()
    sent = len(resource.written)
    siggen.set_waveform(Waveform(**SINE, offset_v=-0.25))
    assert resource.written[sent:] == [
        *OUTPUT_ASKED,
        "OUTP:LOAD 50",
        "VOLT:UNIT VPP",
        "APPL:SINusoid 1000.0,1.0,-0.25",
        *CHECKED,
    ]


def test_a_square_waves_duty_cycle_goes_after_apply() -> None:
    square = Waveform(**{**SINE, "function": Function.SQUARE}, duty_cycle_pct=30.0)
    assert commands(square)[-2:] == ["APPL:SQUare 1000.0,1.0,0.0", "PULS:DCYC 30.0"]


def test_noise_and_dc_take_defaults_for_what_they_ignore() -> None:
    noise = Waveform(function=Function.NOISE, load=Load.HIGH_IMPEDANCE, amplitude=2.0)
    assert commands(noise) == [
        "OUTP:LOAD INFinity",
        "VOLT:UNIT VPP",
        "APPL:NOISe DEF,2.0,0.0",
    ]
    level = Waveform(function=Function.DC, load=Load.FIFTY, offset_v=-2.5)
    assert commands(level)[-1] == "APPL:DC DEF,DEF,-2.5"


def test_an_amplitude_in_dbm() -> None:
    sine = Waveform(**{**SINE, "amplitude": -10.0}, unit=Unit.DBM)
    assert commands(sine)[1:] == ["VOLT:UNIT DBM", "APPL:SINusoid 1000.0,-10.0,0.0"]


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"frequency_hz": None}, "needs a frequency"),
        ({"frequency_hz": 99e-6}, "frequency"),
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
def test_a_waveform_the_generator_would_not_take_raises_before_sending(
    changes: dict[str, Any], match: str
) -> None:
    siggen, resource = generator()
    sent = len(resource.written)
    with pytest.raises(ValueError, match=match):
        siggen.set_waveform(Waveform(**{**SINE, **changes}))
    assert len(resource.written) == sent


@pytest.mark.parametrize(
    "changes",
    [
        {"frequency_hz": 100e-6},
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
def test_a_waveform_at_its_limits_is_taken(changes: dict[str, Any]) -> None:
    siggen, _ = generator()
    siggen.set_waveform(Waveform(**{**SINE, **changes}))


def test_a_refused_waveform_raises() -> None:
    siggen, resource = generator()
    resource.refused.add("VOLT:UNIT")
    with pytest.raises(ScpiError, match=UNDEFINED_HEADER.split(",")[1].strip('"')):
        siggen.set_waveform(Waveform(**SINE))


def test_a_waveform_set_is_the_waveform_read() -> None:
    siggen, _ = generator()
    square = {**SINE, "function": Function.SQUARE, "load": Load.HIGH_IMPEDANCE}
    siggen.set_waveform(
        Waveform(**square, unit=Unit.VRMS, offset_v=-0.25, duty_cycle_pct=30.0)
    )
    assert siggen.waveform() == WaveformState(
        function=Function.SQUARE,
        load=Load.HIGH_IMPEDANCE,
        frequency_hz=1e3,
        amplitude=1.0,
        unit=Unit.VRMS,
        offset_v=-0.25,
        duty_cycle_pct=30.0,
    )


def test_the_fake_answers_high_impedance_as_the_generator_does() -> None:
    siggen, resource = generator()
    siggen.set_waveform(Waveform(**{**SINE, "load": Load.HIGH_IMPEDANCE}))
    assert resource.answers["OUTP:LOAD?"] == HIGH_IMPEDANCE_ANSWER
    assert siggen.get(LOAD) is Load.HIGH_IMPEDANCE


def test_waveform_reads_what_the_generator_has() -> None:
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
    assert siggen.waveform() == WaveformState(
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


def test_output_off_is_a_burst_waiting_for_a_bus_trigger() -> None:
    siggen, resource = generator()
    resource.answers.update({"FUNC:SHAP?": "SIN", "FREQ?": "+1.000000000000E+03"})
    sent = len(resource.written)
    siggen.set_output(False)
    # The burst enabled last.
    assert resource.written[sent:] == [
        "FUNC:SHAP?",
        "FREQ?",
        "BM:SOUR INTernal",
        "BM:NCYC 1",
        "TRIG:SOUR BUS",
        "BM:STAT ON",
        *CHECKED,
    ]
    resource.answers.update({"BM:STAT?": "1", "TRIG:SOUR?": "BUS"})
    assert siggen.output() is False


@pytest.mark.parametrize(
    ("function", "frequency", "count"),
    [
        ("SIN", "+1.000000000000E-02", 1),
        ("SQU", "+1.000000000000E+06", 1),
        ("SIN", "+1.000001000000E+06", 2),
        ("USER", "+2.000000000000E+06", 2),
        ("SIN", "+4.000001000000E+06", 5),
        ("SQU", "+5.000000000000E+06", 5),
        # No least count above 1 for a ramp or triangle.
        ("TRI", "+1.000000000000E+05", 1),
        ("RAMP", "+1.000000000000E+05", 1),
    ],
)
def test_output_off_sets_the_burst_count_the_carrier_needs(
    function: str, frequency: str, count: int
) -> None:
    siggen, resource = generator()
    resource.answers.update({"FUNC:SHAP?": function, "FREQ?": frequency})
    siggen.set_output(False)
    assert f"BM:NCYC {count}" in resource.written
    assert resource.written.index(f"BM:NCYC {count}") < resource.written.index(
        "BM:STAT ON"
    )


@pytest.mark.parametrize("frequency", ["+5.000001000000E+06", "+9.000000000000E-03"])
def test_a_carrier_a_burst_cannot_have_is_not_held_off(frequency: str) -> None:
    siggen, resource = generator()
    resource.answers.update({"FUNC:SHAP?": "SIN", "FREQ?": frequency})
    sent = len(resource.written)
    with pytest.raises(ValueError, match="cannot be held off"):
        siggen.set_output(False)
    assert resource.written[sent:] == ["FUNC:SHAP?", "FREQ?"]


def test_output_on_ends_the_burst() -> None:
    siggen, resource = generator()
    sent = len(resource.written)
    siggen.set_output(True)
    assert resource.written[sent:] == ["BM:STAT OFF", "TRIG:SOUR IMMediate", *CHECKED]
    resource.answers.update({"BM:STAT?": "0", "TRIG:SOUR?": "IMM"})
    assert siggen.output() is True


def test_a_burst_that_is_triggered_is_not_off() -> None:
    siggen, resource = generator()
    resource.answers.update({"BM:STAT?": "1", "TRIG:SOUR?": "IMM"})
    assert siggen.output() is True


@pytest.mark.parametrize("answer", ["NOIS", "DC"])
def test_noise_and_dc_cannot_be_held_off(answer: str) -> None:
    siggen, resource = generator()
    resource.answers.update({"FUNC:SHAP?": answer, "FREQ?": "+1.000000000000E+03"})
    with pytest.raises(ValueError, match="cannot be held off"):
        siggen.set_output(False)
    assert "BM:STAT ON" not in resource.written


def held(frequency: str = "+1.000000000000E+03", offset: str = "+0.0") -> list[str]:
    """What set_waveform() of a 2 kHz, 0.5 Vpp sine with a 0.1 V offset
    sends to a generator held off at `frequency` and `offset`, but its
    queries and set()'s."""
    siggen, resource = generator()
    resource.answers.update({**HELD, "FREQ?": frequency, "VOLT:OFFS?": offset})
    sent = len(resource.written)
    siggen.set_waveform(
        Waveform(**{**SINE, "frequency_hz": 2e3, "amplitude": 0.5}, offset_v=0.1)
    )
    return [c for c in resource.written[sent:] if not c.endswith("?")]


def test_a_waveform_set_while_held_off_goes_without_apply() -> None:
    """APPLy ends the burst that holds the output off."""
    assert held() == [
        "OUTP:LOAD 50",
        "VOLT:UNIT VPP",
        "FUNC:SHAP SINusoid",
        "BM:NCYC 1",
        "FREQ 2000.0",
        "VOLT 0.5",
        "VOLT:OFFS 0.1",
    ]


def test_toward_a_lower_frequency_the_frequency_goes_first() -> None:
    assert held(frequency="+3.000000000000E+06")[2:5] == [
        "FREQ 2000.0",
        "BM:NCYC 1",
        "FUNC:SHAP SINusoid",
    ]


def test_toward_a_smaller_offset_the_offset_goes_first() -> None:
    assert held(offset="-2.5")[-2:] == ["VOLT:OFFS 0.1", "VOLT 0.5"]


def test_a_square_wave_set_while_held_off_gets_applys_duty_cycle() -> None:
    siggen, resource = generator()
    resource.answers.update({**HELD, "FREQ?": "+1.0E+03", "VOLT:OFFS?": "+0.0"})
    siggen.set_waveform(Waveform(**{**SINE, "function": Function.SQUARE}))
    assert resource.written[-len(CHECKED) - 1] == "PULS:DCYC 50.0"


@pytest.mark.parametrize(
    "waveform",
    [
        Waveform(function=Function.NOISE, load=Load.FIFTY, amplitude=1.0),
        Waveform(function=Function.DC, load=Load.FIFTY, offset_v=0.1),
        Waveform(**{**SINE, "frequency_hz": 10e6}),
    ],
)
def test_a_waveform_a_burst_cannot_hold_is_refused_while_held_off(
    waveform: Waveform,
) -> None:
    siggen, resource = generator()
    resource.answers.update(HELD)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="cannot be held off"):
        siggen.set_waveform(waveform)
    assert all(c.endswith("?") for c in resource.written[sent:])


def test_an_arbitrary_message_is_a_block_of_dac_codes_high_byte_first() -> None:
    points = [1.0, -1.0, 0.0, 0.5, -0.5, 0.0, 0.0, 0.0]
    codes = [2047, -2047, 0, 1024, -1024, 0, 0, 0]
    data = b"".join(code.to_bytes(2, "big", signed=True) for code in codes)
    assert arbitrary_message(points) == b"DATA:DAC VOLATILE, #216" + data + b"\n"


def test_the_block_header_counts_its_own_digits() -> None:
    assert arbitrary_message([0.0] * 16000).startswith(b"DATA:DAC VOLATILE, #532000")


@pytest.mark.parametrize("count", [0, 7, 16001])
def test_too_few_or_too_many_points_are_refused(count: int) -> None:
    with pytest.raises(ValueError, match="points"):
        arbitrary_message([0.0] * count)


@pytest.mark.parametrize("point", [1.01, -1.01, float("nan")])
def test_a_point_beyond_a_peak_is_refused(point: float) -> None:
    with pytest.raises(ValueError, match="point 3"):
        arbitrary_message([0.0, 0.0, 0.0, point, 0.0, 0.0, 0.0, 0.0])


def test_download_sends_the_byte_order_then_the_block_and_checks() -> None:
    siggen, resource = generator()
    sent = len(resource.written)
    points = [1.0] * 4 + [-1.0] * 4
    siggen.download_arbitrary(points)
    assert resource.written[sent:] == [BYTE_ORDER, *CHECKED]
    assert resource.written_raw == [arbitrary_message(points)]


def test_a_download_refused_before_sending_sends_nothing() -> None:
    siggen, resource = generator()
    sent = len(resource.written)
    with pytest.raises(ValueError):
        siggen.download_arbitrary([0.0] * 7)
    assert resource.written[sent:] == []
    assert resource.written_raw == []


def test_a_download_the_generator_refuses_raises() -> None:
    siggen, resource = generator()
    resource.errors.append('+790,"Arb waveform must contain at least 8 points"')
    with pytest.raises(ScpiError, match="waveform refused"):
        siggen.download_arbitrary([0.0] * 8)


def test_select_arbitrary_names_the_waveform_user_makes() -> None:
    siggen, resource = generator()
    sent = len(resource.written)
    siggen.select_arbitrary(VOLATILE)
    assert resource.written[sent:] == ["FUNC:USER VOLATILE", *CHECKED]
    assert siggen.arbitrary() == "VOLATILE"


@pytest.mark.parametrize("name", ["", "9LIVES", "TOO_LONG_1", "A B", "A-B"])
def test_what_cannot_be_a_name_is_refused_with_nothing_sent(name: str) -> None:
    siggen, resource = generator()
    sent = len(resource.written)
    with pytest.raises(ValueError, match="name"):
        siggen.select_arbitrary(name)
    assert resource.written[sent:] == []


def test_arbitrary_names_are_the_catalog_unquoted() -> None:
    siggen, resource = generator()
    resource.answers["DATA:CAT?"] = '"SINC","NEG_RAMP","VOLATILE","ARB_1"'
    assert siggen.arbitrary_names() == ["SINC", "NEG_RAMP", "VOLATILE", "ARB_1"]


def test_a_name_is_sent_in_capitals() -> None:
    siggen, resource = generator()
    siggen.select_arbitrary("arb_1")
    assert "FUNC:USER ARB_1" in resource.written


def test_store_arbitrary_copies_volatile_memory_to_a_name() -> None:
    siggen, resource = generator()
    sent = len(resource.written)
    siggen.store_arbitrary("arb_1")
    assert resource.written[sent:] == ["DATA:COPY ARB_1", *CHECKED]


def test_delete_arbitrary_deletes_a_stored_waveform_or_the_volatile_one() -> None:
    siggen, resource = generator()
    sent = len(resource.written)
    siggen.delete_arbitrary("ARB_1")
    siggen.delete_arbitrary(VOLATILE)
    assert resource.written[sent:] == [
        "DATA:DEL ARB_1",
        *CHECKED,
        "DATA:DEL VOLATILE",
        *CHECKED,
    ]


@pytest.mark.parametrize("name", ["VOLATILE", "volatile", "SINC", "cardiac", "9A", ""])
def test_a_name_nothing_can_be_stored_as_is_refused(name: str) -> None:
    siggen, resource = generator()
    sent = len(resource.written)
    with pytest.raises(ValueError):
        siggen.store_arbitrary(name)
    assert resource.written[sent:] == []


@pytest.mark.parametrize("name", ["SINC", "neg_ramp", "A B"])
def test_a_built_in_waveform_is_not_deleted(name: str) -> None:
    siggen, resource = generator()
    sent = len(resource.written)
    with pytest.raises(ValueError):
        siggen.delete_arbitrary(name)
    assert resource.written[sent:] == []


def test_a_store_the_generator_refuses_raises() -> None:
    siggen, resource = generator()
    resource.errors.append('+781,"Not enough memory"')
    with pytest.raises(ScpiError, match="settings refused"):
        siggen.store_arbitrary("ARB_5")


def run(monkeypatch: pytest.MonkeyPatch, *argv: str) -> tuple[Generator, list[str]]:
    """Run the command on a fake generator, its output not held off; the
    resource and what it was sent after open."""
    _, opened = generator()
    resource = Generator(idn=opened.idn, echo=like_a_function_generator)
    resource.answers.update(
        {
            **NOT_HELD,
            "FUNC:SHAP?": "SIN",
            "OUTP:LOAD?": "+5.000000000000E+01",
            "FREQ?": "+1.000000000000E+03",
            "VOLT?": "+1.000000E-01",
            "VOLT:UNIT?": "VPP",
            "VOLT:OFFS?": "+0.000000E+00",
            "PULS:DCYC?": "+5.00000E+01",
        }
    )
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_33120a.main(["--resource", RESOURCE, *argv]) == 0
    assert resource.closed
    return resource, resource.written[len(opened.written) :]


def test_cli_set(monkeypatch: pytest.MonkeyPatch) -> None:
    _, sent = run(
        monkeypatch, "set", "square", "--load", "high-z", "--frequency", "10k",
        "--amplitude", "2", "--duty", "25",
    )  # fmt: skip
    assert sent == [
        *OUTPUT_ASKED,
        "OUTP:LOAD INFinity",
        "VOLT:UNIT VPP",
        "APPL:SQUare 10000.0,2.0,0.0",
        "PULS:DCYC 25.0",
        *CHECKED,
    ]


def test_cli_output_off_holds_it_with_a_burst(monkeypatch: pytest.MonkeyPatch) -> None:
    _, sent = run(monkeypatch, "output", "off")
    assert sent == [
        "FUNC:SHAP?",
        "FREQ?",
        "BM:SOUR INTernal",
        "BM:NCYC 1",
        "TRIG:SOUR BUS",
        "BM:STAT ON",
        *CHECKED,
    ]


def test_cli_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "status")
    assert capsys.readouterr().out.splitlines() == [
        "function: sine",
        "frequency: 1000 Hz",
        "amplitude: 0.1 vpp",
        "offset: 0 V",
        "duty cycle: 50 %",
        "load: 50",
        "output: on",
    ]


def test_cli_identify(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource, _ = run(monkeypatch, "identify")
    assert capsys.readouterr().out == resource.idn + "\n"


def test_cli_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, sent = run(monkeypatch, "errors")
    assert sent == ["SYST:ERR?"]
    assert capsys.readouterr().out == ""
