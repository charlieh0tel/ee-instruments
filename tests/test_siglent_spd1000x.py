import pytest
import pyvisa
from fake_scpi import FakeManager, FakeResource

from ee_instruments import siglent_spd1000x
from ee_instruments.power_supply import Limits, Measurement
from ee_instruments.scpi import ScpiError
from ee_instruments.siglent_spd1000x import SiglentSPD1000X, Status, parse_status

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

RESOURCE = "TCPIP::supply.example::INSTR"
IDN = "Siglent Technologies,SPD1305X,SPD13DCX7R0000,2.1.1.9R1,V1.0"
IDN_1168 = "Siglent Technologies,SPD1168X,SPD13DCX7R0000,2.1.1.9R1,V1.0"
# What set() sends after its commands.
CHECKED = ["*OPC?", "SYST:ERR?"]
# How the supply answers an error query.
NOT_DEFINED = "-113,Undefined header,OVP?\r\n"


def fake(idn: str = IDN) -> FakeResource:
    resource = FakeResource(idn=idn)
    resource.answers.update(
        {
            "CH1:VOLT?": "5.000",
            "CH1:CURR?": "0.500",
            "MEAS:VOLT?": "4.998",
            "MEAS:CURR?": "0.100",
            "SYST:STAT?": "0x10",
            "OCP?": "5.500",
        }
    )
    return resource


def supply(idn: str = IDN) -> tuple[SiglentSPD1000X, FakeResource]:
    resource = fake(idn)
    return SiglentSPD1000X(FakeManager(resource), RESOURCE).open(), resource


def test_open_changes_nothing_and_reads_no_stale_output() -> None:
    _, resource = supply()
    assert resource.clears == 1
    assert resource.written == ["SYST:ERR?", "*CLS", "*IDN?"]


def test_a_raw_socket_is_refused_before_it_is_opened() -> None:
    manager = FakeManager(fake())
    with pytest.raises(ValueError, match="raw socket"):
        SiglentSPD1000X(manager, "TCPIP::supply.example::5025::SOCKET").connect()
    assert manager.opened == []


@pytest.mark.parametrize(
    "idn", ["Siglent Technologies,SPD3303X,0,1.0,V1.0", "SPD1305X", ""]
)
def test_another_model_is_refused_and_closed(idn: str) -> None:
    resource = fake(idn)
    with pytest.raises(ValueError, match="not one of SPD1168X, SPD1305X"):
        SiglentSPD1000X(FakeManager(resource), RESOURCE).open()
    assert resource.closed


def test_set_limits_sends_the_current_limit_first() -> None:
    psu, resource = supply()
    sent = len(resource.written)
    psu.set_limits(Limits(voltage_v=5.0, current_a=0.5))
    assert resource.written[sent:] == ["CH1:CURR 0.5", "CH1:VOLT 5.0", *CHECKED]


@pytest.mark.parametrize(
    ("idn", "limits", "refused"),
    [
        (IDN, Limits(voltage_v=30.0, current_a=5.0), None),
        (IDN, Limits(voltage_v=30.001, current_a=1.0), "voltage"),
        (IDN, Limits(voltage_v=5.0, current_a=5.001), "current"),
        (IDN_1168, Limits(voltage_v=16.0, current_a=8.0), None),
        (IDN_1168, Limits(voltage_v=16.001, current_a=1.0), "voltage"),
        (IDN_1168, Limits(voltage_v=5.0, current_a=8.001), "current"),
    ],
)
def test_the_range_is_the_opened_model_s(
    idn: str, limits: Limits, refused: str | None
) -> None:
    psu, resource = supply(idn)
    sent = len(resource.written)
    if refused is None:
        psu.set_limits(limits)
        return
    with pytest.raises(ValueError, match=refused):
        psu.set_limits(limits)
    assert resource.written[sent:] == []


def test_set_limits_returns_once_they_are_applied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    psu, resource = supply()
    # What was sent last, and for how long, at each sleep.
    slept: list[tuple[str, float]] = []
    monkeypatch.setattr(
        "time.sleep",
        lambda seconds: slept.append((resource.written[-1], seconds)),
    )
    psu.set_limits(Limits(voltage_v=1.0, current_a=0.1))
    psu.set_output(True)
    assert slept == [("SYST:ERR?", siglent_spd1000x.APPLY_S)]
    assert resource.written[-3:] == ["OUTP CH1,ON", *CHECKED]


def test_a_refused_setting_raises() -> None:
    psu, resource = supply()
    resource.refused.add("CH1:VOLT")
    with pytest.raises(ScpiError):
        psu.set_limits(Limits(voltage_v=5.0, current_a=0.5))


def test_limits_and_measure() -> None:
    psu, _ = supply()
    assert psu.limits() == Limits(voltage_v=5.0, current_a=0.5)
    assert psu.measure() == Measurement(voltage_v=4.998, current_a=0.1)


@pytest.mark.parametrize(("on", "word"), [(True, "ON"), (False, "OFF")])
def test_the_output(on: bool, word: str) -> None:
    psu, resource = supply()
    sent = len(resource.written)
    psu.set_output(on)
    assert resource.written[sent:] == [f"OUTP CH1,{word}", *CHECKED]
    resource.answers["SYST:STAT?"] = "0x10" if on else "0x0"
    assert psu.output() is on


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ("0x0", (False, False, False, False)),
        ("0x10", (True, False, False, False)),
        ("0x11", (True, True, False, False)),
        ("0x30", (True, False, True, False)),
        ("0x150", (True, False, False, True)),
        # The manual's example.
        ("0x0224", (False, False, True, False)),
    ],
)
def test_status_bits(answer: str, status: tuple[bool, bool, bool, bool]) -> None:
    on, constant_current, remote_sense, timer_on = status
    assert parse_status(answer) == Status(
        output_on=on,
        constant_current=constant_current,
        remote_sense=remote_sense,
        timer_on=timer_on,
    )


def test_a_status_that_is_no_number_raises() -> None:
    psu, resource = supply()
    resource.answers["SYST:STAT?"] = ""
    with pytest.raises(ValueError, match=r"SYST:STAT\? answered ''"):
        psu.status()


@pytest.mark.parametrize(("on", "word"), [(True, "4W"), (False, "2W")])
def test_remote_sense(on: bool, word: str) -> None:
    psu, resource = supply()
    sent = len(resource.written)
    psu.set_remote_sense(on)
    assert resource.written[sent:] == [f"MODE:SET {word}", *CHECKED]


def test_current_protection() -> None:
    psu, resource = supply()
    psu.set_current_protection(5.5)
    assert resource.written[-3:] == ["OCP 5.5", *CHECKED]
    assert psu.current_protection() == 5.5
    sent = len(resource.written)
    with pytest.raises(ValueError, match="current protection"):
        psu.set_current_protection(5.501)
    assert resource.written[sent:] == []


def test_voltage_protection() -> None:
    psu, _ = supply()
    psu.set_voltage_protection(12.0)
    assert psu.voltage_protection() == 12.0


def test_firmware_without_voltage_protection_raises_and_leaves_no_error() -> None:
    psu, resource = supply()
    resource.refused.add("OVP")
    with pytest.raises(ScpiError):
        psu.set_voltage_protection(12.0)
    # The query is answered, empty, and queues an error.
    resource.answers["OVP?"] = ""
    resource.errors.append(NOT_DEFINED)
    with pytest.raises(ScpiError, match="Undefined header"):
        psu.voltage_protection()
    assert psu.errors() == []


def test_firmware_without_a_reset_raises() -> None:
    psu, resource = supply()
    psu.reset()
    resource.refused.add("*RST")
    with pytest.raises(ScpiError, match="reset refused"):
        psu.reset()


def run(monkeypatch: pytest.MonkeyPatch, *argv: str) -> list[str]:
    """Run the command on a fake supply; what it was sent after open."""
    _, opened = supply()
    resource = fake()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert siglent_spd1000x.main(list(argv)) == 0
    assert resource.closed
    return resource.written[len(opened.written) :]


def test_cli_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "status")
    assert capsys.readouterr().out.splitlines() == [
        "ch1: set 5 V, 0.5 A; measured 4.998 V, 0.1 A; output on",
        "regulation: constant voltage",
        "remote sense: off",
        "timer: off",
        "current protection: 5.5 A",
    ]


@pytest.mark.parametrize(
    ("argv", "commands"),
    [
        (
            ["set", "--voltage", "3300m", "--current", "250m"],
            ["CH1:CURR 0.25", "CH1:VOLT 3.3"],
        ),
        (["output", "on"], ["OUTP CH1,ON"]),
        (["remote-sense", "on"], ["MODE:SET 4W"]),
        (["current-protection", "500m"], ["OCP 0.5"]),
        (["voltage-protection", "12"], ["OVP 12.0"]),
    ],
)
def test_cli_settings(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], commands: list[str]
) -> None:
    assert run(monkeypatch, *argv) == [*commands, *CHECKED]
