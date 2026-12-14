"""Tests for canfd, what the CAN FD tools share."""

import argparse

import pytest

from ee_instruments.canfd import (
    IMPEDANCES,
    POLARITIES,
    add_input_arguments,
    dominant_sign,
)


def test_dominant_is_positive_for_h_l_and_negative_for_l_h() -> None:
    assert [dominant_sign(p) for p in POLARITIES] == [-1, 1]


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser()
    add_input_arguments(ap)
    return ap


def test_input_arguments_default_to_channel_1_at_50_ohms_through_10_to_1() -> None:
    args = parser().parse_args([])
    assert (args.channel, IMPEDANCES[args.impedance], args.probe) == (
        1,
        IMPEDANCES["50"],
        10.0,
    )


@pytest.mark.parametrize("channel", ["0", "5"])
def test_input_arguments_refuse_a_channel_the_scope_lacks(channel: str) -> None:
    with pytest.raises(SystemExit):
        parser().parse_args(["--channel", channel])
