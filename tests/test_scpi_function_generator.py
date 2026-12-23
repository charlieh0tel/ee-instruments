import pytest

from ee_instruments.function_generator import Function, Load
from ee_instruments.scpi import FLOAT, Parameter
from ee_instruments.scpi_function_generator import FUNCTION, LOAD, level_commands


@pytest.mark.parametrize(
    ("answer", "load"),
    [
        ("+5.000000000000000E+01", Load.FIFTY),
        ("50", Load.FIFTY),
        ("9.9E37", Load.HIGH_IMPEDANCE),
        ("+9.90000000000000E+37", Load.HIGH_IMPEDANCE),
    ],
)
def test_a_load_answer_is_fifty_ohm_or_high_impedance(answer: str, load: Load) -> None:
    assert LOAD.parse(answer) is load


def test_another_load_is_refused() -> None:
    with pytest.raises(ValueError, match="not a Load"):
        LOAD.parse("+1.000000000000000E+03")


def test_a_load_is_sent_as_scpi_takes_it() -> None:
    assert (LOAD.format(Load.FIFTY), LOAD.format(Load.HIGH_IMPEDANCE)) == (
        "50",
        "INFinity",
    )


def test_a_function_answer_may_be_its_short_form() -> None:
    assert FUNCTION.parse("SQU") is Function.SQUARE


@pytest.mark.parametrize(
    ("low_before_v", "first"), [(0.5, "LOW"), (0.0, "HIGH"), (-1.0, "HIGH")]
)
def test_the_low_goes_first_only_when_below_the_low_before(
    low_before_v: float, first: str
) -> None:
    commands = level_commands(
        Parameter(header="LOW", codec=FLOAT),
        Parameter(header="HIGH", codec=FLOAT),
        low_v=0.0,
        high_v=1.0,
        low_before_v=low_before_v,
    )
    assert sorted(commands) == ["HIGH 1.0", "LOW 0.0"]
    assert commands[0].startswith(f"{first} ")
