"""lanes: calls in parallel, one at a time in each lane, and their stop."""

import threading
import time

import pytest

from ee_instruments.lanes import Lane, Task, pause, running

# How long a test waits for another thread before it fails.
DEADLINE_S = 30.0


class Stopped(Exception):
    """What a test raises within running()."""


def test_a_lane_makes_its_calls_in_turn_and_lanes_go_at_once() -> None:
    made: list[int] = []
    meet = threading.Barrier(2)

    def call(number: int) -> int:
        meet.wait(DEADLINE_S)
        made.append(number)
        return number

    first = [Task(lambda: call(1)), Task(lambda: call(2))]
    second = [Task(lambda: call(3)), Task(lambda: call(4))]
    with running([Lane("a", first), Lane("b", second)], close_timeout_s=DEADLINE_S):
        assert [task.result.result() for task in [*first, *second]] == [1, 2, 3, 4]
    assert made.index(1) < made.index(2)
    assert made.index(3) < made.index(4)


@pytest.mark.parametrize("fault", [KeyError("a bug"), KeyboardInterrupt()])
def test_what_a_call_raises_is_its_result_and_ends_its_lane(
    fault: BaseException,
) -> None:
    def fail() -> int:
        raise fault

    failing, after = Task(fail), Task(lambda: 1)
    lane = Lane("a", [failing, after])
    with (
        pytest.raises(type(fault)),
        running([lane], close_timeout_s=DEADLINE_S),
    ):
        failing.result.result()
    lane.join(DEADLINE_S)
    assert not after.result.done()


def test_an_interrupt_unwinds_a_call_and_waits_for_it() -> None:
    begun = threading.Event()
    closed: list[str] = []

    def hold() -> None:
        try:
            begun.set()
            pause(DEADLINE_S)
        finally:
            # A close that takes a while is waited for.
            time.sleep(0.1)
            closed.append("a")

    after = Task(lambda: closed.append("after"))
    with (
        pytest.raises(Stopped),
        running(
            [Lane("a", [Task(hold, holds=True), after])], close_timeout_s=DEADLINE_S
        ),
    ):
        assert begun.wait(DEADLINE_S)
        raise Stopped
    assert closed == ["a"]


@pytest.mark.parametrize("holds", [True, False])
def test_a_call_blocked_in_c_is_waited_for_only_so_long_and_only_if_it_holds(
    holds: bool, caplog: pytest.LogCaptureFixture
) -> None:
    begun, release = threading.Event(), threading.Event()

    def block() -> None:
        begun.set()
        release.wait()

    lane = Lane("gateway.example", [Task(block, holds=holds)])
    # Not waited for: a wait of DEADLINE_S would be logged at its end.
    close_timeout_s = 0.0 if holds else DEADLINE_S
    with pytest.raises(Stopped), running([lane], close_timeout_s=close_timeout_s):
        assert begun.wait(DEADLINE_S)
        raise Stopped
    assert lane.is_alive()
    release.set()
    lane.join(DEADLINE_S)
    assert not lane.is_alive()
    assert [record.message for record in caplog.records] == (
        ["not closed within 0 s: gateway.example"] if holds else []
    )


def test_a_lane_interrupted_before_it_begins_makes_no_call() -> None:
    task = Task(lambda: 1)
    lane = Lane("a", [task])
    lane.interrupt()
    lane.start()
    lane.join(DEADLINE_S)
    assert not task.result.done()


def test_a_lane_interrupted_when_its_calls_are_over_is_left_alone() -> None:
    lane = Lane("a", [Task(lambda: 1)])
    lane.start()
    lane.join(DEADLINE_S)
    lane.interrupt()
    assert lane.tasks[0].result.result() == 1


def test_a_pause_lasts_its_time() -> None:
    began = time.monotonic()
    pause(0.06)
    assert time.monotonic() - began >= 0.06
    pause(-1.0)
