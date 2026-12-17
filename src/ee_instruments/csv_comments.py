"""Comment lines in the CSV files this package writes: lines that begin
with `COMMENT`, `# name: value`, before the header row.  A file's first
says the revision that wrote it (`revision()`).  The csv module has no
comments, so a reader here drops them first (`uncommented()`).
"""

from collections.abc import Iterable, Iterator

from ee_instruments import provenance

# What a comment line begins with.
COMMENT = "#"


def revision() -> str:
    """The comment line, with its newline, of the running revision."""
    return f"{COMMENT} {provenance.labeled()}\n"


def uncommented(lines: Iterable[str]) -> Iterator[str]:
    """`lines` without the comment lines."""
    return (line for line in lines if not line.startswith(COMMENT))
