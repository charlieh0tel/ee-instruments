"""A calibration kit's definition: the model of each of its standards.

A kit file is TOML:

    label = "MYKIT"     # the kit's name on the analyzer
    base = "n50"        # the analyzer's built-in kit that is modified

    [standard.1]        # the standard's number in the base kit
    type = "short"      # short, open, load or thru
    offset_delay_s = 0.0
    offset_loss_ohm_per_s = 0.0
    offset_z0_ohm = 50.0
    min_frequency_hz = 0.0
    max_frequency_hz = 3e9
    label = "SHORT"     # optional

    [standard.2]
    type = "open"
    c0 = 0.0            # 1e-15 F
    c1 = 0.0            # 1e-27 F/Hz
    c2 = 0.0            # 1e-36 F/Hz^2
    c3 = 0.0            # 1e-45 F/Hz^3
    ...

The offset delay is one way, in seconds; the offset loss is in ohm/s at
1 GHz; an open's capacitance is `C0 + C1*F + C2*F^2 + C3*F^3` at the
frequency F, its terms in the units above, which are those of the HP
standard definitions table (HP 8753A manual, 08753-99001, table 5-2).  An
open has all four terms and no other standard has any.  Every standard is
coaxial and a load is fixed, not sliding: the file has no key for either.

`parse()` checks a file's form: its keys, their types, that numbers are
finite.  What values and which base kits an analyzer takes is its
driver's to check.
"""

import math
import tomllib
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class StandardType(StrEnum):
    """What a standard is a model of."""

    SHORT = "short"
    OPEN = "open"
    LOAD = "load"
    # A length of line between the ports.
    THRU = "thru"


# The keys of an open's capacitance terms, lowest order first.
CAPACITANCE_KEYS = ("c0", "c1", "c2", "c3")
# The keys every standard has, each a number.
OFFSET_KEYS = (
    "offset_delay_s",
    "offset_loss_ohm_per_s",
    "offset_z0_ohm",
    "min_frequency_hz",
    "max_frequency_hz",
)
TYPE_KEY = "type"
LABEL_KEY = "label"
BASE_KEY = "base"
STANDARD_KEY = "standard"


@dataclass(frozen=True, kw_only=True)
class Standard:
    """One standard's model."""

    type: StandardType
    # One way, seconds.
    offset_delay_s: float
    # Ohm/s at 1 GHz.
    offset_loss_ohm_per_s: float
    offset_z0_ohm: float
    min_frequency_hz: float
    max_frequency_hz: float
    # An open's C0 to C3, in 1e-15 F, 1e-27 F/Hz, 1e-36 F/Hz^2 and
    # 1e-45 F/Hz^3; None for any other standard.
    capacitance: tuple[float, float, float, float] | None = None
    label: str | None = None


@dataclass(frozen=True, kw_only=True)
class Kit:
    """A kit: its name, the built-in kit it modifies, as the analyzer's
    driver names it, and its standards by their numbers in that kit."""

    label: str
    base: str
    standards: dict[int, Standard]


def _number(table: dict[str, Any], key: str, where: str) -> float:
    value = table.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{where}: {key} is not a number: {value!r}")
    if not math.isfinite(value):
        raise ValueError(f"{where}: {key} is not finite: {value!r}")
    return float(value)


def _string(table: dict[str, Any], key: str, where: str) -> str:
    value = table.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{where}: {key} is not a string: {value!r}")
    return value


def _standard(number: str, table: object) -> Standard:
    where = f"standard {number}"
    if not isinstance(table, dict):
        raise ValueError(f"{where}: not a table")
    name = _string(table, TYPE_KEY, where)
    try:
        kind = StandardType(name)
    except ValueError as error:
        raise ValueError(
            f"{where}: {TYPE_KEY} is not one of {', '.join(StandardType)}"
        ) from error
    known = {TYPE_KEY, LABEL_KEY, *OFFSET_KEYS}
    if kind is StandardType.OPEN:
        known.update(CAPACITANCE_KEYS)
    if unknown := sorted(set(table) - known):
        raise ValueError(f"{where}: a {kind} has no {', '.join(unknown)}")
    capacitance = None
    if kind is StandardType.OPEN:
        c0, c1, c2, c3 = (_number(table, key, where) for key in CAPACITANCE_KEYS)
        capacitance = (c0, c1, c2, c3)
    standard = Standard(
        type=kind,
        capacitance=capacitance,
        label=_string(table, LABEL_KEY, where) if LABEL_KEY in table else None,
        **{key: _number(table, key, where) for key in OFFSET_KEYS},
    )
    if standard.min_frequency_hz > standard.max_frequency_hz:
        raise ValueError(f"{where}: min_frequency_hz above max_frequency_hz")
    return standard


def parse(text: str) -> Kit:
    """A kit file's text as a Kit.  Raises ValueError for text that is
    not TOML, a key missing, unknown or of the wrong type, a number not
    finite, a standard number not a positive integer, no standards, or a
    minimum frequency above the maximum."""
    try:
        table = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"not TOML: {error}") from error
    if unknown := sorted(set(table) - {LABEL_KEY, BASE_KEY, STANDARD_KEY}):
        raise ValueError(f"kit: unknown {', '.join(unknown)}")
    standards = table.get(STANDARD_KEY)
    if not isinstance(standards, dict) or not standards:
        raise ValueError("kit: no standards")
    for number in standards:
        if not (number.isascii() and number.isdecimal() and int(number) > 0):
            raise ValueError(f"standard {number}: not a positive integer")
    return Kit(
        label=_string(table, LABEL_KEY, "kit"),
        base=_string(table, BASE_KEY, "kit"),
        standards={
            int(number): _standard(number, standard)
            for number, standard in standards.items()
        },
    )
