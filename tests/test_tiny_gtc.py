"""tiny_gtc against a fake answering as the bench unit did."""

import pytest
import pyvisa
from fake_scpi import FakeManager, FakeResource

from ee_instruments import tiny_gtc
from ee_instruments.scpi import ScpiError
from ee_instruments.tiny_gtc import (
    Function,
    Input,
    Lock,
    LockState,
    Prescaler,
    Slope,
    Source,
    TinyGtc,
)
from ee_instruments.units import MS_PER_S

RESOURCE = "ASRL/dev/ttyACM0::INSTR"
IDN = "Zeenko,tinyGTC,V1.1/V1.0-425-ge8f46,07D49415"
# What set() sends after its commands.
CHECKED = ["*OPC?", "SYST:ERR?"]
# The bench unit's answers (V1.0-425-ge8f46), counter 1, as found.
FOUND = {
    "conf1?": "freq",
    "inp1:sour?": "a",
    "inp1:imp?": "1e6",
    "inp1:lev?": "0.00000000000000",
    "inp1:slop?": "pos",
    "inp1:presc?": "OFF",
    "inp1:gate?": "1.00000000000000",
    "samp1:coun?": "1",
    "trig1:cont?": "1",
    "data1:log?": "off",
    "tbas:conf:lock?": "off",
    "tbas:stat?": "UNL",
    "calc:outl?": "1",
}
NO_READING = "9.91e37"


def gtc() -> tuple[TinyGtc, FakeResource]:
    resource = FakeResource(idn=IDN)
    resource.answers.update(FOUND)
    return TinyGtc(FakeManager(resource), RESOURCE).open(), resource


def test_counter_state_parses_the_units_answers() -> None:
    counter, _ = gtc()
    state = counter.counter_state(1)
    assert state == tiny_gtc.CounterState(
        function="freq",
        source=Source.A,
        impedance_ohm=1e6,
        level_v=0.0,
        slope=Slope.POSITIVE,
        prescaler=Prescaler.OFF,
        gate_s=1.0,
        sample_count=1,
        continuous=True,
        usb_log=False,
    )


def test_lock_and_filter_parse_the_units_answers() -> None:
    counter, _ = gtc()
    assert counter.lock() is Lock.OFF
    assert counter.lock_state() is LockState.UNLOCKED
    assert counter.outlier_filter() is True


def test_configure_sends_the_function_and_frequency() -> None:
    counter, resource = gtc()
    sent = len(resource.written)
    counter.configure(2, Function.TIME_PHASE_UNWRAPPED, frequency_hz=10e6)
    assert resource.written[sent:] == ["conf2:tpha:unwr 10000000.0", *CHECKED]


def test_configure_refuses_a_frequency_a_function_does_not_take() -> None:
    counter, _ = gtc()
    with pytest.raises(ValueError, match="takes no frequency"):
        counter.configure(1, Function.TIME_INTERVAL, frequency_hz=10e6)


@pytest.mark.parametrize("c", [0, 3])
def test_a_counter_other_than_1_or_2_is_refused(c: int) -> None:
    counter, _ = gtc()
    with pytest.raises(ValueError, match="not one of"):
        counter.set_gate(c, 1.0)


def test_set_input_sends_every_setting_and_reads_nothing_back() -> None:
    counter, resource = gtc()
    sent = len(resource.written)
    counter.set_input(
        1, Input(impedance_ohm=50, level_v=0.5, prescaler=Prescaler.DIVIDE_BY_8)
    )
    assert resource.written[sent:] == [
        "inp1:imp 50.0",
        "inp1:lev 0.5",
        "inp1:slop pos",
        "inp1:presc on",
        *CHECKED,
    ]


def test_an_impedance_the_unit_has_not_is_refused() -> None:
    with pytest.raises(ValueError, match="impedance"):
        Input(impedance_ohm=75, level_v=0.0)


def test_a_refused_setting_raises() -> None:
    counter, resource = gtc()
    resource.refused.add("inp1:gate")
    with pytest.raises(ScpiError, match="settings refused"):
        counter.set_gate(1, 20.0)


def test_readings_parse_and_mark_no_reading() -> None:
    counter, resource = gtc()
    resource.answers["samp1:coun?"] = "3"
    resource.answers["read1?"] = f"1.00000000000000e+07,{NO_READING},9.99e+06"
    assert counter.readings(1) == [1e7, None, 9.99e6]


def test_readings_wait_for_every_gate_then_restore_the_timeout() -> None:
    counter, resource = gtc()
    resource.answers["inp1:gate?"] = "10.0000000000000"
    resource.answers["samp1:coun?"] = "5"
    resource.answers["read1?"] = "1"
    timeouts: list[float] = []
    answer = resource._answer

    def recording(query: str) -> str:
        timeouts.append(resource.timeout)
        return answer(query)

    resource._answer = recording  # type: ignore[method-assign]
    saved = resource.timeout
    counter.readings(1)
    assert timeouts[-1] == (10 * 5 + tiny_gtc.READ_MARGIN_S) * MS_PER_S
    assert resource.timeout == saved


def test_readings_wait_a_timeout_given() -> None:
    counter, resource = gtc()
    resource.answers["read1?"] = "1"
    timeouts: list[float] = []
    answer = resource._answer

    def recording(query: str) -> str:
        timeouts.append(resource.timeout)
        return answer(query)

    resource._answer = recording  # type: ignore[method-assign]
    sent = len(resource.written)
    counter.readings(1, timeout_s=2.5)
    assert timeouts[-1] == 2.5 * MS_PER_S
    assert resource.written[sent:] == ["inp1:gate?", "samp1:coun?", "read1?"]


def test_readings_not_in_time_drop_the_late_answer() -> None:
    counter, resource = gtc()
    resource.silent.add("read1?")
    read = resource.read

    def late() -> str:
        # The answer comes just after the read times out.
        try:
            return read()
        except pyvisa.errors.VisaIOError:
            if "read1?" in resource.silent:
                resource.silent.discard("read1?")
                resource.output.append("1.0e7")
            raise

    resource.read = late  # type: ignore[method-assign]
    with pytest.raises(TimeoutError):
        counter.readings(1)
    assert not resource.output
    resource.answers["read1?"] = "2.0e7"
    assert counter.readings(1) == [2e7]


def test_readings_wait_for_an_answer_later_than_the_flush() -> None:
    """A gate of 10 s and a timeout of 2: the answer comes only to a read
    that waits the gate out."""
    counter, resource = gtc()
    resource.answers["inp1:gate?"] = "10"
    resource.silent.add("read1?")
    read = resource.read
    saved = resource.timeout

    def slow() -> str:
        if "read1?" in resource.silent and resource.timeout > 20 * MS_PER_S:
            resource.silent.discard("read1?")
            resource.output.append(NO_READING)
        return read()

    resource.read = slow  # type: ignore[method-assign]
    with pytest.raises(TimeoutError, match="read1"):
        counter.readings(1, timeout_s=2.0)
    assert resource.timeout == saved
    assert not resource.output
    resource.answers["read1?"] = "2.0e7"
    assert counter.readings(1) == [2e7]


def test_readings_that_never_come_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    counter, resource = gtc()
    resource.silent.add("read1?")
    with pytest.raises(TimeoutError, match="read1"):
        counter.readings(1, timeout_s=2.0)
    assert "the late answer did not come" in caplog.text


@pytest.mark.parametrize("lock", [Lock.EXTERNAL_GPS, Lock.SWITCHING])
def test_a_lock_the_unit_only_reports_cannot_be_set(lock: Lock) -> None:
    counter, _ = gtc()
    with pytest.raises(ValueError, match="read only"):
        counter.set_lock(lock)


def test_a_serial_resource_gets_line_feeds() -> None:
    manager = FakeManager(FakeResource(idn=IDN))
    TinyGtc(manager, RESOURCE).open()
    assert manager.opened == [
        (RESOURCE, {"read_termination": "\n", "write_termination": "\n"})
    ]


def cli(monkeypatch: pytest.MonkeyPatch, resource: FakeResource, *argv: str) -> int:
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda _: FakeManager(resource))
    return tiny_gtc.main(["--resource", RESOURCE, *argv])


def written(resource: FakeResource) -> list[str]:
    """The settings sent, without the checks after them."""
    return [w for w in resource.written if not w.endswith("?") and w != "*CLS"]


def test_configure_sends_the_function_then_the_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeResource(idn=IDN)
    argv = ("configure", "freq", "--channel", "2", "--frequency", "10M")
    assert cli(monkeypatch, resource, *argv, "--gate", "100m") == 0
    assert written(resource) == ["conf2:freq 10000000.0", "inp2:gate 0.1"]


def test_configure_leaves_the_gate_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = FakeResource(idn=IDN)
    assert cli(monkeypatch, resource, "configure", "tint") == 0
    assert written(resource) == ["conf1:tint"]


def test_configure_refuses_a_frequency_for_a_function_without_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeResource(idn=IDN)
    with pytest.raises(ValueError, match="takes no frequency"):
        cli(monkeypatch, resource, "configure", "per", "--frequency", "1k")
    assert written(resource) == []


@pytest.mark.parametrize("option", ["--function=freq", "--frequency=10M", "--gate=1"])
def test_read_takes_no_setting(option: str, monkeypatch: pytest.MonkeyPatch) -> None:
    resource = FakeResource(idn=IDN)
    with pytest.raises(SystemExit):
        cli(monkeypatch, resource, "read", option)
    assert resource.written == []


def test_read_sets_the_count_and_waits_the_timeout_given(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeResource(idn=IDN)
    resource.answers.update(FOUND)
    resource.answers["inp2:gate?"] = "1"
    resource.answers["read2?"] = f"1.0e7,{NO_READING}"
    timeouts: list[float] = []
    answer = resource._answer

    def recording(query: str) -> str:
        if query == "read2?":
            timeouts.append(resource.timeout)
        return answer(query)

    resource._answer = recording  # type: ignore[method-assign]
    argv = ("read", "--channel", "2", "--count", "2", "--timeout", "40")
    assert cli(monkeypatch, resource, *argv) == 0
    assert resource.written[-1:] == ["read2?"]
    assert "samp2:coun 2" in resource.written
    assert timeouts == [40 * MS_PER_S]
    assert capsys.readouterr().out == "10000000.0\nnone\n"
