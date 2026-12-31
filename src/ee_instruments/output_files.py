"""The files a command writes: none over another, none over what it read."""

import os
from collections.abc import Iterable
from pathlib import Path


def write_new(path: Path, data: bytes) -> None:
    """Write a file.  Raises FileExistsError for one there already."""
    with path.open("xb") as file:
        file.write(data)


def check_apart(outputs: Iterable[Path | None], inputs: Iterable[Path | None]) -> None:
    """Raises ValueError for an output that is an input, or another output:
    the same path, or, where both are there, the same file (a link to it,
    hard or symbolic), which writing it would destroy."""
    seen = [path for path in inputs if path is not None]
    for output in filter(None, outputs):
        for other in seen:
            if output.resolve() == other.resolve() or (
                output.exists() and other.exists() and os.path.samefile(output, other)
            ):
                raise ValueError(f"{output}: the same file as {other}, not written")
        seen.append(output)
