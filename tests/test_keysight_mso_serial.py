from pathlib import Path

import pytest

from ee_instruments.keysight_mso_serial import main, packets

DATA = Path(__file__).parent / "keysight_mso_serial"


def row(rx: str = "", tx: str = "", time: str = "1.0ms") -> dict[str, str]:
    return {"Time": time, "Rx": rx, "Tx": tx}


def test_one_direction_is_one_packet() -> None:
    assert list(packets([row(rx="00"), row(rx="08")])) == ["RX: 00 08"]


def test_direction_change_ends_packet() -> None:
    rows = [row(rx="00"), row(tx="CD"), row(tx="98"), row(rx="01")]
    assert list(packets(rows)) == ["RX: 00", "TX: CD 98", "RX: 01"]


def test_empty_row_ends_packet() -> None:
    rows = [row(rx="00"), row(), row(rx="01")]
    assert list(packets(rows)) == ["RX: 00", "RX: 01"]


def test_both_ends_packet_and_prints_alone() -> None:
    rows = [row(tx="CD"), row(rx="AA", tx="BB", time="-2.0ms"), row(tx="00")]
    assert list(packets(rows)) == [
        "TX: CD",
        "BOTH at -2.0ms: Rx=AA, Tx=BB",
        "TX: 00",
    ]


def test_both_without_time() -> None:
    assert list(packets([{"Rx": "AA", "Tx": "BB"}])) == ["BOTH at N/A: Rx=AA, Tx=BB"]


def test_missing_and_blank_cells() -> None:
    rows: list[dict[str, str | None]] = [{"Rx": " 00 "}, {"Tx": None}, {}]
    assert list(packets(rows)) == ["RX: 00"]


def test_no_rows() -> None:
    assert list(packets([])) == []


def test_capture(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(DATA / "scope_0.csv")]) == 0
    assert capsys.readouterr().out == (DATA / "scope_0.txt").read_text()
