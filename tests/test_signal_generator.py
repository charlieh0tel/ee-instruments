import pytest

from ee_instruments import hp_8662a
from ee_instruments.hp_8662a import HP8662A, HP8663A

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
