"""spectrum_analyzer_cli's tracking-generator verb, on a parser alone and
on a model that records what it is sent."""

import argparse

import pytest
from test_spectrum_analyzer import Analyzer, Tracking

from ee_instruments import spectrum_analyzer_cli
from ee_instruments.spectrum_analyzer import NoTrackingGenerator


def parse(*argv: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    spectrum_analyzer_cli.add_tracking_generator(parser.add_subparsers())
    return parser.parse_args([spectrum_analyzer_cli.VERB, *argv])


def test_the_verb_takes_a_state_and_by_default_no_level() -> None:
    args = parse("on")
    assert (args.state, args.level) == ("on", None)
    assert parse("off", "--level", "-5").level == -5.0


@pytest.mark.parametrize("argv", [(), ("up",), ("--level", "-5")])
def test_the_verb_needs_on_or_off(argv: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit):
        parse(*argv)


def test_a_level_out_of_range_is_refused_before_opening() -> None:
    with pytest.raises(ValueError, match="tracking generator level 1.0 dBm"):
        spectrum_analyzer_cli.check_tracking_generator(
            Tracking, parse("on", "--level", "1")
        )
    spectrum_analyzer_cli.check_tracking_generator(
        Tracking, parse("on", "--level", "0")
    )


def test_a_level_for_a_model_without_one_is_refused_before_opening() -> None:
    with pytest.raises(NoTrackingGenerator):
        spectrum_analyzer_cli.check_tracking_generator(
            Analyzer, parse("off", "--level", "0")
        )
    # With no level there is nothing to check: the analyzer refuses.
    spectrum_analyzer_cli.check_tracking_generator(Analyzer, parse("off"))


@pytest.mark.parametrize(
    ("argv", "sent"),
    [
        (("on",), [("on", True)]),
        (("off",), [("on", False)]),
        (("on", "--level", "-5"), [("level", -5.0), ("on", True)]),
        (("off", "--level", "-5"), [("on", False), ("level", -5.0)]),
    ],
)
def test_the_level_is_set_before_on_and_after_off(
    argv: tuple[str, ...], sent: list[tuple[str, object]]
) -> None:
    analyzer = Tracking(fitted=True)
    spectrum_analyzer_cli.set_tracking_generator(analyzer, parse(*argv))
    assert analyzer.sent == sent


def test_an_analyzer_without_one_refuses_the_verb() -> None:
    analyzer = Tracking(fitted=False)
    with pytest.raises(NoTrackingGenerator):
        spectrum_analyzer_cli.set_tracking_generator(
            analyzer, parse("on", "--level", "-5")
        )
    assert analyzer.sent == []


def test_the_state_is_printed_a_value_a_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    spectrum_analyzer_cli.print_tracking_generator(Tracking(fitted=True))
    assert capsys.readouterr().out.splitlines() == [
        "tracking_generator_on: True",
        "tracking_generator_level_dBm: -20.0",
    ]


def test_nothing_is_printed_for_an_analyzer_without_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    spectrum_analyzer_cli.print_tracking_generator(Tracking(fitted=False))
    spectrum_analyzer_cli.print_tracking_generator(Analyzer())
    assert capsys.readouterr().out == ""
