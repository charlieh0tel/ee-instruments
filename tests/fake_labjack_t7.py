"""A fake LabJack T7-Pro on the loopback interface, for tests: Modbus TCP
from a register file holding a T7-Pro's identity, `LAST_ERR_DETAIL` set
with each exception reply, and a UDP discovery responder.

Addresses and values are written out here, not taken from
labjack_t7_registers, so that its table is checked against another
reading.
"""

import socket
import struct
import threading
from typing import Self

from fake_modbus import HEADER, LOOPBACK, POLL_S, READ, FakeModbusServer

SERIAL = 470035215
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
INTERNAL_FLASH_READ = 61812
# What erased flash reads.
ERASED = 0xFF
# What a T7-Pro's HARDWARE_INSTALLED holds: the high-resolution ADC, WiFi,
# the RTC and the SD card.
PRO_INSTALLED = 0xF
# The bytes a datagram holds at most.
DATAGRAM_BYTES = 1500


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
        for address, words in (
            (PRODUCT_ID, float_words(7.0)),
            (HARDWARE_VERSION, float_words(1.35)),
            (FIRMWARE_VERSION, float_words(1.0299)),
            (HARDWARE_INSTALLED, uint32_words(PRO_INSTALLED if pro else 0)),
            (SERIAL_NUMBER, uint32_words(serial)),
            (TEST, uint32_words(0x00112233)),
        ):
            self.set_words(address, words)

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
        return super().reply(request)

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
