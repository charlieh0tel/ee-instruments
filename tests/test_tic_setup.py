import argparse
import logging
from collections.abc import Callable
from typing import Any

import pytest
import pyvisa
from fake_scpi import FACTORY_TIMEBASE, FakeResource, like_a_counter

from ee_instruments import tic_setup
from ee_instruments.keysight_mso import Edge

# A fast edge and a slow one: 3.2 ns and 20.8 ns 10-90%.
FAST = Edge(top=2.59, base=-0.02, rise_s=3.2e-9)
SLOW = Edge(top=2.79, base=0.08, rise_s=20.8e-9)
MIDPOINT = 0.5
NS = 1e-9
IMPEDANCE = ["--impedance", "1e6,1e6"]


def test_the_midpoint_level() -> None:
    assert FAST.level(MIDPOINT) == pytest.approx(1.285)
    assert SLOW.level(MIDPOINT) == pytest.approx(1.435)


def test_a_threshold_below_the_midpoint_is_crossed_early() -> None:
    assert tic_setup.lead_s(FAST, 1.0, MIDPOINT) == pytest.approx(
        0.437 * NS, abs=0.01 * NS
    )
    assert tic_setup.lead_s(SLOW, 1.0, MIDPOINT) == pytest.approx(
        4.17 * NS, abs=0.01 * NS
    )
    assert tic_setup.lead_s(FAST, FAST.level(MIDPOINT), MIDPOINT) == 0


def test_a_threshold_above_the_midpoint_is_crossed_late() -> None:
    assert tic_setup.lead_s(SLOW, 2.0, MIDPOINT) < 0


def test_a_slow_channel_2_edge_makes_a_fixed_level_read_short() -> None:
    error = tic_setup.ti_error_s({1: FAST, 2: SLOW}, 1.0, MIDPOINT)
    assert error == pytest.approx(-3.73 * NS, abs=0.01 * NS)


def test_report() -> None:
    lines = tic_setup.report({1: FAST, 2: SLOW}, {1: 1, 2: 3}, MIDPOINT)
    assert len(lines) == 4
    assert "1.285" in lines[1]
    assert "CH2      CH3" in lines[2]
    assert "1.435" in lines[2]
    assert "reads -3.7" in lines[3]


def test_impedances_are_one_per_channel() -> None:
    assert tic_setup.parse_impedances("50,1e6") == {1: 50.0, 2: 1e6}
    with pytest.raises(argparse.ArgumentTypeError, match="one per channel"):
        tic_setup.parse_impedances("50")


def test_impedances_are_ones_the_counters_have() -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="not one of 50, 1e"):
        tic_setup.parse_impedances("50,75")


def test_scope_channels_are_one_per_channel_and_on_the_scope() -> None:
    assert tic_setup.parse_scope_channels("1,3") == {1: 1, 2: 3}
    for text in ("1", "0,1", "1,5", "a,b"):
        with pytest.raises(argparse.ArgumentTypeError):
            tic_setup.parse_scope_channels(text)


def test_report_on_one_channel_has_no_time_interval() -> None:
    lines = tic_setup.report({2: SLOW}, {1: 1, 2: 3}, MIDPOINT)
    assert len(lines) == 2
    assert "CH2      CH3" in lines[1]


def test_levels_are_one_per_channel() -> None:
    assert tic_setup.parse_levels("1.25,1.5") == {1: 1.25, 2: 1.5}
    assert tic_setup.parse_levels("-5.125,5.125") == {1: -5.125, 2: 5.125}
    for text in ("1.25", "1,2,3", "a,b", "1,5.2", "-5.2,1"):
        with pytest.raises(argparse.ArgumentTypeError):
            tic_setup.parse_levels(text)


@pytest.mark.parametrize("text", ["0", "1", "-0.5", "half"])
def test_fraction_is_inside_the_edge(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        tic_setup.parse_fraction(text)


def test_every_model_has_a_driver() -> None:
    assert sorted(tic_setup.COUNTERS) == ["53132A", "53230A"]


class Bench:
    """A resource manager opening fake resources by name."""

    def __init__(self, resources: dict[str, FakeResource]) -> None:
        self.resources = resources

    def open_resource(self, resource_name: str, **kwargs: Any) -> object:
        return self.resources[resource_name]


def fake_counter(echo: Callable[[str, str], str] = like_a_counter) -> FakeResource:
    resource = FakeResource(idn="Agilent Technologies,53230A,0,1", echo=echo)
    resource.answers["CONF?"] = '"TINT (@1),(@2)"'
    resource.answers["READ?"] = "+1.0E-006"
    resource.answers.update(FACTORY_TIMEBASE)
    return resource


def fake_scope(scope_channels: tuple[int, ...] = (1, 2)) -> FakeResource:
    resource = FakeResource()
    resource.answers[":MEAS:DEF? THR"] = "THR,PERC,+90.0,+50.0,+10.0"
    for c, edge in zip(scope_channels, (FAST, SLOW), strict=True):
        resource.answers[f":MEAS:vtop? CHAN{c}"] = str(edge.top)
        resource.answers[f":MEAS:vbase? CHAN{c}"] = str(edge.base)
        resource.answers[f":MEAS:risetime? CHAN{c}"] = str(edge.rise_s)
    return resource


def run(
    monkeypatch: pytest.MonkeyPatch, resources: dict[str, FakeResource], argv: list[str]
) -> int:
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: Bench(resources))
    return tic_setup.main(argv)


def test_main_sets_given_levels_and_reads(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    counter = fake_counter()
    argv = ["--levels", "1.25,1.5", "--counter", "counter", "--readings", "2"]
    argv += IMPEDANCE
    assert run(monkeypatch, {"counter": counter}, argv) == 0
    assert "INP1:LEV 1.25" in counter.written
    assert "INP2:LEV 1.5" in counter.written
    out = capsys.readouterr().out
    assert "verified" not in out
    assert out.count("TI 1.000000000000e-06 s") == 2
    # Each channel read back, after the settings and before the readings.
    for query in ("INP1:LEV?", "INP2:LEV?"):
        sent, read = counter.written.index("INP2:LEV 1.5"), counter.written.index(query)
        assert sent < read < counter.written.index("READ?")


def test_main_takes_levels_from_the_scope(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    counter = fake_counter()
    argv = ["--scope", "scope", "--counter", "counter", *IMPEDANCE]
    assert run(monkeypatch, {"scope": fake_scope(), "counter": counter}, argv) == 0
    assert "INP1:LEV 1.285" in counter.written
    assert "INP2:LEV 1.435" in counter.written
    assert "reads -3.7" in capsys.readouterr().out


def test_dry_run_leaves_the_counter(monkeypatch: pytest.MonkeyPatch) -> None:
    argv = ["--scope", "scope", "--counter", "counter", "--dry-run", *IMPEDANCE]
    assert run(monkeypatch, {"scope": fake_scope()}, argv) == 0


def test_main_logs_info_to_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    configured: dict[str, object] = {}
    monkeypatch.setattr(logging, "basicConfig", configured.update)
    argv = ["--scope", "scope", "--counter", "counter", "--dry-run", *IMPEDANCE]
    assert run(monkeypatch, {"scope": fake_scope()}, argv) == 0
    assert configured["level"] == logging.INFO
    assert "stream" not in configured


def test_main_sets_each_channels_impedance(monkeypatch: pytest.MonkeyPatch) -> None:
    counter = fake_counter()
    argv = ["--levels", "1.25,1.5", "--counter", "counter", "--impedance", "50,1e6"]
    assert run(monkeypatch, {"counter": counter}, argv) == 0
    assert "INP1:IMP 50.0" in counter.written
    assert "INP2:IMP 1000000.0" in counter.written


def test_impedance_has_no_default(monkeypatch: pytest.MonkeyPatch) -> None:
    argv = ["--levels", "1.25,1.5", "--counter", "counter"]
    with pytest.raises(SystemExit):
        run(monkeypatch, {"counter": fake_counter()}, argv)


def test_main_leaves_the_timebase_without_reference(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    counter = fake_counter()
    argv = ["--levels", "1.25,1.5", "--counter", "counter", "--impedance", "50,50"]
    assert run(monkeypatch, {"counter": counter}, argv) == 0
    assert not any(w.startswith("ROSC") for w in counter.written)
    assert "timebase" not in capsys.readouterr().out


@pytest.mark.parametrize("reference", ["internal", "external"])
def test_main_sets_and_reports_the_timebase(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    reference: str,
) -> None:
    counter = fake_counter()
    argv = ["--levels", "1.25,1.5", "--counter", "counter", "--impedance", "50,50"]
    argv += ["--reference", reference]
    assert run(monkeypatch, {"counter": counter}, argv) == 0
    # Read back after it was set.
    read = max(i for i, w in enumerate(counter.written) if w == "ROSC:SOUR?")
    assert counter.written.index("ROSC:SOUR:AUTO OFF") < read
    assert f"53230A has timebase {reference}" in capsys.readouterr().out


def test_main_prints_each_channels_settings_as_read_back(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    def rounding(header: str, value: str) -> str:
        """Levels to a 5 mV step."""
        if header.endswith(":LEV"):
            return f"{round(float(value) / 0.005) * 0.005:+.11E}"
        return like_a_counter(header, value)

    argv = ["--levels", "1.252,1.5", "--counter", "counter", "--impedance", "50,1e6"]
    assert run(monkeypatch, {"counter": fake_counter(rounding)}, argv) == 0
    out = capsys.readouterr().out
    assert (
        "53230A has CH1 1.250 V, 50 ohm, positive edge, DC coupled,"
        " x1 attenuation, low-pass off, noise rejection off" in out
    )
    assert "CH2 1.500 V, 1e+06 ohm, positive edge, DC coupled" in out
    assert not caplog.records


def test_main_warns_of_a_setting_the_counter_has_otherwise(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    def stuck(header: str, value: str) -> str:
        """Channel 2 stays AC coupled, at auto level, 10 mV off."""
        answers = {"INP2:COUP": "AC", "INP2:LEV:AUTO": "1", "INP2:LEV": "+1.51E+00"}
        return answers.get(header) or like_a_counter(header, value)

    argv = ["--levels", "1.25,1.5", "--counter", "counter", *IMPEDANCE]
    assert run(monkeypatch, {"counter": fake_counter(stuck)}, argv) == 0
    assert (
        "CH2 1.510 V, 1e+06 ohm, positive edge, AC coupled" in capsys.readouterr().out
    )
    assert [r.getMessage() for r in caplog.records] == [
        "53230A CH2: auto level on",
        "53230A CH2: level_v 1.51, not 1.5",
        "53230A CH2: coupling AC, not DC",
    ]
    assert all(r.levelno == logging.WARNING for r in caplog.records)


def test_main_warns_of_a_timebase_the_counter_has_otherwise(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    def stuck(header: str, value: str) -> str:
        """The timebase stays internal, selected automatically."""
        answers = {"ROSC:SOUR": "INT", "ROSC:SOUR:AUTO": "1"}
        return answers.get(header) or like_a_counter(header, value)

    argv = ["--levels", "1.25,1.5", "--counter", "counter", *IMPEDANCE]
    argv += ["--reference", "external"]
    assert run(monkeypatch, {"counter": fake_counter(stuck)}, argv) == 0
    assert "53230A has timebase internal" in capsys.readouterr().out
    assert [r.getMessage() for r in caplog.records] == [
        "53230A: timebase internal, not external",
        "53230A: automatic timebase selection on",
    ]


def test_main_warns_of_another_function(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    counter = fake_counter()
    counter.answers["CONF?"] = '"FREQ +1.0E+07,(@1)"'
    argv = ["--levels", "1.25,1.5", "--counter", "counter", *IMPEDANCE]
    assert run(monkeypatch, {"counter": counter}, argv) == 0
    assert [r.getMessage() for r in caplog.records] == [
        "53230A: function FREQ +1.0E+07,(@1)"
    ]


def test_main_reads_each_channel_from_its_scope_channel(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    counter = fake_counter()
    argv = ["--scope", "scope", "--scope-channels", "1,3", "--counter", "counter"]
    argv += IMPEDANCE
    resources = {"scope": fake_scope((1, 3)), "counter": counter}
    assert run(monkeypatch, resources, argv) == 0
    assert "INP1:LEV 1.285" in counter.written
    assert "INP2:LEV 1.435" in counter.written
    assert "CH2      CH3" in capsys.readouterr().out


def test_main_sets_one_channel_from_its_scope_channel(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    counter = fake_counter()
    argv = ["--scope", "scope", "--counter", "counter", "--channel", "2"]
    argv += ["--scope-channels", "1,3", "--impedance", "50,1e6"]
    # Only scope channel 3 is measured.
    scope = fake_scope((4, 3))
    assert run(monkeypatch, {"scope": scope, "counter": counter}, argv) == 0
    measured = [w for w in scope.written if w.startswith(":MEAS:") and "CHAN" in w]
    assert measured
    assert all(w.endswith(" CHAN3") for w in measured)
    commands = [w for w in counter.written if not w.split(" ", 1)[0].endswith("?")]
    assert not any(w.startswith("INP1:") for w in commands)
    assert "INP2:LEV 1.435" in commands
    assert "INP2:IMP 1000000.0" in commands
    for command in ("ABOR", "*RST", "READ?"):
        assert command not in counter.written
    out = capsys.readouterr().out
    assert "53230A has CH2 1.435 V, 1e+06 ohm, positive edge, DC coupled" in out
    assert "time interval reads" not in out


def test_main_sets_one_channel_at_a_given_level(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    counter = fake_counter()
    argv = ["--levels", "1.25,1.5", "--counter", "counter", "--channel", "1"]
    argv += IMPEDANCE
    assert run(monkeypatch, {"counter": counter}, argv) == 0
    assert "INP1:LEV 1.25" in counter.written
    assert not any(w.startswith("INP2:") for w in counter.written)
