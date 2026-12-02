import pytest
import vxi11
from fake_scpi import UNDEFINED_HEADER, FakeManager, FakeResource

from ee_instruments.hp_8662a import HP8662A, HP8663A
from ee_instruments.rs_smb100a import Fm, FmSource, RhodeSchwarzSMB100A
from ee_instruments.scpi import ScpiError

RESOURCE = "TCPIP::gateway::gpib0,25::INSTR"


class FakeVxi11:
    """A python-vxi11 Instrument that records what is written."""

    def __init__(self, resource_name: str) -> None:
        # Each write, decoded.
        self.written: list[str] = []

    def write_raw(self, data: bytes) -> None:
        self.written.append(data.decode("ascii"))

    def clear(self) -> None:
        pass

    def local(self) -> None:
        pass

    def close(self) -> None:
        pass


@pytest.fixture
def hp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(vxi11, "Instrument", FakeVxi11)


def test_hp_8662a_sends_program_codes(hp: None) -> None:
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
def test_each_model_takes_its_whole_range(
    hp: None, cls: type[HP8662A], hz: float, dBm: float
) -> None:
    with cls(RESOURCE) as siggen:
        siggen.set_frequency(hz)
        siggen.set_power(dBm)


@pytest.mark.parametrize(
    "cls, hz, dBm",
    [(HP8662A, 1281e6, 20.0), (HP8663A, 50e3, 16.1)],
)
def test_out_of_range_is_refused_before_sending(
    hp: None, cls: type[HP8662A], hz: float, dBm: float
) -> None:
    with cls(RESOURCE) as siggen:
        with pytest.raises(ValueError, match="Frequency"):
            siggen.set_frequency(hz)
        with pytest.raises(ValueError, match="Power"):
            siggen.set_power(dBm)
        assert siggen.inst.written == []


def smb(
    resource: FakeResource | None = None,
) -> tuple[RhodeSchwarzSMB100A, FakeResource]:
    resource = resource or FakeResource()
    return RhodeSchwarzSMB100A(FakeManager(resource), RESOURCE).open(), resource


def test_smb100a_sets_and_reads_nothing_back() -> None:
    siggen, resource = smb()
    sent = len(resource.written)
    siggen.set_frequency(1e9)
    siggen.set_power(-10.0)
    siggen.set_output(True)
    checked = ["*OPC?", "SYST:ERR?"]
    assert resource.written[sent:] == [
        ":FREQ 1000000000.0",
        *checked,
        ":POW -10.0",
        *checked,
        ":OUTP ON",
        *checked,
    ]


def test_smb100a_getters_read_what_it_has() -> None:
    siggen, resource = smb()
    resource.answers.update({":FREQ?": "1000000000", ":POW?": "-10.00", ":OUTP?": "1"})
    assert siggen.frequency_hz() == 1e9
    assert siggen.power_dBm() == -10.0
    assert siggen.output() is True


def test_smb100a_fm_reads_a_clipped_deviation() -> None:
    def clipped(header: str, value: str) -> str:
        return "1000" if header == ":FM:DEV" else value

    siggen, resource = smb(FakeResource(echo=clipped))
    siggen.set_fm(rate_hz=1e3, deviation_hz=50e3)
    assert ":FM:SOUR INTernal" in resource.written
    resource.answers.update({":FM:SOUR?": "INT", ":FM:STAT?": "1"})
    assert siggen.fm() == Fm(
        on=True, source=FmSource.INTERNAL, rate_hz=1e3, deviation_hz=1e3
    )


def test_smb100a_refused_command_raises() -> None:
    resource = FakeResource()
    resource.refused.add(":POW")
    siggen, _ = smb(resource)
    with pytest.raises(ScpiError, match=UNDEFINED_HEADER.split(",")[1].strip('"')):
        siggen.set_power(-10.0)


def test_smb100a_range_is_the_20_ghz_option() -> None:
    siggen, resource = smb()
    with pytest.raises(ValueError):
        siggen.set_frequency(20.1e9)
    assert not any(w.startswith(":FREQ") for w in resource.written)


@pytest.mark.parametrize("rate_hz, source", [(400.0, "M1"), (1000.0, "M2")])
def test_hp_8662a_fm_from_its_internal_source(
    hp: None, rate_hz: float, source: str
) -> None:
    with HP8662A(RESOURCE) as siggen:
        siggen.set_fm(rate_hz=rate_hz, deviation_hz=5e3)
        assert siggen.inst.written == [f"FM5KZ{source}\n"]


@pytest.mark.parametrize(
    "cls, rate_hz", [(HP8662A, 2e3), (HP8663A, 5.0), (HP8663A, 100e3)]
)
def test_fm_rate_the_source_cannot_make_is_refused_before_sending(
    hp: None, cls: type[HP8662A], rate_hz: float
) -> None:
    with cls(RESOURCE) as siggen:
        with pytest.raises(ValueError, match="FM rate"):
            siggen.set_fm(rate_hz=rate_hz, deviation_hz=5e3)
        assert siggen.inst.written == []
