"""An instrument's memory dumped to a file, a chunk at a time, for the
dump verbs.

How far the read is goes to standard error after each chunk; once it is
done, the file's size and SHA-256 go to standard output.  A plain dump
refuses a file already there, which may be the only backup, and writes the
file only once the whole memory is read.  A resumed dump appends each
chunk as it is read and takes a file already there for the start of the
dump.
"""

import contextlib
import hashlib
import sys
from collections.abc import Callable
from pathlib import Path


def dump(
    file: Path,
    read: Callable[[range], bytes],
    *,
    name: str,
    units: int,
    chunk: int,
    unit: str = "byte",
    unit_bytes: int = 1,
    resume: bool = False,
) -> bytes:
    """Read `units` units, `unit_bytes` bytes each, by `read()` of a range
    of them counted from 0, `chunk` at a time, into `file`; returns the
    file's bytes.  Raises, before anything is read, FileExistsError for a
    plain dump's file that is there, and ValueError for a file to resume
    that is longer than the memory or not whole units."""
    done = 0
    if not resume and file.exists():
        raise FileExistsError(f"{file}: there already, not written over")
    if resume and file.exists():
        size = file.stat().st_size
        if size > units * unit_bytes or size % unit_bytes:
            raise ValueError(
                f"{file}: {size} bytes, not whole {unit}s of the {name}'s"
                f" {units * unit_bytes}"
            )
        done = size // unit_bytes
    data = bytearray()
    with file.open("ab") if resume else contextlib.nullcontext() as appended:
        for start in range(done, units, chunk):
            stop = min(start + chunk, units)
            read_now = read(range(start, stop))
            if appended is None:
                data += read_now
            else:
                appended.write(read_now)
                appended.flush()
            print(f"{name}: {stop} of {units} {unit}s", file=sys.stderr)
    if resume:
        data = bytearray(file.read_bytes())
    else:
        with file.open("xb") as created:
            created.write(data)
    print(f"{name} of {len(data)} bytes written to {file}")
    print(f"SHA-256 {hashlib.sha256(data).hexdigest()}")
    return bytes(data)
