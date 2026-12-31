"""A fake LabJack T7-Pro on the loopback interface, for tests: Modbus TCP
from a register file holding a T7-Pro's identity, `LAST_ERR_DETAIL` set
with each exception reply, a stream port that sends the packets a test
gives it when the stream is enabled, and a UDP discovery responder.

Addresses and values are written out here, not taken from
labjack_t7_registers, so that its table is checked against another
reading.
"""

import socket
import struct
import threading
from typing import Self

from fake_modbus import HEADER, LOOPBACK, POLL_S, READ, WRITE, FakeModbusServer

SERIAL = 470035215
# The AIN channels the fake holds settings for.
AIN_CHANNELS = 255
# Addresses.
AIN0 = 0
AIN_RANGE = 40000
AIN_NEGATIVE_CH = 41000
AIN_RESOLUTION_INDEX = 41500
AIN_SETTLING_US = 42000
LAST_ERR_DETAIL = 55000
TEST = 55100
PRODUCT_ID = 60000
HARDWARE_VERSION = 60002
FIRMWARE_VERSION = 60004
HARDWARE_INSTALLED = 60010
SERIAL_NUMBER = 60028
INTERNAL_FLASH_READ_POINTER = 61810
STREAM_SCANRATE_HZ = 4002
STREAM_ENABLE = 4990
INTERNAL_FLASH_READ = 61812
# AIN#_NEGATIVE_CH for a single-ended input.
SINGLE_ENDED = 199
# What erased flash reads.
ERASED = 0xFF
# What a T7-Pro's HARDWARE_INSTALLED holds: the high-resolution ADC, WiFi,
# the RTC and the SD card.
PRO_INSTALLED = 0xF
# The bytes a datagram holds at most.
DATAGRAM_BYTES = 1500
# How long an enable waits for the stream's data connection, s.
STREAM_CONNECT_WAIT_S = 2.0
# What a stop of a stream not running gets: STREAM_NOT_RUNNING, by
# exception 3.
STREAM_NOT_RUNNING = 2620
ILLEGAL_DATA_VALUE = 3
# A stream packet's MBAP protocol and unit IDs, as a T7-Pro sends them.
STREAM_PROTOCOL_ID = 1
STREAM_UNIT_ID = 0
# The calibration block read from a T7-Pro, serial 470035215, and where it
# is in flash.
CALIBRATION_HEX = (
    "39a5be9db9a5b8334702f3a0c1298a7e38048ffcb8048c0f4702f2dabf8799ba"
    "365415d4b6540d944702ed5dbdd8e70534a9cd35b4a9847d4702adc2bc2d10ad"
    "39a5bdd9b9a5b6314702f44fc129895438048fb3b8048a804702f392bf8798e0"
    "36541546b6540a394702eeacbdd8e5c134a9bec1b4a986d04702b02ebc2d1641"
    "464cd1024181114b464c976bc2914306c2b9333343e9cccd37283aa8395009e3"
    "33212aa5"
)
CALIBRATION_ADDRESS = 0x3C4000


def stream_packet(
    transaction: int,
    samples: list[int],
    *,
    status: int = 0,
    additional: int = 0,
    backlog: int = 0,
) -> bytes:
    """A stream packet as a T7-Pro sends it."""
    pdu = struct.pack(">BBBHHH", 76, 16, 0, backlog, status, additional)
    pdu += struct.pack(f">{len(samples)}H", *samples)
    return (
        HEADER.pack(transaction, STREAM_PROTOCOL_ID, 1 + len(pdu), STREAM_UNIT_ID) + pdu
    )


def float_words(value: float) -> tuple[int, int]:
    high, low = struct.unpack(">HH", struct.pack(">f", value))
    return high, low


def uint32_words(value: int) -> tuple[int, int]:
    return value >> 16, value & 0xFFFF


class FakeT7(FakeModbusServer):
    """A T7-Pro, or a T7 with `pro` False.  `error_code` is what
    LAST_ERR_DETAIL holds after an exception reply."""

    def __init__(self, *, pro: bool = True, serial: int = SERIAL) -> None:
        super().__init__()
        self.error_code = 0
        self.serial = serial
        # Internal flash, by byte address; the rest is erased.
        self.flash: dict[int, int] = {}
        # The packets the stream sends when enabled, in order.
        self.stream_packets: list[bytes] = []
        self._stream_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._stream_listener.bind((LOOPBACK, 0))
        self._stream_listener.listen()
        self._stream_listener.settimeout(POLL_S)
        self.stream_port: int = self._stream_listener.getsockname()[1]
        # The stream's data connection, once accepted.
        self.stream_connection: socket.socket | None = None
        self._stream_connected = threading.Event()
        for address, words in (
            (PRODUCT_ID, float_words(7.0)),
            (HARDWARE_VERSION, float_words(1.35)),
            (FIRMWARE_VERSION, float_words(1.0299)),
            (HARDWARE_INSTALLED, uint32_words(PRO_INSTALLED if pro else 0)),
            (SERIAL_NUMBER, uint32_words(serial)),
            (TEST, uint32_words(0x00112233)),
        ):
            self.set_words(address, words)
        # Every channel at +-10 V and single-ended, as the device starts.
        for channel in range(AIN_CHANNELS):
            self.set_words(AIN_RANGE + 2 * channel, float_words(10.0))
            self.set_words(AIN_NEGATIVE_CH + channel, (SINGLE_ENDED,))
        # The rate STREAM_SCANRATE_HZ holds once a stream is enabled; None:
        # the rate written.
        self.scan_rate_hz: float | None = None

    def __enter__(self) -> Self:
        self._start(self._accept_stream)
        return super().__enter__()

    def __exit__(self, *args: object) -> None:
        super().__exit__(*args)
        if self.stream_connection is not None:
            self.stream_connection.close()
        self._stream_listener.close()

    def _accept_stream(self) -> None:
        while not self._stop.is_set():
            try:
                connection, _ = self._stream_listener.accept()
            except TimeoutError:
                continue
            if self.stream_connection is not None:
                self.stream_connection.close()
            self.stream_connection = connection
            self._stream_connected.set()

    def calibrate(self) -> None:
        """Puts the T7-Pro's calibration block in flash."""
        data = bytes.fromhex(CALIBRATION_HEX)
        self.flash.update(
            {CALIBRATION_ADDRESS + n: byte for n, byte in enumerate(data)}
        )

    @property
    def streaming(self) -> bool:
        return bool(self.words.get(STREAM_ENABLE + 1, 0))

    def set_words(self, address: int, words: tuple[int, ...]) -> None:
        for n, word in enumerate(words):
            self.words[address + n] = word

    def reply(self, request: bytes) -> bytes:
        """A read of INTERNAL_FLASH_READ reads flash from the pointer,
        which it leaves where it was."""
        function, address, count = struct.unpack_from(">BHH", request, HEADER.size)
        if function == READ and address == INTERNAL_FLASH_READ:
            high, low = (
                self.words.get(INTERNAL_FLASH_READ_POINTER + n, 0) for n in (0, 1)
            )
            pointer = high << 16 | low
            data = bytes(self.flash.get(pointer + n, ERASED) for n in range(2 * count))
            self.set_words(address, struct.unpack(f">{count}H", data))
        if function == WRITE and address == STREAM_ENABLE:
            (enable,) = struct.unpack_from(">I", request, HEADER.size + 6)
            if not enable and not self.streaming:
                self.words[LAST_ERR_DETAIL] = STREAM_NOT_RUNNING
                transaction, _, _, unit = HEADER.unpack_from(request)
                answer = struct.pack(">BB", function | 0x80, ILLEGAL_DATA_VALUE)
                return HEADER.pack(transaction, 0, 1 + len(answer), unit) + answer
            reply = super().reply(request)
            if enable:
                if self.scan_rate_hz is not None:
                    self.set_words(STREAM_SCANRATE_HZ, float_words(self.scan_rate_hz))
                self._send_stream()
            return reply
        return super().reply(request)

    def _send_stream(self) -> None:
        """Sends the stream's packets on its data connection."""
        assert self._stream_connected.wait(STREAM_CONNECT_WAIT_S)
        # The next stream has a connection of its own to wait for.
        self._stream_connected.clear()
        assert self.stream_connection is not None
        for packet in self.stream_packets:
            self.stream_connection.sendall(packet)

    def excepted(self, address: int, code: int) -> None:
        self.words[LAST_ERR_DETAIL] = self.error_code


class FakeDiscovery:
    """Answers a broadcast for SERIAL_NUMBER as a T7 does, from a UDP port
    on the loopback interface, after `junk` datagrams that are not an
    answer.  Use as a context manager."""

    def __init__(self, *, serial: int = SERIAL, junk: int = 0) -> None:
        self.serial = serial
        self.junk = junk
        # Every request received.
        self.requests: list[bytes] = []
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.bind((LOOPBACK, 0))
        self._socket.settimeout(POLL_S)
        self.port: int = self._socket.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._stop.set()
        self._thread.join()
        self._socket.close()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                request, sender = self._socket.recvfrom(DATAGRAM_BYTES)
            except TimeoutError:
                continue
            self.requests.append(request)
            transaction, _, _, unit = HEADER.unpack_from(request)
            for _ in range(self.junk):
                self._socket.sendto(b"junk", sender)
            answer = struct.pack(">BBHH", 3, 4, *uint32_words(self.serial))
            self._socket.sendto(
                HEADER.pack(transaction, 0, 1 + len(answer), unit) + answer, sender
            )
