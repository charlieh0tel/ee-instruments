import dataclasses
import importlib
from collections.abc import Callable
from typing import Any, TypeVar

import pytest
import pyvisa
from fake_scpi import FACTORY_TIMEBASE, FakeManager, FakeResource, like_a_counter

from ee_instruments.hp_53132a import HP53132A
from ee_instruments.keysight_53230a import Keysight53230A
from ee_instruments.scpi import ScpiError, SettingsMismatch
from ee_instruments.tic import (
    FIFTY_OHM,
    FUNCTION_QUERY,
    HIGH_IMPEDANCE_OHM,
    MEASUREMENT_TIMEOUT_S,
    Arm,
    ArmSource,
    ArmState,
    Attenuation,
    Channel,
    ChannelChange,
    ChannelState,
    Coupling,
    Function,
    Measurement,
    NoExternalReference,
    Reference,
    Slope,
    TimeIntervalCounter,
    WrongModel,
)
from ee_instruments.units import MS_PER_S

RESOURCE = "TCPIP::gateway::gpib0,3::INSTR"
START = Channel(1.285, Slope.POSITIVE, Coupling.DC, HIGH_IMPEDANCE_OHM)
STOP = Channel(1.435, Slope.NEGATIVE, Coupling.AC, FIFTY_OHM)
MEASUREMENT = Measurement(START, STOP, Reference.EXTERNAL)
INTERNAL = dataclasses.replace(MEASUREMENT, reference=Reference.INTERNAL)
IDN = {
    Keysight53230A: "Agilent Technologies,53230A,MY00000000,02.05-1519.666-1.19",
    HP53132A: "HEWLETT-PACKARD,53132A,0,4613",
}
COUNTERS = sorted(IDN, key=lambda c: c.MODEL)
TI_S = "+1.23456789012E-006"
# What a setter sends after its commands.
CHECKED = ["*OPC?", "SYST:ERR?"]

C = TypeVar("C", bound=TimeIntervalCounter)


def like_these_counters(header: str, value: str) -> str:
    """like_a_counter, and :FUNC? leaves out a time interval's channels."""
    interval = header == ":FUNC" and value == '"TINT 1,2"'
    return '"TINT"' if interval else like_a_counter(header, value)


class Counter(FakeResource):
    """A counter: selecting a timebase source turns automatic selection
    off, as both models' references say, unless `auto_stays`."""

    auto_stays = False

    def _write(self, message: str) -> None:
        super()._write(message)
        selected = message.startswith("ROSC:SOUR ") and "ROSC:SOUR" not in self.refused
        if selected and not self.auto_stays:
            self.answers["ROSC:SOUR:AUTO?"] = "0"


def counter(
    cls: type[C],
    echo: Callable[[str, str], str] = like_these_counters,
) -> tuple[C, Counter]:
    resource = Counter(idn=IDN[cls], echo=echo)
    # The 53230A's CONF:TINT selects the function.
    resource.answers[":FUNC?"] = '"TINT"'
    resource.answers.update(FACTORY_TIMEBASE)
    return cls(FakeManager(resource), RESOURCE).open(), resource


@pytest.mark.parametrize("cls", COUNTERS)
def test_configure_resets_and_sets_and_reads_nothing_back(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    measurement = Measurement(START, STOP)
    sent = len(resource.written)
    instrument.configure(measurement)
    # A timebase a reset changes is read before it.
    before = [] if cls.NONVOLATILE_REFERENCE else ["ROSC:SOUR:AUTO?"]
    assert resource.written[sent:] == [
        "*IDN?",
        *before,
        "ABOR",
        "*RST",
        "*CLS",
        "*OPC?",
        *instrument.commands(measurement),
        *CHECKED,
    ]


@pytest.mark.parametrize("cls", COUNTERS)
def test_both_channels_get_every_setting(cls: type[TimeIntervalCounter]) -> None:
    instrument, _ = counter(cls)

    def nodes(c: int) -> list[str]:
        """Each of channel c's headers after its first mnemonic."""
        commands = instrument.channel_commands(c, START)
        return [command.split(" ", 1)[0].split(":", 1)[1] for command in commands]

    assert nodes(1) == nodes(2)
    assert {"IMP", "COUP", "SLOP", "LEV", "LEV:AUTO"} <= set(nodes(1))


@pytest.mark.parametrize("cls", COUNTERS)
def test_channel_values_are_sent(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    instrument.configure(MEASUREMENT)
    written = "\n".join(resource.written)
    assert "LEV 1.285" in written
    assert "LEV 1.435" in written
    assert "SLOP NEG" in written
    assert "COUP AC" in written
    assert "IMP 50" in written
    assert "IMP 1000000.0" in written


def test_the_53230a_times_out_on_its_own_first() -> None:
    instrument, resource = counter(Keysight53230A)
    instrument.configure(MEASUREMENT)
    assert f"SYST:TIM {MEASUREMENT_TIMEOUT_S}" in resource.written
    assert resource.timeout > MEASUREMENT_TIMEOUT_S * 1000


def test_the_53132a_uses_its_own_function_and_arming() -> None:
    instrument, resource = counter(HP53132A)
    instrument.configure(MEASUREMENT)
    assert ':FUNC "TINT 1,2"' in resource.written
    assert "TINT:ARM:STAR:SOUR IMM" in resource.written
    assert not any(c.startswith("SYST:TIM") for c in resource.written)


@pytest.mark.parametrize("cls", COUNTERS)
def test_function_is_what_the_counter_measures(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    instrument.configure(MEASUREMENT)
    assert instrument.function().startswith(Function.TIME_INTERVAL)
    assert resource.written[-1] == FUNCTION_QUERY


def test_function_reads_another_function() -> None:
    instrument, resource = counter(HP53132A)
    resource.answers[":FUNC?"] = '"FREQ 1"'
    assert instrument.function() == "FREQ 1"


@pytest.mark.parametrize("cls", COUNTERS)
def test_a_rounded_level_is_taken_and_read(cls: type[TimeIntervalCounter]) -> None:
    def rounding(header: str, value: str) -> str:
        if header.endswith(":LEV"):
            return f"{round(float(value) / 0.005) * 0.005:+.11E}"
        return like_these_counters(header, value)

    instrument, _ = counter(cls, echo=rounding)
    instrument.configure(
        dataclasses.replace(
            MEASUREMENT, start=dataclasses.replace(START, level_v=1.287)
        )
    )
    assert instrument.channel_state(1).level_v == pytest.approx(1.285)


@pytest.mark.parametrize("cls", COUNTERS)
def test_a_level_is_sent_to_the_millivolt(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    instrument.set_channel(1, dataclasses.replace(START, level_v=1.2850000000000001))
    assert resource.written[-3].endswith(":LEV 1.285")


@pytest.mark.parametrize("cls", COUNTERS)
def test_a_refused_setting_raises(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    resource.refused.add("INP1:IMP")
    with pytest.raises(ScpiError, match="Undefined header"):
        instrument.configure(MEASUREMENT)


@pytest.mark.parametrize("cls", COUNTERS)
def test_another_model_is_refused(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    resource.idn = "FAKE,34401A,0,1"
    with pytest.raises(WrongModel, match=f"not a {cls.MODEL}"):
        instrument.configure(MEASUREMENT)
    assert "*RST" not in resource.written


@pytest.mark.parametrize("cls", COUNTERS)
def test_read_ti(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    resource.answers["READ?"] = TI_S
    assert instrument.read_ti() == pytest.approx(1.23456789012e-6)


@pytest.mark.parametrize("cls", COUNTERS)
def test_read_ti_waits_the_timeout_given_then_restores_it(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    resource.answers["READ?"] = TI_S
    timeouts: list[float] = []
    answer = resource._answer

    def recording(query: str) -> str:
        if query == "READ?":
            timeouts.append(resource.timeout)
        return answer(query)

    resource._answer = recording  # type: ignore[method-assign]
    saved = resource.timeout
    assert instrument.read_ti(timeout_s=12.5) == pytest.approx(1.23456789012e-6)
    assert timeouts == [12.5 * MS_PER_S]
    assert resource.timeout == saved


@pytest.mark.parametrize("cls", COUNTERS)
def test_no_measurement_is_none(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    resource.answers["READ?"] = "+9.91000000000E+037"
    resource.errors.append('+321,"Measurement timeout occurred"')
    assert instrument.read_ti() is None
    # Left queued, the error would make the next set() fail.
    assert instrument.errors() == []


@pytest.mark.parametrize("stalls", [False, True])
@pytest.mark.parametrize("cls", COUNTERS)
def test_a_timeout_is_none_and_recovers(
    cls: type[TimeIntervalCounter], stalls: bool, caplog: pytest.LogCaptureFixture
) -> None:
    instrument, resource = counter(cls)
    resource.stalls = stalls
    resource.silent.add("READ?")
    # The reply comes late, after the query has given up.
    resource.late = [TI_S]
    clears = resource.clears
    assert instrument.read_ti() is None
    # One after the READ? timed out; behind a gateway the flush's reads do not.
    assert resource.clears == clears + 1
    assert "ABOR" in resource.written[-3:]
    assert "recovered after" in caplog.text
    resource.silent.clear()
    resource.answers["READ?"] = "+2.0E-006"
    assert instrument.read_ti() == pytest.approx(2e-6)


@pytest.mark.parametrize("cls", COUNTERS)
def test_set_channel_sets_that_channel_alone_and_reads_nothing_back(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    instrument.configure(MEASUREMENT)
    first = len(resource.written)
    changed = dataclasses.replace(STOP, level_v=0.75)
    instrument.set_channel(2, changed)
    commands = instrument.channel_commands(2, changed)
    assert resource.written[first:] == ["*IDN?", *commands, *CHECKED]
    assert all(c.startswith(("INP2:", "EVEN2:")) for c in commands)


@pytest.mark.parametrize("cls", COUNTERS)
def test_set_channel_raises_on_a_refused_command(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    resource.refused.add("INP2:COUP")
    with pytest.raises(ScpiError, match="Undefined header"):
        instrument.set_channel(2, STOP)


@pytest.mark.parametrize("cls", COUNTERS)
def test_channel_state_reads_what_the_counter_has(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    stop = dataclasses.replace(
        STOP,
        level_v=12.0,
        attenuation=Attenuation.X10,
        low_pass=True,
        noise_rejection=True,
    )
    instrument.configure(dataclasses.replace(INTERNAL, stop=stop))
    first = len(resource.written)
    assert instrument.channel_state(1) == ChannelState(
        level_v=1.285,
        auto_level=False,
        slope=Slope.POSITIVE,
        coupling=Coupling.DC,
        impedance_ohm=HIGH_IMPEDANCE_OHM,
        attenuation=Attenuation.X1,
        low_pass=False,
        noise_rejection=False,
    )
    assert instrument.channel_state(2) == ChannelState(
        level_v=12.0,
        auto_level=False,
        slope=Slope.NEGATIVE,
        coupling=Coupling.AC,
        impedance_ohm=FIFTY_OHM,
        attenuation=Attenuation.X10,
        low_pass=True,
        noise_rejection=True,
    )
    written = resource.written[first:]
    assert written.count("*IDN?") == 2
    assert all(w.endswith("?") for w in written)


@pytest.mark.parametrize("cls", COUNTERS)
def test_channel_state_reads_values_a_channel_would_refuse(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    instrument.configure(INTERNAL)
    event = cls.EVENT_HEADER.format(c=1)
    resource.answers.update(
        {"INP1:IMP?": "+7.50000000E+001", f"{event}:LEV:AUTO?": "1"}
    )
    state = instrument.channel_state(1)
    assert state.impedance_ohm == 75.0
    assert state.auto_level is True


@pytest.mark.parametrize(
    ("cls", "query", "answer"),
    [(HP53132A, "INP1:ATT?", "+5"), (Keysight53230A, "INP1:RANG?", "+5.00E+002")],
)
def test_channel_state_refuses_an_attenuation_that_is_not_one(
    cls: type[TimeIntervalCounter], query: str, answer: str
) -> None:
    instrument, resource = counter(cls)
    instrument.configure(INTERNAL)
    resource.answers[query] = answer
    with pytest.raises(ValueError, match=query.replace("?", r"\?")):
        instrument.channel_state(1)


def test_the_53230a_range_is_a_whole_attenuation() -> None:
    instrument, resource = counter(Keysight53230A)
    instrument.configure(INTERNAL)
    resource.answers["INP1:RANG?"] = "+7.00000000E+000"
    with pytest.raises(ValueError, match="INP1:RANG"):
        instrument.channel_state(1)


@pytest.mark.parametrize("cls", COUNTERS)
def test_channel_state_refuses_a_channel_the_counter_has_not(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    first = len(resource.written)
    with pytest.raises(ValueError, match="channel 3"):
        instrument.channel_state(3)
    assert resource.written[first:] == []


@pytest.mark.parametrize("cls", COUNTERS)
def test_set_channel_refuses_another_model(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    resource.idn = "FAKE,34401A,0,1"
    first = len(resource.written)
    with pytest.raises(WrongModel, match=f"not a {cls.MODEL}"):
        instrument.set_channel(1, START)
    with pytest.raises(WrongModel, match=f"not a {cls.MODEL}"):
        instrument.channel_state(1)
    assert resource.written[first:] == ["*IDN?", "*IDN?"]


@pytest.mark.parametrize("c", [0, 3])
def test_set_channel_refuses_a_channel_the_counter_has_not(c: int) -> None:
    instrument, resource = counter(HP53132A)
    first = len(resource.written)
    with pytest.raises(ValueError, match=f"channel {c}"):
        instrument.set_channel(c, START)
    assert resource.written[first:] == []


@pytest.mark.parametrize("cls", COUNTERS)
def test_configure_selects_the_timebase_with_auto_off(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    instrument.configure(MEASUREMENT)
    source = resource.written.index("ROSC:SOUR EXT")
    assert resource.written.index("*RST") < source
    if not cls.NONVOLATILE_REFERENCE:
        # The source first: turning auto off first goes to the last selection.
        assert source < resource.written.index("ROSC:SOUR:AUTO OFF")
    assert instrument.reference() is Reference.EXTERNAL
    assert instrument.reference_auto() is False


@pytest.mark.parametrize("cls", COUNTERS)
def test_reference_auto_reads_what_the_counter_has(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    assert instrument.reference_auto() is True
    assert resource.written[-1] == "ROSC:SOUR:AUTO?"


@pytest.mark.parametrize("cls", COUNTERS)
def test_an_internal_reference_is_not_checked(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    instrument.configure(INTERNAL)
    assert "ROSC:EXT:CHEC ONCE" not in resource.written
    assert instrument.reference() is Reference.INTERNAL


@pytest.mark.parametrize("cls", COUNTERS)
def test_configure_checks_an_external_reference_last(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    instrument.configure(MEASUREMENT)
    check = resource.written.index("ROSC:EXT:CHEC ONCE")
    commands = [*instrument.commands(MEASUREMENT), "ROSC:SOUR EXT"]
    assert check > max(resource.written.index(c) for c in commands)
    assert resource.written[check + 1 : check + 3] == CHECKED
    assert instrument.reference() is Reference.EXTERNAL


@pytest.mark.parametrize("cls", COUNTERS)
def test_no_reference_leaves_the_timebase_alone(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    instrument.configure(dataclasses.replace(MEASUREMENT, reference=None))
    assert not any(w.startswith("ROSC") and "?" not in w for w in resource.written)
    assert Measurement(START, STOP).reference is None


class Volatile(Counter):
    """A 53132A: `*RST` turns automatic timebase selection on."""

    def _write(self, message: str) -> None:
        super()._write(message)
        if message == "*RST":
            self.answers["ROSC:SOUR:AUTO?"] = "1"


def volatile(source: str) -> tuple[HP53132A, Volatile]:
    """A 53132A on a timebase `source`, automatic selection off."""
    resource = Volatile(idn=IDN[HP53132A], echo=like_these_counters)
    resource.answers.update({"ROSC:SOUR:AUTO?": "0", "ROSC:SOUR?": source})
    return HP53132A(FakeManager(resource), RESOURCE).open(), resource


@pytest.mark.parametrize("source", list(Reference))
def test_no_reference_sets_a_53132a_timebase_again_after_the_reset(
    source: Reference,
) -> None:
    instrument, resource = volatile(source.value)
    instrument.configure(dataclasses.replace(MEASUREMENT, reference=None))
    written = resource.written
    assert written.index("ROSC:SOUR:AUTO?") < written.index("*RST")
    assert written.index(f"ROSC:SOUR {source.value}") > written.index("*RST")
    assert instrument.reference_auto() is False
    assert instrument.reference() is source
    assert ("ROSC:EXT:CHEC ONCE" in written) is (source is Reference.EXTERNAL)


def test_no_reference_leaves_a_53132a_selecting_its_timebase_itself() -> None:
    instrument, resource = volatile("INT")
    resource.answers["ROSC:SOUR:AUTO?"] = "1"
    instrument.configure(dataclasses.replace(MEASUREMENT, reference=None))
    assert not any(w.startswith("ROSC:SOUR ") for w in resource.written)
    assert instrument.reference_auto() is True


def test_a_53230a_timebase_is_not_read_for_no_reference() -> None:
    instrument, resource = counter(Keysight53230A)
    instrument.configure(dataclasses.replace(MEASUREMENT, reference=None))
    assert not any(w.startswith("ROSC") for w in resource.written)


@pytest.mark.parametrize("cls", COUNTERS)
def test_a_refused_external_source_is_no_external_reference(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    resource.refused.add("ROSC:SOUR")
    with pytest.raises(NoExternalReference, match="no valid external reference"):
        instrument.set_reference(Reference.EXTERNAL)


@pytest.mark.parametrize("cls", COUNTERS)
def test_a_refused_internal_source_is_not_no_external_reference(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    resource.answers["ROSC:SOUR?"] = "EXT"
    resource.refused.add("ROSC:SOUR")
    with pytest.raises(ScpiError) as raised:
        instrument.set_reference(Reference.INTERNAL)
    assert not isinstance(raised.value, NoExternalReference)


@pytest.mark.parametrize("cls", COUNTERS)
def test_an_invalid_external_reference_raises(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    # Stands in for +2009, no valid external timebase.
    resource.refused.add("ROSC:EXT:CHEC")
    with pytest.raises(NoExternalReference, match="no valid external reference"):
        instrument.configure(MEASUREMENT)


def test_the_53132a_checks_the_reference_at_each_measurement_again() -> None:
    instrument, resource = counter(HP53132A)
    instrument.configure(MEASUREMENT)
    check = resource.written.index("ROSC:EXT:CHEC ONCE")
    assert resource.written.index("ROSC:EXT:CHEC ON") > check
    assert resource.written[-3:] == ["ROSC:EXT:CHEC ON", *CHECKED]
    assert instrument.reference_check() is True
    assert resource.written[-1] == "ROSC:EXT:CHEC?"


def test_the_53132a_checks_the_reference_again_after_a_check_that_failed() -> None:
    instrument, resource = counter(HP53132A)
    # Stands in for +2009, no valid external timebase.
    resource.refused.add("ROSC:EXT:CHEC ONCE")
    with pytest.raises(NoExternalReference, match="no valid external reference"):
        instrument.check_reference()
    check = resource.written.index("ROSC:EXT:CHEC ONCE")
    assert resource.written[check + 1 :] == [
        *CHECKED,
        "SYST:ERR?",
        "ROSC:EXT:CHEC ON",
        *CHECKED,
    ]
    assert instrument.reference_check() is True


def test_the_53132a_checks_the_reference_again_after_a_check_not_answered() -> None:
    instrument, resource = counter(HP53132A)
    resource.silent.add("*OPC?")
    with pytest.raises(TimeoutError):
        instrument.check_reference()
    assert "ROSC:EXT:CHEC ON" in resource.written


def test_the_53132a_sets_the_timebase_and_reads_it_back() -> None:
    instrument, resource = counter(HP53132A)
    first = len(resource.written)
    instrument.set_reference(Reference.INTERNAL)
    assert resource.written[first:] == [
        "*IDN?",
        "ROSC:SOUR INT",
        "ROSC:SOUR:AUTO OFF",
        *CHECKED,
        "ROSC:SOUR?",
        "ROSC:SOUR:AUTO?",
    ]


@pytest.mark.parametrize("cls", [HP53132A, Keysight53230A])
def test_a_timebase_that_reads_back_otherwise_raises(
    cls: type[TimeIntervalCounter],
) -> None:
    def stuck(header: str, value: str) -> str:
        """Automatic selection stays on."""
        return "1" if header == "ROSC:SOUR:AUTO" else like_a_counter(header, value)

    instrument, resource = counter(cls, echo=stuck)
    resource.auto_stays = True
    with pytest.raises(SettingsMismatch, match="ROSC:SOUR:AUTO"):
        instrument.set_reference(Reference.INTERNAL)


def test_the_53230a_sets_the_external_reference_frequency() -> None:
    instrument, resource = counter(Keysight53230A)
    resource.answers["ROSC:EXT:FREQ?"] = "+5.00000000E+006"
    instrument.configure(MEASUREMENT)
    assert "ROSC:EXT:FREQ 10000000.0" in resource.written
    assert instrument.reference_frequency_hz() == 10e6
    instrument, resource = counter(Keysight53230A)
    instrument.configure(INTERNAL)
    assert not any(w.startswith("ROSC:EXT:FREQ") for w in resource.written)


@pytest.mark.parametrize("reference", list(Reference))
@pytest.mark.parametrize("cls", COUNTERS)
def test_set_reference_sets_the_timebase_alone(
    cls: type[TimeIntervalCounter], reference: Reference
) -> None:
    instrument, resource = counter(cls)
    first = len(resource.written)
    instrument.set_reference(reference)
    written = resource.written[first:]
    assert instrument.reference() is reference
    assert ("ROSC:EXT:CHEC ONCE" in written) is (reference is Reference.EXTERNAL)
    assert not {"ABOR", "*RST"} & set(written)
    assert not any(w.startswith(("INP", "EVEN")) for w in written)


@pytest.mark.parametrize("cls", COUNTERS)
def test_reference_reads_a_quoted_answer(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    resource.answers["ROSC:SOUR?"] = '"ext"'
    assert instrument.reference() is Reference.EXTERNAL


@pytest.mark.parametrize("ohms", [0.0, 75.0, 1e5])
def test_a_channel_refuses_an_impedance_neither_model_has(ohms: float) -> None:
    with pytest.raises(ValueError, match="impedance"):
        dataclasses.replace(START, impedance_ohm=ohms)


@pytest.mark.parametrize(
    ("volts", "attenuation"),
    [(5.13, Attenuation.X1), (-5.13, Attenuation.X1), (51.3, Attenuation.X10)],
)
def test_a_channel_refuses_a_level_beyond_its_range(
    volts: float, attenuation: Attenuation
) -> None:
    with pytest.raises(ValueError, match="level"):
        dataclasses.replace(START, level_v=volts, attenuation=attenuation)


def test_x10_attenuation_widens_the_level_range() -> None:
    wide = dataclasses.replace(START, level_v=-51.25, attenuation=Attenuation.X10)
    assert wide.level_v == -51.25


# The input settings as each model spells them: attenuation x10, the filter
# on and noise rejection on, on channel 2.
WIDE_FILTERED_QUIET = {
    Keysight53230A: ["INP2:RANG 50", "INP2:FILT ON", "INP2:NREJ ON"],
    HP53132A: ["INP2:ATT 10", "INP2:FILT ON", "EVEN2:HYST:REL 100"],
}
# The same at their defaults, on channel 1: x1, the filter and noise
# rejection off.
DEFAULT_INPUT = {
    Keysight53230A: ["INP1:RANG 5", "INP1:FILT OFF", "INP1:NREJ OFF"],
    HP53132A: ["INP1:ATT 1", "INP1:FILT OFF", "EVEN1:HYST:REL 0"],
}


@pytest.mark.parametrize("cls", COUNTERS)
def test_input_settings_are_sent(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    stop = dataclasses.replace(
        STOP,
        level_v=12.0,
        attenuation=Attenuation.X10,
        low_pass=True,
        noise_rejection=True,
    )
    instrument.configure(dataclasses.replace(INTERNAL, stop=stop))
    for command in [*WIDE_FILTERED_QUIET[cls], *DEFAULT_INPUT[cls]]:
        assert command in resource.written


def test_the_53230a_sets_the_probe_factor_before_the_range() -> None:
    instrument, resource = counter(Keysight53230A)
    instrument.configure(INTERNAL)
    probe = resource.written.index("INP1:PROB 1")
    assert probe < resource.written.index("INP1:RANG 5")
    assert instrument.probe(1) == 1
    assert resource.written[-1] == "INP1:PROB?"


def test_the_53230a_takes_one_reading_a_trigger() -> None:
    instrument, resource = counter(Keysight53230A)
    instrument.configure(INTERNAL)
    for command in ("SAMP:COUN 1", "TRIG:COUN 1", "TRIG:SOUR IMM"):
        assert command in resource.written
    assert instrument.sample_count() == 1
    assert instrument.trigger_count() == 1
    assert resource.written[-2:] == ["SAMP:COUN?", "TRIG:COUN?"]


def test_the_53132a_measures_once_a_read() -> None:
    instrument, resource = counter(HP53132A)
    instrument.configure(INTERNAL)
    assert "INIT:CONT OFF" in resource.written
    assert "TINT:ARM:STOP:SOUR IMM" in resource.written
    assert instrument.continuous() is False
    assert resource.written[-1] == "INIT:CONT?"


@pytest.mark.parametrize(
    ("firmware", "quiet", "sensitive"), [("4613", 100, 0), ("3402", 0, 100)]
)
def test_the_53132a_hysteresis_follows_its_firmware(
    firmware: str, quiet: int, sensitive: int
) -> None:
    instrument, resource = counter(HP53132A)
    resource.idn = f"HEWLETT-PACKARD,53132A,0,{firmware}"
    start = dataclasses.replace(START, noise_rejection=True)
    instrument.configure(dataclasses.replace(INTERNAL, start=start))
    assert f"EVEN1:HYST:REL {quiet}" in resource.written
    assert f"EVEN2:HYST:REL {sensitive}" in resource.written
    assert instrument.channel_state(1).noise_rejection is True
    assert instrument.channel_state(2).noise_rejection is False


@pytest.mark.parametrize("firmware", ["4613", "3402"])
def test_the_53132a_raises_on_a_hysteresis_between_least_and_most(
    firmware: str,
) -> None:
    instrument, resource = counter(HP53132A)
    resource.idn = f"HEWLETT-PACKARD,53132A,0,{firmware}"
    instrument.configure(INTERNAL)
    resource.answers["EVEN1:HYST:REL?"] = "+50"
    with pytest.raises(ValueError, match="EVEN1:HYST:REL. answered '\\+50'"):
        instrument.channel_state(1)


@pytest.mark.parametrize(
    ("firmware", "answer", "on"),
    [("4613", "+100", True), ("4613", "+0", False), ("3402", "+0", True)],
)
def test_the_53132a_reads_noise_rejection_at_either_end(
    firmware: str, answer: str, on: bool
) -> None:
    instrument, resource = counter(HP53132A)
    resource.idn = f"HEWLETT-PACKARD,53132A,0,{firmware}"
    instrument.configure(INTERNAL)
    resource.answers["EVEN1:HYST:REL?"] = answer
    assert instrument.channel_state(1).noise_rejection is on


# How each model spells arming on an external edge, negative-going.
EXTERNAL_ARM = {
    Keysight53230A: ["TINT:GATE:SOUR EXT", "TINT:GATE:POL NEG"],
    HP53132A: ["TINT:ARM:STAR:SOUR EXT", "TINT:ARM:STAR:SLOP NEG"],
}
# The same at the default: at once, slope positive.
IMMEDIATE_ARM = {
    Keysight53230A: ["TINT:GATE:SOUR IMM", "TINT:GATE:POL POS"],
    HP53132A: ["TINT:ARM:STAR:SOUR IMM", "TINT:ARM:STAR:SLOP POS"],
}


@pytest.mark.parametrize("external", [False, True])
@pytest.mark.parametrize("cls", COUNTERS)
def test_arming_is_set_and_arm_reads_it(
    cls: type[TimeIntervalCounter], external: bool
) -> None:
    instrument, resource = counter(cls)
    arm = Arm(ArmSource.EXTERNAL, Slope.NEGATIVE) if external else Arm()
    instrument.configure(dataclasses.replace(INTERNAL, arm=arm))
    commands = (EXTERNAL_ARM if external else IMMEDIATE_ARM)[cls]
    for command in commands:
        assert command in resource.written
    queries = [f"{command.split(' ', 1)[0]}?" for command in commands]
    assert not set(queries) & set(resource.written)
    assert instrument.arm() == ArmState(source=arm.source, slope=arm.slope)
    assert resource.written[-2:] == queries


@pytest.mark.parametrize("cls", COUNTERS)
def test_the_timeout_sets_how_long_the_resource_waits(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    instrument.configure(dataclasses.replace(INTERNAL, timeout_s=20.0))
    assert resource.timeout == instrument.resource_timeout_s(20.0) * 1000
    assert resource.timeout >= 20.0 * 1000


def test_the_53230a_times_out_on_its_own_first_at_any_timeout() -> None:
    instrument, resource = counter(Keysight53230A)
    instrument.configure(dataclasses.replace(INTERNAL, timeout_s=20.0))
    assert "SYST:TIM 20.0" in resource.written
    assert "SYST:TIM?" not in resource.written
    assert resource.timeout > 20.0 * 1000
    assert instrument.timeout_s() == 20.0


@pytest.mark.parametrize("seconds", [0.0, 0.005, 2001.0])
def test_a_measurement_refuses_a_timeout_out_of_range(seconds: float) -> None:
    with pytest.raises(ValueError, match="timeout"):
        dataclasses.replace(INTERNAL, timeout_s=seconds)


def test_the_53230a_writes_no_timebase_setting_it_already_has() -> None:
    instrument, resource = counter(Keysight53230A)
    resource.answers.update({"ROSC:SOUR:AUTO?": "0", "ROSC:SOUR?": "EXT"})
    instrument.configure(MEASUREMENT)
    timebase = [w for w in resource.written if w.startswith("ROSC:")]
    assert [w for w in timebase if not w.endswith("?")] == ["ROSC:EXT:CHEC ONCE"]
    # Read before, automatic selection for the source too, and again after.
    assert [w for w in timebase if w.endswith("?")] == [
        "ROSC:EXT:FREQ?",
        "ROSC:SOUR:AUTO?",
        "ROSC:SOUR?",
        "ROSC:SOUR:AUTO?",
        "ROSC:EXT:FREQ?",
        "ROSC:SOUR?",
        "ROSC:SOUR:AUTO?",
    ]


def test_the_53230a_writes_a_source_that_automatic_selection_chose() -> None:
    instrument, resource = counter(Keysight53230A)
    resource.answers.update({"ROSC:SOUR:AUTO?": "1", "ROSC:SOUR?": "EXT"})
    instrument.set_reference(Reference.EXTERNAL)
    written = resource.written
    assert written.index("ROSC:SOUR EXT") < written.index("ROSC:SOUR?")


def test_the_53230a_writes_only_the_timebase_setting_that_differs() -> None:
    instrument, resource = counter(Keysight53230A)
    resource.answers["ROSC:SOUR:AUTO?"] = "0"
    instrument.configure(MEASUREMENT)
    commands = [
        w for w in resource.written if w.startswith("ROSC:") and not w.endswith("?")
    ]
    assert commands == ["ROSC:SOUR EXT", "ROSC:EXT:CHEC ONCE"]


def test_the_53230a_selecting_a_source_leaves_automatic_selection_unwritten() -> None:
    instrument, resource = counter(Keysight53230A)
    first = len(resource.written)
    instrument.set_reference(Reference.INTERNAL)
    # Selecting the source turned automatic selection off.
    assert resource.written[first:] == [
        "*IDN?",
        "ROSC:SOUR:AUTO?",
        "ROSC:SOUR INT",
        *CHECKED,
        "ROSC:SOUR:AUTO?",
        "ROSC:SOUR?",
        "ROSC:SOUR:AUTO?",
    ]


def test_the_53230a_reads_each_timebase_setting_before_writing_it() -> None:
    instrument, resource = counter(Keysight53230A)
    resource.auto_stays = True
    resource.answers["ROSC:EXT:FREQ?"] = "+5.00000000E+006"
    first = len(resource.written)
    instrument.set_reference(Reference.EXTERNAL)
    assert resource.written[first:] == [
        "*IDN?",
        "ROSC:EXT:FREQ?",
        "ROSC:EXT:FREQ 10000000.0",
        *CHECKED,
        "ROSC:SOUR:AUTO?",
        "ROSC:SOUR EXT",
        *CHECKED,
        "ROSC:SOUR:AUTO?",
        "ROSC:SOUR:AUTO OFF",
        *CHECKED,
        "ROSC:EXT:FREQ?",
        "ROSC:SOUR?",
        "ROSC:SOUR:AUTO?",
        "ROSC:EXT:CHEC ONCE",
        *CHECKED,
    ]


def test_the_53230a_refused_timebase_setting_raises() -> None:
    instrument, resource = counter(Keysight53230A)
    resource.auto_stays = True
    resource.refused.add("ROSC:SOUR:AUTO")
    with pytest.raises(ScpiError, match="Undefined header"):
        instrument.set_reference(Reference.INTERNAL)


def test_the_53230a_refused_reference_frequency_is_not_no_external_reference() -> None:
    instrument, resource = counter(Keysight53230A)
    resource.answers["ROSC:EXT:FREQ?"] = "+5.00000000E+006"
    resource.refused.add("ROSC:EXT:FREQ")
    with pytest.raises(ScpiError, match="Undefined header") as raised:
        instrument.set_reference(Reference.EXTERNAL)
    assert not isinstance(raised.value, NoExternalReference)


def test_the_53132a_writes_every_timebase_setting() -> None:
    instrument, resource = counter(HP53132A)
    resource.answers.update({"ROSC:SOUR:AUTO?": "0", "ROSC:SOUR?": "EXT"})
    instrument.configure(MEASUREMENT)
    assert "ROSC:SOUR:AUTO OFF" in resource.written
    assert "ROSC:SOUR EXT" in resource.written


def run(
    cls: type[TimeIntervalCounter],
    resource: FakeResource,
    monkeypatch: pytest.MonkeyPatch,
    *argv: str,
) -> None:
    """The model's command, at `resource`."""
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda _: FakeManager(resource))
    main = importlib.import_module(cls.__module__).main
    assert main(["--resource", RESOURCE, *argv]) == 0


@pytest.mark.parametrize("cls", COUNTERS)
def test_the_command_s_status_prints_the_settings_read_back(
    cls: type[TimeIntervalCounter],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    instrument, resource = counter(cls)
    instrument.configure(INTERNAL)
    sent = len(resource.written)
    run(cls, resource, monkeypatch, "status")
    # Opening clears the status; status itself only asks.
    assert [w for w in resource.written[sent:] if not w.endswith("?")] == ["*CLS"]
    assert capsys.readouterr().out.splitlines() == [
        "function: TINT",
        (
            "CH1 1.285 V, 1e+06 ohm, positive edge, DC coupled, x1 attenuation,"
            " low-pass off, noise rejection off, auto level off"
        ),
        (
            "CH2 1.435 V, 50 ohm, negative edge, AC coupled, x1 attenuation,"
            " low-pass off, noise rejection off, auto level off"
        ),
        "time interval arm: immediate, positive edge",
        "timebase: internal, automatic selection off",
    ]


@pytest.mark.parametrize("cls", COUNTERS)
def test_the_command_s_read_prints_each_reading_and_none_for_none(
    cls: type[TimeIntervalCounter],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, resource = counter(cls)
    answers = iter([TI_S, "+9.91000000000E+037"])
    answer = resource._answer
    timeouts: list[float] = []

    def reading(query: str) -> str:
        if query == "READ?":
            timeouts.append(resource.timeout)
            return next(answers)
        return answer(query)

    resource._answer = reading  # type: ignore[method-assign]
    run(cls, resource, monkeypatch, "read", "--count", "2", "--timeout", "3")
    assert capsys.readouterr().out == "1.23456789012e-06\nnone\n"
    assert timeouts == [3 * MS_PER_S] * 2


@pytest.mark.parametrize("cls", COUNTERS)
def test_the_command_s_read_waits_the_model_s_timeout_by_default(
    cls: type[TimeIntervalCounter], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, resource = counter(cls)
    resource.answers["READ?"] = TI_S
    answer = resource._answer
    timeouts: list[float] = []

    def reading(query: str) -> str:
        if query == "READ?":
            timeouts.append(resource.timeout)
        return answer(query)

    resource._answer = reading  # type: ignore[method-assign]
    run(cls, resource, monkeypatch, "read")
    assert timeouts == [cls.TIMEOUT_S * MS_PER_S]


# What select() sends before the function.
ONE_READING = {
    HP53132A: [
        "ABOR",
        "INIT:CONT OFF",
        "ABOR",
        "EVEN1:LEV:REL 50",
        "EVEN2:LEV:REL 50",
    ],
    Keysight53230A: ["ABOR", "SAMP:COUN 1", "TRIG:COUN 1"],
}
# A gate time of 2 s, for frequency and for totalize.
GATES = {
    (HP53132A, "FREQ"): ["FREQ:ARM:STOP:SOUR TIM", "FREQ:ARM:STOP:TIM 2.0"],
    (HP53132A, "TOT"): ["TOT:ARM:STOP:SOUR TIM", "TOT:ARM:STOP:TIM 2.0"],
    (Keysight53230A, "FREQ"): ["FREQ:GATE:SOUR TIME", "FREQ:GATE:TIME 2.0"],
    (Keysight53230A, "TOT"): ["TOT:GATE:SOUR TIME", "TOT:GATE:TIME 2.0"],
}


@pytest.mark.parametrize("cls", COUNTERS)
def test_select_sends_the_function_alone_and_resets_nothing(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    sent = len(resource.written)
    instrument.select(Function.PERIOD)
    assert resource.written[sent:] == [
        "*IDN?",
        *ONE_READING[cls],
        ':FUNC "PER 1"',
        *CHECKED,
    ]


@pytest.mark.parametrize("cls", COUNTERS)
@pytest.mark.parametrize(
    ("function", "channels", "sent", "node"),
    [
        (Function.FREQUENCY, (3,), "FREQ 3", "FREQ"),
        (Function.FREQUENCY_RATIO, (3, 1), "FREQ:RAT 3,1", "FREQ"),
        (Function.PERIOD, (2,), "PER 2", "FREQ"),
        (Function.TOTALIZE, None, "TOT 1", "TOT"),
    ],
)
def test_select_sets_the_gate_after_the_function(
    cls: type[TimeIntervalCounter],
    function: Function,
    channels: tuple[int, ...] | None,
    sent: str,
    node: str,
) -> None:
    instrument, _ = counter(cls)
    assert instrument.select_commands(function, channels=channels, gate_time_s=2.0) == [
        f':FUNC "{sent}"',
        *GATES[cls, node],
    ]


@pytest.mark.parametrize("cls", COUNTERS)
def test_every_function_is_selected_on_each_of_its_channels(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, _ = counter(cls)
    for function, possible in cls.FUNCTIONS.items():
        for channels in possible:
            instrument.select(function, channels=channels)
            assert instrument.function().startswith(function)


@pytest.mark.parametrize("cls", COUNTERS)
@pytest.mark.parametrize(
    ("function", "channels", "gate_time_s", "message"),
    [
        (Function.TIME_INTERVAL, None, 1.0, "no gate time"),
        (Function.PERIOD, None, 1001.0, "gate time"),
        (Function.PERIOD, None, 1e-7, "gate time"),
        (Function.PERIOD, (1, 2), None, "channels 1,2: not one of 1 2 3"),
        (Function.PHASE, (1,), None, "channels 1: not one of 1,2"),
    ],
)
def test_select_refuses_before_sending_anything(
    cls: type[TimeIntervalCounter],
    function: Function,
    channels: tuple[int, ...] | None,
    gate_time_s: float | None,
    message: str,
) -> None:
    instrument, resource = counter(cls)
    sent = len(resource.written)
    with pytest.raises(ValueError, match=message):
        instrument.select(function, channels=channels, gate_time_s=gate_time_s)
    assert resource.written[sent:] == []


def test_select_refuses_a_function_the_model_lacks() -> None:
    instrument, _ = counter(Keysight53230A)
    with pytest.raises(ValueError, match="53230A: no function RISE_TIME"):
        instrument.select(Function.RISE_TIME)


@pytest.mark.parametrize("cls", COUNTERS)
def test_a_refused_function_raises(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    resource.refused.add(":FUNC")
    with pytest.raises(ScpiError, match="Undefined header"):
        instrument.select(Function.FREQUENCY, channels=(3,))


@pytest.mark.parametrize("cls", COUNTERS)
def test_gate_time_is_the_function_s(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    instrument.select(Function.FREQUENCY_RATIO, gate_time_s=2.0)
    resource.answers[":FUNC?"] = '"FREQ:RAT 2,1"'
    assert instrument.gate_time_s() == 2.0
    resource.answers[":FUNC?"] = '"PHAS"'
    assert instrument.gate_time_s() is None


@pytest.mark.parametrize("cls", COUNTERS)
def test_change_channel_sends_what_is_given_alone(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    sent = len(resource.written)
    instrument.change_channel(2, ChannelChange(level_v=12.0, coupling=Coupling.DC))
    event = cls.EVENT_HEADER.format(c=2)
    assert resource.written[sent:] == [
        "*IDN?",
        "INP2:COUP DC",
        f"{event}:LEV:AUTO OFF",
        f"{event}:LEV 12.0",
        *CHECKED,
    ]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"level_v": 51.3}, "beyond"),
        ({"level_v": 6.0, "attenuation": Attenuation.X1}, "beyond"),
        ({"level_v": 1.0, "auto_level": True}, "auto level on"),
        ({"impedance_ohm": 75.0}, "impedance"),
    ],
)
def test_a_change_refuses_what_no_counter_takes(
    change: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        ChannelChange(**change)


@pytest.mark.parametrize("cls", COUNTERS)
def test_the_command_s_configure_sends_what_is_given(
    cls: type[TimeIntervalCounter], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, resource = counter(cls)
    sent = len(resource.written)
    argv = ["configure", "frequency-ratio", "--channels", "2,1", "--gate-time", "2"]
    argv += ["--impedance-1", "50", "--attenuation-1", "10", "--slope-1", "negative"]
    argv += ["--level-2", "-100m", "--low-pass-2", "on", "--noise-rejection-2", "off"]
    run(cls, resource, monkeypatch, *argv)
    settings = [
        w for w in resource.written[sent:] if not w.endswith("?") and w != "*CLS"
    ]
    instrument, _ = counter(cls)
    one = ChannelChange(
        impedance_ohm=FIFTY_OHM, attenuation=Attenuation.X10, slope=Slope.NEGATIVE
    )
    two = ChannelChange(level_v=-0.1, low_pass=True, noise_rejection=False)
    assert settings == [
        *ONE_READING[cls],
        ':FUNC "FREQ:RAT 2,1"',
        *GATES[cls, "FREQ"],
        *instrument.change_commands(1, one),
        *instrument.change_commands(2, two),
    ]


@pytest.mark.parametrize("cls", COUNTERS)
def test_the_command_s_configure_sets_auto_level(
    cls: type[TimeIntervalCounter], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, resource = counter(cls)
    run(cls, resource, monkeypatch, "configure", "period", "--auto-level-1", "on")
    assert f"{cls.EVENT_HEADER.format(c=1)}:LEV:AUTO ON" in resource.written


@pytest.mark.parametrize("cls", COUNTERS)
def test_the_command_s_configure_refuses_a_change_before_sending_anything(
    cls: type[TimeIntervalCounter], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, resource = counter(cls)
    argv = ("configure", "period", "--level-1", "1", "--auto-level-1", "on")
    with pytest.raises(ValueError, match="auto level on"):
        run(cls, resource, monkeypatch, *argv)
    assert "ABOR" not in resource.written


@pytest.mark.parametrize("cls", COUNTERS)
@pytest.mark.parametrize(
    ("gate", "waited_s"), [("+1.00000000E+001", 10.0), ("+9.90000000E+037", 0.0)]
)
def test_the_command_s_read_waits_the_gate_time_too(
    cls: type[TimeIntervalCounter],
    gate: str,
    waited_s: float,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resource = counter(cls)
    resource.answers[":FUNC?"] = '"TOT"'
    resource.answers[f"{cls.GATE_TIME.format(node='TOT')}?"] = gate
    resource.answers["READ?"] = "+1.0E+007"
    answer = resource._answer
    timeouts: list[float] = []

    def reading(query: str) -> str:
        if query == "READ?":
            timeouts.append(resource.timeout)
        return answer(query)

    resource._answer = reading  # type: ignore[method-assign]
    run(cls, resource, monkeypatch, "read")
    assert timeouts == [(cls.TIMEOUT_S + waited_s) * MS_PER_S]


@pytest.mark.parametrize("cls", COUNTERS)
def test_the_command_s_status_prints_the_gate_time(
    cls: type[TimeIntervalCounter],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    instrument, resource = counter(cls)
    instrument.configure(INTERNAL)
    instrument.select(Function.PERIOD, gate_time_s=0.5)
    run(cls, resource, monkeypatch, "status")
    assert capsys.readouterr().out.splitlines()[:2] == [
        "function: PER 1",
        "gate time: 0.5 s",
    ]


@pytest.mark.parametrize(
    ("function", "query"),
    [
        ("FREQ", "READ:FREQ?"),
        ("PER 1", "READ:PER?"),
        ("FREQ:RAT 1,2", "READ?"),
        ("TINT", "READ?"),
    ],
)
def test_the_53132a_is_asked_for_a_frequency_or_a_period_by_name(
    function: str, query: str
) -> None:
    instrument, resource = counter(HP53132A)
    resource.answers[":FUNC?"] = f'"{function}"'
    resource.answers[query] = "+1.00000000380E-007"
    assert instrument.reading() == 1.0000000038e-07
    assert [w for w in resource.written if w.startswith("READ")] == [query]
