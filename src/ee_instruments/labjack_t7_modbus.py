"""The LabJack T7 by Modbus TCP: `ModbusBackend`, and `discover()`, which
finds a T7 on the LAN by its serial number.

Source: https://support.labjack.com/docs/3-1-modbus-map-t-series-datasheet
(Modbus TCP on port 502; the error detail register).  A Modbus exception
reply leaves its cause in `LAST_ERR_DETAIL`, which the backend reads and
names.

Discovery broadcasts a Modbus read of `SERIAL_NUMBER` as UDP to port
52362, which a T7 answers from its address; LJM finds devices so.  A
datagram that is not an answer to it is logged and dropped.  It goes to
the directed broadcast address of each IPv4 interface that is up, has
one, and is not loopback, as Linux's SIOCGIFFLAGS and SIOCGIFBRDADDR
ioctls give them (netdevice(7)); so this module runs on Linux only.
"""

import errno
import fcntl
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

logger = logging.getLogger(__name__)

DISCOVERY_PORT = 52362
# Linux's ioctls for an interface's flags and broadcast address
# (<linux/sockios.h>), and the flags used (<net/if.h>).
SIOCGIFFLAGS = 0x8913
SIOCGIFBRDADDR = 0x8919
IFF_UP = 0x1
IFF_BROADCAST = 0x2
IFF_LOOPBACK = 0x8
# struct ifreq: the interface's name, then a union that holds the flags (a
# short) or a sockaddr_in, whose IPv4 address is 4 bytes in.
IFREQ = struct.Struct("16s24x")
IFREQ_FLAGS = struct.Struct("=h")
IFREQ_UNION_AT = 16
SOCKADDR_IN_ADDRESS_AT = 4
IPV4_BYTES = 4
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
        timeout_s: float = modbus_tcp.DEFAULT_TIMEOUT_S,
    ) -> None:
        self.host = host
        self._client = modbus_tcp.Client(host, port=port, timeout_s=timeout_s)

    def close(self) -> None:
        self._client.close()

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


def _interface_request(probe: socket.socket, request: int, name: str) -> bytes:
    """The ifreq that ioctl `request` fills for interface `name`."""
    return fcntl.ioctl(probe, request, IFREQ.pack(name.encode()))


def broadcast_addresses() -> list[str]:
    """The directed broadcast address of each IPv4 interface that is up,
    broadcasts and is not loopback, in the kernel's order, each once."""
    found: list[str] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        for _, name in socket.if_nameindex():
            try:
                flags = _interface_request(probe, SIOCGIFFLAGS, name)
            except OSError as error:
                logger.warning("%s: flags not read (%s); skipped", name, error)
                continue
            (bits,) = IFREQ_FLAGS.unpack_from(flags, IFREQ_UNION_AT)
            if bits & IFF_LOOPBACK or not bits & IFF_UP or not bits & IFF_BROADCAST:
                continue
            try:
                reply = _interface_request(probe, SIOCGIFBRDADDR, name)
            except OSError as error:
                # No IPv4 address, so no IPv4 broadcast address.
                if error.errno != errno.EADDRNOTAVAIL:
                    logger.warning(
                        "%s: broadcast address not read (%s); skipped", name, error
                    )
                continue
            at = IFREQ_UNION_AT + SOCKADDR_IN_ADDRESS_AT
            address = socket.inet_ntoa(reply[at : at + IPV4_BYTES])
            if address not in found:
                found.append(address)
    return found


def discover(
    serial: int,
    *,
    addresses: Sequence[str] | None = None,
    port: int = DISCOVERY_PORT,
    timeout_s: float = DISCOVERY_TIMEOUT_S,
) -> str:
    """The address of the T7 with serial number `serial`, from the first
    answer to a request sent to `port` at each of `addresses`, by default
    broadcast_addresses().  Raises OSError if the request reaches none of
    them, and TimeoutError if no T7 with that serial number answers in
    `timeout_s`."""
    targets = broadcast_addresses() if addresses is None else list(addresses)
    request = modbus_tcp.frame(
        DISCOVERY_TRANSACTION,
        1,
        modbus_tcp.read_request(SERIAL_NUMBER.address, SERIAL_NUMBER.words),
    )
    deadline = time.monotonic() + timeout_s
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sent = 0
        for target in targets:
            try:
                sender.sendto(request, (target, port))
            except OSError as error:
                logger.warning("%s: discovery not sent (%s)", target, error)
                continue
            sent += 1
        if not sent:
            raise OSError(
                f"discovery reached no network: sent to {', '.join(targets) or 'none'}"
            )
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
