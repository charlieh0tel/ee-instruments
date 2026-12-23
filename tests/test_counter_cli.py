"""counter_cli's read verb, on a parser alone."""

import argparse

import pytest

from ee_instruments import counter_cli


def read_parser(channels: tuple[int, ...] = ()) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    counter_cli.add_read(
        parser.add_subparsers(), summary="", timeout_help="", channels=channels
    )
    return parser


def test_read_is_one_reading_and_the_model_s_timeout_by_default() -> None:
    args = read_parser().parse_args(["read"])
    assert (args.count, args.timeout) == (1, None)
    assert "channel" not in vars(args)


def test_read_takes_a_count_and_a_timeout_with_a_prefix() -> None:
    args = read_parser().parse_args(["read", "--count", "10", "--timeout", "500m"])
    assert (args.count, args.timeout) == (10, 0.5)


def test_one_channel_takes_no_channel_option() -> None:
    with pytest.raises(SystemExit):
        read_parser((1,)).parse_args(["read", "--channel", "1"])


def test_more_than_one_channel_is_chosen_among_the_first_by_default() -> None:
    parser = read_parser((1, 2))
    assert parser.parse_args(["read"]).channel == 1
    assert parser.parse_args(["read", "--channel", "2"]).channel == 2
    with pytest.raises(SystemExit):
        parser.parse_args(["read", "--channel", "3"])


def test_a_reading_is_printed_as_it_is_and_none_for_no_reading(
    capsys: pytest.CaptureFixture[str],
) -> None:
    counter_cli.print_reading(1.0000000001e7)
    counter_cli.print_reading(None)
    counter_cli.print_reading(-1.5e-9)
    assert capsys.readouterr().out == "10000000.001\nnone\n-1.5e-09\n"
