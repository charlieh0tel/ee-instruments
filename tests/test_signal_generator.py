import pytest
import pyvisa
from fake_scpi import UNDEFINED_HEADER, FakeManager, FakeResource
from fake_signal_generator import FakeGenerator
from fake_vxi11 import (
    CREATE_LINK,
    DESTROY_LINK,
    DEVICE_CLEAR,
    DEVICE_LOCAL,
    DEVICE_WRITE,
    FakeGateway,
)
from pyvisa.constants import StatusCode

from ee_instruments import hp_8662a, rs_smb100a
from ee_instruments.hp_8662a import HP8662A, HP8663A
from ee_instruments.rs_smb100a import (
    SPECIFIED_MAX_DBM,
    FmSource,
    FmState,
    RhodeSchwarzSMB100A,
)
from ee_instruments.scpi import ScpiError
from ee_instruments.signal_generator import Coupling

RESOURCE = "TCPIP::gateway::gpib0,25::INSTR"


class FakeHp(FakeResource):
    """An 8662A or 8663A: keeps what is written and what else is done,
    answers the status message (MS) and a serial poll."""

    def __init__(self) -> None:
        super().__init__()
        # The status message, and the status byte after each program code
        # other than MS: the last one repeats.
        self.message = "00,000,0"
        self.status_bytes = [0]
        self.status_byte = 0
        # "clear", "local", "poll" and "close", as they came.
        self.events: list[str] = []

    @property
    def codes(self) -> list[str]:
        """Each message written, decoded."""
        return [message.decode("ascii") for message in self.written_raw]

    def write_raw(self, message: bytes) -> int:
        if message == b"MS\n":
            self.output.append(self.message)
        else:
            self.status_byte = self.status_bytes[0]
            self.status_bytes = self.status_bytes[1:] or self.status_bytes
        return super().write_raw(message)

    def read_stb(self) -> int:
        self.events.append("poll")
        return self.status_byte

    def clear(self) -> None:
        self.events.append("clear")

    def local(self) -> None:
        self.events.append("local")

    def close(self) -> None:
        self.events.append("close")


@pytest.fixture
def hp() -> FakeHp:
    return FakeHp()


def opened(cls: type[HP8662A], resource: FakeHp) -> HP8662A:
    return cls(FakeManager(resource), RESOURCE)


def test_hp_8662a_opening_sends_nothing_and_closing_goes_to_local(hp: FakeHp) -> None:
    with opened(HP8662A, hp) as siggen:
        assert hp.events == [] and hp.codes == []
        assert hp.timeout == HP8662A.TIMEOUT_S * 1000
        siggen.reset()
        assert hp.events == ["clear"]
        siggen.preset()
    assert hp.codes == ["SP00\n", "AO\n"]
    assert hp.events == ["clear", "local", "close"]


def test_hp_8662a_keeps_no_level_from_before_it_was_opened(hp: FakeHp) -> None:
    siggen = opened(HP8662A, hp).open()
    siggen.set_power(-22.0)
    siggen.close()
    sent = len(hp.codes)
    # Set from the front panel since, say: the level is not known.
    siggen.open()
    siggen.set_output(True)
    assert hp.codes[sent:] == []
    siggen.set_power(-30.0)
    siggen.set_output(True)
    assert hp.codes[sent:] == ["AP-30.0DM\n", "AP-30.0DM\n"]


@pytest.mark.parametrize("model, level", [(HP8662A, "-139.9 dBm"), (HP8663A, "off")])
def test_hp_8662a_on_without_a_level_warns_and_sends_nothing(
    hp: FakeHp, caplog: pytest.LogCaptureFixture, model: type[HP8662A], level: str
) -> None:
    with opened(model, hp) as siggen:
        siggen.set_output(False)
        siggen.set_output(True)
    assert hp.codes == ["AO\n"]
    [record] = caplog.records
    assert record.levelname == "WARNING"
    assert f"(after output off: {level}); set --level" in record.getMessage()


def test_hp_8662a_off_needs_no_level(hp: FakeHp) -> None:
    with opened(HP8662A, hp) as siggen:
        siggen.set_output(False)
    assert hp.codes == ["AO\n"]


def test_hp_8662a_close_closes_when_local_fails(hp: FakeHp) -> None:
    def local() -> None:
        raise pyvisa.errors.VisaIOError(StatusCode.error_io)

    siggen = opened(HP8662A, hp).open()
    hp.local = local  # type: ignore[method-assign]
    with pytest.raises(pyvisa.errors.VisaIOError):
        siggen.close()
    assert hp.events == ["close"]


def test_hp_8662a_not_open_refuses(hp: FakeHp) -> None:
    siggen = opened(HP8662A, hp)
    with pytest.raises(RuntimeError, match="not open"):
        siggen.set_frequency(150e6)
    siggen.close()
    assert hp.events == []


def test_hp_8662a_sends_program_codes(hp: FakeHp) -> None:
    with opened(HP8662A, hp) as siggen:
        siggen.set_frequency(150e6)
        siggen.set_power(-22.0)
        siggen.set_output(True)
        siggen.set_output(False)
        siggen.set_output(True)
    # The first AP does not take, so it is sent twice; on sends the level
    # again; AO turns RF off.
    assert hp.codes == [
        "FR150000000.0HZ\n",
        "AP-22.0DM\n",
        "AP-22.0DM\n",
        "AP-22.0DM\n",
        "AO\n",
        "AP-22.0DM\n",
    ]


def test_hp_8662a_a_level_is_sent_at_once_whatever_the_output(hp: FakeHp) -> None:
    with opened(HP8662A, hp) as siggen:
        siggen.set_power(-22.0)
        assert hp.codes == ["AP-22.0DM\n", "AP-22.0DM\n"]
        sent = len(hp.codes)
        # After off, and after preset: sent all the same, and it is the
        # one that on sends again.
        siggen.set_output(False)
        siggen.set_power(-40.0)
        siggen.preset()
        siggen.set_power(-50.0)
        siggen.set_output(False)
        siggen.set_output(True)
        assert hp.codes[sent:] == [
            "AO\n",
            "AP-40.0DM\n",
            "SP00\n",
            "AO\n",
            "AP-50.0DM\n",
            "AO\n",
            "AP-50.0DM\n",
        ]


@pytest.mark.parametrize(
    "cls, hz, dBm",
    [
        (HP8662A, 1280e6, 13.0),
        (HP8662A, 10e3, -139.9),
        (HP8663A, 2560e6, 16.0),
        (HP8663A, 100e3, -129.9),
    ],
)
def test_each_model_takes_its_whole_range(
    hp: FakeHp, cls: type[HP8662A], hz: float, dBm: float
) -> None:
    with opened(cls, hp) as siggen:
        siggen.set_frequency(hz)
        siggen.set_power(dBm)


@pytest.mark.parametrize(
    "cls, hz, dBm",
    [
        (HP8662A, 1281e6, 13.1),
        (HP8662A, 9e3, -140.0),
        (HP8663A, 50e3, 16.1),
        (HP8663A, 2561e6, -130.0),
    ],
)
def test_out_of_range_is_refused_before_sending(
    hp: FakeHp, cls: type[HP8662A], hz: float, dBm: float
) -> None:
    with opened(cls, hp) as siggen:
        with pytest.raises(ValueError, match="frequency .* Hz not from"):
            siggen.set_frequency(hz)
        with pytest.raises(ValueError, match="power .* dBm not from"):
            siggen.set_power(dBm)
        assert hp.codes == []


@pytest.mark.parametrize("cls", [HP8662A, HP8663A])
@pytest.mark.parametrize("dBm", [-22.05, 5.26, 12.99, -0.001])
def test_a_level_between_tenths_is_refused_not_rounded(
    hp: FakeHp, cls: type[HP8662A], dBm: float
) -> None:
    with opened(cls, hp) as siggen:
        with pytest.raises(ValueError, match="dBm not a multiple of 0.1 dB"):
            siggen.set_power(dBm)
        siggen.set_output(True)
        assert hp.codes == []


@pytest.mark.parametrize("dBm", [-22.3, 0.0, 0.1, 0.3, -129.9, 12.7, -0.7])
def test_a_level_on_a_tenth_is_sent_as_it_is(hp: FakeHp, dBm: float) -> None:
    with opened(HP8662A, hp) as siggen:
        siggen.set_power(dBm)
        siggen.set_output(True)
        assert hp.codes[-1] == f"AP{dBm:.1f}DM\n"


def test_a_model_with_no_step_takes_any_level_in_range() -> None:
    assert RhodeSchwarzSMB100A.POWER_STEP_DB is None
    siggen, resource = smb()
    siggen.set_power(-22.05)
    assert ":POW -22.05" in resource.written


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
    assert siggen.fm() == FmState(
        on=True, source=FmSource.INTERNAL, rate_hz=1e3, deviation_hz=1e3
    )


def test_smb100a_external_fm_sets_no_rate_and_reads_nothing_back() -> None:
    siggen, resource = smb()
    sent = len(resource.written)
    siggen.set_external_fm(deviation_hz=5e3)
    assert [w for w in resource.written[sent:] if w.startswith(":")] == [
        ":FM:SOUR EXTernal",
        ":FM:EXT:COUP AC",
        ":FM:DEV 5000.0",
        ":FM:STAT ON",
    ]
    assert not any(w.startswith(":") and "?" in w for w in resource.written[sent:])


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
    hp: FakeHp, rate_hz: float, source: str
) -> None:
    with opened(HP8662A, hp) as siggen:
        siggen.set_fm(rate_hz=rate_hz, deviation_hz=5e3)
        assert hp.codes == [f"FM5KZ{source}\n"]


@pytest.mark.parametrize(
    "cls, rate_hz", [(HP8662A, 2e3), (HP8663A, 5.0), (HP8663A, 100e3)]
)
def test_fm_rate_the_source_cannot_make_is_refused_before_sending(
    hp: FakeHp, cls: type[HP8662A], rate_hz: float
) -> None:
    with opened(cls, hp) as siggen:
        with pytest.raises(ValueError, match="FM rate"):
            siggen.set_fm(rate_hz=rate_hz, deviation_hz=5e3)
        assert hp.codes == []


@pytest.mark.parametrize("cls, code", [(HP8662A, "M0"), (HP8663A, "FMFO")])
def test_hp_8662a_fm_off_is_each_models_code_and_reads_nothing(
    hp: FakeHp, cls: type[HP8662A], code: str
) -> None:
    with opened(cls, hp) as siggen:
        siggen.set_fm_off()
        assert hp.codes == [f"{code}\n"]
        assert hp.events == []


def test_smb100a_fm_off_sets_the_state_and_reads_nothing_back() -> None:
    siggen, resource = smb()
    sent = len(resource.written)
    siggen.set_fm_off()
    assert resource.written[sent:] == [":FM:STAT OFF", "*OPC?", "SYST:ERR?"]


@pytest.mark.parametrize(
    "cls, message",
    [
        # Entry error 43, external reference (13), special function 85.
        (HP8662A, "43,13,85,00,00,00,00,00,00,00,00,00,10"),
        (HP8663A, "13,000,0"),
    ],
)
def test_hp_8662a_status_is_the_ms_message(
    hp: FakeHp, cls: type[HP8662A], message: str
) -> None:
    hp.message = message + "\r\n"
    with opened(cls, hp) as siggen:
        assert siggen.status() == message
        assert hp.codes == ["MS\n"]
        assert hp.events == []


def test_hp_8663a_fm_clears_a_latched_error_sets_and_checks(hp: FakeHp) -> None:
    hp.status_byte = HP8663A.STB_ENTRY_ERROR
    siggen = HP8663A(FakeManager(hp), RESOURCE).open()
    siggen.set_fm(rate_hz=1e3, deviation_hz=5e3)
    assert hp.codes == ["MS\n", "FM5KZMF1000HZ\n", "MS\n"]
    assert hp.events == ["poll", "poll"]
    assert not hp.output


@pytest.mark.parametrize("coupling, code", [(Coupling.AC, "M3"), (Coupling.DC, "M4")])
def test_hp_external_fm_is_the_couplings_code(
    hp: FakeHp, coupling: Coupling, code: str
) -> None:
    with opened(HP8662A, hp) as siggen:
        siggen.set_external_fm(deviation_hz=2.5e3, coupling=coupling)
        assert hp.codes == [f"FM2.5KZ{code}\n"]
        assert hp.events == []


def test_hp_8663a_external_fm_is_checked_as_the_internal_is(hp: FakeHp) -> None:
    siggen = HP8663A(FakeManager(hp), RESOURCE).open()
    siggen.set_external_fm(deviation_hz=5e3)
    assert hp.codes == ["MS\n", "FM5KZM3\n", "MS\n"]
    hp.status_bytes = [HP8663A.STB_ENTRY_ERROR]
    hp.message = "13,000,0"
    with pytest.raises(ValueError, match="rejected; status 13,000,0"):
        siggen.set_external_fm(deviation_hz=200e3)


def test_hp_8663a_fm_rejected_raises_with_the_status(hp: FakeHp) -> None:
    hp.status_bytes = [HP8663A.STB_ENTRY_ERROR]
    hp.message = "13,000,0"
    siggen = HP8663A(FakeManager(hp), RESOURCE).open()
    with pytest.raises(ValueError, match="rejected; status 13,000,0"):
        siggen.set_fm(rate_hz=1e3, deviation_hz=200e3)


def test_hp_8662a_through_vxi11_is_one_link_written_and_sent_to_local() -> None:
    manager = pyvisa.ResourceManager("@py")
    with (
        FakeGateway() as gateway,
        HP8662A(manager, gateway.resource_name("gpib0,25")) as siggen,
    ):
        siggen.reset()
        siggen.set_frequency(150e6)
    manager.close()
    assert gateway.procedures() == [
        CREATE_LINK,
        DEVICE_CLEAR,
        DEVICE_WRITE,
        DEVICE_LOCAL,
        DESTROY_LINK,
    ]


def test_smb100a_level_underrange_is_logged_and_no_refusal(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resource = FakeResource()
    siggen, _ = smb(resource)
    # As an SMB100A queued it for -125 dBm after -80 dBm.
    resource.errors.append('-221,"Settings conflict;Level Underrange"')
    with caplog.at_level("WARNING"):
        siggen.set_power(-125.0)
    assert "Level Underrange" in caplog.text
    resource.errors.append('-221,"Settings conflict;Level Underrange"')
    resource.errors.append('-222,"Data out of range"')
    with pytest.raises(ScpiError, match="Data out of range"):
        siggen.set_power(-126.0)


def test_check_power_at_is_the_ranges_and_by_default_their_top() -> None:
    FakeGenerator.check_power_at(power_dBm=10.0, frequency_hz=2e9)
    with pytest.raises(ValueError, match="frequency"):
        FakeGenerator.check_power_at(power_dBm=0.0, frequency_hz=3e9)
    with pytest.raises(ValueError, match="power 10.1 dBm not from"):
        FakeGenerator.check_power_at(power_dBm=10.1, frequency_hz=1e9)


class SteppedGenerator(FakeGenerator):
    """A generator whose level command carries tenths of a dB."""

    POWER_STEP_DB = 0.1


def test_check_power_at_refuses_a_level_between_the_steps() -> None:
    SteppedGenerator.check_power_at(power_dBm=-0.3, frequency_hz=1e9)
    with pytest.raises(ValueError, match="power -0.25 dBm not a multiple of 0.1 dB"):
        SteppedGenerator.check_power_at(power_dBm=-0.25, frequency_hz=1e9)
    FakeGenerator.check_power_at(power_dBm=-0.25, frequency_hz=1e9)


@pytest.mark.parametrize(
    "hz, dBm",
    [
        (100e3, 4.0),
        (499e3, 4.0),
        (500e3, 5.0),
        (14.9e6, 5.0),
        (15e6, 10.0),
        (74.9e6, 10.0),
        (75e6, 11.0),
        (20e9, 11.0),
    ],
)
def test_smb100a_specified_maximum_by_frequency(hz: float, dBm: float) -> None:
    assert RhodeSchwarzSMB100A.max_power_dBm(hz) == dBm
    RhodeSchwarzSMB100A.check_power_at(power_dBm=dBm, frequency_hz=hz)
    with pytest.raises(ValueError, match=f"above the {dBm} dBm specified"):
        RhodeSchwarzSMB100A.check_power_at(power_dBm=dBm + 0.5, frequency_hz=hz)


def test_smb100a_specified_maximum_starts_at_the_lowest_frequency() -> None:
    assert SPECIFIED_MAX_DBM[0][0] == RhodeSchwarzSMB100A.FREQUENCY_RANGE_HZ[0]


def test_smb100a_level_overrange_raises() -> None:
    resource = FakeResource()
    siggen, _ = smb(resource)
    # As an SMB100A queued it for 12 dBm at 1 GHz, and took the level.
    resource.errors.append('-221,"Settings conflict;Level Overrange"')
    with pytest.raises(ScpiError, match="Level Overrange"):
        siggen.set_power(12.0)


def smb_cli(
    monkeypatch: pytest.MonkeyPatch, *argv: str, resource: FakeResource | None = None
) -> list[str]:
    """Run rs_smb100a's command on a fake generator; what it was sent after
    opening.  The generator is closed after."""
    resource = resource or FakeResource()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert rs_smb100a.main(["--resource", RESOURCE, *argv]) == 0
    assert resource.closed
    opened = resource.written.index("*CLS") + 1
    return resource.written[opened:]


def test_smb100a_cli_status_prints_what_it_has(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeResource()
    resource.answers.update(
        {
            ":FREQ?": "1000000000",
            ":POW?": "-10.00",
            ":OUTP?": "1",
            ":FM:STAT?": "0",
            ":FM:SOUR?": "INT",
            ":LFO:FREQ?": "1000",
            ":FM:DEV?": "5000",
        }
    )
    smb_cli(monkeypatch, "status", resource=resource)
    assert capsys.readouterr().out.splitlines() == [
        "frequency: 1e+09 Hz",
        "level: -10 dBm",
        "output: on",
        "fm: off",
        "fm source: internal",
        "fm rate: 1000 Hz",
        "fm deviation: 5000 Hz",
    ]


def test_smb100a_cli_set_sends_the_frequency_then_the_level(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = smb_cli(monkeypatch, "set", "--frequency", "1G", "--level", "-10")
    assert sent == [
        ":FREQ 1000000000.0",
        "*OPC?",
        "SYST:ERR?",
        ":POW -10.0",
        "*OPC?",
        "SYST:ERR?",
    ]


def test_smb100a_cli_set_refuses_an_overrange_level_before_opening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeResource()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match="above the 5.0 dBm specified"):
        rs_smb100a.main(
            ["--resource", RESOURCE, "set", "--frequency", "10M", "--level", "6"]
        )
    assert resource.written == []


def hp_cli(monkeypatch: pytest.MonkeyPatch, hp: FakeHp, *argv: str) -> None:
    """Run hp_8662a's command on a fake generator."""
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: FakeManager(hp))
    assert hp_8662a.main(["--resource", RESOURCE, *argv]) == 0


def test_hp_8662a_cli_set_sends_the_frequency_then_the_level(
    monkeypatch: pytest.MonkeyPatch, hp: FakeHp
) -> None:
    hp_cli(monkeypatch, hp, "set", "--frequency", "150M", "--level", "-22")
    # The first AP does not take, so it is sent twice.
    assert hp.codes == ["FR150000000.0HZ\n", "AP-22.0DM\n", "AP-22.0DM\n"]
    assert hp.events == ["local", "close"]


def test_hp_8662a_cli_set_of_a_frequency_alone_sends_no_level_or_output(
    monkeypatch: pytest.MonkeyPatch, hp: FakeHp
) -> None:
    hp_cli(monkeypatch, hp, "set", "--frequency", "150M")
    assert hp.codes == ["FR150000000.0HZ\n"]
    assert hp.events == ["local", "close"]


def test_hp_8662a_cli_set_of_a_level_alone_sends_only_the_level(
    monkeypatch: pytest.MonkeyPatch, hp: FakeHp
) -> None:
    hp_cli(monkeypatch, hp, "set", "--level", "-22")
    assert hp.codes == ["AP-22.0DM\n", "AP-22.0DM\n"]


def test_hp_8662a_cli_set_of_nothing_is_refused_before_opening(
    monkeypatch: pytest.MonkeyPatch, hp: FakeHp
) -> None:
    with pytest.raises(ValueError, match="give --frequency, --level or both"):
        hp_cli(monkeypatch, hp, "set")
    assert hp.codes == [] and hp.events == []


def test_hp_8662a_cli_output_on_warns_and_sends_nothing(
    monkeypatch: pytest.MonkeyPatch, hp: FakeHp, caplog: pytest.LogCaptureFixture
) -> None:
    hp_cli(monkeypatch, hp, "output", "on")
    assert "the level from before is not known" in caplog.text
    assert hp.codes == []
    assert hp.events == ["local", "close"]


@pytest.mark.parametrize("model, dBm", [("8662A", 13.1), ("8663A", 16.1)])
def test_hp_8662a_cli_model_sets_the_range(
    monkeypatch: pytest.MonkeyPatch, hp: FakeHp, model: str, dBm: float
) -> None:
    with pytest.raises(ValueError, match="power .* dBm not from"):
        hp_cli(monkeypatch, hp, "--model", model, "set", "--level", str(dBm))
    assert hp.codes == []
    hp_cli(monkeypatch, hp, "--model", model, "set", "--level", str(dBm - 0.1))


def test_hp_8662a_cli_model_is_by_default_the_8663a(
    monkeypatch: pytest.MonkeyPatch, hp: FakeHp
) -> None:
    assert hp_8662a.DEFAULT_MODEL == HP8663A.MODEL
    # Above the 8662A's 13 dBm, within the 8663A's 16.
    hp_cli(monkeypatch, hp, "set", "--level", "16")
    assert hp.codes[-1] == "AP16.0DM\n"
    # Below the 8663A's 100 kHz, within the 8662A's range.
    with pytest.raises(ValueError, match="frequency .* Hz not from"):
        hp_cli(monkeypatch, hp, "set", "--frequency", "50k", "--level", "0")


def test_hp_8662a_cli_fm_leaves_the_output_as_it_is(
    monkeypatch: pytest.MonkeyPatch, hp: FakeHp
) -> None:
    hp_cli(
        monkeypatch, hp, "--model", "8662A", "fm", "--rate", "1k", "--deviation", "5k"
    )
    assert hp.codes == ["FM5KZM2\n"]


@pytest.mark.parametrize("model, code", [("8662A", "M0"), ("8663A", "FMFO")])
def test_hp_8662a_cli_fm_off(
    monkeypatch: pytest.MonkeyPatch, hp: FakeHp, model: str, code: str
) -> None:
    hp_cli(monkeypatch, hp, "--model", model, "fm", "--off")
    assert hp.codes == [f"{code}\n"]


def test_smb100a_cli_fm_off(monkeypatch: pytest.MonkeyPatch) -> None:
    assert smb_cli(monkeypatch, "fm", "--off") == [
        ":FM:STAT OFF",
        "*OPC?",
        "SYST:ERR?",
    ]


@pytest.mark.parametrize(
    "model, message",
    [
        (["--model", "8662A"], "00,00,00,00,00,00,00,00,00,00,00,00,00"),
        ([], "13,000,0"),
    ],
)
def test_hp_8662a_cli_status_prints_the_message_and_sets_nothing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    hp: FakeHp,
    model: list[str],
    message: str,
) -> None:
    hp.message = message
    hp_cli(monkeypatch, hp, *model, "status")
    assert capsys.readouterr().out == f"status message: {message}\n"
    assert hp.codes == ["MS\n"]
    assert hp.events == ["local", "close"]


def test_hp_8662a_cli_status_with_no_answer_raises_and_closes(
    monkeypatch: pytest.MonkeyPatch, hp: FakeHp
) -> None:
    def write_only(message: bytes) -> int:
        return FakeResource.write_raw(hp, message)

    hp.write_raw = write_only  # type: ignore[method-assign]
    with pytest.raises(TimeoutError):
        hp_cli(monkeypatch, hp, "status")
    assert hp.events[-2:] == ["local", "close"]


def test_hp_8662a_cli_output_off(monkeypatch: pytest.MonkeyPatch, hp: FakeHp) -> None:
    hp_cli(monkeypatch, hp, "output", "off")
    assert hp.codes == ["AO\n"]
