"""Calls made in parallel lanes: each `Lane` is a thread that makes its calls
in turn, and `running()` starts lanes and stops them.

Whatever is raised within `running()`, Ctrl-C too, is raised in each lane as
KeyboardInterrupt, by CPython's PyThreadState_SetAsyncExc: a lane's call
unwinds in its own thread, closing what it has open, as it would in the main
thread.  A thread takes it at its next Python bytecode, so a call blocked in C
(a socket's connect, a USB transfer, a name's lookup) takes it on its return;
pyvisa-py waits for a socket in selects of 2 s at most.  `running()` waits for
the calls that hold something to close, for so long, and for no other: the
threads are daemons, which end with the program.
"""

import ctypes
import logging
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

logger = logging.getLogger(__name__)

# What a call returns.
T = TypeVar("T")

# How often a wait looks whether it is over, or has been interrupted.
POLL_S = 0.05


@dataclass(frozen=True)
class Task(Generic[T]):
    """A call for a lane to make, and its result."""

    call: Callable[[], T]
    # Whether it opens what an interrupt is to wait for it to close.
    holds: bool = False
    # What the call returned or raised; never done if the lane stopped first.
    result: Future[T] = field(default_factory=Future)


class Lane(threading.Thread, Generic[T]):
    """Makes the calls of its tasks in turn, and none after one that
    raises."""

    def __init__(self, name: str, tasks: Sequence[Task[T]]) -> None:
        super().__init__(name=name, daemon=True)
        self.tasks = tasks
        # The task whose call is being made.
        self._current: Task[T] | None = None
        # Held to change the two below, so that an interrupt comes while the
        # calls are made or not at all.
        self._lock = threading.Lock()
        self._interruptible = False
        self._interrupted = False

    def holds(self) -> bool:
        """Whether the call being made is one to wait for."""
        current = self._current
        return self.is_alive() and current is not None and current.holds

    def run(self) -> None:
        try:
            with self._lock:
                if self._interrupted:
                    return
                self._interruptible = True
            self._make_calls()
            with self._lock:
                self._interruptible = False
        except KeyboardInterrupt:
            # interrupt()'s, between two calls: whoever sent it knows.
            return

    def _make_calls(self) -> None:
        for task in self.tasks:
            self._current = task
            try:
                value = task.call()
            # Raised again where the result is asked for.
            except BaseException as error:  # noqa: BLE001
                task.result.set_exception(error)
                return
            finally:
                self._current = None
            task.result.set_result(value)

    def interrupt(self) -> None:
        """Raise KeyboardInterrupt in the lane, once; nothing if its calls are
        over, and none is made if it has not begun."""
        with self._lock:
            self._interrupted = True
            if self._interruptible and self.ident is not None:
                self._interruptible = False
                ctypes.pythonapi.PyThreadState_SetAsyncExc(
                    ctypes.c_ulong(self.ident), ctypes.py_object(KeyboardInterrupt)
                )


def pause(seconds: float) -> None:
    """A sleep in a lane, which an interrupt ends within POLL_S."""
    deadline = time.monotonic() + seconds
    while (left_s := deadline - time.monotonic()) > 0:
        time.sleep(min(left_s, POLL_S))


@contextmanager
def running(lanes: Sequence[Lane[Any]], *, close_timeout_s: float) -> Iterator[None]:
    """The lanes started.  Whatever is raised within is raised again once the
    lanes are interrupted and their calls that hold something have ended, or
    `close_timeout_s` is over, which is logged."""
    try:
        for lane in lanes:
            lane.start()
        yield
    except BaseException:
        for lane in lanes:
            lane.interrupt()
        deadline = time.monotonic() + close_timeout_s
        while holding := [lane.name for lane in lanes if lane.holds()]:
            if time.monotonic() >= deadline:
                logger.warning(
                    "not closed within %g s: %s", close_timeout_s, ", ".join(holding)
                )
                break
            time.sleep(POLL_S)
        raise
