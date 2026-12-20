"""What a calibration or correction loaded from a file is checked against.

A file names the ID of the fixture it was taken with, as "0001", or none;
`check_fixture()` refuses a file of another fixture than the one asked
for.  A driver refuses a file of another instrument, or whose data its
instrument does not hold, as its docstring says.  Each refusal is a
`CalibrationMismatch`.
"""


class CalibrationMismatch(ValueError):
    """A calibration file not of the fixture, the instrument or its setup,
    or whose data is not the instrument's."""


def check_fixture(*, saved: str | None, asked: str | None) -> None:
    """Raises CalibrationMismatch if `asked`, a fixture's ID, is given and
    is not `saved`, the file's."""
    if asked is not None and saved != asked:
        raise CalibrationMismatch(f"the file's fixture is {saved!r}, not {asked!r}")
