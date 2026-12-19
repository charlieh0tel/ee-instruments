import pytest

from ee_instruments.function_generator import Function, Load
from ee_instruments.scpi_function_generator import FUNCTION, LOAD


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
