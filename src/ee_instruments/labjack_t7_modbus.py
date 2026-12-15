"""The LabJack T7 by Modbus TCP: `ModbusBackend`, and `discover()`, which
finds a T7 on the LAN by its serial number.

Source: https://support.labjack.com/docs/3-1-modbus-map-t-series-datasheet
(Modbus TCP on port 502; the error detail register).  A Modbus exception
reply leaves its cause in `LAST_ERR_DETAIL`, which the backend reads and
names.

A stream's packets come on a connection of their own, to port 702, opened
before the stream is enabled and closed when it is stopped.

Discovery broadcasts a Modbus read of `SERIAL_NUMBER` as UDP to port
52362, which a T7 answers from its address; LJM finds devices so.  A
datagram that is not an answer to it is logged and dropped.
"""

import logging
import socket
import struct
import time
from collections.abc import Sequence

from ee_instruments import modbus_tcp
from ee_instruments.labjack_t7_registers import (
    WORD_BYTES,
    DeviceError,
    Register,
    decode,
    encode,
    register,
)
from ee_instruments.labjack_t7_stream import (
    PROTOCOL_ID as STREAM_PROTOCOL_ID,
)
from ee_instruments.labjack_t7_stream import STREAM_PORT, Packet, parse_packet

logger = logging.getLogger(__name__)

DISCOVERY_PORT = 52362
BROADCAST = "255.255.255.255"
# How long discovery listens for answers, s.
DISCOVERY_TIMEOUT_S = 1.0
# The most a datagram from a T7 holds, bytes.
DATAGRAM_BYTES = 1500
# The transaction ID discovery's request carries.
DISCOVERY_TRANSACTION = 0x4C4A
SERIAL_NUMBER = register("SERIAL_NUMBER")
LAST_ERR_DETAIL = register("LAST_ERR_DETAIL")


class ModbusBackend:
    """A T7 at `host`, by Modbus TCP: each register read or written by a
    request of its own."""

    def __init__(
        self,
        host: str,
        *,
        port: int = modbus_tcp.PORT,
        stream_port: int = STREAM_PORT,
        timeout_s: float = modbus_tcp.DEFAULT_TIMEOUT_S,
    ) -> None:
        self.host = host
        self.stream_port = stream_port
        self.timeout_s = timeout_s
        self._client = modbus_tcp.Client(host, port=port, timeout_s=timeout_s)
        # The stream's data connection, while it is open.
        self._stream: socket.socket | None = None

    def close(self) -> None:
        self.stop_stream()
        self._client.close()

    def start_stream(self, writes: Sequence[tuple[Register, float]]) -> None:
        self.stop_stream()
        self._stream = socket.create_connection(
            (self.host, self.stream_port), timeout=self.timeout_s
        )
        self.write(writes)

    def read_packet(self, *, timeout_s: float | None) -> Packet:
        if self._stream is None:
            raise ConnectionError(f"{self.host}: no stream connection open")
        transaction, pdu = modbus_tcp.receive_frame(
            self._stream,
            deadline=None if timeout_s is None else time.monotonic() + timeout_s,
            timeout_s=timeout_s,
            name=f"{self.host} stream",
            protocol_id=STREAM_PROTOCOL_ID,
        )
        return parse_packet(pdu, transaction)

    def stop_stream(self) -> None:
        if self._stream is not None:
            self._stream.close()
            self._stream = None

    def read(self, registers: Sequence[Register]) -> list[float]:
        return [decode(each.type, self._words(each, each.words)) for each in registers]

    def read_buffer(self, buffer: Register, size: int) -> bytes:
        words = self._words(buffer, size // WORD_BYTES)
        return struct.pack(f">{len(words)}H", *words)

    def _words(self, each: Register, count: int) -> tuple[int, ...]:
        """`count` words read from `each`'s address on, in one request."""
        try:
            return self._client.read(each.address, count)
        except modbus_tcp.ModbusError as error:
            raise self._device_error(each, error) from None

    def write(self, writes: Sequence[tuple[Register, float]]) -> None:
        for each, value in writes:
            try:
                self._client.write(each.address, encode(each.type, value))
            except modbus_tcp.ModbusError as error:
                raise self._device_error(each, error) from None

    def _device_error(
        self, each: Register, error: modbus_tcp.ModbusError
    ) -> DeviceError:
        """`error`, a Modbus exception reply to a request for `each`, with
        the code the device holds for it."""
        words = self._client.read(LAST_ERR_DETAIL.address, LAST_ERR_DETAIL.words)
        code = int(decode(LAST_ERR_DETAIL.type, words))
        return DeviceError(f"{self.host}: {each.name}", error.errors[0], code=code)


def discovered_serial(data: bytes) -> int | None:
    """The serial number in an answer to discovery's request; None for a
    datagram that is not one."""
    try:
        transaction, pdu = modbus_tcp.unframe(data)
        if transaction != DISCOVERY_TRANSACTION:
            return None
        return int(decode(SERIAL_NUMBER.type, modbus_tcp.read_reply(pdu, 2)))
    except (modbus_tcp.ProtocolError, modbus_tcp.ModbusError):
        return None


def discover(
    serial: int,
    *,
    address: tuple[str, int] = (BROADCAST, DISCOVERY_PORT),
    timeout_s: float = DISCOVERY_TIMEOUT_S,
) -> str:
    """The address of the T7 with serial number `serial`, from the first
    answer to a broadcast to `address`.  Raises TimeoutError if none
    answers in `timeout_s`."""
    request = modbus_tcp.frame(
        DISCOVERY_TRANSACTION,
        1,
        modbus_tcp.read_request(SERIAL_NUMBER.address, SERIAL_NUMBER.words),
    )
    deadline = time.monotonic() + timeout_s
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sender.sendto(request, address)
        while (remaining := deadline - time.monotonic()) > 0:
            sender.settimeout(remaining)
            try:
                data, (host, _) = sender.recvfrom(DATAGRAM_BYTES)
            except TimeoutError:
                break
            found = discovered_serial(data)
            if found is None:
                logger.warning("%s: dropped a datagram, not a T7's answer", host)
            elif found == serial:
                return str(host)
    raise TimeoutError(f"no T7 with serial {serial} answered in {timeout_s} s")
