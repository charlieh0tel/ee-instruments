import hashlib
from pathlib import Path

import pytest
from fake_hp_e4418b import FakeE4418B
from fake_scpi import FakeManager

from ee_instruments.hp_e4418b import (
    HPE4418B,
    PEEK_WORDS,
    RAM_BYTES,
    WORD_BYTES,
    dump_ram,
)

RESOURCE = "TCPIP::gateway::gpib0,13::INSTR"
RAM_WORDS = RAM_BYTES // WORD_BYTES


def opened(resource: FakeE4418B) -> HPE4418B:
    meter = HPE4418B(FakeManager(resource), RESOURCE).open()
    resource.written.clear()
    return meter


def test_the_whole_ram_is_written_and_described(tmp_path: Path) -> None:
    resource = FakeE4418B()
    file = tmp_path / "ram.bin"
    dump_ram(opened(resource), file)
    assert file.read_bytes() == resource.ram
    note = (tmp_path / "ram.bin.txt").read_text()
    assert hashlib.sha256(resource.ram).hexdigest() in note
    assert "firmware A1.07.00" in note
    peeks = [line for line in resource.written if line.startswith("DIAG:")]
    assert peeks[0] == "DIAG:PEEK:BLOCK? 14680064,256"
    assert peeks[-1] == "DIAG:PEEK:BLOCK? 15203840,256"
    assert len(peeks) == RAM_WORDS // PEEK_WORDS
    # Free run off meanwhile, and nothing else set.
    assert [line for line in resource.written if "?" not in line] == [
        "INIT1:CONT OFF",
        "INIT1:CONT ON",
    ]


@pytest.mark.parametrize("name", ["ram.bin", "ram.bin.txt"])
def test_nothing_is_read_or_written_over_a_file(tmp_path: Path, name: str) -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    (tmp_path / name).write_text("kept")
    with pytest.raises(FileExistsError):
        dump_ram(meter, tmp_path / "ram.bin")
    assert not any(line.startswith("DIAG:") for line in resource.written)
    assert [path.read_text() for path in tmp_path.iterdir()] == ["kept"]


def test_an_answer_that_ends_elsewhere_raises(tmp_path: Path) -> None:
    resource = FakeE4418B()
    resource.peek_end = b"\0\n"
    with pytest.raises(ValueError, match="then"):
        dump_ram(opened(resource), tmp_path / "ram.bin")
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize(
    "words",
    [
        range(PEEK_WORDS + 1),
        range(-1, 1),
        range(RAM_WORDS - 1, RAM_WORDS + 1),
        range(0),
        range(0, 4, 2),
    ],
)
def test_words_outside_the_ram_are_refused_unsent(words: range) -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    with pytest.raises(ValueError, match="not up to"):
        meter.read_ram(words)
    assert resource.written == []
