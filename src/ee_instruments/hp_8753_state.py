"""An HP 8753's state as a file: its learn string, and the analyzer it was
read from.  Learn strings of different firmware revisions are not
compatible (third_party/hp/8753-firmware-history.pdf).

The file is JSON, an object of:

    format        FORMAT, which says what the file is
    version       VERSION
    revision      the revision of ee-instruments that wrote it
                  (`provenance.revision()`); a file without one is read
    identity      the analyzer's `identity_with_serial()`: its model and
                  firmware revision are the learn string's
    date          when it was read, ISO 8601
    learn_string  the block as OUTPLEAS sent it, header and all, in
                  hexadecimal
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Self

from ee_instruments import json_fields

FORMAT = "ee-instruments HP 8753 state"
# The version written and read.
VERSION = 1


@dataclass(frozen=True, kw_only=True)
class SavedState:
    """A learn string read from an analyzer."""

    identity: str
    when: datetime
    # Its header and all.
    learn_string: bytes

    def json(self) -> str:
        """The file's text."""
        file = {
            **json_fields.header(format=FORMAT, version=VERSION),
            "identity": self.identity,
            "date": self.when.isoformat(timespec="seconds"),
            "learn_string": self.learn_string.hex(),
        }
        return json_fields.dumps(file, indent=1) + "\n"

    @classmethod
    def parse(cls, content: str) -> Self:
        """A file's text as a state.  Raises ValueError for text that is not
        JSON, not this format or not its version, or a field missing or not of
        its form."""
        file = json_fields.document(content, format=FORMAT, version=VERSION)
        text = json_fields.string(file, "learn_string")
        try:
            learn_string = bytes.fromhex(text)
        except ValueError as error:
            raise ValueError(f"learn_string: {error}") from error
        return cls(
            identity=json_fields.string(file, "identity"),
            when=json_fields.timestamp(file, "date"),
            learn_string=learn_string,
        )
