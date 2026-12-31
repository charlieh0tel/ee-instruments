"""units: a number with an SI prefix, and a negative one after its option."""

import argparse
import math

import pytest

from ee_instruments.units import (
    SI_EPILOG,
    SI_EXPONENTS,
    SINumberError,
    arguments,
    check_range,
    numbers,
    si_number,
    si_numbers,
)


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1k", 1e3),
        ("1M", 1e6),
        ("1G", 1e9),
        ("1m", 1e-3),
        ("1u", 1e-6),
        ("1n", 1e-9),
        ("1p", 1e-12),
    ],
)
def test_each_prefix_scales(text: str, value: float) -> None:
    assert si_number(text) == value


def test_every_prefix_is_tested_and_in_the_help() -> None:
    assert sorted(SI_EXPONENTS) == sorted("kMGmunp")
    assert " ".join(SI_EXPONENTS) in SI_EPILOG


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1.5M", 1.5e6),
        ("2.2M", 2.2e6),
        ("0.1u", 0.1e-6),
        ("4.7n", 4.7e-9),
        ("22p", 22e-12),
        ("300M", 300e6),
        ("1.1k", 1.1e3),
        ("-10n", -10e-9),
        ("+3G", 3e9),
        (".5k", 500.0),
        ("5.k", 5000.0),
    ],
)
def test_a_prefixed_number_is_exactly_the_exponent_form(
    text: str, value: float
) -> None:
    assert si_number(text) == value


@pytest.mark.parametrize(
    "text", ["1e6", "300e6", "-3.5", ".5", "50", "+2", "1E-9", "-10e-9", "0", " 1 "]
)
def test_a_number_without_a_prefix_is_as_float_takes_it(text: str) -> None:
    assert si_number(text) == float(text)


def test_infinity_and_nan_are_as_float_takes_them() -> None:
    assert si_number("inf") == math.inf
    assert si_number("-inf") == -math.inf
    assert math.isnan(si_number("nan"))


@pytest.mark.parametrize(
    "text",
    [
        "",
        " ",
        "k",
        "-k",
        "M",
        "1kk",
        "1Mk",
        "1K",
        "1g",
        "1U",
        "1T",
        "1f",
        "1\N{MICRO SIGN}",
        "1 k",
        "1k ",
        "1 M",
        "1e3k",
        "1e-3m",
        "infM",
        "nank",
        "300MHz",
        "10ms",
        "1x",
        "0x10",
        "1,5k",
        "--1k",
        "1.5.k",
    ],
)
def test_anything_else_is_refused(text: str) -> None:
    with pytest.raises(SINumberError, match="invalid value") as raised:
        si_number(text)
    assert repr(text) in str(raised.value)
    assert "G M k m u n p" in str(raised.value)


def test_the_error_is_a_value_error_and_an_argparse_one() -> None:
    assert issubclass(SINumberError, ValueError)
    assert issubclass(SINumberError, argparse.ArgumentTypeError)


def test_argparse_prints_what_is_accepted(capsys: pytest.CaptureFixture[str]) -> None:
    parser = argparse.ArgumentParser(prog="command")
    parser.add_argument("--center", type=si_number, metavar="HZ")
    assert parser.parse_args(["--center", "300M"]).center == 300e6
    with pytest.raises(SystemExit):
        parser.parse_args(["--center", "300x"])
    error = capsys.readouterr().err.splitlines()[-1]
    assert error == (
        "command: error: argument --center: invalid value: '300x'; want a number,"
        " with at most one SI prefix after it (G M k m u n p; case matters, no"
        " space, no unit)"
    )


@pytest.mark.parametrize(
    "number", ["-10n", "-10e-9", "-10", "-.5", "-1.5,1.5", "-10:1:-1"]
)
def test_a_negative_number_is_joined_to_the_long_option_before_it(number: str) -> None:
    assert arguments(["verb", "--start", number, "--stop", "30n"]) == [
        "verb",
        f"--start={number}",
        "--stop",
        "30n",
    ]


@pytest.mark.parametrize(
    "argv",
    [
        ["--start", "10n"],
        ["--start", "-o"],
        ["--start", "--stop"],
        ["--start", "-inf"],
        ["--start=1", "-10n"],
        ["-s", "-10n"],
        ["verb", "-10n"],
        ["-10n"],
        ["--start", "--", "-10n"],
        ["--", "--start", "-10n"],
        [],
    ],
)
def test_other_arguments_are_left_as_they_are(argv: list[str]) -> None:
    assert arguments(argv) == argv


def test_the_command_lines_arguments_are_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("sys.argv", ["command", "--start", "-10n"])
    assert arguments() == ["--start=-10n"]


@pytest.mark.parametrize("number", ["-10n", "-10e-9", "-10"])
def test_argparse_takes_a_negative_number_after_an_option(number: str) -> None:
    parser = argparse.ArgumentParser(prog="command")
    parser.add_argument("--start", type=si_number)
    parser.add_argument("--log", action="store_true")
    argv = ["--log", "--start", number]
    assert parser.parse_args(arguments(argv)).start == si_number(number)


def test_a_negative_number_after_an_option_without_a_value_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = argparse.ArgumentParser(prog="command")
    parser.add_argument("--log", action="store_true")
    parser.add_argument("offset", type=si_number)
    with pytest.raises(SystemExit):
        parser.parse_args(arguments(["--log", "-10n"]))
    assert "argument --log: ignored explicit argument '-10n'" in capsys.readouterr().err
    given = parser.parse_args(arguments(["--log", "--", "-10n"]))
    assert (given.log, given.offset) == (True, -10e-9)


@pytest.mark.parametrize("value", [1.0, 1.5, 2.0])
def test_check_range_takes_the_ends(value: float) -> None:
    check_range("x", value, (1.0, 2.0))


@pytest.mark.parametrize(
    ("value", "unit", "message"),
    [
        (0.5, "", "^x 0.5 not from 1.0 to 2.0$"),
        (2.5, "Hz", "^x 2.5 Hz not from 1.0 to 2.0$"),
    ],
)
def test_check_range_refuses_beyond_them(value: float, unit: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        check_range("x", value, (1.0, 2.0), unit=unit)


def test_a_list_is_separated_by_commas() -> None:
    assert numbers("-60,-50.5") == (-60.0, -50.5)
    assert si_numbers("10,1k,2.5M") == (10.0, 1e3, 2.5e6)
    assert si_numbers("50M") == (50e6,)


@pytest.mark.parametrize("text", ["", "1,", "1;2", "1k"])
def test_a_list_of_what_is_no_number_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="could not convert"):
        numbers(text)


@pytest.mark.parametrize("text", ["", "10M,", "10 M", "10MHz"])
def test_a_list_of_what_is_no_si_number_is_refused(text: str) -> None:
    with pytest.raises(SINumberError):
        si_numbers(text)
