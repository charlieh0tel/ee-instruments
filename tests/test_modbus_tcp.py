"""Tests for modbus_tcp, against a fake server."""

import socket
import struct
from collections.abc import Iterator

import pytest
from fake_modbus import LOOPBACK, FakeModbusServer

from ee_instruments import modbus_tcp

# A timeout for the faults that wait it out, s.
SHORT_TIMEOUT_S = 0.2


@pytest.fixture
def server() -> Iterator[FakeModbusServer]:
    with FakeModbusServer() as fake:
        yield fake


@pytest.fixture
def client(server: FakeModbusServer) -> Iterator[modbus_tcp.Client]:
    with modbus_tcp.Client(
        LOOPBACK, port=server.port, timeout_s=SHORT_TIMEOUT_S
    ) as opened:
        yield opened


def test_a_read_sends_function_3_and_returns_the_words(
    server: FakeModbusServer, client: modbus_tcp.Client
) -> None:
    server.words.update({55100: 0x0011, 55101: 0x2233})
    assert client.read(55100, 2) == (0x0011, 0x2233)
    assert server.requests == [bytes.fromhex("0001 0000 0006 01 03 d73c 0002")]


def test_a_write_sends_function_16_with_its_words(
    server: FakeModbusServer, client: modbus_tcp.Client
) -> None:
    client.write(40000, [0x4120, 0x0000])
    assert server.requests == [
        bytes.fromhex("0001 0000 000b 01 10 9c40 0002 04 4120 0000")
    ]
    assert server.writes == [(40000, (0x4120, 0x0000))]


def test_each_request_has_the_next_transaction_id(
    server: FakeModbusServer, client: modbus_tcp.Client
) -> None:
    client.read(0, 1)
    client.write(0, [1])
    client.read(0, 1)
    assert [request[:2] for request in server.requests] == [
        b"\x00\x01",
        b"\x00\x02",
        b"\x00\x03",
    ]


def test_a_read_longer_than_a_request_takes_is_split_in_order(
    server: FakeModbusServer, client: modbus_tcp.Client
) -> None:
    count = modbus_tcp.MAX_READ_REGISTERS + 3
    server.words.update({1000 + n: n for n in range(count)})
    assert client.read(1000, count) == tuple(range(count))
    assert [struct.unpack_from(">HH", request, 8) for request in server.requests] == [
        (1000, modbus_tcp.MAX_READ_REGISTERS),
        (1000 + modbus_tcp.MAX_READ_REGISTERS, 3),
    ]


def test_a_write_longer_than_a_request_takes_is_refused_unsent(
    server: FakeModbusServer, client: modbus_tcp.Client
) -> None:
    with pytest.raises(ValueError, match="registers"):
        client.write(0, [0] * (modbus_tcp.MAX_WRITE_REGISTERS + 1))
    with pytest.raises(ValueError, match="16-bit"):
        client.write(0, [0x10000])
    assert server.requests == []


def test_an_exception_reply_raises_modbus_error_with_its_code(
    server: FakeModbusServer, client: modbus_tcp.Client
) -> None:
    server.faults.exceptions[4990] = 3
    with pytest.raises(modbus_tcp.ModbusError, match=r"exception 3 \(illegal data"):
        client.read(4990, 1)
    with pytest.raises(modbus_tcp.ModbusError) as raised:
        client.write(4990, [1])
    assert (raised.value.function, raised.value.code) == (16, 3)
    assert client.read(0, 1) == (0,)


def test_a_reply_to_another_transaction_is_dropped(
    server: FakeModbusServer,
    client: modbus_tcp.Client,
    caplog: pytest.LogCaptureFixture,
) -> None:
    server.words[7] = 0x1234
    server.faults.stale_first = True
    assert client.read(7, 1) == (0x1234,)
    assert "dropped a reply to transaction 0, not 1" in caplog.text


def test_no_reply_raises_timeout_error_and_the_late_reply_is_dropped(
    server: FakeModbusServer, client: modbus_tcp.Client
) -> None:
    server.faults.silent = True
    with pytest.raises(TimeoutError, match="no reply"):
        client.read(0, 1)
    server.faults.silent = False
    server.words[0] = 5
    assert client.read(0, 1) == (5,)


def test_a_part_reply_closes_the_connection(
    server: FakeModbusServer, client: modbus_tcp.Client
) -> None:
    server.faults.half_reply = True
    with pytest.raises(TimeoutError, match="connection closed"):
        client.read(0, 1)
    with pytest.raises(OSError):
        client.read(0, 1)


def test_a_closed_connection_raises_connection_error(
    server: FakeModbusServer, client: modbus_tcp.Client
) -> None:
    server.faults.close = True
    with pytest.raises(ConnectionError, match="closed"):
        client.read(0, 1)


def test_unframe_refuses_what_is_not_a_whole_modbus_frame() -> None:
    assert modbus_tcp.unframe(bytes.fromhex("0102 0000 0003 01 0304")) == (
        0x0102,
        bytes.fromhex("0304"),
    )
    for data in ("0102 0000", "0102 0001 0003 01 0304", "0102 0000 0004 01 0304"):
        with pytest.raises(modbus_tcp.ProtocolError):
            modbus_tcp.unframe(bytes.fromhex(data))


def test_a_reply_of_another_function_or_size_is_a_protocol_error() -> None:
    with pytest.raises(modbus_tcp.ProtocolError, match="function 16"):
        modbus_tcp.read_reply(bytes.fromhex("10 0000 0001"), 1)
    with pytest.raises(modbus_tcp.ProtocolError, match="read of 2"):
        modbus_tcp.read_reply(bytes.fromhex("03 02 0001"), 2)
    with pytest.raises(modbus_tcp.ProtocolError, match="write of 1"):
        modbus_tcp.write_reply(bytes.fromhex("10 0001 0001"), 0, 1)


def test_a_read_count_outside_the_limits_is_refused() -> None:
    for count in (0, modbus_tcp.MAX_READ_REGISTERS + 1):
        with pytest.raises(ValueError):
            modbus_tcp.read_request(0, count)


def test_unframe_takes_another_protocol_id_when_told() -> None:
    data = bytes.fromhex("0000 0001 0003 00 4c10")
    assert modbus_tcp.unframe(data, protocol_id=1) == (0, bytes.fromhex("4c10"))
    with pytest.raises(modbus_tcp.ProtocolError, match="protocol 1, not 0"):
        modbus_tcp.unframe(data)


def test_receive_frame_waits_without_limit_for_no_deadline() -> None:
    sender, receiver = socket.socketpair()
    with sender, receiver:
        sender.sendall(bytes.fromhex("0007 0000 0003 01 0304"))
        assert modbus_tcp.receive_frame(
            receiver, deadline=None, timeout_s=None, name="peer"
        ) == (7, bytes.fromhex("0304"))
        assert receiver.gettimeout() is None
