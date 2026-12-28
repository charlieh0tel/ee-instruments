from typing import Any

import pytest
import pyvisa
from fake_scpi import (
    HIGH_IMPEDANCE_ANSWER,
    UNDEFINED_HEADER,
    FakeManager,
    FakeResource,
    like_a_function_generator,
)

from ee_instruments import keysight_33500b
from ee_instruments.function_generator import (
    Function,
    Load,
    Unit,
    Waveform,
    WaveformState,
)
from ee_instruments.keysight_33500b import (
    CHANNELS,
    Channel,
    Keysight33500B,
    duty_cycle_range_pct,
)
from ee_instruments.scpi import ScpiError

RESOURCE = "TCPIP::generator::5025::SOCKET"
# What set() sends after its commands.
CHECKED = ["*OPC?", "SYST:ERR?"]
# A 1 kHz, 1 Vpp sine into 50 ohm.
SINE: dict[str, Any] = {
    "function": Function.SINE,
    "load": Load.FIFTY,
    "frequency_hz": 1e3,
    "amplitude": 1.0,
}


def channel(
    number: int = 1,
    *,
    frequency_hz: float = 1e3,
    offset_v: float = 0.0,
    low_v: float = -0.05,
) -> tuple[Channel, FakeResource]:
    """A channel whose generator has the frequency, offset and low level
    given."""
    resource = FakeResource(
        idn="Agilent Technologies,33512B,MY0,5.03", echo=like_a_function_generator
    )
    resource.answers.update(
        {
            f"SOUR{number}:FREQ?": f"{frequency_hz:+.12E}",
            f"SOUR{number}:VOLT:OFFS?": f"{offset_v:+.12E}",
            f"SOUR{number}:VOLT:LOW?": f"{low_v:+.12E}",
        }
    )
    generator = Keysight33500B(FakeManager(resource), RESOURCE).open()
    return generator.channel(channel=number), resource


def sent(resource: FakeResource, start: int) -> list[str]:
    """What was written from `start`, without the checks set() adds."""
    return [w for w in resource.written[start:] if w not in CHECKED]


def set_waveform(
    waveform: Waveform,
    *,
    frequency_hz: float = 1e3,
    offset_v: float = 0.0,
    low_v: float = -0.05,
) -> list[str]:
    """What setting `waveform` sends on channel 1, its queries included."""
    output, resource = channel(
        frequency_hz=frequency_hz, offset_v=offset_v, low_v=low_v
    )
    start = len(resource.written)
    output.set_waveform(waveform)
    return sent(resource, start)


def test_a_channel_the_generator_lacks_is_refused() -> None:
    with pytest.raises(ValueError, match="channel 3"):
        channel(3)


def test_a_waveform_goes_setting_by_setting_with_the_channel_s_headers() -> None:
    output, resource = channel(2)
    start = len(resource.written)
    output.set_waveform(Waveform(**SINE))
    assert sent(resource, start) == [
        "OUTP2:LOAD 50",
        "SOUR2:VOLT:UNIT VPP",
        "SOUR2:FREQ?",
        "SOUR2:VOLT:OFFS?",
        "SOUR2:VOLT:LOW?",
        "SOUR2:VOLT:LOW -0.5",
        "SOUR2:VOLT:HIGH 0.5",
        "SOUR2:FREQ 1000.0",
        "SOUR2:FUNC SINusoid",
    ]
    assert "OUTP2 ON" not in resource.written


def test_the_unit_goes_before_a_high_impedance_and_after_50_ohm() -> None:
    high = set_waveform(Waveform(**{**SINE, "load": Load.HIGH_IMPEDANCE}))
    assert high[:2] == ["SOUR1:VOLT:UNIT VPP", "OUTP1:LOAD INFinity"]
    fifty = set_waveform(Waveform(**{**SINE, "unit": Unit.DBM, "amplitude": 0.0}))
    assert fifty[:2] == ["OUTP1:LOAD 50", "SOUR1:VOLT:UNIT DBM"]


LOW, HIGH = "SOUR1:VOLT:LOW", "SOUR1:VOLT:HIGH"


@pytest.mark.parametrize(
    ("low_before_v", "amplitude", "offset_v", "order"),
    [
        # 0..1 V to 2..3 V, up: the high first.
        (0.0, 1.0, 2.5, [f"{HIGH} 3.0", f"{LOW} 2.0"]),
        # 2..3 V to 0..1 V, down: the low first.
        (2.0, 1.0, 0.5, [f"{LOW} 0.0", f"{HIGH} 1.0"]),
        # 0..1 V to -3..-2 V.
        (0.0, 1.0, -2.5, [f"{LOW} -3.0", f"{HIGH} -2.0"]),
        # 0..1 V to -4..4 V, wider both ways: the low is lower.
        (0.0, 8.0, 0.0, [f"{LOW} -4.0", f"{HIGH} 4.0"]),
        # -4..4 V to 1..2 V, narrower both ways: the low is higher.
        (-4.0, 1.0, 1.5, [f"{HIGH} 2.0", f"{LOW} 1.0"]),
        # The same low: the high first.
        (0.0, 2.0, 1.0, [f"{HIGH} 2.0", f"{LOW} 0.0"]),
        # 0.2 + 0.1 is 0.30000000000000004 in floats: sent rounded.
        (0.0, 0.2, 0.2, [f"{HIGH} 0.3", f"{LOW} 0.1"]),
        # 0.3 - 0.2 is 0.09999999999999998, the same low once rounded.
        (0.1, 0.4, 0.3, [f"{HIGH} 0.5", f"{LOW} 0.1"]),
        # The least amplitude keeps its 4 digits.
        (0.0, 1.001e-3, 0.0, [f"{LOW} -0.0005005", f"{HIGH} 0.0005005"]),
    ],
)
def test_an_amplitude_in_vpp_goes_as_levels_that_never_cross(
    low_before_v: float, amplitude: float, offset_v: float, order: list[str]
) -> None:
    waveform = Waveform(**{**SINE, "amplitude": amplitude, "offset_v": offset_v})
    sent = set_waveform(waveform, low_v=low_before_v)
    assert sent[5:7] == order
    assert not any(w.startswith(("SOUR1:VOLT ", "SOUR1:VOLT:OFFS ")) for w in sent)


@pytest.mark.parametrize("unit", [Unit.VRMS, Unit.DBM])
@pytest.mark.parametrize(
    ("offset_before_v", "offset_v", "order"),
    [
        (2.0, 1.0, ["SOUR1:VOLT:OFFS 1.0", "SOUR1:VOLT 1.0"]),
        (1.0, 1.0, ["SOUR1:VOLT:OFFS 1.0", "SOUR1:VOLT 1.0"]),
        (0.0, -1.0, ["SOUR1:VOLT 1.0", "SOUR1:VOLT:OFFS -1.0"]),
    ],
)
def test_the_smaller_offset_is_held_while_an_amplitude_not_in_vpp_changes(
    unit: Unit, offset_before_v: float, offset_v: float, order: list[str]
) -> None:
    waveform = Waveform(**{**SINE, "unit": unit, "offset_v": offset_v})
    # Whatever the low level before.
    for low_v in (-5.0, 5.0):
        sent = set_waveform(waveform, offset_v=offset_before_v, low_v=low_v)
        assert sent[5:7] == order
        assert not any(w.startswith((f"{LOW} ", f"{HIGH} ")) for w in sent)


def test_toward_a_higher_frequency_the_function_goes_first() -> None:
    square = Waveform(**{**SINE, "function": Function.SQUARE, "frequency_hz": 10e6})
    assert set_waveform(square, frequency_hz=1e3)[7:] == [
        "SOUR1:FUNC:SQU:DCYC 50.0",
        "SOUR1:FUNC SQUare",
        "SOUR1:FREQ 10000000.0",
    ]


def test_toward_a_lower_frequency_the_frequency_goes_first() -> None:
    ramp = Waveform(**{**SINE, "function": Function.RAMP, "frequency_hz": 100e3})
    assert set_waveform(ramp, frequency_hz=10e6)[7:] == [
        "SOUR1:FREQ 100000.0",
        "SOUR1:FUNC:RAMP:SYMM 100.0",
        "SOUR1:FUNC RAMP",
    ]


def test_a_duty_cycle_given_is_sent() -> None:
    square = Waveform(**{**SINE, "function": Function.SQUARE, "duty_cycle_pct": 20.0})
    assert "SOUR1:FUNC:SQU:DCYC 20.0" in set_waveform(square)


def test_noise_has_no_frequency_and_dc_only_its_level() -> None:
    noise = Waveform(function=Function.NOISE, load=Load.FIFTY, amplitude=2.0)
    assert set_waveform(noise)[5:] == [
        "SOUR1:VOLT:LOW -1.0",
        "SOUR1:VOLT:HIGH 1.0",
        "SOUR1:FUNC NOISe",
    ]
    level = Waveform(function=Function.DC, load=Load.FIFTY, offset_v=-2.5)
    # No amplitude: the offset alone, whatever the low level before.
    for low_v in (-5.0, 5.0):
        assert set_waveform(level, low_v=low_v)[5:] == [
            "SOUR1:FUNC DC",
            "SOUR1:VOLT:OFFS -2.5",
        ]


@pytest.mark.parametrize(
    ("frequency_hz", "limits"),
    [
        (1e3, (0.01, 99.98)),
        (100e3, (0.16, 99.84)),
        (1e6, (1.6, 98.4)),
        (10e6, (16.0, 84.0)),
        (20e6, (32.0, 68.0)),
        # 1.632%: 1.63% would be 15.98 ns.
        (1.02e6, (1.64, 98.36)),
    ],
)
def test_a_duty_cycle_is_limited_by_16_ns_and_the_ends(
    frequency_hz: float, limits: tuple[float, float]
) -> None:
    assert duty_cycle_range_pct(frequency_hz) == limits


def test_a_duty_cycle_that_would_round_to_a_pulse_under_16_ns_is_refused() -> None:
    output, resource = channel()
    square = {**SINE, "function": Function.SQUARE, "frequency_hz": 1.02e6}
    start = len(resource.written)
    for duty_cycle_pct in (1.63, 98.37):
        with pytest.raises(ValueError, match="duty cycle"):
            output.set_waveform(
                Waveform(**{**square, "duty_cycle_pct": duty_cycle_pct})
            )
    assert resource.written[start:] == []
    output.set_waveform(Waveform(**{**square, "duty_cycle_pct": 1.64}))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"frequency_hz": 30e6}, "frequency"),
        ({"function": Function.RAMP, "frequency_hz": 300e3}, "frequency"),
        ({"function": Function.USER}, "not a function"),
        ({"amplitude": 11.0}, "amplitude"),
        ({"amplitude": 0.5e-3}, "amplitude"),
        ({"amplitude": 4.0, "offset_v": 3.5}, "offset"),
        ({"offset_v": float("nan")}, "not finite"),
        ({"unit": Unit.VRMS, "offset_v": float("nan")}, "not finite"),
        ({"function": Function.SQUARE, "duty_cycle_pct": 99.99}, "duty cycle"),
        (
            {"function": Function.SQUARE, "frequency_hz": 10e6, "duty_cycle_pct": 15},
            "duty cycle",
        ),
        ({"unit": Unit.DBM, "load": Load.HIGH_IMPEDANCE}, "dBm"),
    ],
)
def test_a_waveform_beyond_the_limits_is_refused_with_nothing_sent(
    change: dict[str, Any], message: str
) -> None:
    output, resource = channel()
    start = len(resource.written)
    with pytest.raises(ValueError, match=message):
        output.set_waveform(Waveform(**{**SINE, **change}))
    assert resource.written[start:] == []


def test_a_high_impedance_takes_twice_the_amplitude() -> None:
    high = Waveform(**{**SINE, "load": Load.HIGH_IMPEDANCE, "amplitude": 20.0})
    assert "SOUR1:VOLT:HIGH 10.0" in set_waveform(high)


def test_an_error_the_generator_queues_raises() -> None:
    output, resource = channel()
    resource.refused.add("SOUR1:FUNC")
    with pytest.raises(ScpiError, match="Undefined header"):
        output.set_waveform(Waveform(**SINE))
    assert UNDEFINED_HEADER not in resource.errors


def test_the_outputs_start_together() -> None:
    output, resource = channel()
    start = len(resource.written)
    output.generator.synchronize_phases()
    assert sent(resource, start) == ["SOUR1:PHAS:SYNC"]


def test_the_waveform_is_read_from_the_generator() -> None:
    output, resource = channel(2)
    resource.answers.update(
        {
            "SOUR2:FUNC?": "SQU",
            "OUTP2:LOAD?": "9.9E37",
            "SOUR2:FREQ?": "+1.000000000000000E+06",
            "SOUR2:VOLT?": "+2.0000000000000E+00",
            "SOUR2:VOLT:UNIT?": "VPP",
            "SOUR2:VOLT:OFFS?": "+5.0000000000000E-01",
            "SOUR2:FUNC:SQU:DCYC?": "+2.500000000000000E+01",
        }
    )
    assert output.waveform() == WaveformState(
        function=Function.SQUARE,
        load=Load.HIGH_IMPEDANCE,
        frequency_hz=1e6,
        amplitude=2.0,
        unit=Unit.VPP,
        offset_v=0.5,
        duty_cycle_pct=25.0,
    )


def test_the_output_is_each_channel_s_own() -> None:
    output, resource = channel(2)
    start = len(resource.written)
    output.set_output(True)
    assert sent(resource, start) == ["OUTP2 ON"]
    assert output.output() is True


def run(monkeypatch: pytest.MonkeyPatch, *argv: str) -> tuple[FakeResource, list[str]]:
    """Run the command on a fake generator; the resource and what it was
    sent after open."""
    resource = FakeResource(
        idn="Agilent Technologies,33512B,MY0,5.03", echo=like_a_function_generator
    )
    for number in CHANNELS:
        resource.answers.update(
            {
                f"SOUR{number}:FUNC?": "SIN",
                f"OUTP{number}:LOAD?": HIGH_IMPEDANCE_ANSWER,
                f"SOUR{number}:FREQ?": "+1.000000000000E+03",
                f"SOUR{number}:VOLT?": "+1.000000000000E-01",
                f"SOUR{number}:VOLT:UNIT?": "VPP",
                f"SOUR{number}:VOLT:OFFS?": "+0.000000000000E+00",
                f"SOUR{number}:VOLT:LOW?": "-5.000000000000E-02",
                f"SOUR{number}:FUNC:SQU:DCYC?": "+5.000000000000E+01",
                f"OUTP{number}?": "0",
            }
        )
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert keysight_33500b.main(["--resource", RESOURCE, *argv]) == 0
    assert resource.closed
    _, opened = channel()
    return resource, resource.written[len(opened.written) :]


def test_cli_set_on_channel_2(monkeypatch: pytest.MonkeyPatch) -> None:
    _, written = run(
        monkeypatch, "set", "sine", "--channel", "2", "--load", "50",
        "--frequency", "1k", "--amplitude", "1",
    )  # fmt: skip
    assert [w for w in written if w not in CHECKED] == [
        "OUTP2:LOAD 50",
        "SOUR2:VOLT:UNIT VPP",
        "SOUR2:FREQ?",
        "SOUR2:VOLT:OFFS?",
        "SOUR2:VOLT:LOW?",
        "SOUR2:VOLT:LOW -0.5",
        "SOUR2:VOLT:HIGH 0.5",
        "SOUR2:FREQ 1000.0",
        "SOUR2:FUNC SINusoid",
    ]


def test_cli_output_on_channel_1_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    assert run(monkeypatch, "output", "on")[1] == ["OUTP1 ON", *CHECKED]


def test_cli_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "status", "--channel", "2")
    assert capsys.readouterr().out.splitlines() == [
        "function: sine",
        "frequency: 1000 Hz",
        "amplitude: 0.1 vpp",
        "offset: 0 V",
        "duty cycle: 50 %",
        "load: inf",
        "output: off",
    ]


def test_cli_identify(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource, _ = run(monkeypatch, "identify")
    assert capsys.readouterr().out == resource.idn + "\n"


def test_cli_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, written = run(monkeypatch, "errors")
    assert written == ["SYST:ERR?"]
    assert capsys.readouterr().out == ""
