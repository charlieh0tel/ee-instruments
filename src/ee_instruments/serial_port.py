"""A serial port taken by one program at a time.

Two programs reading one port each get some of the bytes, so a driver takes
its port alone, and one already held raises `PortInUse` with nothing read or
sent.

`check_free()` is before the port is opened, as opening it changes its
settings and drops what it has received.  It looks in Linux's
`/proc/*/fd` for a process that has the port open, however that one opened
it.  Another user's processes cannot be looked into, and other systems have
no such files: a port held there is taken for free.

`take()` and pyserial's `exclusive=True` are a lock (flock) for as long as
the port is open.  It refuses only a program that asks for the lock too, and
is refused only by one that has it.
"""

import errno
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import serial

PROCESSES = Path("/proc")


class PortInUse(serial.SerialException):  # type: ignore[misc]
    """Another program has the port."""


def holders(path: str) -> list[int]:
    """The processes that have the port open, of those that can be looked
    into, by process ID."""
    device = os.path.realpath(path)
    found = set()
    for link in PROCESSES.glob("[0-9]*/fd/*"):
        try:
            target = os.readlink(link)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            # Closed or ended meanwhile, or another user's.
            continue
        if target == device:
            found.add(int(link.parts[-3]))
    return sorted(found)


def check_free(path: str) -> None:
    """Raises PortInUse if a process has the port open."""
    if found := holders(path):
        processes = ", ".join(map(str, found))
        raise PortInUse(f"{path}: held by process {processes}")


@contextmanager
def _locking(path: str) -> Iterator[None]:
    """pyserial's error for a lock another program has, as PortInUse."""
    try:
        yield
    except serial.SerialException as error:
        if error.errno in (errno.EAGAIN, errno.EACCES) and "lock" in str(error):
            raise PortInUse(f"{path}: locked by another program") from error
        raise


def open_port(path: str, *, baud_rate: int, timeout_s: float) -> serial.Serial:
    """The port, opened and locked.  Raises PortInUse if another program
    has it."""
    check_free(path)
    with _locking(path):
        return serial.Serial(path, baud_rate, timeout=timeout_s, exclusive=True)


def take(resource: object, path: str) -> None:
    """Lock the port of a pyvisa-py serial resource, open; nothing for any
    other resource.  pyvisa-py opens it with no lock (pyvisa_py/serial.py,
    `SerialSession.after_parsing`, 0.8.1)."""
    sessions = getattr(getattr(resource, "visalib", None), "sessions", None)
    if sessions is None:
        return
    port = getattr(sessions.get(getattr(resource, "session", None)), "interface", None)
    if isinstance(port, serial.Serial):
        with _locking(path):
            port.exclusive = True
