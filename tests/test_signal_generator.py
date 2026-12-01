import pytest
from fake_scpi import UNDEFINED_HEADER, FakeManager, FakeResource

from ee_instruments import hp_8662a
from ee_instruments.hp_8662a import HP8662A, HP8663A
from ee_instruments.rs_smb100a import RhodeSchwarzSMB100A
from ee_instruments.scpi import ScpiError

RESOURCE = "TCPIP::gateway::gpib0,25::INSTR"


class FakeVxi11:
    """A python-vxi11 Instrument that records what is written."""

    def __init__(self, resource_name):
        self.written = []

    def write_raw(self, data):
        self.written.append(data.decode("ascii"))

    def clear(self):
        pass

    def local(self):
        pass

    def close(self):
        pass


@pytest.fixture
def hp(monkeypatch):
    monkeypatch.setattr(hp_8662a.vxi11, "Instrument", FakeVxi11)


def test_hp_8662a_sends_program_codes(hp):
    with HP8662A(RESOURCE) as siggen:
        siggen.set_frequency(150e6)
        siggen.set_power(-22.0)
        siggen.set_output(True)
        siggen.set_output(False)
        siggen.set_output(True)
        written = siggen.inst.written
    assert written[0] == "FR150000000.0HZ\n"
    # The first AP does not take, so it is sent twice; AO turns RF off.
    assert written[1:] == ["AP-22.0DM\n", "AP-22.0DM\n", "AO\n", "AP-22.0DM\n"]


@pytest.mark.parametrize(
    "cls, hz, dBm",
    [(HP8662A, 1280e6, 19.9), (HP8663A, 2560e6, 16.0)],
)
def test_each_model_takes_its_whole_range(hp, cls, hz, dBm):
    with cls(RESOURCE) as siggen:
        siggen.set_frequency(hz)
        siggen.set_power(dBm)


@pytest.mark.parametrize(
    "cls, hz, dBm",
    [(HP8662A, 1281e6, 20.0), (HP8663A, 50e3, 16.1)],
)
def test_out_of_range_is_refused_before_sending(hp, cls, hz, dBm):
    with cls(RESOURCE) as siggen:
        with pytest.raises(ValueError, match="Frequency"):
            siggen.set_frequency(hz)
        with pytest.raises(ValueError, match="Power"):
            siggen.set_power(dBm)
        assert siggen.inst.written == []


def smb(resource=None):
    resource = resource or FakeResource()
    return RhodeSchwarzSMB100A(FakeManager(resource), RESOURCE).open(), resource


def test_smb100a_sets_and_reads_back(monkeypatch):
    siggen, resource = smb()
    siggen.set_frequency(1e9)
    siggen.set_power(-10.0)
    siggen.set_output(True)
    for command, query in (
        (":FREQ 1000000000.0", ":FREQ?"),
        (":POW -10.0", ":POW?"),
        (":OUTP 1", ":OUTP?"),
    ):
        assert resource.written.index(command) < resource.written.index(query)


def test_smb100a_setting_that_reads_back_otherwise_raises():
    def clipped(header, value):
        return "+1.0E+00" if header == ":FM:DEV" else value

    siggen, _ = smb(FakeResource(echo=clipped))
    with pytest.raises(ScpiError, match="FM deviation"):
        siggen.set_fm(1e3, 50e3)


def test_smb100a_refused_command_raises():
    resource = FakeResource()
    resource.refused.add(":POW")
    siggen, _ = smb(resource)
    with pytest.raises(ScpiError, match=UNDEFINED_HEADER.split(",")[1].strip('"')):
        siggen.set_power(-10.0)


def test_smb100a_range_is_the_20_ghz_option():
    siggen, resource = smb()
    with pytest.raises(ValueError):
        siggen.set_frequency(20.1e9)
    assert not any(w.startswith(":FREQ") for w in resource.written)
