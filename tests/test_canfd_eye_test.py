import argparse

import pytest

from ee_instruments.canfd_eye_test import parse_rate, parse_window, rate_label


@pytest.mark.parametrize(
    ("text", "bps"),
    [
        ("500k", 500_000),
        ("1M", 1_000_000),
        ("2.5m", 2_500_000),
        ("2000000", 2_000_000),
        (" 5Mbps ", 5_000_000),
        (".5M", 500_000),
        ("5.k", 5_000),
    ],
)
def test_parse_rate(text: str, bps: int) -> None:
    assert parse_rate(text) == bps


@pytest.mark.parametrize("text", ["", "fast", "1G", "-1M", "1.2.3", "."])
def test_parse_rate_rejects(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        parse_rate(text)


def test_parse_window() -> None:
    assert parse_window("820-900ns") == pytest.approx((820e-9, 900e-9))


@pytest.mark.parametrize("text", ["900-820", "0-10", "820", "a-b", "1.2.3-5", ".-5"])
def test_parse_window_rejects(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        parse_window(text)


@pytest.mark.parametrize(
    ("bps", "label"),
    [(500_000, "500k"), (1_000_000, "1M"), (2_500_000, "2.5M")],
)
def test_rate_label(bps: int, label: str) -> None:
    assert rate_label(bps) == label
