"""Checks of the values in a JSON (or TOML) file, as it is read: each
returns the value as its type or raises ValueError naming it.

A keyed check names the value `where: key`, or `key` when `where` is
empty; the others take its name whole, as `what`.

`dumps()` writes a value as such a file has it.  `header()` begins a
file of a format: its `format`, `version` and the `revision` of
ee-instruments that wrote it (`provenance.revision()`), which `document()`
checks is text, if the file has one, and drops.
"""

import functools
import json
import math
from datetime import datetime
from typing import Any

from ee_instruments import provenance

# JSON text of a value; a number that is not finite is refused, as JSON has
# none.
dumps = functools.partial(json.dumps, allow_nan=False)
# The key of the revision that wrote a file.
REVISION_KEY = provenance.NAME


def header(*, format: str, version: int) -> dict[str, Any]:
    """The keys a file of a format begins with."""
    return {"format": format, "version": version, REVISION_KEY: provenance.revision()}


def document(text: str, *, format: str, version: int) -> dict[str, Any]:
    """A JSON file's object, with its `format` and `version` checked and
    its `revision`, if any, dropped.  Raises ValueError for text that is
    not JSON, not an object of that format, another version, or a revision
    that is not text."""
    try:
        file = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"not JSON: {error}") from error
    if not isinstance(file, dict) or file.get("format") != format:
        raise ValueError(f"not a file of the format {format!r}")
    found = file.get("version")
    if isinstance(found, bool) or found != version:
        raise ValueError(f"version {found!r}: not {version}")
    if REVISION_KEY in file:
        string(file, REVISION_KEY)
        del file[REVISION_KEY]
    return file


def table(
    value: object, what: str, keys: tuple[str, ...] | None = None
) -> dict[str, Any]:
    """An object; of exactly `keys`, if given."""
    if not isinstance(value, dict):
        raise ValueError(f"{what} is not an object: {value!r}")
    if keys is None:
        return value
    if missing := [key for key in keys if key not in value]:
        raise ValueError(f"{what} lacks {', '.join(missing)}")
    if unknown := [key for key in value if key not in keys]:
        raise ValueError(f"{what} has {', '.join(map(repr, unknown))}, not of the form")
    return value


def rows(value: object, what: str) -> list[Any]:
    """A list."""
    if not isinstance(value, list):
        raise ValueError(f"{what} is not a list: {value!r}")
    return value


def texts(table: dict[str, Any], key: str, where: str = "") -> list[str]:
    """`key`'s list of texts."""
    values = rows(table[key], _name(where, key))
    if not all(isinstance(value, str) for value in values):
        raise ValueError(f"{_name(where, key)} is not all text: {values!r}")
    return values


def finite(value: object, what: str) -> float:
    """A finite number, not a boolean."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{what} is not a number: {value!r}")
    try:
        number = float(value)
    except OverflowError as error:
        raise ValueError(f"{what} is not finite: {value!r}") from error
    if not math.isfinite(number):
        raise ValueError(f"{what} is not finite: {value!r}")
    return number


def truth(value: object, what: str) -> bool:
    """A boolean."""
    if not isinstance(value, bool):
        raise ValueError(f"{what} is not true or false: {value!r}")
    return value


def _name(where: str, key: str) -> str:
    return f"{where}: {key}" if where else key


def number(table: dict[str, Any], key: str, where: str = "") -> float:
    """`table[key]`, a finite number; missing is not one."""
    return finite(table.get(key), _name(where, key))


def whole(table: dict[str, Any], key: str, where: str = "") -> int:
    """`table[key]`, an integer, not a boolean."""
    value = table.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{_name(where, key)} is not a whole number: {value!r}")
    return value


def string(table: dict[str, Any], key: str, where: str = "") -> str:
    """`table[key]`, a string."""
    value = table.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{_name(where, key)} is not a string: {value!r}")
    return value


def timestamp(table: dict[str, Any], key: str, where: str = "") -> datetime:
    """`table[key]`, an ISO 8601 date and time with its offset from UTC: one
    without is refused, as it says no instant."""
    name = _name(where, key)
    text = string(table, key, where)
    try:
        when = datetime.fromisoformat(text)
    except ValueError as error:
        raise ValueError(f"{name}: {error}") from error
    if when.utcoffset() is None:
        raise ValueError(f"{name}: {when.isoformat()} has no offset from UTC")
    return when


def optional_string(table: dict[str, Any], key: str, where: str = "") -> str | None:
    """`table[key]`, a string or null (or missing)."""
    value = table.get(key)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{_name(where, key)} is not a string or null: {value!r}")
    return value
