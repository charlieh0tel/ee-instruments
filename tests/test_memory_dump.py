"""Tests for memory_dump, an instrument's memory dumped to a file."""

import hashlib
from pathlib import Path

import pytest

from ee_instruments import memory_dump

MEMORY = bytes(range(10))


def read(units: range) -> bytes:
    """Two bytes a unit: the memory's bytes at twice the unit numbers."""
    return MEMORY[2 * units.start : 2 * units.stop]


def test_a_dump_is_read_a_chunk_at_a_time_and_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "m.bin"
    data = memory_dump.dump(
        file, read, name="RAM", units=5, chunk=2, unit="word", unit_bytes=2
    )
    assert data == file.read_bytes() == MEMORY
    printed = capsys.readouterr()
    assert printed.err.splitlines() == [
        "RAM: 2 of 5 words",
        "RAM: 4 of 5 words",
        "RAM: 5 of 5 words",
    ]
    assert printed.out.splitlines() == [
        f"RAM of 10 bytes written to {file}",
        f"SHA-256 {hashlib.sha256(MEMORY).hexdigest()}",
    ]


def test_a_dump_that_fails_writes_nothing(tmp_path: Path) -> None:
    file = tmp_path / "m.bin"

    def failing(units: range) -> bytes:
        if units.start:
            raise TimeoutError
        return read(units)

    with pytest.raises(TimeoutError):
        memory_dump.dump(file, failing, name="RAM", units=5, chunk=2, unit_bytes=2)
    assert not file.exists()


def test_a_file_there_is_not_written_over_and_nothing_is_read(
    tmp_path: Path,
) -> None:
    file = tmp_path / "m.bin"
    file.write_bytes(b"backup")

    def unread(units: range) -> bytes:
        raise AssertionError(units)

    with pytest.raises(FileExistsError, match="not written over"):
        memory_dump.dump(file, unread, name="RAM", units=5, chunk=2, unit_bytes=2)
    assert file.read_bytes() == b"backup"


def test_a_resumed_dump_reads_only_what_the_file_lacks(tmp_path: Path) -> None:
    file = tmp_path / "m.bin"
    file.write_bytes(MEMORY[:4])
    asked: list[range] = []

    def recorded(units: range) -> bytes:
        asked.append(units)
        return read(units)

    data = memory_dump.dump(
        file, recorded, name="ROM", units=5, chunk=2, unit_bytes=2, resume=True
    )
    assert data == file.read_bytes() == MEMORY
    assert asked == [range(2, 4), range(4, 5)]


def test_a_resumed_dump_that_fails_keeps_the_chunks_read(tmp_path: Path) -> None:
    file = tmp_path / "m.bin"

    def failing(units: range) -> bytes:
        if units.start >= 2:
            raise TimeoutError
        return read(units)

    with pytest.raises(TimeoutError):
        memory_dump.dump(
            file, failing, name="ROM", units=5, chunk=2, unit_bytes=2, resume=True
        )
    assert file.read_bytes() == MEMORY[:4]


@pytest.mark.parametrize("kept", [MEMORY + b"x", MEMORY[:3]])
def test_a_file_to_resume_not_whole_units_of_the_memory_is_refused(
    tmp_path: Path, kept: bytes
) -> None:
    file = tmp_path / "m.bin"
    file.write_bytes(kept)
    with pytest.raises(ValueError, match="not whole words of the ROM's 10"):
        memory_dump.dump(
            file,
            read,
            name="ROM",
            units=5,
            chunk=2,
            unit="word",
            unit_bytes=2,
            resume=True,
        )
    assert file.read_bytes() == kept
