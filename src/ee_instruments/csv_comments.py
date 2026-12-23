"""Comment lines in the CSV files this package writes: lines that begin
with `COMMENT`, `# name: value`, before the header row.  A file's first
says the revision that wrote it (`revision()`); `line()` is any other.  The
csv module has no comments, so a reader here drops them first
(`uncommented()`).
"""

from collections.abc import Iterable, Iterator

from ee_instruments import provenance

# What a comment line begins with.
COMMENT = "#"


def line(text: str) -> str:
    """A comment line of `text`, with its newline."""
    return f"{COMMENT} {text}\n"


def revision() -> str:
    """The comment line, with its newline, of the running revision."""
    return line(provenance.labeled())


def uncommented(lines: Iterable[str]) -> Iterator[str]:
    """`lines` without the comment lines."""
    return (each for each in lines if not each.startswith(COMMENT))
