"""Tests for labjack_t7_stream: packets and their scans."""

import struct

import pytest

from ee_instruments import modbus_tcp
from ee_instruments.labjack_t7_stream import (
    AUTO_RECOVERY_ACTIVE,
    AUTO_RECOVERY_END,
    AUTO_RECOVERY_END_OVERFLOW,
    BUFFER_FULL,
    BURST_COMPLETE,
    SCAN_OVERLAP,
    SEPARATOR,
    Packet,
    PacketLost,
    RawScan,
    ScanDecoder,
    ScanOverlap,
    SkippedScans,
    StreamError,
    StreamOverflow,
    parse_packet,
)


def packet(
    transaction: int,
    samples: list[int],
    *,
    status: int = 0,
    additional: int = 0,
    backlog: int = 0,
) -> Packet:
    return Packet(transaction, backlog, status, additional, tuple(samples))


def numbers(scans: list[RawScan]) -> list[int]:
    return [scan.number for scan in scans]


def test_a_packet_parses_as_the_t7_sends_it() -> None:
    # A packet from a T7-Pro: transaction 34, status 2941, 2389 scans
    # skipped, after the MBAP header.
    pdu = bytes.fromhex("4c 10 00 0000 0b7d 0955 8dcd 82f7")
    assert parse_packet(pdu, 34) == Packet(34, 0, 2941, 2389, (0x8DCD, 0x82F7))


@pytest.mark.parametrize(
    "pdu",
    [
        "03 10 00 0000 0000 0000",
        "4c 11 00 0000 0000 0000",
        "4c 10",
        "4c 10 00 0000 0000 0000 01",
    ],
)
def test_what_is_not_a_stream_packet_is_refused(pdu: str) -> None:
    with pytest.raises(modbus_tcp.ProtocolError):
        parse_packet(bytes.fromhex(pdu), 0)


def test_scans_are_numbered_and_may_span_packets() -> None:
    decoder = ScanDecoder(3)
    decoder.feed(packet(0, [1, 2, 3, 4]))
    assert decoder.take() == [RawScan(0, (1, 2, 3))]
    decoder.feed(packet(1, [5, 6, 7, 8, 9]))
    assert decoder.take() == [RawScan(1, (4, 5, 6)), RawScan(2, (7, 8, 9))]
    assert decoder.take() == []


def test_transaction_ids_wrap() -> None:
    decoder = ScanDecoder(1)
    decoder.feed(packet(0xFFFF, [1]))
    decoder.feed(packet(0, [2]))
    assert numbers(decoder.take()) == [0, 1]


def test_a_gap_in_transaction_ids_raises_packet_lost_and_ends() -> None:
    decoder = ScanDecoder(1)
    decoder.feed(packet(5, [1]))
    decoder.feed(packet(7, [2]))
    assert numbers(decoder.take()) == [0]
    with pytest.raises(PacketLost, match="packet 7 came, not 6"):
        decoder.take()
    assert decoder.done


def test_auto_recovery_is_logged_once_and_its_samples_kept(
    caplog: pytest.LogCaptureFixture,
) -> None:
    decoder = ScanDecoder(2)
    for transaction in range(3):
        decoder.feed(
            packet(transaction, [1, 2], status=AUTO_RECOVERY_ACTIVE, backlog=100)
        )
    assert numbers(decoder.take()) == [0, 1, 2]
    assert caplog.text.count("auto-recovery active") == 1


def test_skipped_scans_are_raised_at_the_separator_and_counted() -> None:
    decoder = ScanDecoder(2)
    decoder.feed(packet(0, [1, 2, 3]))
    decoder.feed(
        packet(
            1,
            [4, SEPARATOR, SEPARATOR, 7, 8],
            status=AUTO_RECOVERY_END,
            additional=2389,
        )
    )
    assert decoder.take() == [RawScan(0, (1, 2)), RawScan(1, (3, 4))]
    with pytest.raises(SkippedScans) as raised:
        decoder.take()
    assert (raised.value.count, raised.value.next_scan) == (2389, 2391)
    assert decoder.take() == [RawScan(2391, (7, 8))]
    decoder.feed(packet(2, [9, 10]))
    assert numbers(decoder.take()) == [2392]


def test_a_separator_out_of_scan_alignment_is_not_found() -> None:
    decoder = ScanDecoder(2)
    decoder.feed(packet(0, [1, SEPARATOR]))
    decoder.feed(packet(1, [SEPARATOR, 4], status=AUTO_RECOVERY_END, additional=1))
    assert numbers(decoder.take()) == [0]
    with pytest.raises(StreamError, match="no separator"):
        decoder.take()


def test_auto_recovery_end_without_a_separator_ends_the_stream() -> None:
    decoder = ScanDecoder(2)
    decoder.feed(packet(0, [1, 2], status=AUTO_RECOVERY_END, additional=5))
    with pytest.raises(StreamError, match="no separator"):
        decoder.take()
    assert decoder.done


def test_a_scan_overlap_is_raised_before_the_packets_scans() -> None:
    decoder = ScanDecoder(1)
    decoder.feed(packet(0, [1]))
    decoder.feed(packet(1, [2], status=SCAN_OVERLAP))
    assert numbers(decoder.take()) == [0]
    with pytest.raises(ScanOverlap):
        decoder.take()
    assert numbers(decoder.take()) == [1]
    assert not decoder.ended


@pytest.mark.parametrize("status", [AUTO_RECOVERY_END_OVERFLOW, BUFFER_FULL])
def test_an_overflow_raises_and_ends_the_stream(status: int) -> None:
    decoder = ScanDecoder(1)
    decoder.feed(packet(0, [1]))
    decoder.feed(packet(1, [2], status=status))
    assert numbers(decoder.take()) == [0]
    with pytest.raises(StreamOverflow, match=f"status {status}"):
        decoder.take()
    assert decoder.done


def test_a_burst_ends_with_its_data_and_drops_the_padding(
    caplog: pytest.LogCaptureFixture,
) -> None:
    decoder = ScanDecoder(2)
    decoder.feed(
        packet(
            0, [1, 2, 3, 4, SEPARATOR, SEPARATOR], status=BURST_COMPLETE, additional=4
        )
    )
    assert decoder.take() == [RawScan(0, (1, 2)), RawScan(1, (3, 4))]
    assert decoder.done
    decoder.feed(packet(1, [5, 6]))
    assert decoder.take() == []
    assert "after the stream ended" in caplog.text


def test_an_unknown_status_ends_the_stream() -> None:
    decoder = ScanDecoder(1)
    decoder.feed(packet(0, [1], status=2605))
    with pytest.raises(StreamError, match="status 2605"):
        decoder.take()


def test_the_sample_codec_is_big_endian() -> None:
    pdu = bytes.fromhex("4c 10 00 0000 0000 0000") + struct.pack(">H", 0x1234)
    assert parse_packet(pdu, 0).samples == (0x1234,)
