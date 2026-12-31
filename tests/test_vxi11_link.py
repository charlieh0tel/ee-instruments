import logging
import socket
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import ExitStack, closing
from functools import partial

import pytest
import pyvisa
from fake_scpi import FakeResource
from fake_vxi11 import (
    ASYNC,
    ATN_CONTROL,
    BUS_ADDRESS,
    BUS_STATUS,
    CORE,
    CREATE_LINK,
    DESTROY_LINK,
    DEVICE_ABORT,
    DEVICE_CLEAR,
    DEVICE_LOCAL,
    DEVICE_READ,
    LOOPBACK,
    NDAC,
    SEND_COMMAND,
    UNLISTEN,
    Call,
    FakeGateway,
)
from pyvisa.constants import StatusCode
from pyvisa_py.protocols import rpc

from ee_instruments.lanes import Lane, Task, running
from ee_instruments.scpi import VXI11_LINK, Connection, resource_manager
from ee_instruments.vxi11_link import GatewayLink, gateway_link, has_listener, local

# A gateway's device, and an instrument's own.
DEVICE = "gpib0,5"
# How long a test waits for another thread before it fails.
DEADLINE_S = 30.0
OWN_DEVICE = "inst0"
# The first link the fake gateway makes: the resource's.
LINK = 1
# What opening makes of the core channel: the resource's link, then one more,
# made and destroyed, for the abort port.
OPENING = [CREATE_LINK, CREATE_LINK, DESTROY_LINK]


@pytest.fixture
def manager() -> Iterator[pyvisa.ResourceManager]:
    manager = pyvisa.ResourceManager("@py")
    yield manager
    manager.close()


class Aborting(Connection):
    """A driver that asks for the gateway's abort channel."""

    ABORT_CHANNEL = True


def timed_out(manager: pyvisa.ResourceManager, gateway: FakeGateway) -> Connection:
    """A connection to the gateway's device whose read just timed out."""
    connection = Aborting(manager, gateway.resource_name(DEVICE)).open()
    with pytest.raises(TimeoutError):
        connection.read()
    return connection


def test_settle_aborts_the_link_and_the_first_clear_works(
    manager: pyvisa.ResourceManager, caplog: pytest.LogCaptureFixture
) -> None:
    with FakeGateway(stalls=True) as gateway, caplog.at_level(logging.INFO):
        connection = timed_out(manager, gateway)
        assert gateway.stalled == {LINK}
        connection.settle()
        connection.close()
        assert gateway.links == {}
    assert Call(ASYNC, DEVICE_ABORT, LINK) in gateway.calls
    assert gateway.procedures(ASYNC) == [DEVICE_ABORT]
    assert gateway.procedures() == [*OPENING, DEVICE_READ, DEVICE_CLEAR, DESTROY_LINK]
    assert "clearing again" not in caplog.text


def test_a_link_refused_is_a_connection_error(
    manager: pyvisa.ResourceManager,
) -> None:
    with FakeGateway() as gateway:
        gateway.busy.add(DEVICE)
        connection = Connection(manager, gateway.resource_name(DEVICE))
        with pytest.raises(ConnectionError, match="error creating link: 3; a gateway"):
            connection.open()
        gateway.busy.clear()
        with connection:
            assert gateway.links == {LINK: DEVICE}


def test_the_second_link_is_to_the_same_device(
    manager: pyvisa.ResourceManager,
) -> None:
    with FakeGateway() as gateway:
        seen: list[dict[int, str]] = []
        connection = Aborting(manager, gateway.resource_name(DEVICE)).open()
        seen.append(dict(gateway.links))
        connection.close()
    assert seen == [{LINK: DEVICE}]
    assert gateway.procedures() == [*OPENING, DESTROY_LINK]


def test_a_gateway_without_an_abort_port_gets_two_clears(
    manager: pyvisa.ResourceManager, caplog: pytest.LogCaptureFixture
) -> None:
    with (
        FakeGateway(stalls=True, abort_channel=False) as gateway,
        caplog.at_level(logging.INFO),
    ):
        connection = timed_out(manager, gateway)
        connection.settle()
        connection.close()
    assert "no VXI-11 abort port" in caplog.text
    assert gateway.procedures(ASYNC) == []
    assert gateway.procedures()[len(OPENING) :] == [
        DEVICE_READ,
        DEVICE_CLEAR,
        DEVICE_CLEAR,
        DESTROY_LINK,
    ]
    assert "clearing again" in caplog.text


def test_an_instrument_s_own_device_gets_no_second_link_and_no_abort(
    manager: pyvisa.ResourceManager,
) -> None:
    with FakeGateway() as gateway:
        connection = Aborting(manager, gateway.resource_name(OWN_DEVICE)).open()
        with pytest.raises(TimeoutError):
            connection.read()
        connection.settle()
        connection.close()
    assert gateway.procedures(ASYNC) == []
    assert gateway.procedures() == [
        CREATE_LINK,
        DEVICE_READ,
        DEVICE_CLEAR,
        DESTROY_LINK,
    ]


@pytest.mark.parametrize("device", [DEVICE, OWN_DEVICE])
def test_local_is_device_local_on_the_resource_s_link(
    manager: pyvisa.ResourceManager, device: str
) -> None:
    with FakeGateway() as gateway:
        connection = Connection(manager, gateway.resource_name(device)).open()
        connection.local()
        connection.close()
    assert gateway.calls[-2:] == [
        Call(CORE, DEVICE_LOCAL, LINK),
        Call(CORE, DESTROY_LINK, LINK),
    ]


def test_local_raises_what_the_gateway_answers(
    manager: pyvisa.ResourceManager,
) -> None:
    with FakeGateway(stalls=True) as gateway:
        connection = timed_out(manager, gateway)
        with pytest.raises(pyvisa.errors.VisaIOError) as raised:
            connection.local()
        connection.close()
    assert raised.value.error_code == StatusCode.error_io


def test_a_driver_makes_no_second_link_unless_it_asks(
    manager: pyvisa.ResourceManager,
) -> None:
    with FakeGateway(stalls=True) as gateway:
        connection = Connection(manager, gateway.resource_name(DEVICE)).open()
        with pytest.raises(TimeoutError):
            connection.read()
        connection.settle()
        connection.close()
    assert gateway.procedures(ASYNC) == []
    assert gateway.procedures() == [
        CREATE_LINK,
        DEVICE_READ,
        DEVICE_CLEAR,
        DEVICE_CLEAR,
        DESTROY_LINK,
    ]


def test_another_resource_is_not_sent_to_local() -> None:
    assert local(FakeResource()) is False
    assert local(object()) is False


def test_another_resource_has_no_gateway_link() -> None:
    assert gateway_link(FakeResource()) is None
    assert gateway_link(object()) is None


def test_abort_of_a_link_the_gateway_does_not_have_raises() -> None:
    with FakeGateway() as gateway:
        link = GatewayLink(LOOPBACK, gateway.abort_port, LINK)
        with pytest.raises(pyvisa.errors.VisaIOError) as raised:
            link.abort()
    assert raised.value.error_code == StatusCode.error_invalid_access_key
    assert gateway.calls == [Call(ASYNC, DEVICE_ABORT, LINK)]


def test_abort_with_nothing_listening_raises_oserror() -> None:
    with socket.socket() as unused:
        unused.bind((LOOPBACK, 0))
        port = unused.getsockname()[1]
    with pytest.raises(OSError):
        GatewayLink(LOOPBACK, port, LINK).abort()


def test_a_failed_abort_is_logged_and_the_clears_follow(
    manager: pyvisa.ResourceManager, caplog: pytest.LogCaptureFixture
) -> None:
    with FakeGateway(stalls=True) as gateway, caplog.at_level(logging.INFO):
        connection = timed_out(manager, gateway)
        aborter = connection._aborter
        assert isinstance(aborter, GatewayLink)
        aborter.link = LINK + 1
        connection.settle()
        connection.close()
    assert "abort after a timeout failed" in caplog.text
    assert "clearing again" in caplog.text
    assert gateway.procedures().count(DEVICE_CLEAR) == 2


def test_without_vxi11_link_there_is_no_abort_and_no_local(
    manager: pyvisa.ResourceManager,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # None in sys.modules makes the import raise ImportError.
    monkeypatch.setitem(sys.modules, VXI11_LINK, None)
    with FakeGateway() as gateway:
        connection = Aborting(manager, gateway.resource_name(DEVICE)).open()
        connection.local()
        connection.close()
    assert gateway.procedures() == [CREATE_LINK, DESTROY_LINK]
    assert f"{VXI11_LINK} cannot be imported" in caplog.text
    assert "cannot go to local" in caplog.text


def test_scpi_imports_without_pyvisa_py() -> None:
    code = (
        "import sys; sys.modules['pyvisa_py'] = None;"
        " import ee_instruments.scpi;"
        f" assert {VXI11_LINK!r} not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def short(value: int) -> bytes:
    return value.to_bytes(2, "big")


@pytest.mark.parametrize("bus_address", [21, 0])
@pytest.mark.parametrize("address", [5, 0, 30])
def test_a_listener_is_found_by_ndac(address: int, bus_address: int) -> None:
    with FakeGateway() as gateway:
        gateway.bus_address = bus_address
        gateway.listeners = {address}
        assert has_listener(gateway.resource_name(f"gpib0,{address}")) is True
        assert has_listener(gateway.resource_name("gpib0,7")) is False
        assert gateway.links == {}
    addressed = bytes([UNLISTEN, 0x40 + bus_address, 0x20 + address])
    assert gateway.commands[: len(gateway.commands) // 2] == [
        (BUS_STATUS, short(BUS_ADDRESS)),
        (SEND_COMMAND, addressed),
        (ATN_CONTROL, short(0)),
        (BUS_STATUS, short(NDAC)),
        (ATN_CONTROL, short(1)),
        (SEND_COMMAND, bytes([UNLISTEN])),
    ]
    # Nothing is left addressed to listen.
    assert gateway.attention and gateway.listening == set()


@pytest.mark.parametrize("refused", [BUS_STATUS, SEND_COMMAND, ATN_CONTROL])
def test_a_gateway_that_refuses_a_bus_command_does_not_say(
    refused: int, caplog: pytest.LogCaptureFixture
) -> None:
    with FakeGateway() as gateway:
        gateway.listeners = {5}
        gateway.refused = {refused}
        assert has_listener(gateway.resource_name(DEVICE)) is None
        assert gateway.links == {}
    assert "does not say what listens on gpib0" in caplog.text


def test_the_bus_is_put_back_when_ndac_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing(seconds: float) -> None:
        raise TimeoutError

    monkeypatch.setattr("ee_instruments.vxi11_link.time.sleep", failing)
    with FakeGateway() as gateway:
        with pytest.raises(TimeoutError):
            has_listener(gateway.resource_name(DEVICE))
        assert gateway.links == {}
    assert gateway.attention and gateway.listening == set()


@pytest.mark.parametrize("device", [OWN_DEVICE, "gpib0", "gpib0,5,3", "gpib0,31"])
def test_what_has_no_primary_address_on_a_gpib_is_not_asked(device: str) -> None:
    with FakeGateway() as gateway:
        assert has_listener(gateway.resource_name(device)) is None
    assert gateway.calls == []


def test_another_resource_name_has_no_listener_to_ask_for() -> None:
    assert has_listener("GPIB0::5::INSTR") is None
    assert has_listener("no resource") is None


def test_a_gateway_that_cannot_be_reached_raises_oserror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuses(*args: object) -> None:
        raise rpc.RPCError("can't connect to server")

    monkeypatch.setattr("ee_instruments.vxi11_link.Vxi11CoreClient", refuses)
    with pytest.raises(ConnectionError, match="can't connect to server"):
        has_listener(f"TCPIP::{LOOPBACK}::{DEVICE}::INSTR")


def test_links_in_parallel_lanes_keep_apart() -> None:
    """pyvisa-py's sessions, and the manager they share, made by several
    threads at once: each has its own gateway's answers, and each link is
    ended."""
    rounds, lanes = 20, 4
    meet = threading.Barrier(lanes)
    resource_manager(f"TCPIP::{LOOPBACK}::INSTR").close()

    def polls(gateway: FakeGateway) -> set[tuple[int, bool | None]]:
        meet.wait(DEADLINE_S)
        name = gateway.resource_name("gpib0,7")
        found = set()
        for _ in range(rounds):
            listens = has_listener(name)
            with closing(Connection.at(name).connect()) as instrument:
                found.add((instrument.serial_poll(), listens))
                instrument.local()
        return found

    with ExitStack() as stack:
        gateways = [stack.enter_context(FakeGateway()) for _ in range(lanes)]
        for number, gateway in enumerate(gateways):
            gateway.status_byte = number
            gateway.listeners = {7} if number % 2 else set()
        tasks = [Task(partial(polls, gateway)) for gateway in gateways]
        threads = [Lane(str(n), [task]) for n, task in enumerate(tasks)]
        with running(threads, close_timeout_s=DEADLINE_S):
            answered = [task.result.result() for task in tasks]
    assert answered == [{(n, bool(n % 2))} for n in range(lanes)]
    assert all(gateway.links == {} for gateway in gateways)
    assert all(
        gateway.procedures().count(DEVICE_LOCAL) == rounds for gateway in gateways
    )
