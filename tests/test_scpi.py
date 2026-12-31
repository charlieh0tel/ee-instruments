import argparse
import errno
import logging
import math
import os
import socket
import time
from collections.abc import Callable
from enum import StrEnum
from typing import Any, NoReturn, Self

import pytest
import pyvisa
from fake_scpi import UNDEFINED_HEADER, FakeManager, FakeResource
from pyvisa.constants import StatusCode

from ee_instruments import scpi
from ee_instruments.cli import (
    add_host_argument,
    add_resource_argument,
    print_errors,
    print_identity,
)
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    FLOATS,
    FLUSH_LIMIT_S,
    FLUSH_POLL_S,
    FLUSH_TIMEOUT_S,
    INFINITY,
    INT,
    MAX_ERRORS,
    MAX_STALE,
    MESSAGE_AVAILABLE,
    Codec,
    Connection,
    EndlessOutput,
    HostNotFound,
    Parameter,
    PresetInstrument,
    ScpiError,
    ScpiInstrument,
    SettingsMismatch,
    definite_block,
    gateway_host,
    gpib_board,
    in_unit,
    keyword,
    lan_host,
    on_gpib,
    on_off,
    reading,
    readings,
    resource_manager,
    same_boolean,
    same_keyword,
    same_text,
)
from ee_instruments.units import MS_PER_S

RESOURCE = "TCPIP::instrument::inst0::INSTR"
SOCKET = "TCPIP::instrument::5025::SOCKET"
GATEWAY_RESOURCE = "TCPIP::gateway.example::gpib0,3::INSTR"
SCIENTIFIC = "+1.00000E+006"


def opened(resource: FakeResource, name: str = RESOURCE) -> ScpiInstrument:
    return ScpiInstrument(FakeManager(resource), name).open()


@pytest.mark.parametrize("settle", [False, True])
def test_a_timeout_is_set_within_and_put_back_after(settle: bool) -> None:
    resource = FakeResource()
    instrument = opened(resource)
    before, clears = resource.timeout, resource.clears
    with instrument._timeout(2.5, settle=settle):
        assert resource.timeout == 2500
    assert resource.timeout == before
    with instrument._timeout(None, settle=settle):
        assert resource.timeout == before
    with pytest.raises(TimeoutError), instrument._timeout(2.5, settle=settle):
        raise TimeoutError
    assert resource.timeout == before
    assert resource.clears == clears + settle
    with pytest.raises(ValueError), instrument._timeout(2.5, settle=settle):
        raise ValueError
    assert resource.timeout == before
    assert resource.clears == clears + settle


def test_the_resource_option_names_its_setting(
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = argparse.ArgumentParser()
    add_resource_argument(parser, "--meter", section="hp_436a", whose="the 436A")
    assert parser.parse_args([]).meter is None
    assert parser.parse_args(["--meter", SOCKET]).meter == SOCKET
    parser.print_help()
    help_text = " ".join(capsys.readouterr().out.split())
    assert (
        "--meter RESOURCE the 436A's VISA resource, or its name in --config"
        " (default: [hp_436a] resource in --config)" in help_text
    )


def test_a_resource_option_without_a_setting_is_required(
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = argparse.ArgumentParser()
    add_resource_argument(parser, "--resource", section=None)
    assert parser.parse_args(["--resource", SOCKET]).resource == SOCKET
    parser.print_help()
    assert "VISA resource" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        parser.parse_args([])
    assert "--resource" in capsys.readouterr().err


def test_an_optional_resource_option_without_a_setting_is_none_left_out(
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = argparse.ArgumentParser()
    add_resource_argument(parser, "--resource", section=None, optional=True)
    assert parser.parse_args([]).resource is None
    assert parser.parse_args(["--resource", SOCKET]).resource == SOCKET
    parser.print_help()
    help_text = capsys.readouterr().out
    assert "VISA resource" in help_text
    assert "default" not in help_text


def test_the_host_option_names_its_setting_if_it_has_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = argparse.ArgumentParser()
    add_host_argument(parser, section="e5810a", whose="the gateway")
    assert parser.parse_args([]).host is None
    assert parser.parse_args(["--host", "10.0.0.1"]).host == "10.0.0.1"
    parser.print_help()
    help_text = " ".join(capsys.readouterr().out.split())
    assert (
        "--host HOST the gateway's host (default: [e5810a] host in --config)"
        in help_text
    )
    parser = argparse.ArgumentParser()
    add_host_argument(parser)
    assert parser.parse_args([]).host is None
    parser.print_help()
    help_text = " ".join(capsys.readouterr().out.split())
    assert "--host HOST host" in help_text
    assert "default" not in help_text


def test_the_identify_verb_prints_the_identity(
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = FakeResource()
    print_identity(opened(resource), argparse.Namespace())
    assert capsys.readouterr().out == resource.idn + "\n"


def test_open_keeps_the_errors_it_cleared() -> None:
    resource = FakeResource()
    resource.errors.append(UNDEFINED_HEADER)
    assert opened(resource).errors_at_open == [UNDEFINED_HEADER]
    assert opened(FakeResource()).errors_at_open == []


class Unflushed(ScpiInstrument):
    FLUSH_ON_OPEN = False


class Uncleared(ScpiInstrument):
    CLEAR_ON_OPEN = False


def test_open_without_a_flush_or_a_clear() -> None:
    resource = FakeResource()
    resource.errors.append(UNDEFINED_HEADER)
    instrument = Unflushed(FakeManager(resource), RESOURCE).open()
    # A flush's last read would time out and be followed by a second.
    assert resource.clears == 1
    assert instrument.errors_at_open == [UNDEFINED_HEADER]
    resource = FakeResource()
    resource.errors.append(UNDEFINED_HEADER)
    uncleared = Uncleared(FakeManager(resource), RESOURCE).open()
    assert (resource.clears, resource.written) == (0, [])
    assert uncleared.errors_at_open == []


@pytest.mark.parametrize(
    ("name", "gpib"),
    [
        ("GPIB0::22::INSTR", True),
        ("gpib::22", True),
        ("TCPIP::gateway.example::gpib0,22::INSTR", True),
        ("TCPIP::meter.example::INSTR", False),
        ("TCPIP::meter.example::5025::SOCKET", False),
        ("ASRL/dev/ttyACM0::INSTR", False),
        ("GPIB", False),
    ],
)
def test_on_gpib(name: str, gpib: bool) -> None:
    assert on_gpib(name) == gpib


@pytest.mark.parametrize(
    ("name", "host", "board"),
    [
        ("GPIB0::22::INSTR", None, 0),
        ("gpib::22", None, 0),
        ("GPIB12::9::1::INSTR", None, 12),
        ("TCPIP::gateway.example::gpib0,22::INSTR", "gateway.example", None),
        ("TCPIP::gateway.example,1024::gpib0,22::INSTR", "gateway.example", None),
        ("TCPIP::Meter.example::INSTR", "Meter.example", None),
        ("TCPIP::scope.example::5025::SOCKET", "scope.example", None),
        ("ASRL/dev/ttyACM0::INSTR", None, None),
        ("no resource", None, None),
    ],
)
def test_the_host_or_the_board_of_a_resource(
    name: str, host: str | None, board: int | None
) -> None:
    assert (lan_host(name), gpib_board(name)) == (host, board)


def test_connect_sends_nothing() -> None:
    resource = FakeResource()
    resource.errors.append(UNDEFINED_HEADER)
    instrument = ScpiInstrument(FakeManager(resource), RESOURCE).connect()
    assert (resource.clears, resource.written) == (0, [])
    assert resource.timeout == ScpiInstrument.TIMEOUT_S * MS_PER_S
    assert instrument.errors() == [UNDEFINED_HEADER]


def test_the_errors_verb_prints_those_at_open_then_since_each_once(
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = FakeResource()
    resource.errors.append(UNDEFINED_HEADER)
    instrument = opened(resource)
    resource.errors += [UNDEFINED_HEADER, '-222,"Data out of range"']
    print_errors(instrument, argparse.Namespace())
    assert capsys.readouterr().out.splitlines() == [
        UNDEFINED_HEADER,
        '-222,"Data out of range"',
    ]


def test_open_clears_flushes_and_clears_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resource = FakeResource()
    resource.late = ["+1.0E-03"]
    resource.errors.append(UNDEFINED_HEADER)
    with caplog.at_level(logging.INFO):
        instrument = opened(resource)
    # Before the flush, and after its last read timed out.
    assert resource.clears == 2
    assert "+1.0E-03" in caplog.text
    assert UNDEFINED_HEADER in caplog.text
    assert resource.written[-1] == "*CLS"
    assert instrument.query("*IDN?") == resource.idn
    assert resource.timeout == ScpiInstrument.TIMEOUT_S * 1000


@pytest.fixture
def polls(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """scpi's time, which only a sleep advances, and its own wait for stale
    output; keeps each sleep."""
    slept: list[float] = []
    monkeypatch.setattr("ee_instruments.scpi.FLUSH_TIMEOUT_S", FLUSH_TIMEOUT_S)
    monkeypatch.setattr("ee_instruments.scpi.time.monotonic", lambda: sum(slept))
    monkeypatch.setattr("ee_instruments.scpi.time.sleep", slept.append)
    return slept


class CountedReads(FakeResource):
    """Counts the reads, and has `delayed` output after so many polls."""

    def __init__(self) -> None:
        super().__init__()
        self.stalls = True
        self.reads = 0
        self.polls = 0
        # Poll count -> the output that arrives by it.
        self.delayed: dict[int, str] = {}

    def read(self) -> str:
        self.reads += 1
        return super().read()

    def read_stb(self) -> int:
        self.polls += 1
        if (output := self.delayed.pop(self.polls, None)) is not None:
            self.output.append(output)
        return super().read_stb()


def test_open_behind_a_gateway_reads_nothing_unasked(polls: list[float]) -> None:
    resource = CountedReads()
    # Bits other than MAV are not output.
    resource.status_byte = 0xEF
    instrument = opened(resource, GATEWAY_RESOURCE)
    # The answer to SYST:ERR? alone; no read timed out, so no second clear.
    assert (resource.reads, resource.clears) == (1, 1)
    assert sum(polls) == pytest.approx(FLUSH_TIMEOUT_S, abs=FLUSH_POLL_S)
    assert instrument.query("*IDN?") == resource.idn
    assert resource.timeout == ScpiInstrument.TIMEOUT_S * 1000


def test_open_behind_a_gateway_drops_output_there_and_output_that_comes_late(
    polls: list[float], caplog: pytest.LogCaptureFixture
) -> None:
    resource = CountedReads()
    resource.late = ["+1.0E-03"]
    resource.delayed = {5: "+2.0E-03"}
    instrument = opened(resource, GATEWAY_RESOURCE)
    assert "+1.0E-03" in caplog.text and "+2.0E-03" in caplog.text
    # The two, and the answer to SYST:ERR?.
    assert (resource.reads, resource.clears) == (3, 1)
    assert instrument.query("*IDN?") == resource.idn


def test_a_flush_behind_a_gateway_of_endless_output_raises(
    polls: list[float],
) -> None:
    resource = FakeResource()
    instrument = opened(resource, GATEWAY_RESOURCE)
    resource.output.extend(["1"] * (MAX_STALE + 1))
    with pytest.raises(EndlessOutput):
        instrument.flush()


def test_a_message_said_to_wait_that_does_not_come_is_settled(
    polls: list[float],
) -> None:
    resource = FakeResource()
    instrument = opened(resource, GATEWAY_RESOURCE)
    resource.status_byte = MESSAGE_AVAILABLE
    assert instrument.flush() == []
    assert resource.clears == 2


def test_a_serial_poll_not_answered_on_opening_is_a_timeout(
    polls: list[float],
) -> None:
    class Unpolled(FakeResource):
        def read_stb(self) -> int:
            raise pyvisa.errors.VisaIOError(StatusCode.error_io)

    resource = Unpolled()
    with pytest.raises(TimeoutError):
        opened(resource, GATEWAY_RESOURCE)
    assert resource.closed


def test_reset_waits_for_rst_to_finish() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    instrument.reset()
    assert resource.written[-2:] == ["*RST", "*OPC?"]


def test_preset_checks_for_errors_and_does_not_wait_by_opc() -> None:
    resource = FakeResource()
    instrument = PresetInstrument(FakeManager(resource), RESOURCE).open()
    sent = len(resource.written)
    instrument.preset()
    assert resource.written[sent:] == ["SYST:PRES", "SYST:ERR?"]
    resource.refused.add("SYST:PRES")
    with pytest.raises(ScpiError, match="preset refused"):
        instrument.preset()


def test_open_through_a_gateway_that_stalls_after_a_timeout(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resource = FakeResource()
    resource.stalls = True
    with caplog.at_level(logging.INFO):
        instrument = opened(resource)
    # The first clear, and the one after the flush's timed-out read that
    # failed once.
    assert resource.clears == 2
    assert "clearing again" in caplog.text
    assert instrument.query("*IDN?") == resource.idn


class AbortableResource(FakeResource):
    """A resource whose abort() frees a gateway that stalled, unless it
    `fails`."""

    def __init__(self, *, fails: bool = False) -> None:
        super().__init__()
        self.stalls = True
        self.fails = fails
        self.aborts = 0

    def abort(self) -> None:
        self.aborts += 1
        if self.fails:
            raise ConnectionRefusedError("no abort channel")
        self.stalled = False


def test_settle_aborts_first_where_the_resource_can(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resource = AbortableResource()
    with caplog.at_level(logging.INFO):
        instrument = opened(resource)
    assert resource.aborts == 1
    # The first clear, and one after the flush's timed-out read.
    assert resource.clears == 2
    assert "clearing again" not in caplog.text
    assert instrument.query("*IDN?") == resource.idn


def test_a_failed_abort_is_logged_and_the_clears_follow(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resource = AbortableResource(fails=True)
    with caplog.at_level(logging.INFO):
        instrument = opened(resource)
    assert resource.aborts == 1
    assert "abort after a timeout failed" in caplog.text
    assert "clearing again" in caplog.text
    assert resource.clears == 2
    assert instrument.query("*IDN?") == resource.idn


def test_local_is_the_resource_s_own() -> None:
    class Local(FakeResource):
        def __init__(self) -> None:
            super().__init__()
            self.locals = 0

        def local(self) -> None:
            self.locals += 1

    resource = Local()
    instrument = opened(resource)
    written = list(resource.written)
    instrument.local()
    assert resource.locals == 1
    assert resource.written == written


def test_a_resource_that_cannot_go_to_local_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    instrument = opened(FakeResource())
    instrument.local()
    assert "cannot go to local" in caplog.text


def test_flush_settles_after_its_last_read() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.output.append("+1.0E-03")
    clears = resource.clears
    assert instrument.flush() == ["+1.0E-03"]
    assert resource.clears == clears + 1
    assert resource.timeout == ScpiInstrument.TIMEOUT_S * 1000


class Chatty(FakeResource):
    """An instrument that answers every read."""

    def __init__(self) -> None:
        super().__init__()
        self.reads = 0

    def read(self) -> str:
        self.reads += 1
        return "+1.23E+00\n"


def test_flush_gives_up_on_an_instrument_that_answers_every_read() -> None:
    resource = Chatty()
    connection = Connection(FakeManager(resource), RESOURCE).open()
    with pytest.raises(EndlessOutput, match=f"{MAX_STALE} messages"):
        connection.flush()
    assert resource.reads == MAX_STALE
    assert resource.clears == 0
    assert resource.timeout == Connection.TIMEOUT_S * 1000


def test_flush_gives_up_when_its_time_is_up(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = Chatty()
    connection = Connection(FakeManager(resource), RESOURCE).open()
    # Each look at the clock is a third of the limit later.
    clock = (step * FLUSH_LIMIT_S / 3 for step in range(1000))
    monkeypatch.setattr(time, "monotonic", lambda: next(clock))
    with pytest.raises(EndlessOutput):
        connection.flush()
    assert resource.reads == 2
    assert resource.timeout == Connection.TIMEOUT_S * 1000


def test_settle_raises_when_the_second_clear_fails_too() -> None:
    class Stuck(FakeResource):
        def clear(self) -> None:
            raise pyvisa.errors.VisaIOError(StatusCode.error_io)

    instrument = ScpiInstrument(FakeManager(Stuck()), RESOURCE)
    with pytest.raises(pyvisa.errors.VisaIOError):
        instrument.open()


def test_an_open_that_fails_closes_the_resource() -> None:
    resource = Chatty()
    instrument = ScpiInstrument(FakeManager(resource), RESOURCE)
    with pytest.raises(EndlessOutput):
        instrument.open()
    assert resource.closed
    assert instrument.inst is None


def test_a_subclass_s_open_that_fails_in_a_with_closes_the_resource() -> None:
    class Failing(Connection):
        def open(self) -> Self:
            super().open()
            raise LookupError("the wrong instrument")

    resource = FakeResource()
    with pytest.raises(LookupError), Failing(FakeManager(resource), RESOURCE):
        pass
    assert resource.closed


class BadDescriptor:
    """A manager whose every opening raises the EBADF pyvisa-py's VXI-11
    does for a host it cannot resolve."""

    def open_resource(self, resource_name: str, **kwargs: Any) -> NoReturn:
        raise OSError(errno.EBADF, "Bad file descriptor")


@pytest.mark.parametrize("host", ["instrument", "instrument,1024"])
def test_a_host_that_does_not_resolve_is_not_found(
    host: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    def unresolved(name: str, *args: object) -> NoReturn:
        asked.append(name)
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", unresolved)
    with pytest.raises(HostNotFound, match="^instrument: host not found$") as raised:
        ScpiInstrument(BadDescriptor(), f"TCPIP::{host}::INSTR").open()
    assert isinstance(raised.value.__cause__, socket.gaierror)
    assert asked == ["instrument"]


def test_a_bad_descriptor_for_a_host_that_resolves_is_raised_as_it_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: [])
    with pytest.raises(OSError) as raised:
        ScpiInstrument(BadDescriptor(), RESOURCE).open()
    assert raised.value.errno == errno.EBADF
    assert not isinstance(raised.value, HostNotFound)


class Refusing:
    """A manager whose resource does not open."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    def open_resource(self, resource_name: str, **kwargs: object) -> object:
        raise self.error


@pytest.mark.parametrize(
    ("error", "name"),
    [(KeyError("fault"), RESOURCE), (Exception("fault"), "GPIB0::5::INSTR")],
)
def test_what_is_not_a_refused_link_is_raised_as_it_is(
    error: Exception, name: str
) -> None:
    with pytest.raises(type(error)) as raised:
        Connection(Refusing(error), name).open()
    assert raised.value is error


def test_open_without_clear() -> None:
    class Quiet(ScpiInstrument):
        CLEAR_ON_OPEN = False

    resource = FakeResource()
    Quiet(FakeManager(resource), RESOURCE).open()
    assert resource.clears == 0
    assert resource.written == []


@pytest.mark.parametrize("name", [SOCKET, "ASRL/dev/ttyACM0::INSTR"])
def test_a_socket_or_a_serial_port_gets_line_termination(name: str) -> None:
    manager = FakeManager(FakeResource())
    ScpiInstrument(manager, name).open()
    assert manager.opened == [
        (name, {"read_termination": "\n", "write_termination": "\n"})
    ]


def test_a_resource_that_is_not_message_based_is_refused() -> None:
    with pytest.raises(TypeError):
        ScpiInstrument(FakeManager(object()), RESOURCE).open()


def test_closed_instrument_refuses_io() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    instrument.close()
    assert resource.closed
    with pytest.raises(RuntimeError):
        instrument.query("*IDN?")


@pytest.mark.parametrize("status", [StatusCode.error_timeout, StatusCode.error_io])
def test_no_answer_is_a_timeout(status: StatusCode) -> None:
    instrument = opened(FakeResource(timeout_status=status))
    instrument.write("READ")
    with pytest.raises(TimeoutError):
        instrument.read()


class UsbFailing(FakeResource):
    """A resource whose every transfer fails as pyvisa-py's USB backend
    fails one: a ValueError raised while handling the USB error, here an
    OSError with this errno."""

    def __init__(self, error_number: int) -> None:
        super().__init__()
        self.error_number = error_number

    def _fail(self) -> NoReturn:
        try:
            raise OSError(self.error_number, os.strerror(self.error_number))
        except OSError as error:
            raise ValueError(str(error))  # noqa: B904

    def write(self, message: str) -> int:
        self._fail()

    def write_raw(self, message: bytes) -> int:
        self._fail()

    def read(self) -> str:
        self._fail()


def test_a_usb_timeout_is_a_timeout() -> None:
    instrument = opened(FakeResource())
    instrument.inst = UsbFailing(errno.ETIMEDOUT)
    with pytest.raises(TimeoutError):
        instrument.write("READ")
    with pytest.raises(TimeoutError):
        instrument.write_bytes(b"READ\n")
    with pytest.raises(TimeoutError):
        instrument.read()


def test_another_usb_error_is_raised_as_it_is() -> None:
    instrument = opened(FakeResource())
    instrument.inst = UsbFailing(errno.EPIPE)
    with pytest.raises(ValueError, match="Broken pipe"):
        instrument.write("READ")
    with pytest.raises(ValueError, match="Broken pipe"):
        instrument.read()


def test_another_visa_error_is_raised_as_it_is() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.timeout_status = StatusCode.error_resource_not_found
    with pytest.raises(pyvisa.errors.VisaIOError):
        instrument.read()
    with pytest.raises(pyvisa.errors.VisaIOError):
        instrument.read_bytes(1)


def test_read_bytes_takes_the_count_asked_and_leaves_the_rest() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.raw += b"#A\x00\n\xff"
    assert instrument.read_bytes(2) == b"#A"
    assert instrument.read_bytes(3) == b"\x00\n\xff"


def test_write_bytes_sends_the_bytes_as_they_are() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    since = len(resource.written)
    instrument.write_bytes(b"#A\x00\x03\x00\n\xff")
    assert resource.written_raw == [b"#A\x00\x03\x00\n\xff"]
    assert resource.written[since:] == []


def test_write_bytes_needs_an_open_resource() -> None:
    instrument = ScpiInstrument(FakeManager(FakeResource()), RESOURCE)
    with pytest.raises(RuntimeError, match="not open"):
        instrument.write_bytes(b"#A")


def test_serial_poll_reads_the_status_byte_and_sends_nothing() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.status_byte = 0x51
    since = len(resource.written)
    assert instrument.serial_poll() == 0x51
    assert resource.written[since:] == []


def test_serial_poll_needs_a_resource_that_has_one() -> None:
    class Unpolled:
        """A message-based resource with no serial poll."""

        timeout = 0.0
        read_termination = ""
        write_termination = ""

        def write(self, message: str) -> int:
            return len(message)

        def write_raw(self, message: bytes) -> int:
            return len(message)

        def read(self) -> str:
            return "1"

        def read_bytes(self, count: int) -> bytes:
            return bytes(count)

        def clear(self) -> None:
            pass

        def close(self) -> None:
            pass

    class Quiet(ScpiInstrument):
        CLEAR_ON_OPEN = False

    instrument = Quiet(FakeManager(Unpolled()), RESOURCE).open()
    with pytest.raises(TypeError, match="no serial poll"):
        instrument.serial_poll()


def test_serial_poll_needs_an_open_resource() -> None:
    instrument = ScpiInstrument(FakeManager(FakeResource()), RESOURCE)
    with pytest.raises(RuntimeError, match="not open"):
        instrument.serial_poll()


@pytest.mark.parametrize("status", [StatusCode.error_timeout, StatusCode.error_io])
def test_too_few_bytes_is_a_timeout(status: StatusCode) -> None:
    resource = FakeResource(timeout_status=status)
    instrument = opened(resource)
    resource.raw += b"#"
    with pytest.raises(TimeoutError):
        instrument.read_bytes(2)


def test_errors_drains_the_queue() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.errors.extend([UNDEFINED_HEADER, UNDEFINED_HEADER])
    assert instrument.errors() == [UNDEFINED_HEADER, UNDEFINED_HEADER]
    assert instrument.errors() == []


@pytest.mark.parametrize("answer", ["", "No error", "+1.0E-03"])
def test_an_error_answer_without_a_code_names_the_resource(answer: str) -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.errors.append(answer)
    with pytest.raises(ValueError, match=f"{RESOURCE}: SYST:ERR. answered"):
        instrument.errors()


def test_an_endless_error_queue_raises() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.errors.extend([UNDEFINED_HEADER] * (MAX_ERRORS + 1))
    with pytest.raises(ScpiError):
        instrument.errors()


def test_check_errors_raises_with_its_context() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.errors.append(UNDEFINED_HEADER)
    with pytest.raises(ScpiError, match="setup failed: -113") as raised:
        instrument.check_errors("setup failed")
    assert raised.value.errors == [UNDEFINED_HEADER]
    instrument.check_errors("setup failed")


def test_check_errors_raises_the_error_it_is_given() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.errors.append(UNDEFINED_HEADER)
    with pytest.raises(SettingsMismatch, match="setup failed: -113"):
        instrument.check_errors("setup failed", raises=SettingsMismatch)


def test_clear_errors_logs_what_it_drops(caplog: pytest.LogCaptureFixture) -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.errors.append(UNDEFINED_HEADER)
    with caplog.at_level(logging.INFO):
        instrument.clear_errors()
    assert UNDEFINED_HEADER in caplog.text
    assert not resource.errors


def test_set_sends_waits_and_checks_errors() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    instrument.set("INP1:COUP DC", "INP1:FILT OFF")
    assert resource.written[-4:] == [
        "INP1:COUP DC",
        "INP1:FILT OFF",
        "*OPC?",
        "SYST:ERR?",
    ]


def test_set_raises_on_a_refused_command() -> None:
    resource = FakeResource()
    resource.refused.add("INP1:FILT")
    instrument = opened(resource)
    with pytest.raises(ScpiError, match="Undefined header"):
        instrument.set("INP1:COUP DC", "INP1:FILT OFF")


@pytest.mark.parametrize(
    ("compare", "expected", "actual", "same"),
    [
        (same_text, "POS", "pos\n", True),
        (same_text, "TINT 1,2", '"TINT 1,2"', True),
        (same_text, "POS", "NEG", False),
        (same_boolean, "OFF", "0", True),
        (same_boolean, "ON", "0", False),
        (same_boolean, "OFF", "maybe", False),
    ],
)
def test_comparisons(
    compare: Callable[[str, str], bool], expected: str, actual: str, same: bool
) -> None:
    assert compare(expected, actual) == same


@pytest.mark.parametrize(
    "expected, actual, same",
    [
        ("VOLTage:DC", '"VOLT:DC"', True),
        ("VOLTage:DC", "voltage:dc", True),
        ("DISTortion", "DIST", True),
        ("SINAD", "SINAD", True),
        ("PERCent", "PERC", True),
        ("VOLTage:DC", "VOLT:AC", False),
        ("DISTortion", "DISTO", False),
        ("THD", "THDN", False),
    ],
)
def test_same_keyword(expected: str, actual: str, same: bool) -> None:
    assert same_keyword(expected, actual) is same


@pytest.mark.parametrize("on", [False, True])
def test_on_off_is_a_boolean_the_instrument_reads_back(on: bool) -> None:
    assert on_off(on) == ("ON" if on else "OFF")
    assert same_boolean(on_off(on), str(int(on)))


class Coupling(StrEnum):
    """An input's coupling, as SCPI names it in mixed case."""

    AC = "AC"
    DC = "DC"
    GROUND = "GROund"


LEVEL = Parameter(header="INP1:LEV", codec=FLOAT)
COUNT = Parameter(header="SAMP:COUN", codec=INT)
FILTER = Parameter(header="INP1:FILT", codec=BOOL)
COUPLING = Parameter(header="INP1:COUP", codec=keyword(Coupling))


def test_a_parameter_makes_its_command_and_query() -> None:
    assert LEVEL.command(1e9) == "INP1:LEV 1000000000.0"
    assert LEVEL.command(2) == "INP1:LEV 2.0"
    assert COUNT.command(3) == "SAMP:COUN 3"
    assert FILTER.command(True) == "INP1:FILT ON"
    assert FILTER.command(False) == "INP1:FILT OFF"
    assert COUPLING.command(Coupling.GROUND) == "INP1:COUP GROund"
    assert LEVEL.query() == "INP1:LEV?"


@pytest.mark.parametrize("value", [True, math.nan, math.inf, 10**400, "1.0", None])
def test_a_float_that_is_not_a_finite_number_is_refused(value: float) -> None:
    with pytest.raises(ValueError, match="finite"):
        LEVEL.command(value)


def test_a_keyword_of_another_type_is_refused() -> None:
    codec: Codec[Any] = COUPLING.codec
    with pytest.raises(ValueError, match="not a Coupling"):
        codec.format("GROund")


@pytest.mark.parametrize(
    ("answer", "value"),
    [
        ("12345678901234567891", 12345678901234567891),
        ("+1.2345678901234567891E+19", 12345678901234567891),
        (" -3. ", -3),
        ("2E3", 2000),
    ],
)
def test_an_integer_is_parsed_exactly(answer: str, value: int) -> None:
    assert INT.parse(answer) == value


NOT_FINITE = ["1_0", "", "inf", "-INF", "nan", "0x10", "1e999", "1.0 V"]


@pytest.mark.parametrize("answer", NOT_FINITE)
@pytest.mark.parametrize("parse", [FLOAT.parse, in_unit(" Hz").parse, FLOATS.parse])
def test_an_answer_that_is_no_finite_number_is_refused(
    parse: Callable[[str], object], answer: str
) -> None:
    with pytest.raises(ValueError, match="not a (finite )?number"):
        parse(answer)


@pytest.mark.parametrize(
    ("answer", "value"),
    [("+9.9E+37", 9.9e37), (" -.5 ", -0.5), ("3.", 3.0), ("1e-999", 0.0)],
)
def test_a_number_as_scpi_writes_one_is_read(answer: str, value: float) -> None:
    assert FLOAT.parse(answer) == value
    assert readings(f"{answer},{answer}") == [value, value]


@pytest.mark.parametrize("answer", ["1_0", "", "inf", "nan", "0x10", "1.5", "1e-1"])
def test_what_is_not_an_integer_is_refused(answer: str) -> None:
    with pytest.raises(ValueError, match="not a"):
        INT.parse(answer)


def test_a_bool_is_refused_as_an_integer() -> None:
    with pytest.raises(ValueError, match="integer"):
        COUNT.command(True)


@pytest.mark.parametrize(
    ("answer", "value"),
    [("1", True), ("ON", True), ("0", False), ("off", False)],
)
def test_get_reads_a_boolean(answer: str, value: bool) -> None:
    resource = FakeResource()
    resource.answers["INP1:FILT?"] = answer
    assert opened(resource).get(FILTER) is value


@pytest.mark.parametrize(
    ("answer", "value"),
    [
        ("GRO", Coupling.GROUND),
        ("ground", Coupling.GROUND),
        ("DC", Coupling.DC),
        ("'GRO'", Coupling.GROUND),
        ('"DC"', Coupling.DC),
    ],
)
def test_get_reads_a_keyword_long_or_short(answer: str, value: Coupling) -> None:
    resource = FakeResource()
    resource.answers["INP1:COUP?"] = answer
    assert opened(resource).get(COUPLING) is value


def test_get_reads_numbers_in_scientific_form() -> None:
    resource = FakeResource()
    resource.answers["INP1:LEV?"] = SCIENTIFIC
    resource.answers["SAMP:COUN?"] = "+1.00000000000E+000"
    instrument = opened(resource)
    assert instrument.get(LEVEL) == 1e6
    count = instrument.get(COUNT)
    assert count == 1
    assert isinstance(count, int)


@pytest.mark.parametrize(
    ("parameter", "answer"),
    [(LEVEL, "fast"), (COUNT, "1.9"), (FILTER, "2"), (COUPLING, "GROU")],
)
def test_get_raises_on_an_answer_of_another_type(
    parameter: Parameter[object], answer: str
) -> None:
    resource = FakeResource()
    resource.answers[parameter.query()] = answer
    with pytest.raises(ValueError, match=f"{parameter.header}. answered"):
        opened(resource).get(parameter)


def test_expect_passes_on_the_value_and_raises_on_another() -> None:
    resource = FakeResource()
    resource.answers["INP1:COUP?"] = "GRO"
    instrument = opened(resource)
    instrument.expect(COUPLING, Coupling.GROUND)
    with pytest.raises(SettingsMismatch, match="INP1:COUP: expected DC, read GRO"):
        instrument.expect(COUPLING, Coupling.DC)


class Managers:
    """Stands in for pyvisa.ResourceManager: one manager a backend, as
    pyvisa keeps them, and each backend asked for."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        # Backend -> its manager.
        self.made: dict[str, object] = {}

    def __call__(self, backend: str) -> object:
        self.asked.append(backend)
        return self.made.setdefault(backend, FakeManager(FakeResource()))


@pytest.fixture
def managers(monkeypatch: pytest.MonkeyPatch) -> Managers:
    made = Managers()
    monkeypatch.setattr(pyvisa, "ResourceManager", made)
    return made


def test_at_gives_a_driver_with_the_names_manager(managers: Managers) -> None:
    instrument = ScpiInstrument.at("GPIB0::22::INSTR")
    assert isinstance(instrument, ScpiInstrument)
    assert instrument.resource_name == "GPIB0::22::INSTR"
    assert instrument.resource_manager is managers.made["@agilent82357"]
    assert instrument.inst is None


@pytest.mark.parametrize(
    "name",
    [
        "GPIB0::22::INSTR",
        "GPIB1::11::INSTR",
        "GPIB::22",
        "gpib0::22::instr",
        "GPIB0::INTFC",
        "GPIB12::9::1::INSTR",
    ],
)
def test_a_gpib_boards_resource_is_the_82357_backends(
    managers: Managers, name: str
) -> None:
    assert resource_manager(name) is managers.made["@agilent82357"]
    assert managers.asked == ["@agilent82357"]


@pytest.mark.parametrize(
    "name",
    [
        "TCPIP::gateway.example::gpib0,16::INSTR",
        "TCPIP::gateway::GPIB0,16::INSTR",
        "TCPIP::scope::5025::SOCKET",
        "USB0::0x0957::0x17B2::MY1::0::INSTR",
        "ASRL1::INSTR",
    ],
)
def test_any_other_resource_is_pyvisa_pys(managers: Managers, name: str) -> None:
    assert resource_manager(name) is managers.made["@py"]
    assert managers.asked == ["@py"]


def test_resources_of_one_backend_share_its_manager(managers: Managers) -> None:
    gateway = resource_manager("TCPIP::gateway.example::gpib0,16::INSTR")
    adapter = resource_manager("GPIB0::22::INSTR")
    assert resource_manager("TCPIP::gateway.example::gpib0,13::INSTR") is gateway
    assert resource_manager("GPIB1::11::INSTR") is adapter
    assert gateway is not adapter
    assert len(managers.made) == 2


def test_a_manager_is_asked_for_by_one_thread_at_a_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held: list[bool] = []

    def manager(backend: str) -> None:
        held.append(scpi._manager_lock.locked())

    monkeypatch.setattr(pyvisa, "ResourceManager", manager)
    resource_manager(RESOURCE)
    resource_manager("GPIB0::22::INSTR")
    assert held == [True, True]
    assert not scpi._manager_lock.locked()


def test_pyvisa_keeps_one_manager_a_backend_until_it_is_closed() -> None:
    first = resource_manager(RESOURCE)
    try:
        assert resource_manager(SOCKET) is first
    finally:
        first.close()


def test_a_resource_with_no_device_clear_still_opens(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # As pyvisa-py's USB instrument answers a clear.
    class NoClear(FakeResource):
        def clear(self) -> None:
            raise pyvisa.errors.VisaIOError(StatusCode.error_nonsupported_operation)

    resource = NoClear()
    with caplog.at_level(logging.INFO):
        instrument = ScpiInstrument(FakeManager(resource), RESOURCE).open()
    assert "no device clear" in caplog.text
    assert instrument.identity()
    instrument.settle()


def test_a_clear_that_fails_otherwise_raises() -> None:
    class Broken(FakeResource):
        def clear(self) -> None:
            raise pyvisa.errors.VisaIOError(StatusCode.error_connection_lost)

    with pytest.raises(pyvisa.errors.VisaIOError):
        ScpiInstrument(FakeManager(Broken()), RESOURCE).open()


@pytest.mark.parametrize(
    ("size", "header"), [(0, b"#10"), (9, b"#19"), (10, b"#210"), (123456, b"#6123456")]
)
def test_a_definite_block_gives_its_length_s_digits_then_its_length(
    size: int, header: bytes
) -> None:
    data = bytes(range(256)) * (size // 256) + bytes(size % 256)
    assert definite_block(data) == header + data


def test_a_number_in_a_unit_is_sent_with_it_and_answered_without() -> None:
    assert in_unit(" Hz").format(1.5e6) == "1500000.0 Hz"
    assert in_unit("DB", lambda value: str(int(value))).format(10.0) == "10DB"
    assert in_unit(" Hz").parse("1.5E+06") == 1.5e6
    with pytest.raises(ValueError, match="not a finite number"):
        in_unit(" Hz").format(float("inf"))


def test_readings_are_the_comma_separated_numbers() -> None:
    assert readings("+1.5E+00,-2.0E-03,+9.91E+37") == [1.5, -2e-3, 9.91e37]


def test_readings_raise_for_what_is_no_number() -> None:
    with pytest.raises(ValueError):
        readings("1.0,x")


def test_floats_are_written_and_read_comma_separated() -> None:
    assert FLOATS.format((0.2, -1e-3, 3)) == "0.2,-0.001,3.0"
    assert FLOATS.parse("+2.0E-01,-1.0E-03") == (0.2, -1e-3)


@pytest.mark.parametrize("values", [(1.0, float("nan")), (True,)])
def test_floats_raise_for_what_is_no_finite_number(values: tuple[float, ...]) -> None:
    with pytest.raises(ValueError):
        FLOATS.format(values)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1.5, 1.5),
        (-9.8e37, -9.8e37),
        (INFINITY, None),
        (-INFINITY, None),
        (9.91e37, None),
    ],
)
def test_a_reading_of_infinity_or_more_is_none(
    value: float, expected: float | None
) -> None:
    assert reading(value) == expected


@pytest.mark.parametrize(
    ("resource_name", "host"),
    [
        ("TCPIP::gateway.example::gpib0,18::INSTR", "gateway.example"),
        ("tcpip0::gateway.example::GPIB1,3", "gateway.example"),
        ("TCPIP::meter.example::INSTR", None),
        ("TCPIP::meter.example::inst0::INSTR", None),
        ("TCPIP::meter.example::hislip0::INSTR", None),
        ("TCPIP::scope.example::5025::SOCKET", None),
        ("GPIB0::22::INSTR", None),
        ("ASRL/dev/ttyACM0::INSTR", None),
        ("gateway.example", None),
        ("", None),
    ],
)
def test_gateway_host_is_the_host_of_a_gateways_gpib_device(
    resource_name: str, host: str | None
) -> None:
    assert gateway_host(resource_name) == host


@pytest.mark.parametrize("name", ["msox4054a", "53230a", "GPIB0", ""])
def test_what_is_no_resource_name_is_refused_by_name(
    managers: Managers, name: str
) -> None:
    with pytest.raises(ValueError, match=f"'{name}': not a VISA resource name"):
        resource_manager(name)
    assert not managers.made
