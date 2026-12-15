"""The LabJack T7's stream data: its spontaneous packets, and the scans
they carry, numbered from 0.

Source: https://support.labjack.com/docs/3-2-4-low-level-stream-t-series-datasheet
(the packet, the status codes, the separator scan), and what a T7-Pro
sent (docs/testing/labjack_t7.md).

A packet is a Modbus TCP frame of function 76, sent unasked to port 702,
with protocol ID 1 and unit ID 0 in its MBAP header (as a T7-Pro sent
them; the datasheet gives the unit ID as 1 and no protocol ID); after the
header, the function, 16, a reserved byte, the backlog,
the status, additional status information, then big-endian 16-bit
samples, at most `MAX_SAMPLES_PER_PACKET`.  The samples run on from
packet to packet, a scan of one per channel; a scan may span two packets.
Each packet's transaction ID is one more than the last's.

The status decides what the packet means:

- 0: samples.
- 2940, auto-recovery active: the device's buffer filled and it is
  sending what it holds while it counts the scans it cannot keep.  The
  samples are good; it is logged.
- 2941, auto-recovery end: additional is the number of scans skipped.  A
  scan of all 0xFFFF in the packet separates the old data from the new.
  The scans before it are taken, then `SkippedScans` is raised, and the
  scan after the separator is numbered past the skipped ones; the
  separator is no scan.
- 2942: `ScanOverlap`, a scan started before the last one ended; the
  packet's samples are kept after it.
- 2943, auto-recovery end overflow, and 2945, buffer full: the stream has
  stopped, or the skipped count is lost: `StreamOverflow`, and the stream
  ends.
- 2944, burst complete: additional is the number of samples that are
  data, the rest padding; the stream ends.

A transaction ID other than the next raises `PacketLost`, and the stream
ends, since how many scans went with the packet is not known.
"""

import logging
import struct
from collections import deque
from dataclasses import dataclass

from ee_instruments import modbus_tcp
from ee_instruments.scpi import InstrumentError

logger = logging.getLogger(__name__)

STREAM_PORT = 702
# The MBAP protocol ID a stream packet carries: 1, not Modbus's 0.
PROTOCOL_ID = 1
FUNCTION = 76
# The byte after the function, always this.
FUNCTION_DATA = 16
# A packet's PDU header: function, FUNCTION_DATA, reserved, backlog,
# status, additional status information.
PDU_HEADER = struct.Struct(">BBBHHH")
SAMPLE = struct.Struct(">H")
MAX_SAMPLES_PER_PACKET = 512
# The value of every sample of the separator scan.
SEPARATOR = 0xFFFF
# Statuses.
OK = 0
AUTO_RECOVERY_ACTIVE = 2940
AUTO_RECOVERY_END = 2941
SCAN_OVERLAP = 2942
AUTO_RECOVERY_END_OVERFLOW = 2943
BURST_COMPLETE = 2944
BUFFER_FULL = 2945


@dataclass(frozen=True)
class Packet:
    """A stream packet: its transaction ID, backlog, status, additional
    status information, and samples."""

    transaction: int
    backlog: int
    status: int
    additional: int
    samples: tuple[int, ...]


@dataclass(frozen=True)
class RawScan:
    """A scan's number and its samples, one a channel, as the device
    sent them."""

    number: int
    samples: tuple[int, ...]


class StreamError(InstrumentError):
    """The stream reported a fault, or its packets were not as they
    should be."""

    def __init__(self, message: str) -> None:
        super().__init__("stream", [message])


class SkippedScans(StreamError):
    """The device skipped `count` scans; the next scan read is
    `next_scan`."""

    def __init__(self, count: int, next_scan: int) -> None:
        super().__init__(f"{count} scans skipped; the next is scan {next_scan}")
        self.count = count
        self.next_scan = next_scan


class ScanOverlap(StreamError):
    """A scan started before the last one ended (status 2942)."""


class StreamOverflow(StreamError):
    """The stream stopped, or lost count of the scans it skipped (status
    2943 or 2945)."""


class PacketLost(StreamError):
    """A packet's transaction ID was not the one after the last."""


def parse_packet(pdu: bytes, transaction: int) -> Packet:
    """The packet whose PDU, after its MBAP header, is `pdu`.  Raises
    modbus_tcp.ProtocolError for a PDU that is not a stream packet's."""
    if len(pdu) < PDU_HEADER.size or (len(pdu) - PDU_HEADER.size) % SAMPLE.size:
        raise modbus_tcp.ProtocolError(f"a stream packet of {len(pdu)} bytes")
    function, data, _, backlog, status, additional = PDU_HEADER.unpack_from(pdu)
    if (function, data) != (FUNCTION, FUNCTION_DATA):
        raise modbus_tcp.ProtocolError(
            f"function {function} ({data}), not a stream packet's"
        )
    count = (len(pdu) - PDU_HEADER.size) // SAMPLE.size
    samples = struct.unpack_from(f">{count}H", pdu, PDU_HEADER.size)
    return Packet(transaction, backlog, status, additional, samples)


class ScanDecoder:
    """The scans of a stream of `channels` channels, from its packets in
    order.  `feed()` each packet; `take()` returns the scans since, and
    raises, in its place among them, what the packets reported."""

    def __init__(self, channels: int) -> None:
        self.channels = channels
        # Scans decoded and errors met, in order, not yet taken.
        self._pending: deque[RawScan | StreamError] = deque()
        # The samples of a scan begun in one packet, to end in the next.
        self._carry: list[int] = []
        self._next_scan = 0
        self._last_transaction: int | None = None
        self._recovering = False
        # The stream has ended: no more packets are taken.
        self.ended = False

    @property
    def done(self) -> bool:
        """The stream has ended and everything decoded has been taken."""
        return self.ended and not self._pending

    def take(self) -> list[RawScan]:
        """The scans decoded and not yet taken, up to the first error
        among them; with that error first, it is raised."""
        scans: list[RawScan] = []
        while self._pending:
            head = self._pending[0]
            if isinstance(head, StreamError):
                if scans:
                    break
                self._pending.popleft()
                raise head
            scans.append(head)
            self._pending.popleft()
        return scans

    def feed(self, packet: Packet) -> None:
        """Decodes `packet`."""
        if self.ended:
            logger.warning(
                "stream: dropped packet %d, after the stream ended", packet.transaction
            )
            return
        expected = (
            None
            if self._last_transaction is None
            else (self._last_transaction + 1) % modbus_tcp.TRANSACTION_LIMIT
        )
        self._last_transaction = packet.transaction
        if expected is not None and packet.transaction != expected:
            self._end(PacketLost(f"packet {packet.transaction} came, not {expected}"))
            return
        status = packet.status
        if status == AUTO_RECOVERY_ACTIVE:
            if not self._recovering:
                logger.warning(
                    "stream: auto-recovery active, %d samples backlogged",
                    packet.backlog,
                )
            self._recovering = True
        else:
            self._recovering = False
        if status in (OK, AUTO_RECOVERY_ACTIVE):
            self._scans(packet.samples)
        elif status == AUTO_RECOVERY_END:
            self._recovered(packet)
        elif status == SCAN_OVERLAP:
            self._pending.append(
                ScanOverlap(f"scan overlap before scan {self._next_scan}")
            )
            self._scans(packet.samples)
        elif status == BURST_COMPLETE:
            self._scans(packet.samples[: packet.additional])
            self.ended = True
        elif status in (AUTO_RECOVERY_END_OVERFLOW, BUFFER_FULL):
            self._end(
                StreamOverflow(
                    f"status {status} after scan {self._next_scan - 1}; the stream"
                    " stopped"
                )
            )
        else:
            self._end(StreamError(f"status {status}, not a stream status"))

    def _end(self, error: StreamError) -> None:
        self._pending.append(error)
        self.ended = True

    def _completed(self, samples: tuple[int, ...]) -> list[tuple[int, ...]]:
        """The scans `samples` completes, after any begun before."""
        run = [*self._carry, *samples]
        whole = len(run) - len(run) % self.channels
        self._carry = run[whole:]
        return [
            tuple(run[at : at + self.channels]) for at in range(0, whole, self.channels)
        ]

    def _number(self, scans: list[tuple[int, ...]]) -> None:
        for scan in scans:
            self._pending.append(RawScan(self._next_scan, scan))
            self._next_scan += 1

    def _scans(self, samples: tuple[int, ...]) -> None:
        self._number(self._completed(samples))

    def _recovered(self, packet: Packet) -> None:
        scans = self._completed(packet.samples)
        separator = (SEPARATOR,) * self.channels
        if separator not in scans:
            self._end(
                StreamError(
                    f"auto-recovery ended, {packet.additional} scans skipped, with"
                    " no separator scan"
                )
            )
            return
        at = scans.index(separator)
        self._number(scans[:at])
        self._next_scan += packet.additional
        self._pending.append(SkippedScans(packet.additional, self._next_scan))
        self._number(scans[at + 1 :])
