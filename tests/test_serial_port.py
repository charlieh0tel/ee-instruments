"""serial_port on a pseudoterminal."""

import errno
import fcntl
import os
import pty
from collections.abc import Iterator
from pathlib import Path

import pytest
import serial
from fake_scpi import FakeResource

from ee_instruments import scpi, serial_port, tiny_pfa
from ee_instruments.serial_port import PortInUse

# conftest makes every port look free; this module looks.
HOLDERS = serial_port.holders


@pytest.fixture
def port() -> Iterator[str]:
    """A terminal's path, which nothing has open."""
    master, slave = pty.openpty()
    path = os.ttyname(slave)
    os.close(slave)
    yield path
    os.close(master)


@pytest.fixture
def looks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(serial_port, "holders", HOLDERS)


@pytest.fixture
def held(port: str) -> Iterator[str]:
    """The port, open with no lock, as by a program that asks for none."""
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
    yield port
    os.close(fd)


@pytest.fixture
def locked(held: str) -> Iterator[str]:
    fd = os.open(held, os.O_RDWR | os.O_NOCTTY)
    fcntl.flock(fd, fcntl.LOCK_EX)
    yield held
    os.close(fd)


def never(*args: object, **keywords: object) -> None:
    raise AssertionError("the port was opened")


def test_holders_are_the_processes_with_the_port_open(held: str) -> None:
    assert HOLDERS(held) == [os.getpid()]


def test_a_port_nobody_has_open_has_no_holder(port: str) -> None:
    assert HOLDERS(port) == []


def test_holders_are_found_by_a_link_to_the_port(held: str, tmp_path: Path) -> None:
    link = tmp_path / "tty_unit"
    link.symlink_to(held)
    assert HOLDERS(str(link)) == [os.getpid()]


def test_without_proc_every_port_is_free(
    held: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(serial_port, "PROCESSES", tmp_path / "none")
    assert HOLDERS(held) == []


@pytest.mark.usefixtures("looks")
def test_a_port_held_without_a_lock_is_in_use_and_not_opened(
    held: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(serial, "Serial", never)
    monkeypatch.setattr(scpi, "resource_manager", lambda name: never)
    message = f"^{held}: held by process {os.getpid()}$"
    with pytest.raises(PortInUse, match=message):
        tiny_pfa.TinyPfa.open(held)
    with pytest.raises(PortInUse, match=message):
        scpi.Connection.at(f"ASRL{held}::INSTR").open()


def test_a_port_locked_is_in_use(locked: str) -> None:
    """As where its holder cannot be looked into."""
    with pytest.raises(PortInUse, match="locked by another program"):
        tiny_pfa.TinyPfa.open(locked)
    with pytest.raises(PortInUse, match="locked by another program"):
        scpi.Connection.at(f"ASRL{locked}::INSTR").open()


@pytest.mark.usefixtures("looks")
def test_a_port_opened_is_locked_until_closed(port: str) -> None:
    def lock() -> None:
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)

    with tiny_pfa.TinyPfa.open(port), pytest.raises(BlockingIOError):
        lock()
    lock()
    with (
        scpi.Connection.at(f"ASRL{port}::INSTR"),
        pytest.raises(BlockingIOError),
    ):
        lock()
    lock()


def test_another_error_of_the_port_is_raised_as_it_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def denied(*args: object, **keywords: object) -> None:
        raise serial.SerialException(errno.EACCES, "could not open port")

    monkeypatch.setattr(serial, "Serial", denied)
    with pytest.raises(serial.SerialException, match="could not open") as raised:
        serial_port.open_port("/dev/unit", baud_rate=9600, timeout_s=1.0)
    assert not isinstance(raised.value, PortInUse)


def test_a_resource_with_no_serial_port_is_not_locked() -> None:
    serial_port.take(FakeResource(), "/dev/unit")
