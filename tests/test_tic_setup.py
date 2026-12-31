import argparse
import logging
from collections.abc import Callable
from typing import Any

import pytest
import pyvisa
from fake_scpi import FACTORY_TIMEBASE, FakeResource, like_a_counter

from ee_instruments import tic_setup
from ee_instruments.config import Config
from ee_instruments.keysight_mso import Edge, Impedance
from ee_instruments.tic import Attenuation, Channel, ChannelState, Coupling, Slope

# A fast edge and a slow one: 3.2 ns and 20.8 ns 10-90%.
FAST = Edge(top=2.59, base=-0.02, rise_s=3.2e-9)
SLOW = Edge(top=2.79, base=0.08, rise_s=20.8e-9)
MIDPOINT = 0.5
NS = 1e-9
COUNTER = "TCPIP::counter::INSTR"
SCOPE = "TCPIP::scope::INSTR"
IMPEDANCE = ["--impedance", "1e6,1e6"]


def test_the_midpoint_level() -> None:
    assert FAST.level(MIDPOINT) == pytest.approx(1.285)
    assert SLOW.level(MIDPOINT) == pytest.approx(1.435)


def test_a_threshold_below_the_midpoint_is_crossed_early() -> None:
    assert tic_setup._lead_s(FAST, 1.0, MIDPOINT) == pytest.approx(
        0.437 * NS, abs=0.01 * NS
    )
    assert tic_setup._lead_s(SLOW, 1.0, MIDPOINT) == pytest.approx(
        4.17 * NS, abs=0.01 * NS
    )
    assert tic_setup._lead_s(FAST, FAST.level(MIDPOINT), MIDPOINT) == 0


def test_a_threshold_above_the_midpoint_is_crossed_late() -> None:
    assert tic_setup._lead_s(SLOW, 2.0, MIDPOINT) < 0


def test_a_slow_channel_2_edge_makes_a_fixed_level_read_short() -> None:
    error = tic_setup._ti_error_s({1: FAST, 2: SLOW}, 1.0, MIDPOINT)
    assert error == pytest.approx(-3.73 * NS, abs=0.01 * NS)


def test_report() -> None:
    impedances = {1: Impedance.FIFTY, 2: Impedance.ONE_MEG}
    edges = {1: FAST, 2: SLOW}
    lines = tic_setup.report(edges, {1: 1, 2: 3}, impedances, MIDPOINT)
    assert len(lines) == 4
    assert "CH1    50 " in lines[1]
    assert "CH3    1M " in lines[2]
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
    lines = tic_setup.report({2: SLOW}, {1: 1, 2: 3}, {2: Impedance.FIFTY}, MIDPOINT)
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
        tic_setup._parse_fraction(text)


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
    resource.answers[":FUNC?"] = '"TINT"'
    resource.answers["READ?"] = "+1.0E-006"
    # The inputs as a reset leaves them.
    resource.answers.update({"INP1:IMP?": "+1.00000000E+006", "INP2:IMP?": "1E6"})
    resource.answers.update(FACTORY_TIMEBASE)
    return resource


# The scope's horizontal settings.
MAIN_TIMEBASE = {
    ":TIMebase:MODE?": "MAIN",
    ":TIMebase:SCALe?": "+2.0E-07",
    ":TIMebase:POSition?": "+8.1E-07",
    ":TIMebase:REFerence?": "CENT",
}


def channel_answers(channel: int) -> dict[str, str]:
    """A scope channel's settings: on, 50 ohm, -4.15 to +3.85 V."""
    settings = {
        "SCALe": "+1.0E+00",
        "OFFSet": "-1.5E-01",
        "COUPling": "DC",
        "IMPedance": "FIFT",
        "BWLimit": "0",
        "PROBe": "+1.0E+00",
        "DISPlay": "1",
    }
    return {f":CHANnel{channel}:{node}?": v for node, v in settings.items()}


def fake_scope(scope_channels: tuple[int, ...] = (1, 2)) -> FakeResource:
    resource = FakeResource()
    resource.answers[":MEAS:DEF? THR"] = "THR,PERC,+90.0,+50.0,+10.0"
    resource.answers[":RSTate?"] = "RUN"
    resource.answers.update(MAIN_TIMEBASE)
    for c, edge in zip(scope_channels, (FAST, SLOW), strict=True):
        resource.answers.update(channel_answers(c))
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
    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, "--readings", "2"]
    argv += IMPEDANCE
    assert run(monkeypatch, {COUNTER: counter}, argv) == 0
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
    argv = ["--scope", SCOPE, "--counter", COUNTER, *IMPEDANCE]
    assert run(monkeypatch, {SCOPE: fake_scope(), COUNTER: counter}, argv) == 0
    assert "INP1:LEV 1.285" in counter.written
    assert "INP2:LEV 1.435" in counter.written
    assert "reads -3.7" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("state", "sent"), [("RUN", [":STOP", ":RUN"]), ("STOP", []), ("SING", [])]
)
def test_the_edges_are_of_one_acquisition(
    monkeypatch: pytest.MonkeyPatch, state: str, sent: list[str]
) -> None:
    scope = fake_scope()
    scope.answers[":RSTate?"] = state
    argv = ["--scope", SCOPE, "--counter", COUNTER, *IMPEDANCE]
    assert run(monkeypatch, {SCOPE: scope, COUNTER: fake_counter()}, argv) == 0
    assert [w for w in scope.written if w in (":STOP", ":RUN")] == sent
    if sent:
        measured = [i for i, w in enumerate(scope.written) if " CHAN" in w]
        assert len(measured) == 6
        assert scope.written.index(":STOP") < measured[0]
        assert measured[-1] < scope.written.index(":RUN")


def test_an_edge_off_the_screen_is_an_error_and_the_scope_runs_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope = fake_scope()
    scope.answers[":MEAS:vtop? CHAN1"] = "+99E+36"
    argv = ["--scope", SCOPE, "--counter", COUNTER, *IMPEDANCE]
    # No counter to open: opening one would raise KeyError.
    with pytest.raises(ValueError, match=r"CHAN1: .* no top; .* -4.15 to \+3.85 V$"):
        run(monkeypatch, {SCOPE: scope}, argv)
    assert scope.written[-1] == ":RUN"


def test_a_scope_channel_that_is_off_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope = fake_scope()
    scope.answers[":CHANnel2:DISPlay?"] = "0"
    argv = ["--scope", SCOPE, "--counter", COUNTER, *IMPEDANCE]
    with pytest.raises(ValueError, match="CHAN2: off on the scope"):
        run(monkeypatch, {SCOPE: scope}, argv)
    assert ":STOP" not in scope.written


def test_main_opens_each_instrument_with_its_resources_manager(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope, counter = "TCPIP::scope::INSTR", "GPIB0::3::INSTR"
    # Backend -> the resources its manager opens.
    backends = {
        "@py": {scope: fake_scope()},
        "@agilent82357": {counter: fake_counter()},
    }
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: Bench(backends[backend])
    )
    argv = ["--scope", scope, "--counter", counter, *IMPEDANCE]
    assert tic_setup.main(argv) == 0
    assert "INP1:LEV 1.285" in backends["@agilent82357"][counter].written


def test_there_is_no_dry_run(monkeypatch: pytest.MonkeyPatch) -> None:
    argv = ["--scope", SCOPE, "--counter", COUNTER, "--dry-run", *IMPEDANCE]
    with pytest.raises(SystemExit):
        run(monkeypatch, {SCOPE: fake_scope()}, argv)


def test_main_logs_info_to_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    configured: dict[str, object] = {}
    monkeypatch.setattr(logging, "basicConfig", configured.update)
    argv = ["--scope", SCOPE, "--counter", COUNTER, *IMPEDANCE]
    resources = {SCOPE: fake_scope(), COUNTER: fake_counter()}
    assert run(monkeypatch, resources, argv) == 0
    assert configured["level"] == logging.INFO
    assert "stream" not in configured


def test_main_sets_each_channels_impedance(monkeypatch: pytest.MonkeyPatch) -> None:
    counter = fake_counter()
    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, "--impedance", "50,1e6"]
    assert run(monkeypatch, {COUNTER: counter}, argv) == 0
    assert "INP1:IMP 50.0" in counter.written
    assert "INP2:IMP 1000000.0" in counter.written


def test_main_takes_an_si_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    counter = fake_counter()
    argv = ["--levels", "500m,1.5", "--counter", COUNTER, "--impedance", "50,1M"]
    assert run(monkeypatch, {COUNTER: counter}, argv) == 0
    assert "INP1:LEV 0.5" in counter.written
    assert "INP1:IMP 50.0" in counter.written
    assert "INP2:IMP 1000000.0" in counter.written


def test_main_takes_a_negative_level_after_its_option(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counter = fake_counter()
    argv = ["--levels", "-1.5,-500m", "--counter", COUNTER, *IMPEDANCE]
    assert run(monkeypatch, {COUNTER: counter}, argv) == 0
    assert "INP1:LEV -1.5" in counter.written
    assert "INP2:LEV -0.5" in counter.written


def test_impedances_take_an_si_prefix_and_no_unit() -> None:
    assert tic_setup.parse_impedances("50,1M") == {1: 50.0, 2: 1e6}
    for text in ("50,1m", "50,1K", "50,1Mohm"):
        with pytest.raises(argparse.ArgumentTypeError):
            tic_setup.parse_impedances(text)


def test_impedance_has_no_default(monkeypatch: pytest.MonkeyPatch) -> None:
    argv = ["--levels", "1.25,1.5", "--counter", COUNTER]
    with pytest.raises(SystemExit):
        run(monkeypatch, {COUNTER: fake_counter()}, argv)


def test_main_leaves_the_timebase_without_reference(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    counter = fake_counter()
    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, "--impedance", "50,50"]
    assert run(monkeypatch, {COUNTER: counter}, argv) == 0
    assert [w for w in counter.written if w.startswith("ROSC")] == ["ROSC:SOUR?"]
    assert "53230A has timebase internal" in capsys.readouterr().out


@pytest.mark.parametrize("reference", ["internal", "external"])
def test_main_sets_and_reports_the_timebase(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    reference: str,
) -> None:
    counter = fake_counter()
    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, "--impedance", "50,50"]
    argv += ["--reference", reference]
    assert run(monkeypatch, {COUNTER: counter}, argv) == 0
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

    argv = ["--levels", "1.252,1.5", "--counter", COUNTER, "--impedance", "50,1e6"]
    assert run(monkeypatch, {COUNTER: fake_counter(rounding)}, argv) == 0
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

    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, *IMPEDANCE]
    assert run(monkeypatch, {COUNTER: fake_counter(stuck)}, argv) == 0
    assert (
        "CH2 1.510 V, 1e+06 ohm, positive edge, AC coupled" in capsys.readouterr().out
    )
    assert [r.getMessage() for r in caplog.records] == [
        "53230A CH2: auto level on",
        "53230A CH2: level_v 1.51, not 1.5",
        "53230A CH2: coupling AC, not DC",
    ]
    assert all(r.levelno == logging.WARNING for r in caplog.records)


def test_a_timebase_the_counter_has_otherwise_is_an_error_and_exit_1(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def stuck(header: str, value: str) -> str:
        """The timebase stays internal, selected automatically."""
        answers = {"ROSC:SOUR": "INT", "ROSC:SOUR:AUTO": "1"}
        return answers.get(header) or like_a_counter(header, value)

    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, *IMPEDANCE]
    argv += ["--reference", "external"]
    counter = fake_counter(stuck)
    assert run(monkeypatch, {COUNTER: counter}, argv) == 1
    (record,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert "ROSC:SOUR" in record.getMessage()
    assert "READ?" not in counter.written
    assert counter.closed


def test_a_refused_setting_is_an_error_and_exit_1(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    counter = fake_counter()
    counter.refused.add("INP1:IMP")
    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, *IMPEDANCE]
    assert run(monkeypatch, {COUNTER: counter}, argv) == 1
    assert "Undefined header" in caplog.text


def test_no_external_reference_is_an_error_and_exit_1(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    counter = fake_counter()
    # Stands in for +580, no valid external timebase.
    counter.refused.add("ROSC:EXT:CHEC")
    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, *IMPEDANCE]
    argv += ["--reference", "external"]
    assert run(monkeypatch, {COUNTER: counter}, argv) == 1
    assert "no valid external reference" in caplog.text


def test_another_model_is_an_error_and_exit_1(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    counter = fake_counter()
    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, "--model", "53132A"]
    assert run(monkeypatch, {COUNTER: counter}, [*argv, *IMPEDANCE]) == 1
    assert "not a 53132A" in caplog.text
    assert "*RST" not in counter.written


def test_a_scope_level_beyond_the_counters_range_is_an_error_before_the_counter(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    scope = fake_scope()
    # A 12 V pulse: its midpoint is 6 V.
    scope.answers[":MEAS:vtop? CHAN2"] = "12.0"
    scope.answers[":MEAS:vbase? CHAN2"] = "0.0"
    argv = ["--scope", SCOPE, "--counter", COUNTER, *IMPEDANCE]
    # No counter to open: opening one would raise KeyError.
    assert run(monkeypatch, {SCOPE: scope}, argv) == 1
    assert "CH2: level 6.000 V is beyond the counter's +/-5.125 V" in caplog.text


@pytest.mark.parametrize(
    ("attenuation", "wanted_v", "has_v", "differs"),
    [
        # Half a 50 mV step at x10, whose difference is not exactly 0.025.
        (Attenuation.X10, 0.325, 0.30, False),
        (Attenuation.X10, 0.325, 0.35, False),
        (Attenuation.X10, 0.325, 0.40, True),
        # Sent as 1.003 V, which a 5 mV step takes to 1.005 V.
        (Attenuation.X1, 1.0026, 1.005, False),
        (Attenuation.X1, 1.285, 1.285, False),
        (Attenuation.X1, 1.285, 1.29, True),
    ],
)
def test_a_level_differs_by_more_than_the_counters_rounding(
    attenuation: Attenuation, wanted_v: float, has_v: float, differs: bool
) -> None:
    wanted = Channel(wanted_v, Slope.POSITIVE, Coupling.DC, 1e6, attenuation)
    actual = ChannelState(
        level_v=has_v,
        auto_level=False,
        slope=Slope.POSITIVE,
        coupling=Coupling.DC,
        impedance_ohm=1e6,
        attenuation=attenuation,
        low_pass=False,
        noise_rejection=False,
    )
    assert bool(tic_setup.differences(wanted, actual)) is differs


def test_main_warns_of_another_function(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    counter = fake_counter()
    counter.answers[":FUNC?"] = '"FREQ"'
    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, *IMPEDANCE]
    assert run(monkeypatch, {COUNTER: counter}, argv) == 0
    assert [r.getMessage() for r in caplog.records] == ["53230A: function FREQ"]


def test_main_reads_each_channel_from_its_scope_channel(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    counter = fake_counter()
    argv = ["--scope", SCOPE, "--scope-channels", "1,3", "--counter", COUNTER]
    argv += IMPEDANCE
    resources = {SCOPE: fake_scope((1, 3)), COUNTER: counter}
    assert run(monkeypatch, resources, argv) == 0
    assert "INP1:LEV 1.285" in counter.written
    assert "INP2:LEV 1.435" in counter.written
    assert "CH2      CH3" in capsys.readouterr().out


def test_main_sets_one_channel_from_its_scope_channel(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    counter = fake_counter()
    argv = ["--scope", SCOPE, "--counter", COUNTER, "--channel", "2"]
    argv += ["--scope-channels", "1,3", "--impedance", "50,1e6"]
    # Only scope channel 3 is measured.
    scope = fake_scope((4, 3))
    assert run(monkeypatch, {SCOPE: scope, COUNTER: counter}, argv) == 0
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
    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, "--channel", "1"]
    argv += IMPEDANCE
    assert run(monkeypatch, {COUNTER: counter}, argv) == 0
    assert "INP1:LEV 1.25" in counter.written
    assert not any(w.startswith("INP2:") for w in counter.written)


@pytest.mark.parametrize(
    "option", [["--reference", "external"], ["--readings", "5"], ["--readings", "3"]]
)
def test_one_channel_takes_no_reference_or_readings(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    option: list[str],
) -> None:
    counter = fake_counter()
    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, "--channel", "1"]
    with pytest.raises(SystemExit):
        run(monkeypatch, {COUNTER: counter}, [*argv, *IMPEDANCE, *option])
    assert f"it takes no {option[0]}" in capsys.readouterr().err
    assert counter.written == []


def test_main_takes_three_readings_unless_told(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, *IMPEDANCE]
    assert run(monkeypatch, {COUNTER: fake_counter()}, argv) == 0
    assert capsys.readouterr().out.count("TI ") == tic_setup.DEFAULT_READINGS
    argv += ["--readings", "0"]
    assert run(monkeypatch, {COUNTER: fake_counter()}, argv) == 0
    assert capsys.readouterr().out.count("TI ") == 0


# The warning of counter channel `c`, 1 Mohm when the scope measured and
# set to 50 ohm.
LOAD_WARNING = (
    "53230A CH{c}: its level is of an edge the scope measured with the input"
    " at 1e+06 ohm, set to 50 ohm since; run again for the level at this load"
)


def test_main_warns_of_an_input_whose_load_changes_after_the_scope_measured(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    counter = fake_counter()
    counter.answers["INP2:IMP?"] = "50"
    argv = ["--scope", SCOPE, "--counter", COUNTER, "--impedance", "50,50"]
    resources = {SCOPE: fake_scope(), COUNTER: counter}
    assert run(monkeypatch, resources, argv) == 0
    # Read before anything is sent that sets or resets.
    assert counter.written.index("INP1:IMP?") < counter.written.index("ABOR")
    assert [r.getMessage() for r in caplog.records if "ohm" in r.getMessage()] == [
        LOAD_WARNING.format(c=1)
    ]
    caplog.clear()
    # The second run: the inputs are as asked.
    assert run(monkeypatch, resources, argv) == 0
    assert not caplog.records


def test_main_warns_of_one_channels_load_alone(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    counter = fake_counter()
    argv = ["--scope", SCOPE, "--counter", COUNTER, "--channel", "2"]
    argv += ["--scope-channels", "1,3", "--impedance", "50,50"]
    resources = {SCOPE: fake_scope((4, 3)), COUNTER: counter}
    assert run(monkeypatch, resources, argv) == 0
    assert "INP1:IMP?" not in counter.written
    assert [r.getMessage() for r in caplog.records] == [LOAD_WARNING.format(c=2)]


def test_given_levels_read_no_load(monkeypatch: pytest.MonkeyPatch) -> None:
    counter = fake_counter()
    argv = ["--levels", "1.25,1.5", "--counter", COUNTER, "--impedance", "50,50"]
    assert run(monkeypatch, {COUNTER: counter}, argv) == 0
    first = min(i for i, w in enumerate(counter.written) if w.startswith("INP"))
    assert counter.written.index("*RST") < first


def test_the_scope_and_the_counter_are_found_by_name(
    monkeypatch: pytest.MonkeyPatch, site_settings: Config
) -> None:
    scope = site_settings.resource("keysight_mso")
    counter = site_settings.resource("keysight_53230a")
    resources = {scope: fake_scope(), counter: fake_counter()}
    argv = ["--scope", "mso", "--counter", "53230a", *IMPEDANCE]
    assert run(monkeypatch, resources, argv) == 0
    assert "INP1:LEV 1.285" in resources[counter].written
