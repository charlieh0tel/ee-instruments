"""Tests for json_fields, the checks of values read from a file."""

import json
import math
from typing import Any

import pytest

from ee_instruments import json_fields, provenance

FORMAT = "ee-instruments test"


def test_a_document_of_the_format_and_version_is_its_object() -> None:
    text = json.dumps({"format": FORMAT, "version": 2, "x": 1})
    assert json_fields.document(text, format=FORMAT, version=2)["x"] == 1


def test_a_header_has_the_format_version_and_revision() -> None:
    assert json_fields.header(format="f", version=3) == {
        "format": "f",
        "version": 3,
        "revision": provenance.revision(),
    }


def test_a_documents_revision_is_dropped_and_may_be_absent() -> None:
    with_one = json.dumps({**json_fields.header(format="f", version=1), "x": 1})
    without = json.dumps({"format": "f", "version": 1, "x": 1})
    for text in (with_one, without):
        assert json_fields.document(text, format="f", version=1) == {
            "format": "f",
            "version": 1,
            "x": 1,
        }


def test_a_documents_revision_not_text_raises() -> None:
    text = json.dumps({"format": "f", "version": 1, "revision": 7})
    with pytest.raises(ValueError, match="revision"):
        json_fields.document(text, format="f", version=1)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{", "^not JSON"),
        ("[]", "^not a file of the format"),
        (json.dumps({"format": "other", "version": 2}), "^not a file of the format"),
        (json.dumps({"format": FORMAT, "version": 1}), "^version 1: not 2$"),
        (json.dumps({"format": FORMAT, "version": True}), "^version True: not 2$"),
    ],
)
def test_a_document_not_of_the_format_or_version_raises(
    text: str, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        json_fields.document(text, format=FORMAT, version=2)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ([], "^x is not an object"),
        ({"a": 1}, "^x lacks b$"),
        ({"a": 1, "b": 2, "c": 3}, "^x has 'c', not of the form$"),
    ],
)
def test_a_table_not_of_exactly_its_keys_raises(value: object, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        json_fields.table(value, "x", ("a", "b"))


def test_a_table_without_keys_is_any_object() -> None:
    assert json_fields.table({"c": 3}, "x") == {"c": 3}


def test_rows_are_a_list() -> None:
    with pytest.raises(ValueError, match="^x is not a list"):
        json_fields.rows({}, "x")


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (True, "is not a number"),
        ("1", "is not a number"),
        (None, "is not a number"),
        (math.nan, "is not finite"),
        (math.inf, "is not finite"),
        (10**400, "is not finite"),
    ],
)
def test_finite_refuses_what_is_not_a_finite_number(
    value: object, message: str
) -> None:
    with pytest.raises(ValueError, match=f"^x {message}"):
        json_fields.finite(value, "x")


def test_finite_takes_an_integer_as_a_float() -> None:
    assert json_fields.finite(3, "x") == 3.0


TABLE: dict[str, Any] = {"n": 1.5, "w": 2, "s": "a", "z": None, "b": True}


@pytest.mark.parametrize(
    ("check", "key", "message"),
    [
        (json_fields.number, "s", "^t: s is not a number"),
        (json_fields.whole, "n", "^t: n is not a whole number"),
        (json_fields.whole, "b", "^t: b is not a whole number"),
        (json_fields.string, "w", "^t: w is not a string"),
        (json_fields.string, "missing", "^t: missing is not a string"),
        (json_fields.optional_string, "w", "^t: w is not a string or null"),
    ],
)
def test_a_keyed_check_names_where_and_key(check: Any, key: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        check(TABLE, key, "t")


def test_a_keyed_check_without_where_names_the_key_alone() -> None:
    with pytest.raises(ValueError, match="^s is not a number"):
        json_fields.number(TABLE, "s")


def test_keyed_checks_return_the_value() -> None:
    assert (
        json_fields.number(TABLE, "n"),
        json_fields.whole(TABLE, "w"),
        json_fields.string(TABLE, "s"),
        json_fields.optional_string(TABLE, "z"),
    ) == (1.5, 2, "a", None)


def test_dumps_refuses_a_number_that_is_not_finite() -> None:
    assert json_fields.dumps({"a": 1.5}) == '{"a": 1.5}'
    with pytest.raises(ValueError, match="not JSON compliant"):
        json_fields.dumps([math.inf])


def test_a_timestamp_has_its_offset_from_utc() -> None:
    when = json_fields.timestamp({"date": "2026-12-14T20:00:00+01:00"}, "date")
    assert when.utcoffset() is not None
    assert when.isoformat() == "2026-12-14T20:00:00+01:00"


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("2026-12-14T20:00:00", r"^run: date: 2026-12-14T20:00:00 has no offset"),
        ("noon", r"^run: date: Invalid isoformat"),
        (5, r"^run: date is not a string"),
    ],
)
def test_a_timestamp_without_an_offset_or_not_one_is_refused(
    value: object, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        json_fields.timestamp({"date": value}, "date", "run")
