import pytest

from ee_instruments.calibration import CalibrationMismatch, check_fixture


@pytest.mark.parametrize(
    ("saved", "asked"), [("0001", "0001"), ("0001", None), (None, None)]
)
def test_check_fixture_takes(saved: str | None, asked: str | None) -> None:
    check_fixture(saved=saved, asked=asked)


@pytest.mark.parametrize(
    ("saved", "asked", "message"),
    [
        ("0001", "0002", "the file's fixture is '0001', not '0002'"),
        (None, "0001", "the file's fixture is None, not '0001'"),
    ],
)
def test_check_fixture_refuses(saved: str | None, asked: str, message: str) -> None:
    with pytest.raises(CalibrationMismatch, match=message):
        check_fixture(saved=saved, asked=asked)
