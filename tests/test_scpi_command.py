import pytest
from fake_scpi import UNDEFINED_HEADER, FakeManager, FakeResource

from ee_instruments import scpi_command
from ee_instruments.scpi import ScpiInstrument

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


def test_a_verb_is_needed(resource: FakeResource) -> None:
    with pytest.raises(SystemExit):
        scpi_command.main(["--resource", RESOURCE])


def test_the_resource_is_needed(resource: FakeResource) -> None:
    with pytest.raises(SystemExit):
        scpi_command.main(["identify"])
