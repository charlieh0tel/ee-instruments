"""A fake VXI-11 gateway on the loopback interface, for tests.

Its ONC RPC is packed and unpacked here with struct, from RFC 1057 and the
VXI-11 specification, not with pyvisa-py's packers, so that a client made
with those is checked against another reading.

A read finds nothing to read and answers an I/O timeout at once; with
`stalls`, the next core call on that link then fails with an I/O error, as
through an E5810A.

Its GPIB, driven by device_docmd on a link to `INTERFACE`, has a listener at
each address of `listeners`; NDAC reads 0, as an E5810A's does, unless the
gateway itself is addressed to talk.
"""

import select
import socket
import struct
import threading
from dataclasses import dataclass
from typing import Self

# The core RPC program, version 1.
CORE = 0x0607AF
VERSION = 1
# Procedures.
CREATE_LINK = 10
DEVICE_WRITE = 11
DEVICE_READ = 12
DEVICE_READSTB = 13
DEVICE_CLEAR = 15
DEVICE_LOCAL = 17
DEVICE_DOCMD = 22
DESTROY_LINK = 23
# Device_ErrorCode values.
NO_ERROR = 0
NOT_ACCESSIBLE = 3
INVALID_LINK = 4
NOT_SUPPORTED = 8
IO_TIMEOUT = 15
IO_ERROR = 17
# The gateway's interface: the device name with no address.
INTERFACE = "gpib0"
# device_docmd's commands, and what bus status is asked for (VXI-11.2).
SEND_COMMAND = 0x020000
BUS_STATUS = 0x020001
ATN_CONTROL = 0x020002
NDAC = 3
BUS_ADDRESS = 8
# IEEE 488.1's command bytes: unlisten, and the bases of the listen and talk
# addresses.
UNLISTEN = 0x3F
LISTEN = 0x20
TALK = 0x40
# The largest write the server says it takes, bytes.
MAX_RECEIVE = 1024
# A record mark's bit for the last fragment.
LAST_FRAGMENT = 0x80000000
# RPC message types and versions (RFC 1057).
CALL = 0
REPLY = 1
RPC_VERSION = 2
# How long a server thread waits for a client, s.
ACCEPT_TIMEOUT_S = 0.05
LOOPBACK = "127.0.0.1"


@dataclass(frozen=True)
class Call:
    """One RPC call received: its procedure and link (the client ID for
    create_link)."""

    procedure: int
    link: int


def _received(connection: socket.socket, count: int) -> bytes:
    data = b""
    while len(data) < count:
        chunk = connection.recv(count - len(data))
        if not chunk:
            raise ConnectionError("closed")
        data += chunk
    return data


def _record(connection: socket.socket) -> bytes:
    record, last = b"", False
    while not last:
        (mark,) = struct.unpack(">I", _received(connection, 4))
        last = bool(mark & LAST_FRAGMENT)
        record += _received(connection, mark & ~LAST_FRAGMENT)
    return record


def _opaque(data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + data + bytes(-len(data) % 4)


class FakeGateway:
    """Serves the core program; create_link answers abort port 0, for none.
    Use as a context manager."""

    def __init__(self, *, stalls: bool = False) -> None:
        self.stalls = stalls
        # Every call received, in order.
        self.calls: list[Call] = []
        # The devices it refuses a link to, as while a read waits.
        self.busy: set[str] = set()
        # Device name of each link created, by link ID.
        self.links: dict[int, str] = {}
        # Links whose next core call fails.
        self.stalled: set[int] = set()
        self.status_byte = 0
        # The GPIB: the gateway's own address, the addresses something
        # listens at, those addressed to listen and to talk, and ATN.
        self.bus_address = 21
        self.listeners: set[int] = set()
        self.listening: set[int] = set()
        self.talking: int | None = None
        self.attention = True
        # The device_docmd commands it answers NOT_SUPPORTED.
        self.refused: set[int] = set()
        # Each device_docmd command received, with its data, in order.
        self.commands: list[tuple[int, bytes]] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind((LOOPBACK, 0))
        self._listener.listen()
        self._listener.settimeout(ACCEPT_TIMEOUT_S)
        self.core_port: int = self._listener.getsockname()[1]
        self._threads: list[threading.Thread] = []

    def resource_name(self, device: str) -> str:
        return f"TCPIP::{LOOPBACK},{self.core_port}::{device}::INSTR"

    def __enter__(self) -> Self:
        self._start(self._accept)
        return self

    def __exit__(self, *args: object) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join()
        self._listener.close()

    def _start(self, target: object, *args: object) -> None:
        thread = threading.Thread(target=target, args=args, daemon=True)  # type: ignore[arg-type]
        self._threads.append(thread)
        thread.start()

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                connection, _ = self._listener.accept()
            except TimeoutError:
                continue
            connection.settimeout(None)
            self._start(self._serve, connection)

    def _serve(self, connection: socket.socket) -> None:
        with connection:
            while not self._stop.is_set():
                if not select.select([connection], [], [], ACCEPT_TIMEOUT_S)[0]:
                    continue
                try:
                    record = _record(connection)
                except ConnectionError:
                    return
                reply = self._reply(record)
                connection.sendall(
                    struct.pack(">I", LAST_FRAGMENT | len(reply)) + reply
                )

    def _reply(self, record: bytes) -> bytes:
        xid, kind, rpc_version, program, version, procedure = struct.unpack_from(
            ">6I", record
        )
        assert (kind, rpc_version) == (CALL, RPC_VERSION)
        assert (program, version) == (CORE, VERSION)
        # Null credentials and verifier: a flavor and a length, twice.
        assert struct.unpack_from(">4I", record, 24) == (0, 0, 0, 0)
        arguments = record[40:]
        (first,) = struct.unpack_from(">i", arguments)
        with self._lock:
            self.calls.append(Call(procedure, first))
            results = self._results(procedure, first, arguments)
        # Accepted, a null verifier, success.
        return struct.pack(">6I", xid, REPLY, 0, 0, 0, 0) + results

    def _results(self, procedure: int, link: int, arguments: bytes) -> bytes:
        if procedure == CREATE_LINK:
            _, _, _, length = struct.unpack_from(">iIII", arguments)
            device = arguments[16 : 16 + length].decode("ascii")
            if device in self.busy:
                return struct.pack(">iiII", NOT_ACCESSIBLE, 0, 0, 0)
            link = max(self.links, default=0) + 1
            self.links[link] = device
            return struct.pack(">iiII", NO_ERROR, link, 0, MAX_RECEIVE)
        if link not in self.links:
            error = INVALID_LINK
        elif link in self.stalled:
            self.stalled.discard(link)
            error = IO_ERROR
        else:
            error = NO_ERROR
        if procedure == DESTROY_LINK:
            self.links.pop(link, None)
            return struct.pack(">i", error)
        if procedure == DEVICE_READ:
            if not error:
                error = IO_TIMEOUT
                if self.stalls:
                    self.stalled.add(link)
            return struct.pack(">ii", error, 0) + _opaque(b"")
        if procedure == DEVICE_WRITE:
            (length,) = struct.unpack_from(">I", arguments, 16)
            return struct.pack(">iI", error, length)
        if procedure == DEVICE_READSTB:
            return struct.pack(">iI", error, self.status_byte)
        if procedure == DEVICE_DOCMD:
            _, _, _, _, command, network_order, size, length = struct.unpack_from(
                ">iiIIiIiI", arguments
            )
            assert network_order == 1
            data = arguments[32 : 32 + length]
            if not error and self.links[link] != INTERFACE:
                error = NOT_SUPPORTED
            if error:
                return struct.pack(">i", error) + _opaque(b"")
            error, answer = self._bus_command(command, size, data)
            return struct.pack(">i", error) + _opaque(answer)
        assert procedure in (DEVICE_CLEAR, DEVICE_LOCAL), procedure
        return struct.pack(">i", error)

    def _bus_command(self, command: int, size: int, data: bytes) -> tuple[int, bytes]:
        """The error and the data device_docmd answers."""
        self.commands.append((command, data))
        if command in self.refused:
            return NOT_SUPPORTED, b""
        if command == SEND_COMMAND:
            assert size == 1
            self.attention = True
            for byte in data:
                if byte == UNLISTEN:
                    self.listening.clear()
                elif byte & 0x60 == LISTEN:
                    self.listening.add(byte - LISTEN)
                else:
                    assert byte & 0x60 == TALK
                    self.talking = byte - TALK
            return NO_ERROR, data
        assert size == len(data) == 2
        (value,) = struct.unpack(">H", data)
        if command == ATN_CONTROL:
            self.attention = bool(value)
            return NO_ERROR, data
        assert command == BUS_STATUS
        if value == BUS_ADDRESS:
            return NO_ERROR, struct.pack(">H", self.bus_address)
        assert value == NDAC and not self.attention
        held = self.talking == self.bus_address and self.listening & self.listeners
        return NO_ERROR, struct.pack(">H", bool(held))

    def procedures(self) -> list[int]:
        """The procedures called, in order."""
        with self._lock:
            return [call.procedure for call in self.calls]
