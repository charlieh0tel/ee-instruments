"""Tests for cli.run, every command's entry point and error policy."""

import io
import sys
from collections.abc import Callable

import pytest

from ee_instruments import cli


def raising(error: BaseException) -> Callable[[], int]:
    def main() -> int:
        raise error

    return main


@pytest.fixture(autouse=True)
def command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["/venv/bin/hp_8560e"])
    monkeypatch.delenv(cli.TRACEBACK_VARIABLE, raising=False)


def test_a_command_s_status_is_its_main_s() -> None:
    assert cli.run(lambda: 3) == 3


@pytest.mark.parametrize(
    ("error", "line"),
    [
        (ValueError("span 0 Hz below 100"), "hp_8560e: span 0 Hz below 100"),
        (TimeoutError(), "hp_8560e: TimeoutError"),
        (FileNotFoundError(2, "No such file", "x"), "hp_8560e: [Errno 2]"),
        (RuntimeError("ERR 112"), "hp_8560e: ERR 112"),
        (EOFError("EOF when reading a line"), "hp_8560e: EOF when reading a line"),
    ],
)
def test_a_reported_failure_is_one_line_and_status_1(
    error: Exception, line: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.run(raising(error)) == cli.FAILED
    printed = capsys.readouterr().err.splitlines()
    assert len(printed) == 1
    assert printed[0].startswith(line)


def test_a_failure_s_cause_is_named_after_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    try:
        raise TimeoutError("ERR?")
    except TimeoutError as cause:
        error = RuntimeError("meter")
        error.__cause__ = cause
    assert cli.run(raising(error)) == cli.FAILED
    assert capsys.readouterr().err == "hp_8560e: meter: ERR?\n"


def test_a_cause_the_message_has_already_is_not_named_again(
    capsys: pytest.CaptureFixture[str],
) -> None:
    error = ValueError("grab: no picture (the plot draws nothing)")
    error.__cause__ = ValueError("the plot draws nothing")
    assert cli.run(raising(error)) == cli.FAILED
    assert capsys.readouterr().err == f"hp_8560e: {error}\n"


def test_ctrl_c_is_one_line_and_status_130(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.run(raising(KeyboardInterrupt())) == cli.INTERRUPTED
    assert capsys.readouterr().err == "hp_8560e: interrupted\n"


@pytest.mark.parametrize(
    "error", [TypeError("bug"), KeyError("bug"), NotImplementedError("bug")]
)
def test_a_fault_of_the_program_keeps_its_traceback(error: Exception) -> None:
    with pytest.raises(type(error)):
        cli.run(raising(error))


def test_the_variable_keeps_every_traceback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(cli.TRACEBACK_VARIABLE, "1")
    with pytest.raises(ValueError):
        cli.run(raising(ValueError("x")))
    with pytest.raises(KeyboardInterrupt):
        cli.run(raising(KeyboardInterrupt()))


def test_without_a_main_the_command_s_module_s_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "argv", ["/venv/bin/units"])
    monkeypatch.setattr("ee_instruments.units.main", lambda: 7, raising=False)
    assert cli.run() == 7


def test_ask_prompts_on_standard_error_and_waits_for_enter(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n"))
    cli.ask("connect the open to port 1")
    captured = capsys.readouterr()
    assert captured.err == "connect the open to port 1, then press Enter: "
    assert captured.out == ""


def test_ask_with_nobody_there_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    with pytest.raises(EOFError, match="no operator"):
        cli.ask("connect the open to port 1")
