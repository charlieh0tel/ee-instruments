from pathlib import Path

import pytest
from fake_scpi import FakeManager, FakeResource

from ee_instruments import firmware_update
from ee_instruments.firmware_update import (
    UPDATE_COMMAND,
    Updatable,
    update_message,
)

RESOURCE = "TCPIP::instrument::inst0::INSTR"
FIRMWARE = bytes(range(256)) * 4


def opened(resource: FakeResource) -> Updatable:
    return Updatable(FakeManager(resource), RESOURCE).open()


def test_the_message_is_the_command_then_a_definite_block_then_a_newline() -> None:
    assert update_message("SYST:UPD", b"abc") == b"SYST:UPD #13abc\n"


def test_no_firmware_is_refused_with_nothing_sent() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    written = list(resource.written)
    with pytest.raises(ValueError, match="empty"):
        instrument.update(firmware=b"")
    assert (resource.written, resource.written_raw) == (written, [])


def test_update_sends_the_bytes_as_they_are_within_its_timeout() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    written = list(resource.written)
    before = resource.timeout
    instrument.update(firmware=FIRMWARE, timeout_s=30.0)
    assert resource.written_raw == [
        f"{UPDATE_COMMAND} #41024".encode("ascii") + FIRMWARE + b"\n"
    ]
    # Nothing read or written after it, and the timeout put back.
    assert resource.written == written
    assert resource.timeout == before


def test_main_prints_the_identity_then_what_it_sent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = FakeResource()
    monkeypatch.setattr(
        Updatable, "at", classmethod(lambda cls, name: cls(FakeManager(resource), name))
    )
    path = tmp_path / "fw.upd"
    path.write_bytes(FIRMWARE)
    assert firmware_update.main([RESOURCE, str(path), "--command", "X:Y"]) == 0
    assert resource.written_raw == [b"X:Y #41024" + FIRMWARE + b"\n"]
    assert capsys.readouterr().out.splitlines() == [
        f"was: {resource.idn}",
        f"sent {len(FIRMWARE)} bytes from {path}",
    ]
