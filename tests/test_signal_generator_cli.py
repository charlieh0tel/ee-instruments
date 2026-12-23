import argparse

import pytest
from fake_signal_generator import FakeGenerator

from ee_instruments import signal_generator_cli


class LowTopGenerator(FakeGenerator):
    """Specified to 0 dBm above 1 GHz."""

    @classmethod
    def max_power_dBm(cls, frequency_hz: float) -> float:
        return 0.0 if frequency_hz > 1e9 else super().max_power_dBm(frequency_hz)


def run(
    *argv: str, set_starts: bool = False, generator: FakeGenerator | None = None
) -> list[tuple[object, ...]]:
    """Parse and run a core verb on a fake generator; what it was told."""
    generator = generator or LowTopGenerator()

    def make(args: argparse.Namespace) -> FakeGenerator:
        return generator

    parser = argparse.ArgumentParser()
    signal_generator_cli.add_verbs(
        parser.add_subparsers(required=True), make, set_starts=set_starts
    )
    args = parser.parse_args(argv)
    args.run(args)
    return generator.calls


def test_set_sets_the_frequency_then_the_level_and_leaves_the_output() -> None:
    assert run("set", "--frequency", "1.5G", "--level", "-10") == [
        ("open",),
        ("frequency", 1.5e9),
        ("power", -10.0),
        ("close",),
    ]


@pytest.mark.parametrize(
    "argv, call",
    [
        (["--frequency", "100M"], ("frequency", 100e6)),
        (["--level", "5"], ("power", 5.0)),
    ],
)
def test_set_sets_either_alone(argv: list[str], call: tuple[object, ...]) -> None:
    assert run("set", *argv) == [("open",), call, ("close",)]


def test_set_of_nothing_is_refused_before_opening() -> None:
    generator = LowTopGenerator()
    with pytest.raises(ValueError, match="give --frequency, --level or both"):
        run("set", generator=generator)
    assert generator.calls == []


def test_set_refuses_a_level_above_the_maximum_at_the_frequency_before_opening() -> (
    None
):
    generator = LowTopGenerator()
    with pytest.raises(ValueError, match="above the 0.0 dBm specified"):
        run("set", "--frequency", "1.5G", "--level", "5", generator=generator)
    assert generator.calls == []


@pytest.mark.parametrize(
    "argv, match",
    [
        (["--level", "11"], "power 11.0 dBm not from"),
        (["--frequency", "3G"], "frequency 3000000000.0 Hz not from"),
    ],
)
def test_set_out_of_range_alone_is_refused_before_opening(
    argv: list[str], match: str
) -> None:
    generator = LowTopGenerator()
    with pytest.raises(ValueError, match=match):
        run("set", *argv, generator=generator)
    assert generator.calls == []


class SteppedGenerator(FakeGenerator):
    """A generator whose level command carries tenths of a dB."""

    POWER_STEP_DB = 0.1


def test_set_of_a_level_between_the_steps_is_refused_before_opening() -> None:
    generator = SteppedGenerator()
    with pytest.raises(ValueError, match="power -0.25 dBm not a multiple of 0.1 dB"):
        run("set", "--level", "-0.25", generator=generator)
    assert generator.calls == []


def test_set_that_starts_sets_and_turns_the_output_on() -> None:
    assert run("set", "--frequency", "100M", "--level", "-20", set_starts=True) == [
        ("open",),
        ("frequency", 100e6),
        ("power", -20.0),
        ("output", True),
        ("close",),
    ]


def test_set_that_starts_needs_a_level() -> None:
    generator = LowTopGenerator()
    with pytest.raises(ValueError, match="give --level"):
        run("set", "--frequency", "100M", set_starts=True, generator=generator)
    assert generator.calls == []


@pytest.mark.parametrize("state, on", [("on", True), ("off", False)])
def test_output(state: str, on: bool) -> None:
    assert run("output", state) == [("open",), ("output", on), ("close",)]


def test_output_on_is_refused_where_set_starts() -> None:
    generator = LowTopGenerator()
    with pytest.raises(ValueError, match="set --level turns the output on"):
        run("output", "on", set_starts=True, generator=generator)
    assert generator.calls == []
    assert run("output", "off", set_starts=True) == [
        ("open",),
        ("output", False),
        ("close",),
    ]


def test_fm() -> None:
    assert run("fm", "--rate", "1k", "--deviation", "5k") == [
        ("open",),
        ("fm", 1e3, 5e3),
        ("close",),
    ]


def test_fm_off() -> None:
    assert run("fm", "--off") == [("open",), ("fm off",), ("close",)]


@pytest.mark.parametrize(
    "argv, match",
    [
        ([], "give --rate and --deviation, or --off"),
        (["--rate", "1k"], "give --rate and --deviation, or --off"),
        (["--deviation", "5k"], "give --rate and --deviation, or --off"),
        (["--off", "--rate", "1k"], "--off takes no --rate or --deviation"),
        (["--off", "--deviation", "0"], "--off takes no --rate or --deviation"),
        (
            ["--off", "--rate", "1k", "--deviation", "5k"],
            "--off takes no --rate or --deviation",
        ),
    ],
)
def test_fm_needs_both_or_off_alone_before_opening(argv: list[str], match: str) -> None:
    generator = LowTopGenerator()
    with pytest.raises(ValueError, match=match):
        run("fm", *argv, generator=generator)
    assert generator.calls == []


def test_preset() -> None:
    assert run("preset") == [("open",), ("preset",), ("close",)]
