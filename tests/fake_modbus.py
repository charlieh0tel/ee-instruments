"""A fake Modbus TCP server on the loopback interface, for tests.

Its frames are packed and unpacked here with struct, from the Modbus
specifications, not with modbus_tcp's functions, so that the client is
checked against another reading.  It serves functions 3 and 16 from a
register file, logs every request and every write, and injects faults.
"""

import select
import socket
import struct
import threading
from dataclasses import dataclass, field
from typing import Self

LOOPBACK = "127.0.0.1"
# How long a server thread waits for a client or a request, s.
POLL_S = 0.05
READ, WRITE = 3, 16
EXCEPTION_BIT = 0x80
ILLEGAL_DATA_ADDRESS = 2
# The MBAP header: transaction, protocol, length, unit.
HEADER = struct.Struct(">HHHB")


@dataclass
class Faults:
    """What the server does wrong, each until cleared."""

    # Addresses whose request is answered with this exception code.
    exceptions: dict[int, int] = field(default_factory=dict)
    # Requests not answered at all.
    silent: bool = False
    # A reply to another transaction sent ahead of each reply.
    stale_first: bool = False
    # The connection closed on the next request, unanswered.
    close: bool = False
    # Only a reply's header sent, the rest never.
    half_reply: bool = False


class FakeModbusServer:
    """Serves Modbus TCP from `words`, a register file by address, absent
    words reading as 0.  Use as a context manager."""

    def __init__(self) -> None:
        # The register file, by address.
        self.words: dict[int, int] = {}
        # Every request's frame, in order.
        self.requests: list[bytes] = []
        # Every write: its address and words, in order.
        self.writes: list[tuple[int, tuple[int, ...]]] = []
        self.faults = Faults()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind((LOOPBACK, 0))
        self._listener.listen()
        self._listener.settimeout(POLL_S)
        self.port: int = self._listener.getsockname()[1]
        self._threads: list[threading.Thread] = []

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
            self._start(self._serve, connection)

    def _serve(self, connection: socket.socket) -> None:
        with connection:
            while not self._stop.is_set():
                if not select.select([connection], [], [], POLL_S)[0]:
                    continue
                header = connection.recv(HEADER.size)
                if len(header) < HEADER.size:
                    return
                length = HEADER.unpack(header)[2]
                request = header + connection.recv(length - 1)
                with self._lock:
                    self.requests.append(request)
                    faults = self.faults
                    if faults.close:
                        faults.close = False
                        return
                    if faults.silent:
                        continue
                    reply = self.reply(request)
                if faults.stale_first:
                    stale = (HEADER.unpack(reply[: HEADER.size])[0] - 1) % 0x10000
                    connection.sendall(struct.pack(">H", stale) + reply[2:])
                if faults.half_reply:
                    connection.sendall(reply[: HEADER.size])
                    continue
                connection.sendall(reply)

    def reply(self, request: bytes) -> bytes:
        """The whole reply frame to a whole request frame."""
        transaction, _, _, unit = HEADER.unpack_from(request)
        pdu = request[HEADER.size :]
        function, address, count = struct.unpack_from(">BHH", pdu)
        code = self.faults.exceptions.get(address)
        if code is not None:
            self.excepted(address, code)
            answer = struct.pack(">BB", function | EXCEPTION_BIT, code)
        elif function == READ:
            read = [self.words.get(address + n, 0) for n in range(count)]
            answer = struct.pack(f">BB{count}H", READ, 2 * count, *read)
        else:
            assert function == WRITE, function
            words = struct.unpack_from(f">{count}H", pdu, 6)
            self.writes.append((address, words))
            for n, word in enumerate(words):
                self.words[address + n] = word
            answer = struct.pack(">BHH", WRITE, address, count)
        return HEADER.pack(transaction, 0, 1 + len(answer), unit) + answer

    def excepted(self, address: int, code: int) -> None:
        """What the server does when it answers an exception, under the
        lock: nothing here."""
