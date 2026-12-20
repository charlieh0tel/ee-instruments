import pytest

from ee_instruments.idn import Idn, parse_idn


@pytest.mark.parametrize(
    ("answer", "idn"),
    [
        (
            "HEWLETT-PACKARD,4263B,SG40101818,01.06",
            Idn("HEWLETT-PACKARD", "4263B", "SG40101818", "01.06"),
        ),
        (
            "HEWLETT PACKARD,8753A,0,1.00",
            Idn("HEWLETT PACKARD", "8753A", "0", "1.00"),
        ),
        (
            "Agilent Technologies, 33512B, MY0 ,3.03\n",
            Idn("Agilent Technologies", "33512B", "MY0", "3.03"),
        ),
    ],
)
def test_parse_idn(answer: str, idn: Idn) -> None:
    assert parse_idn(answer) == idn


@pytest.mark.parametrize("answer", ["", "HP,4263B", "HP,4263B,SG1", "A,B,C,D,E"])
def test_parse_idn_refuses_an_answer_not_of_four_fields(answer: str) -> None:
    with pytest.raises(ValueError, match="not an identity"):
        parse_idn(answer)
