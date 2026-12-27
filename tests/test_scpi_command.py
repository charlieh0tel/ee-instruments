import pytest
from fake_scpi import UNDEFINED_HEADER, FakeManager, FakeResource

from ee_instruments import scpi_command
from ee_instruments.scpi import ScpiError, ScpiInstrument

RESOURCE = "TCPIP::instrument::5025::SOCKET"


@pytest.fixture
def resource(monkeypatch: pytest.MonkeyPatch) -> FakeResource:
    fake = FakeResource()
    monkeypatch.setattr(
        ScpiInstrument,
        "at",
        classmethod(lambda cls, name: cls(FakeManager(fake), name)),
    )
    return fake


def test_identify_prints_the_identity(
    resource: FakeResource, capsys: pytest.CaptureFixture[str]
) -> None:
    assert scpi_command.main(["--resource", RESOURCE, "identify"]) == 0
    assert capsys.readouterr().out == resource.idn + "\n"


def test_errors_prints_those_queued(
    resource: FakeResource, capsys: pytest.CaptureFixture[str]
) -> None:
    resource.errors.append(UNDEFINED_HEADER)
    assert scpi_command.main(["--resource", RESOURCE, "errors"]) == 0
    assert capsys.readouterr().out == UNDEFINED_HEADER + "\n"


@pytest.mark.parametrize(
    ("answer", "printed"),
    [
        ("+0", "status byte: 0 (no bit set)"),
        ("+16", "status byte: 16 (MAV)"),
        ("+97", "status byte: 97 (bit 0, ESB, MSS)"),
        ("+140", "status byte: 140 (EAV, QUES, OPER)"),
    ],
)
def test_status_prints_the_status_byte_and_its_bits(
    resource: FakeResource,
    capsys: pytest.CaptureFixture[str],
    answer: str,
    printed: str,
) -> None:
    resource.answers["*STB?"] = answer
    assert scpi_command.main(["--resource", RESOURCE, "status"]) == 0
    assert capsys.readouterr().out == printed + "\n"


def test_query_prints_each_answer(
    resource: FakeResource, capsys: pytest.CaptureFixture[str]
) -> None:
    resource.answers["FREQ?"] = "1000"
    argv = ["--resource", RESOURCE, "query", "FREQ?", "*IDN?"]
    assert scpi_command.main(argv) == 0
    assert capsys.readouterr().out == f"1000\n{resource.idn}\n"


def test_send_sends_each_and_reads_the_errors(
    resource: FakeResource, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["--resource", RESOURCE, "send", "FREQ 1000", "DISP:TEXT 'ok?'"]
    assert scpi_command.main(argv) == 0
    assert resource.written[-3:] == ["FREQ 1000", "DISP:TEXT 'ok?'", "SYST:ERR?"]
    assert capsys.readouterr().out == ""


def test_send_fails_if_a_message_is_refused(resource: FakeResource) -> None:
    resource.refused.add("FREQ")
    with pytest.raises(ScpiError, match="message refused"):
        scpi_command.main(["--resource", RESOURCE, "send", "FREQ 1000"])


def test_send_refuses_a_query_before_sending_anything(resource: FakeResource) -> None:
    with pytest.raises(ValueError, match="use the query verb"):
        scpi_command.main(["--resource", RESOURCE, "send", "FREQ 1000", "FREQ?"])
    assert "FREQ 1000" not in resource.written


def test_clear_sends_cls(resource: FakeResource) -> None:
    assert scpi_command.main(["--resource", RESOURCE, "clear"]) == 0
    # Opening sends one too.
    assert resource.written[-2:] == ["*CLS", "*CLS"]


def test_reset_sends_rst(resource: FakeResource) -> None:
    assert scpi_command.main(["--resource", RESOURCE, "reset"]) == 0
    assert resource.written[-2:] == ["*RST", "*OPC?"]


def test_a_verb_is_needed(resource: FakeResource) -> None:
    with pytest.raises(SystemExit):
        scpi_command.main(["--resource", RESOURCE])


def test_the_resource_is_needed(resource: FakeResource) -> None:
    with pytest.raises(SystemExit):
        scpi_command.main(["identify"])
