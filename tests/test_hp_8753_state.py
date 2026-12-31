"""An HP 8753's state as a file."""

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from ee_instruments.hp_8753_state import SavedState

SAVED = SavedState(
    identity="HEWLETT PACKARD,8753D,0000A00000,5.48",
    when=datetime(2026, 12, 30, 12, tzinfo=UTC),
    learn_string=b"#A\x00\x03\x00;\xff",
)


def changed(**fields: Any) -> str:
    """SAVED's file with fields changed, or left out where None."""
    file = json.loads(SAVED.json()) | fields
    return json.dumps({key: value for key, value in file.items() if value is not None})


def test_a_state_is_read_as_it_was_written() -> None:
    assert SavedState.parse(SAVED.json()) == SAVED


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("#A", "not JSON"),
        (changed(format="another"), "not a file of the format"),
        (changed(version=2), "version 2: not 1"),
        (changed(identity=None), "identity is not a string"),
        (changed(date="2026-12-30"), "date"),
        (changed(learn_string=None), "learn_string is not a string"),
        (changed(learn_string="234"), "learn_string: "),
        (changed(learn_string="zz"), "learn_string: "),
    ],
)
def test_what_is_not_a_state_raises(text: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        SavedState.parse(text)
