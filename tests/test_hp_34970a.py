"""Tests of hp_34970a, on a fake."""

import pytest
import pyvisa
from fake_hp_34970a import EMPTY, IDN, SETTINGS, FakeHP34970A
from fake_scpi import FakeManager

from ee_instruments import hp_34970a
from ee_instruments.hp_34970a import (
    CHANNELS,
    HP34970A,
    MODULES,
    ScanState,
    TriggerSource,
)
from ee_instruments.scpi import ScpiError

RESOURCE = "TCPIP::gateway.example::gpib0,9::INSTR"
ERROR = '-113,"Undefined header"'


def opened(fake: FakeHP34970A) -> HP34970A:
    return HP34970A(FakeManager(fake), RESOURCE).open()


def command(
    monkeypatch: pytest.MonkeyPatch, fake: FakeHP34970A, *argv: str
) -> FakeHP34970A:
    """Run the command on the fake; closed after."""
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: FakeManager(fake))
    assert hp_34970a.main(["--resource", RESOURCE, *argv]) == 0
    assert fake.closed
    return fake


def test_opening_reads_the_errors_and_clears_nothing() -> None:
    fake = FakeHP34970A()
    fake.errors.extend([ERROR, ERROR])
    assert opened(fake).errors_at_open == [ERROR, ERROR]
    assert fake.clears == 0
    assert set(fake.written) == {"SYST:ERR?"}


@pytest.mark.parametrize("stale", [IDN, "+0", "+1,+2,+3"])
def test_opening_drops_an_answer_left_unread(
    stale: str, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakeHP34970A()
    fake.output.append(stale)
    instrument = opened(fake)
    assert instrument.errors_at_open == ['-410,"Query INTERRUPTED"']
    assert f"dropped stale output {stale!r}" in caplog.text
    assert instrument.identity() == IDN
    assert fake.clears == 0


def test_an_open_that_times_out_closes_and_sends_no_device_clear() -> None:
    fake = FakeHP34970A()
    fake.silent.add("SYST:ERR?")
    with pytest.raises(TimeoutError):
        opened(fake)
    assert fake.closed
    assert fake.clears == 0


def test_slots() -> None:
    slots = opened(FakeHP34970A({100: "34901A", 300: "34999A"})).slots()
    assert [slot.number for slot in slots] == [100, 200, 300]
    assert [slot.module for slot in slots] == [MODULES["34901A"], None, None]
    assert [str(slot) for slot in slots] == [
        "34901A 20-Channel Multiplexer, 1.0",
        f"empty or not known: {EMPTY}",
        "empty or not known: HEWLETT-PACKARD,34999A,0,1.0",
    ]


@pytest.mark.parametrize(
    ("model", "channels", "others"),
    [
        ("34901A", 22, (96, 97, 98, 99)),
        ("34902A", 16, (97, 98, 99)),
        ("34903A", 20, ()),
        ("34904A", 32, ()),
        ("34905A", 8, (98, 99)),
        ("34906A", 8, (98, 99)),
        ("34908A", 40, (98, 99)),
    ],
)
def test_a_modules_relays(model: str, channels: int, others: tuple[int, ...]) -> None:
    module = MODULES[model]
    assert len(set(module.channels)) == channels
    assert module.relays == (*module.channels, *others)


def test_the_matrix_channels_are_row_then_column() -> None:
    channels = MODULES["34904A"].channels
    assert channels[:9] == (11, 12, 13, 14, 15, 16, 17, 18, 21)
    assert channels[-1] == 48


def test_scan_state_after_a_reset() -> None:
    assert opened(FakeHP34970A()).scan_state() == ScanState(
        scanning=False,
        channels=(),
        source=TriggerSource.IMMEDIATE,
        interval_s=10.0,
        sweeps=1,
        monitoring=False,
        stored=0,
        overflowed=False,
        alarms=False,
    )


def test_scan_state_of_a_scan_with_no_end() -> None:
    fake = FakeHP34970A()
    fake.answers.update(
        {
            "ROUT:SCAN?": "#214(@101,102,103)",
            "TRIG:SOUR?": "ALAR3",
            "TRIG:COUN?": "9.90000200E+37",
            "ROUT:MON:STAT?": "1",
            "DATA:POIN?": "+50000",
            # With configuration change, and with voltage overload.
            "STAT:OPER:COND?": "+272",
            "STAT:QUES:COND?": "+4097",
            "STAT:ALAR:COND?": "+16",
        }
    )
    assert opened(fake).scan_state() == ScanState(
        scanning=True,
        channels=(101, 102, 103),
        source=TriggerSource.ALARM_3,
        interval_s=10.0,
        sweeps=None,
        monitoring=True,
        stored=50000,
        overflowed=True,
        alarms=True,
    )


def test_a_channel_list() -> None:
    assert CHANNELS.format((305, 399)) == "(@305,399)"
    assert CHANNELS.parse("#13(@)") == ()
    assert CHANNELS.parse("#16(@103)") == (103,)
    # 120 channels, the most in a scan list: a length of three digits.
    many = tuple(slot + n for slot in (100, 200, 300) for n in range(1, 41))
    text = CHANNELS.format(many)
    assert CHANNELS.parse(f"#3{len(text)}{text}") == many


@pytest.mark.parametrize(
    "answer", ["", "(@101)", "#17(@103)", "#16(@103", "#16[@103]", "#17(@103,)", "#0"]
)
def test_not_a_channel_list(answer: str) -> None:
    with pytest.raises(ValueError, match="not a"):
        CHANNELS.parse(answer)


def test_relay_cycles() -> None:
    fake = FakeHP34970A({300: "34901A"})
    assert opened(fake).relay_cycles([305, 399]) == {305: 305, 399: 399}
    assert fake.written[-1] == "DIAG:REL:CYCL? (@305,399)"


@pytest.mark.parametrize("relay", [5, 100, 123, 193, 201, 301, 401, -99])
def test_a_relay_with_no_count_is_refused(relay: int) -> None:
    # 34907A: no relays.
    fake = FakeHP34970A({100: "34901A", 300: "34907A"})
    with pytest.raises(ValueError, match=f"no relay {relay} "):
        opened(fake).relay_cycles([101, relay])
    assert not [sent for sent in fake.written if "CYCL" in sent]


@pytest.mark.parametrize("answer", ["+1,+2", "+1,+2,+3,+4", "+1,+2,x"])
def test_cycle_counts_not_as_asked_are_refused(answer: str) -> None:
    fake = FakeHP34970A()
    fake.answers["DIAG:DMM:CYCL?"] = answer
    with pytest.raises(ValueError, match=r"DIAG:DMM:CYCL\? answered"):
        opened(fake).dmm_cycles()


def test_command_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeHP34970A({100: "34902A"})
    fake.answers.update({"ROUT:SCAN?": "#210(@101,116)", "TRIG:SOUR?": "TIM"})
    command(monkeypatch, fake, "status")
    assert capsys.readouterr().out.splitlines() == [
        "slot 100: 34902A 16-Channel Multiplexer, 1.0",
        f"slot 200: empty or not known: {EMPTY}",
        f"slot 300: empty or not known: {EMPTY}",
        "internal DMM: enabled",
        "scanning: no",
        "scan list: 101,116",
        "trigger source: timer",
        "interval: 10 s",
        "sweeps: 1",
        "monitor: off",
        "readings stored: 0",
        "readings lost: no",
        "alarms queued: no",
        "calibration count: 42",
        "calibration message: CAL: 06-01-98",
        "calibration: secured",
    ]
    # Queries alone, none of which clears anything.
    slots = {f"SYST:CTYP? {slot}" for slot in (100, 200, 300)}
    assert set(fake.written) <= {"SYST:ERR?", *slots, *SETTINGS}
    assert fake.clears == 0


@pytest.mark.parametrize(
    ("answers", "text"),
    [
        ({"INST:DMM:INST?": "0"}, "internal DMM: not installed"),
        ({"INST:DMM?": "0"}, "internal DMM: disabled"),
    ],
)
def test_command_status_without_the_dmm(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answers: dict[str, str],
    text: str,
) -> None:
    fake = FakeHP34970A()
    fake.answers.update(answers)
    command(monkeypatch, fake, "status")
    assert text in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize(
    ("verb", "sent"),
    [
        ("clear", ["*CLS"]),
        ("reset", ["*RST", "SYST:ERR?"]),
        ("preset", ["SYST:PRES", "SYST:ERR?"]),
    ],
)
def test_command_clear_reset_and_preset(
    monkeypatch: pytest.MonkeyPatch, verb: str, sent: list[str]
) -> None:
    fake = command(monkeypatch, FakeHP34970A(), verb)
    # Opening's one query, then the verb's: no device clear, and no *OPC?,
    # which a scan in progress may leave unanswered.
    assert fake.written == ["SYST:ERR?", "SYST:ERR?", *sent]
    assert fake.clears == 0


@pytest.mark.parametrize(("verb", "sent"), [("reset", "*RST"), ("preset", "SYST:PRES")])
def test_command_reset_or_preset_refused(
    monkeypatch: pytest.MonkeyPatch, verb: str, sent: str
) -> None:
    fake = FakeHP34970A()
    fake.refused.add(sent)
    with pytest.raises(ScpiError, match=f"{verb} refused"):
        command(monkeypatch, fake, verb)
    assert fake.closed


@pytest.mark.parametrize(
    ("verb", "erased"),
    [
        ("clear", "erase the alarm queue"),
        ("reset", "erases the stored readings, the scan list"),
        ("preset", "erases the stored readings and resets the modules"),
    ],
)
def test_command_help_says_what_is_erased(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    verb: str,
    erased: str,
) -> None:
    monkeypatch.setenv("COLUMNS", "500")
    with pytest.raises(SystemExit):
        hp_34970a.main(["--help"])
    (line,) = (
        line
        for line in capsys.readouterr().out.splitlines()
        if line.split()[:1] == [verb]
    )
    assert erased in line


def test_command_cycles_of_every_relay(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeHP34970A({100: "34905A", 200: "34907A"})
    command(monkeypatch, fake, "cycles")
    assert capsys.readouterr().out.splitlines() == [
        "internal DMM K102: 11",
        "internal DMM K103: 12",
        "internal DMM K104: 13",
        *(f"{n}: {n}" for n in (111, 112, 113, 114, 121, 122, 123, 124, 198, 199)),
    ]


def test_command_cycles_with_no_relays(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeHP34970A()
    fake.answers["INST:DMM:INST?"] = "0"
    command(monkeypatch, fake, "cycles")
    assert capsys.readouterr().out == ""
    assert not [sent for sent in fake.written if "CYCL" in sent]


def test_command_cycles_of_the_relays_named(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeHP34970A({100: "34903A"})
    command(monkeypatch, fake, "cycles", "103", "120")
    assert capsys.readouterr().out == "103: 103\n120: 120\n"
    assert "DIAG:DMM:CYCL?" not in fake.written
