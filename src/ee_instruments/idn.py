"""The fields of an identity answer, `*IDN?`'s (IEEE 488.2, 10.14) or an
HP-IB instrument's `IDN?`: manufacturer, model, serial number and firmware
revision, separated by commas.
"""

from typing import NamedTuple

# The fields of an identity answer.
IDN_FIELDS = 4


class Idn(NamedTuple):
    """An identity answer's fields, blanks stripped."""

    manufacturer: str
    model: str
    serial: str
    firmware: str


def parse_idn(answer: str) -> Idn:
    """An identity answer's fields.  Raises ValueError for an answer not of
    IDN_FIELDS fields."""
    fields = [field.strip() for field in answer.split(",")]
    if len(fields) != IDN_FIELDS:
        raise ValueError(f"not an identity: {answer!r}")
    return Idn(*fields)
