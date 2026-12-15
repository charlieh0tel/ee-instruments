"""A synchronous Modbus TCP client: read holding registers (function 3)
and write multiple registers (function 16), as 16-bit words.

Source: MODBUS Application Protocol Specification V1.1b3 (the functions,
their limits and the exception reply) and MODBUS Messaging on TCP/IP
Implementation Guide V1.0b (the MBAP header), both at modbus.org.

Every request carries a transaction ID of its own.  A reply with another
ID, a late answer to a request that timed out, is logged and dropped.  A
read longer than a request takes is split into several requests, read in
order.  A write is never split: one longer than a request takes is
refused, since half of it might land.

The frame functions are public so that a transport other than TCP, as
a UDP broadcast, can use the same frames.
"""

import logging
import socket
import struct
import time
from collections.abc import Sequence
from types import TracebackType
from typing import Self

from ee_instruments.scpi import InstrumentError

logger = logging.getLogger(__name__)

PORT = 502
# MBAP header: transaction ID, protocol ID (0, Modbus), the length of what
# follows the field (the unit ID and the PDU), and the unit ID.
MBAP = struct.Struct(">HHHB")
PROTOCOL_ID = 0
# The bytes the MBAP length counts before the PDU: the unit ID.
UNIT_ID_BYTES = 1
# Function codes, and the bit an exception reply sets in its function code.
READ_HOLDING_REGISTERS = 3
WRITE_MULTIPLE_REGISTERS = 16
EXCEPTION_BIT = 0x80
# The most registers one request reads or writes (the specification's).
MAX_READ_REGISTERS = 125
MAX_WRITE_REGISTERS = 123
# A register's bytes, and a word's limits.
REGISTER_BYTES = 2
WORD_LIMIT = 0x10000
# Transaction IDs wrap at 16 bits.
TRANSACTION_LIMIT = 0x10000
# How long a request may take unless told, s.
DEFAULT_TIMEOUT_S = 2.0
# Exception codes and their names (the specification's).
EXCEPTION_NAMES = {
    1: "illegal function",
    2: "illegal data address",
    3: "illegal data value",
    4: "server device failure",
    5: "acknowledge",
    6: "server device busy",
    8: "memory parity error",
    10: "gateway path unavailable",
    11: "gateway target device failed to respond",
}
# A read request's PDU: function, starting address, count; a write
# request's header: function, starting address, count, byte count; a
# write reply: function, starting address, count.
READ_REQUEST = struct.Struct(">BHH")
WRITE_REQUEST = struct.Struct(">BHHB")
WRITE_REPLY = struct.Struct(">BHH")
# A read reply's header: function, byte count; an exception reply:
# function, exception code.
READ_REPLY = struct.Struct(">BB")
EXCEPTION_REPLY = struct.Struct(">BB")


class ModbusError(InstrumentError):
    """The server answered a request with an exception reply."""

    def __init__(self, function: int, code: int, *, context: str = "") -> None:
        name = EXCEPTION_NAMES.get(code, "unknown")
        super().__init__(
            context or f"function {function}",
            [f"Modbus exception {code} ({name})"],
        )
        self.function = function
        self.code = code


class ProtocolError(ConnectionError):
    """A reply that is not a Modbus reply to the request sent."""


def read_request(address: int, count: int) -> bytes:
    """The PDU reading `count` holding registers from `address`."""
    if not 1 <= count <= MAX_READ_REGISTERS:
        raise ValueError(f"{count} registers: from 1 to {MAX_READ_REGISTERS}")
    return READ_REQUEST.pack(READ_HOLDING_REGISTERS, address, count)


def write_request(address: int, words: Sequence[int]) -> bytes:
    """The PDU writing `words` to the holding registers from `address`."""
    if not 1 <= len(words) <= MAX_WRITE_REGISTERS:
        raise ValueError(f"{len(words)} registers: from 1 to {MAX_WRITE_REGISTERS}")
    if any(not 0 <= word < WORD_LIMIT for word in words):
        raise ValueError(f"{list(words)}: not all 16-bit words")
    return WRITE_REQUEST.pack(
        WRITE_MULTIPLE_REGISTERS, address, len(words), len(words) * REGISTER_BYTES
    ) + struct.pack(f">{len(words)}H", *words)


def frame(transaction: int, unit: int, pdu: bytes) -> bytes:
    """`pdu` behind its MBAP header."""
    return MBAP.pack(transaction, PROTOCOL_ID, UNIT_ID_BYTES + len(pdu), unit) + pdu


def unframe(data: bytes, *, protocol_id: int = PROTOCOL_ID) -> tuple[int, bytes]:
    """A whole frame's transaction ID and PDU.  Raises ProtocolError for
    one that is not a whole frame of protocol `protocol_id`."""
    if len(data) < MBAP.size:
        raise ProtocolError(f"{len(data)} bytes, shorter than a header")
    transaction, protocol, length, _ = MBAP.unpack_from(data)
    if protocol != protocol_id:
        raise ProtocolError(f"protocol {protocol}, not {protocol_id}")
    if MBAP.size - UNIT_ID_BYTES + length != len(data):
        raise ProtocolError(f"{len(data)} bytes, but the header says {length} more")
    return transaction, data[MBAP.size :]


def _checked_function(pdu: bytes, function: int) -> None:
    """Raises ModbusError for an exception reply to `function`, and
    ProtocolError for a reply to another."""
    if not pdu:
        raise ProtocolError("an empty reply")
    if pdu[0] == function | EXCEPTION_BIT and len(pdu) == EXCEPTION_REPLY.size:
        raise ModbusError(function, EXCEPTION_REPLY.unpack(pdu)[1])
    if pdu[0] != function:
        raise ProtocolError(f"a reply of function {pdu[0]} to function {function}")


def read_reply(pdu: bytes, count: int) -> tuple[int, ...]:
    """The words of the reply to a read of `count` registers."""
    _checked_function(pdu, READ_HOLDING_REGISTERS)
    size = count * REGISTER_BYTES
    if len(pdu) != READ_REPLY.size + size or READ_REPLY.unpack_from(pdu)[1] != size:
        raise ProtocolError(f"a reply of {len(pdu)} bytes to a read of {count}")
    return struct.unpack_from(f">{count}H", pdu, READ_REPLY.size)


def write_reply(pdu: bytes, address: int, count: int) -> None:
    """Checks the reply to a write of `count` registers at `address`."""
    _checked_function(pdu, WRITE_MULTIPLE_REGISTERS)
    if pdu != WRITE_REPLY.pack(WRITE_MULTIPLE_REGISTERS, address, count):
        raise ProtocolError(f"a reply {pdu.hex()} to a write of {count} at {address}")


class Client:
    """A connection to a Modbus TCP server.  Use as a context manager."""

    def __init__(
        self,
        host: str,
        *,
        port: int = PORT,
        unit: int = 1,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self.host = host
        self.unit = unit
        self.timeout_s = timeout_s
        self._transaction = 0
        self._socket = socket.create_connection((host, port), timeout=timeout_s)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._socket.close()

    def read(self, address: int, count: int) -> tuple[int, ...]:
        """`count` words from `address` on, by as many requests as it
        takes."""
        words: list[int] = []
        for start in range(address, address + count, MAX_READ_REGISTERS):
            part = min(MAX_READ_REGISTERS, address + count - start)
            words += read_reply(self._exchange(read_request(start, part)), part)
        return tuple(words)

    def write(self, address: int, words: Sequence[int]) -> None:
        """`words` to the registers from `address` on, in one request."""
        reply = self._exchange(write_request(address, words))
        write_reply(reply, address, len(words))

    def _exchange(self, pdu: bytes) -> bytes:
        """Sends `pdu` and returns the reply's PDU, dropping replies to
        other requests."""
        self._transaction = (self._transaction + 1) % TRANSACTION_LIMIT
        deadline = time.monotonic() + self.timeout_s
        self._socket.settimeout(self.timeout_s)
        self._socket.sendall(frame(self._transaction, self.unit, pdu))
        while True:
            transaction, reply = receive_frame(
                self._socket,
                deadline=deadline,
                timeout_s=self.timeout_s,
                name=self.host,
            )
            if transaction == self._transaction:
                return reply
            logger.warning(
                "%s: dropped a reply to transaction %d, not %d",
                self.host,
                transaction,
                self._transaction,
            )


def receive_frame(
    connection: socket.socket,
    *,
    deadline: float | None,
    timeout_s: float | None,
    name: str,
    protocol_id: int = PROTOCOL_ID,
) -> tuple[int, bytes]:
    """The transaction ID and PDU of the next frame from `connection`, by
    `deadline` (`timeout_s` after the start, for the message; None, waited
    for without limit), `name` the peer's, of protocol `protocol_id`.  A
    frame cut short by the deadline, a closed connection or a frame that is
    not one closes the connection: the rest would be taken for the start of
    the next."""
    try:
        header = _received(
            connection, MBAP.size, deadline, timeout_s=timeout_s, name=name, begun=False
        )
        length = MBAP.unpack(header)[2]
        body = _received(
            connection,
            length - UNIT_ID_BYTES,
            deadline,
            timeout_s=timeout_s,
            name=name,
            begun=True,
        )
        return unframe(header + body, protocol_id=protocol_id)
    except ProtocolError:
        connection.close()
        raise


def _received(
    connection: socket.socket,
    count: int,
    deadline: float | None,
    *,
    timeout_s: float | None,
    name: str,
    begun: bool,
) -> bytes:
    """`count` bytes by `deadline`, None for no limit; `begun`, the frame's
    start was read."""
    data = b""
    while len(data) < count:
        try:
            if deadline is None:
                connection.settimeout(None)
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                connection.settimeout(remaining)
            chunk = connection.recv(count - len(data))
        except TimeoutError:
            if begun or data:
                connection.close()
                raise TimeoutError(
                    f"{name}: no whole reply in {timeout_s} s; connection closed"
                ) from None
            raise TimeoutError(f"{name}: no reply in {timeout_s} s") from None
        if not chunk:
            connection.close()
            raise ConnectionError(f"{name}: the server closed the connection")
        data += chunk
    return data
