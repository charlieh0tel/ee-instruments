import argparse
from typing import Self

import pytest

from ee_instruments import function_generator_cli
from ee_instruments.function_generator import (
    Function,
    FunctionGenerator,
    Load,
    Unit,
    Waveform,
    WaveformState,
)

# What the fake generator holds before anything is set.
INITIAL = WaveformState(
    function=Function.SINE,
    load=Load.FIFTY,
    frequency_hz=1e3,
    amplitude=0.1,
    unit=Unit.VPP,
    offset_v=0.0,
    duty_cycle_pct=50.0,
)


class Generator(FunctionGenerator):
    """Keeps what it is sent, and whether it is open."""

    MAX_FREQUENCY_HZ = {Function.SINE: 1e6, Function.SQUARE: 1e6}
    MIN_FREQUENCY_HZ = 1e-3
    AMPLITUDE_RANGE_VPP = (1e-3, 10.0)

    def __init__(self) -> None:
        self.waveforms: list[Waveform] = []
        self.on = False
        self.opened = False

    def open(self) -> Self:
        self.opened = True
        return self

    def close(self) -> None:
        self.opened = False

    def _set_waveform(self, waveform: Waveform) -> None:
        self.waveforms.append(waveform)

    def waveform(self) -> WaveformState:
        return INITIAL

    def set_output(self, on: bool) -> None:
        self.on = on

    def output(self) -> bool:
        return self.on


def run(*argv: str, channels: tuple[int, ...] = ()) -> tuple[Generator, list[int]]:
    """Parse and run a core verb on a fake generator; it, and the channels
    the opener was asked for."""
    generator, asked = Generator(), []

    def open_output(args: argparse.Namespace) -> Generator:
        asked.append(getattr(args, "channel", 0))
        return generator

    parser = argparse.ArgumentParser()
    verbs = parser.add_subparsers(required=True)
    function_generator_cli.add_verbs(verbs, open_output, channels=channels)
    args = parser.parse_args(argv)
    args.run(args)
    assert not generator.opened
    return generator, asked


def test_set_makes_the_waveform_given() -> None:
    generator, _ = run(
        "set", "square", "--load", "inf", "--frequency", "1k",
        "--amplitude", "2", "--offset", "-0.5", "--duty", "25",
    )  # fmt: skip
    assert generator.waveforms == [
        Waveform(
            function=Function.SQUARE,
            load=Load.HIGH_IMPEDANCE,
            frequency_hz=1e3,
            amplitude=2.0,
            unit=Unit.VPP,
            offset_v=-0.5,
            duty_cycle_pct=25.0,
        )
    ]
    assert not generator.on


def test_set_dc_is_its_offset() -> None:
    generator, _ = run("set", "dc", "--load", "50", "--offset", "1.5")
    assert generator.waveforms == [
        Waveform(function=Function.DC, load=Load.FIFTY, offset_v=1.5)
    ]


def test_set_needs_a_load() -> None:
    with pytest.raises(SystemExit):
        run("set", "sine", "--frequency", "1k", "--amplitude", "1")


def test_set_refuses_what_the_function_lacks() -> None:
    with pytest.raises(ValueError, match="no frequency"):
        run("set", "noise", "--load", "50", "--frequency", "1k", "--amplitude", "1")


def test_set_refuses_what_the_model_lacks() -> None:
    with pytest.raises(ValueError, match="not a function of this model"):
        run("set", "ramp", "--load", "50", "--frequency", "1k", "--amplitude", "1")


@pytest.mark.parametrize(("state", "on"), [("on", True), ("off", False)])
def test_output(state: str, on: bool) -> None:
    generator, _ = run("output", state)
    assert generator.on is on


def test_status(capsys: pytest.CaptureFixture[str]) -> None:
    run("status")
    assert capsys.readouterr().out.splitlines() == [
        "function: sine",
        "frequency: 1000 Hz",
        "amplitude: 0.1 vpp",
        "offset: 0 V",
        "duty cycle: 50 %",
        "load: 50",
        "output: off",
    ]


def test_one_output_has_no_channel_option() -> None:
    with pytest.raises(SystemExit):
        run("output", "on", "--channel", "1")


def test_channel_by_default_the_first() -> None:
    assert run("output", "on", channels=(1, 2))[1] == [1]
    assert run("status", "--channel", "2", channels=(1, 2))[1] == [2]
    with pytest.raises(SystemExit):
        run("output", "on", "--channel", "3", channels=(1, 2))


def test_without_status() -> None:
    parser = argparse.ArgumentParser()
    verbs = parser.add_subparsers()
    function_generator_cli.add_verbs(verbs, lambda args: Generator(), status=False)
    assert set(verbs.choices) == set(function_generator_cli.VERBS) - {"status"}


@pytest.mark.parametrize(
    ("set_starts", "said"),
    [
        (False, function_generator_cli.SET_HELP),
        (True, function_generator_cli.SET_STARTS_HELP),
    ],
)
def test_set_s_help_says_whether_it_turns_the_output_on(
    set_starts: bool, said: str
) -> None:
    parser = argparse.ArgumentParser()
    verbs = parser.add_subparsers()
    function_generator_cli.add_verbs(
        verbs, lambda args: Generator(), set_starts=set_starts
    )
    assert said in parser.format_help()
