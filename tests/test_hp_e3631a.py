import pytest
import pyvisa
from fake_scpi import FakeManager, FakeResource

from ee_instruments import hp_e3631a
from ee_instruments.hp_e3631a import (
    HPE3631A,
    Channel,
    parse_limits,
)
from ee_instruments.power_supply import Limits, Measurement
from ee_instruments.scpi import ScpiError

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

RESOURCE = "TCPIP::gateway::gpib0,5::INSTR"
# What set() sends after its commands.
CHECKED = ["*OPC?", "SYST:ERR?"]
# What APPLy? answers, quotation marks and all (user's guide, APPLy?).
APPLIED = '"5.000000,1.000000"'


def supply() -> tuple[HPE3631A, FakeResource]:
    resource = FakeResource(idn="HEWLETT-PACKARD,E3631A,0,2.1-5.0-1.0")
    return HPE3631A(FakeManager(resource), RESOURCE).open(), resource


def test_set_limits_is_one_apply_and_reads_nothing_back() -> None:
    psu, resource = supply()
    sent = len(resource.written)
    psu.set_limits(Limits(voltage_v=3.3, current_a=0.5), channel=Channel.P6V)
    assert resource.written[sent:] == ["APPL P6V,3.3,0.5", *CHECKED]


def test_the_negative_output_takes_a_negative_voltage() -> None:
    psu, resource = supply()
    psu.set_limits(Limits(voltage_v=-12.0, current_a=0.1), channel=Channel.N25V)
    assert "APPL N25V,-12.0,0.1" in resource.written


@pytest.mark.parametrize(
    ("channel", "voltage_v", "current_a"),
    [
        (Channel.P6V, 0.0, 0.0),
        (Channel.P6V, 6.18, 5.15),
        (Channel.P25V, 25.75, 1.03),
        (Channel.N25V, -25.75, 1.03),
    ],
)
def test_a_range_s_ends_are_taken(
    channel: Channel, voltage_v: float, current_a: float
) -> None:
    psu, _ = supply()
    psu.set_limits(Limits(voltage_v=voltage_v, current_a=current_a), channel=channel)


@pytest.mark.parametrize(
    ("channel", "voltage_v", "current_a", "name"),
    [
        (Channel.P6V, 6.19, 1.0, "voltage"),
        (Channel.P6V, -0.1, 1.0, "voltage"),
        (Channel.P6V, 5.0, 5.16, "current"),
        (Channel.P25V, 25.76, 1.0, "voltage"),
        (Channel.P25V, -1.0, 1.0, "voltage"),
        (Channel.P25V, 12.0, 1.04, "current"),
        (Channel.N25V, 1.0, 1.0, "voltage"),
        (Channel.N25V, -25.76, 1.0, "voltage"),
        (Channel.N25V, -12.0, -0.1, "current"),
    ],
)
def test_a_value_out_of_range_raises_before_sending(
    channel: Channel, voltage_v: float, current_a: float, name: str
) -> None:
    psu, resource = supply()
    sent = len(resource.written)
    with pytest.raises(ValueError, match=name):
        psu.set_limits(
            Limits(voltage_v=voltage_v, current_a=current_a), channel=channel
        )
    assert resource.written[sent:] == []


def test_a_refused_setting_raises() -> None:
    psu, resource = supply()
    resource.refused.add("APPL")
    with pytest.raises(ScpiError):
        psu.set_limits(Limits(voltage_v=12.0, current_a=0.1), channel=Channel.P25V)


def test_limits_reads_the_quoted_pair_of_the_output_named() -> None:
    psu, resource = supply()
    resource.answers["APPL? P6V"] = APPLIED
    assert psu.limits(channel=Channel.P6V) == Limits(voltage_v=5.0, current_a=1.0)
    assert resource.written[-1] == "APPL? P6V"


@pytest.mark.parametrize("answer", ["", '"5.0"', '"5.0,1.0,2.0"', '"five,one"'])
def test_an_answer_that_is_no_pair_raises(answer: str) -> None:
    with pytest.raises(ValueError, match="not a voltage and a current"):
        parse_limits(answer)


def test_limits_names_the_query_whose_answer_is_no_pair() -> None:
    psu, resource = supply()
    resource.answers["APPL? N25V"] = "?"
    with pytest.raises(ValueError, match=r"APPL\? N25V answered '\?'"):
        psu.limits(channel=Channel.N25V)


def test_measure_asks_for_the_output_named() -> None:
    psu, resource = supply()
    resource.answers.update(
        {"MEAS:VOLT? N25V": "-1.20012E+01", "MEAS:CURR? N25V": "-1.0E-04"}
    )
    sent = len(resource.written)
    measured = psu.measure(channel=Channel.N25V)
    assert measured == Measurement(voltage_v=-12.0012, current_a=-1e-4)
    assert resource.written[sent:] == ["MEAS:VOLT? N25V", "MEAS:CURR? N25V"]


def test_a_measurement_that_is_no_number_raises() -> None:
    psu, resource = supply()
    resource.answers["MEAS:VOLT? P6V"] = "volts"
    with pytest.raises(ValueError, match="answered 'volts'"):
        psu.measure(channel=Channel.P6V)


@pytest.mark.parametrize(("on", "word"), [(True, "ON"), (False, "OFF")])
def test_the_outputs_switch_together(on: bool, word: str) -> None:
    psu, resource = supply()
    sent = len(resource.written)
    psu.set_output(on)
    assert resource.written[sent:] == [f"OUTP {word}", *CHECKED]
    resource.answers["OUTP?"] = str(int(on))
    assert psu.output() is on


@pytest.mark.parametrize(("on", "word"), [(True, "ON"), (False, "OFF")])
def test_tracking(on: bool, word: str) -> None:
    psu, resource = supply()
    sent = len(resource.written)
    psu.set_tracking(on)
    assert resource.written[sent:] == [f"OUTP:TRAC {word}", *CHECKED]
    resource.answers["OUTP:TRAC?"] = str(int(on))
    assert psu.tracking() is on


def test_open_sends_no_reset_and_no_setting() -> None:
    _, resource = supply()
    assert all(c.endswith("?") or c == "*CLS" for c in resource.written)


def run(monkeypatch: pytest.MonkeyPatch, *argv: str) -> tuple[FakeResource, list[str]]:
    """Run the command on a fake supply; the resource and what it was sent
    after open."""
    _, opened = supply()
    resource = FakeResource(idn=opened.idn)
    for channel in Channel:
        resource.answers.update(
            {
                f"APPL? {channel}": APPLIED,
                f"MEAS:VOLT? {channel}": "+4.99970E+00",
                f"MEAS:CURR? {channel}": "+1.0E-03",
            }
        )
    resource.answers.update({"OUTP?": "1", "OUTP:TRAC?": "0"})
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_e3631a.main(list(argv)) == 0
    assert resource.closed
    return resource, resource.written[len(opened.written) :]


def test_cli_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "status")
    assert capsys.readouterr().out.splitlines() == [
        "output: on",
        "p6v: set 5 V, 1 A; measured 4.9997 V, 0.001 A",
        "p25v: set 5 V, 1 A; measured 4.9997 V, 0.001 A",
        "n25v: set 5 V, 1 A; measured 4.9997 V, 0.001 A",
        "tracking: off",
    ]


def test_cli_identify(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource, _ = run(monkeypatch, "identify")
    assert capsys.readouterr().out == resource.idn + "\n"


def test_cli_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource, sent = run(monkeypatch, "errors")
    assert sent == ["SYST:ERR?"]
    assert capsys.readouterr().out == ""


def test_cli_set_takes_si_prefixes(monkeypatch: pytest.MonkeyPatch) -> None:
    _, sent = run(
        monkeypatch,
        "set",
        "--channel",
        "p6v",
        "--voltage",
        "3300m",
        "--current",
        "250m",
    )
    assert sent == ["APPL P6V,3.3,0.25", *CHECKED]


def test_cli_set(monkeypatch: pytest.MonkeyPatch) -> None:
    _, sent = run(
        monkeypatch, "set", "--channel", "n25v", "--voltage", "-12", "--current", "0.25"
    )
    assert sent == ["APPL N25V,-12.0,0.25", *CHECKED]


def test_cli_set_out_of_range_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="voltage"):
        run(monkeypatch, "set", "--channel", "p6v", "--voltage", "7", "--current", "1")


def test_cli_measure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "measure", "--channel", "p25v")
    assert capsys.readouterr().out == "4.9997 0.001\n"


@pytest.mark.parametrize(
    ("verb", "state", "command"),
    [
        ("output", "on", "OUTP ON"),
        ("output", "off", "OUTP OFF"),
        ("track", "on", "OUTP:TRAC ON"),
        ("track", "off", "OUTP:TRAC OFF"),
    ],
)
def test_cli_switches(
    monkeypatch: pytest.MonkeyPatch, verb: str, state: str, command: str
) -> None:
    _, sent = run(monkeypatch, verb, state)
    assert sent == [command, *CHECKED]
