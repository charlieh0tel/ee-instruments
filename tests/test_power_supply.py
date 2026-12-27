"""PowerSupply and its verbs, on supplies of one channel and of several."""

import argparse
from typing import Self

import pytest

from ee_instruments import power_supply_cli
from ee_instruments.power_supply import Limits, Measurement, PowerSupply, Range

RANGE = Range(voltage_v=(0.0, 30.0), current_a=(0.0, 5.0))
LIMITS = Limits(voltage_v=5.0, current_a=0.5)


class Single(PowerSupply):
    """Keeps what it is told, by channel."""

    RANGES = {"CH1": RANGE}

    def __init__(self) -> None:
        self.programmed: dict[str, Limits] = {}
        # By channel; None is every channel's.
        self.switched: dict[str | None, bool] = {}

    def open(self) -> Self:
        return self

    def close(self) -> None:
        pass

    def _set_limits(self, limits: Limits, *, channel: str) -> None:
        self.programmed[channel] = limits

    def _limits(self, *, channel: str) -> Limits:
        return self.programmed[channel]

    def _measure(self, *, channel: str) -> Measurement:
        return Measurement(voltage_v=self.programmed[channel].voltage_v, current_a=0.25)

    def _set_output(self, on: bool, *, channel: str | None) -> None:
        self.switched[channel] = on

    def _output(self, *, channel: str | None) -> bool:
        return self.switched[channel]


class Dual(Single):
    """Two channels, each with its switch."""

    RANGES = {"CH1": RANGE, "CH2": RANGE}


class Joined(Dual):
    """Two channels and one switch."""

    SWITCHED_TOGETHER = True


def run(supply: PowerSupply, *argv: str) -> None:
    parser = argparse.ArgumentParser()
    power_supply_cli.add_verbs(parser.add_subparsers(required=True), type(supply))
    args = parser.parse_args(argv)
    args.act(supply, args)


def test_a_supply_of_one_channel_needs_none_named() -> None:
    supply = Single()
    supply.set_limits(LIMITS)
    supply.set_output(True)
    assert supply.limits() == supply.limits(channel="CH1") == LIMITS
    assert supply.measure().voltage_v == LIMITS.voltage_v
    assert supply.output() is supply.output(channel="CH1") is True


def test_a_supply_of_several_acts_on_the_one_named() -> None:
    supply = Dual()
    supply.set_limits(LIMITS, channel="CH2")
    supply.set_output(True, channel="CH2")
    assert supply.programmed == {"CH2": LIMITS}
    assert supply.switched == {"CH2": True}


def test_a_supply_of_several_has_no_default() -> None:
    supply = Dual()
    with pytest.raises(ValueError, match="name a channel: one of CH1, CH2"):
        supply.set_limits(LIMITS)
    with pytest.raises(ValueError, match="name a channel"):
        supply.limits()
    with pytest.raises(ValueError, match="name a channel"):
        supply.measure()
    with pytest.raises(ValueError, match="name a channel"):
        supply.set_output(True)
    with pytest.raises(ValueError, match="name a channel"):
        supply.output()
    assert not supply.programmed and not supply.switched


def test_a_channel_the_supply_lacks_is_refused() -> None:
    with pytest.raises(ValueError, match="channel CH2: not one of CH1"):
        Single().set_output(True, channel="CH2")


def test_channels_that_switch_together_take_no_name() -> None:
    supply = Joined()
    supply.set_output(True)
    assert supply.output()
    assert supply.switched == {None: True}
    with pytest.raises(ValueError, match="switch together"):
        supply.set_output(False, channel="CH1")
    with pytest.raises(ValueError, match="switch together"):
        supply.output(channel="CH1")
    assert supply.switched == {None: True}


@pytest.mark.parametrize(
    ("voltage_v", "current_a", "name"),
    [
        (30.1, 1.0, "voltage"),
        (-0.1, 1.0, "voltage"),
        (float("nan"), 1.0, "voltage"),
        (5.0, 5.1, "current"),
        (5.0, -0.1, "current"),
    ],
)
def test_limits_out_of_range_are_not_sent(
    voltage_v: float, current_a: float, name: str
) -> None:
    supply = Single()
    with pytest.raises(ValueError, match=f"CH1: {name}"):
        supply.set_limits(Limits(voltage_v=voltage_v, current_a=current_a))
    assert not supply.programmed


def test_verbs_of_one_channel(capsys: pytest.CaptureFixture[str]) -> None:
    supply = Single()
    run(supply, "set", "--voltage", "5", "--current", "500m")
    run(supply, "output", "on")
    run(supply, "measure")
    run(supply, "status")
    assert capsys.readouterr().out.splitlines() == [
        "5 0.25",
        "ch1: set 5 V, 0.5 A; measured 5 V, 0.25 A; output on",
    ]
    with pytest.raises(SystemExit):
        run(supply, "measure", "--channel", "ch1")


def test_verbs_of_several_channels_require_one() -> None:
    supply = Dual()
    run(supply, "output", "on", "--channel", "ch2")
    assert supply.switched == {"CH2": True}
    for argv in (["output", "off"], ["measure"], ["measure", "--channel", "ch3"]):
        with pytest.raises(SystemExit):
            run(supply, *argv)


def test_verbs_of_channels_that_switch_together(
    capsys: pytest.CaptureFixture[str],
) -> None:
    supply = Joined()
    for channel in ("ch1", "ch2"):
        run(supply, "set", "--channel", channel, "--voltage", "5", "--current", "1")
    run(supply, "output", "off")
    run(supply, "status")
    assert capsys.readouterr().out.splitlines() == [
        "output: off",
        "ch1: set 5 V, 1 A; measured 5 V, 0.25 A",
        "ch2: set 5 V, 1 A; measured 5 V, 0.25 A",
    ]
    with pytest.raises(SystemExit):
        run(supply, "output", "on", "--channel", "ch1")
