from collections.abc import Callable
from types import ModuleType
from typing import Any, TypeVar

import pytest
import pyvisa
from fake_scpi import FakeManager, FakeResource

from ee_instruments import hp_34401a, keithley_2015
from ee_instruments.dmm import (
    Dmm,
    Function,
    Terminals,
    TriggerSource,
    TriggerState,
    _same_function,
)
from ee_instruments.hp_34401a import HP34401A, Statistics
from ee_instruments.keithley_2015 import (
    ACQUIRE_FUNDAMENTAL,
    Distortion,
    DistortionState,
    DistortionUnit,
    Fundamental,
    Keithley2015,
    NoFundamental,
    Shaping,
)
from ee_instruments.scpi import ScpiError

RESOURCE = "TCPIP::gateway::gpib0,22::INSTR"

# What an acquisition sets, once a reading has ranged the meter.
ACQUISITION = [":SENS:DIST:FREQ 12345.0", ACQUIRE_FUNDAMENTAL]

D = TypeVar("D", bound=Dmm)


def short_forms(header: str, value: str) -> str:
    """How a SCPI meter answers: a function in its short form, quoted."""
    if header == ":SENS:FUNC":
        mnemonics = value.strip("'").split(":")
        return (
            '"'
            + ":".join("".join(c for c in m if not c.islower()) for m in mnemonics)
            + '"'
        )
    return value


def opened(
    cls: type[D], echo: Callable[[str, str], str] = short_forms
) -> tuple[D, FakeResource]:
    resource = FakeResource(echo=echo)
    return cls(FakeManager(resource), RESOURCE).open(), resource


class Fake2015(FakeResource):
    """A 2015 with a signal of `signal_hz`, or none.  An acquisition finds it
    only once a reading has ranged the meter, and says nothing if not."""

    def __init__(self, signal_hz: float | None = 1000.008) -> None:
        super().__init__(echo=short_forms)
        self.signal_hz = signal_hz
        self.ranged = False
        self.answers[":READ?"] = "-2.0E+01"

    def _write(self, message: str) -> None:
        super()._write(message)
        if message in ("*RST", ":SENS:DIST:RANG:AUTO ON"):
            self.ranged = False
        elif message == ":READ?":
            self.ranged = True
        elif message == ACQUIRE_FUNDAMENTAL and self.ranged and self.signal_hz:
            self.answers[":SENS:DIST:FREQ?"] = str(self.signal_hz)


def settings_sent(written: list[str]) -> list[str]:
    """The :SENS commands written, without the queries."""
    return [w for w in written if w.startswith(":SENS") and not w.endswith("?")]


def opened_2015(resource: Fake2015 | None = None) -> tuple[Keithley2015, Fake2015]:
    if resource is None:
        resource = Fake2015()
    return Keithley2015(FakeManager(resource), RESOURCE).open(), resource


def meter(
    echo: Callable[[str, str], str] = short_forms,
) -> tuple[Dmm, FakeResource]:
    return opened(Dmm, echo)


@pytest.mark.parametrize(
    "function, header",
    [
        (Function.DC_VOLTS, "VOLT:DC"),
        (Function.AC_CURRENT, "CURR:AC"),
        (Function.FOUR_WIRE_RESISTANCE, "FRES"),
    ],
)
def test_a_functions_header_is_its_short_form(function: Function, header: str) -> None:
    assert function.header == header


def test_configure_sets_a_function_auto_ranged_and_reads_nothing_back() -> None:
    dmm, resource = meter()
    sent = len(resource.written)
    dmm.configure(Function.DC_VOLTS, nplc=10)
    assert resource.written[sent:] == [
        ":SENS:FUNC 'VOLTage:DC'",
        ":SENS:VOLT:DC:RANG:AUTO ON",
        ":SENS:VOLT:DC:NPLC 10.0",
        "*OPC?",
        "SYST:ERR?",
    ]


def test_a_refused_setting_raises() -> None:
    dmm, resource = meter()
    resource.refused.add(":SENS:VOLT:DC:NPLC")
    with pytest.raises(ScpiError, match="Undefined header"):
        dmm.configure(Function.DC_VOLTS, nplc=10)


@pytest.mark.parametrize(
    "answer, function",
    [
        ('"VOLT"', Function.DC_VOLTS),
        ('"VOLT:DC"', Function.DC_VOLTS),
        ('"VOLT:AC"', Function.AC_VOLTS),
        ('"FRES"', Function.FOUR_WIRE_RESISTANCE),
    ],
)
def test_function_reads_the_one_selected(answer: str, function: Function) -> None:
    dmm, resource = meter()
    resource.answers[":SENS:FUNC?"] = answer
    assert dmm.function() is function


def test_function_raises_on_one_it_does_not_know() -> None:
    dmm, resource = meter()
    resource.answers[":SENS:FUNC?"] = '"DIST"'
    with pytest.raises(ValueError, match="DIST"):
        dmm.function()


def test_getters_read_a_functions_settings() -> None:
    dmm, resource = meter()
    resource.answers.update(
        {
            ":SENS:VOLT:DC:RANG?": "+1.00000000E+01",
            ":SENS:VOLT:DC:RANG:AUTO?": "0",
            ":SENS:VOLT:DC:NPLC?": "+1.00000000E+01",
            ":SENS:FREQ:APER?": "+1.00000000E-01",
        }
    )
    assert dmm.range_(Function.DC_VOLTS) == 10.0
    assert dmm.auto_range(Function.DC_VOLTS) is False
    assert dmm.nplc(Function.DC_VOLTS) == 10.0
    assert dmm.aperture_s(Function.FREQUENCY) == 0.1


def test_a_given_range() -> None:
    dmm, resource = meter()
    dmm.configure(Function.RESISTANCE, range_=1e3)
    assert ":SENS:RES:RANG 1000.0" in resource.written


@pytest.mark.parametrize("function", [Function.FREQUENCY, Function.PERIOD])
def test_frequency_and_period_have_no_range(function: Function) -> None:
    dmm, resource = meter()
    dmm.configure(function)
    assert not any(
        ":RANG" in w or ":NPLC" in w or ":APER" in w for w in resource.written
    )


def test_an_aperture() -> None:
    dmm, resource = meter()
    dmm.configure(Function.PERIOD, aperture_s=0.1)
    assert ":SENS:FUNC 'PERiod'" in resource.written
    assert ":SENS:PER:APER 0.1" in resource.written


@pytest.mark.parametrize(
    "function, settings, match",
    [
        (Function.FREQUENCY, {"range_": 10.0}, "no range"),
        (Function.PERIOD, {"nplc": 1.0}, "NPLC"),
        (Function.DC_VOLTS, {"aperture_s": 0.1}, "no aperture"),
    ],
)
def test_a_setting_the_function_lacks_raises_before_sending(
    function: Function, settings: dict[str, float], match: str
) -> None:
    dmm, resource = meter()
    sent = len(resource.written)
    with pytest.raises(ValueError, match=match):
        dmm.configure(function, **settings)
    assert len(resource.written) == sent


def test_every_function_but_the_counted_takes_an_integration_time() -> None:
    assert Dmm.NPLC_FUNCTIONS.isdisjoint({Function.FREQUENCY, Function.PERIOD})
    assert len(Dmm.NPLC_FUNCTIONS) == len(Function) - 2
    dmm, resource = meter()
    dmm.configure(Function.AC_VOLTS, nplc=1.0)
    assert ":SENS:VOLT:AC:NPLC 1.0" in resource.written


@pytest.mark.parametrize(
    "expected, answer, matches",
    [
        ("VOLTage:DC", '"VOLT"', True),
        ("CURRent:DC", '"CURR:DC"', True),
        ("VOLTage:AC", '"VOLT"', False),
        ("VOLTage:DC", '"VOLT:AC"', False),
    ],
)
def test_a_function_may_be_read_back_without_its_dc_node(
    expected: str, answer: str, matches: bool
) -> None:
    assert _same_function(expected, answer) is matches


def test_a_reading() -> None:
    dmm, resource = meter()
    resource.answers[":READ?"] = "+1.23456E+00"
    assert dmm.read_value() == pytest.approx(1.23456)


@pytest.mark.parametrize(
    "answer", ["+9.90000000E+37", "-9.90000000E+37", "+9.91000000E+37"]
)
def test_an_overload_is_none(answer: str) -> None:
    dmm, resource = meter()
    resource.answers[":READ?"] = answer
    assert dmm.read_value() is None
    resource.answers[":READ?"] = resource.answers[":FETC?"] = f"+1.0E+00,{answer}"
    assert dmm.read_values() == [1.0, None]
    assert dmm.fetch_values() == [1.0, None]


def test_triggering_by_default() -> None:
    dmm, resource = meter()
    dmm.configure_trigger()
    for command in (
        ":TRIG:SOUR IMMediate",
        ":TRIG:COUN 1",
        ":SAMP:COUN 1",
        ":TRIG:DEL:AUTO ON",
    ):
        assert command in resource.written
    assert not any(
        w.startswith(":TRIG:DEL") and "AUTO" not in w for w in resource.written
    )


def test_triggering_with_a_delay() -> None:
    dmm, resource = meter()
    dmm.configure_trigger(source=TriggerSource.BUS, delay_s=0.5, count=3, samples=4)
    for command in (
        ":TRIG:SOUR BUS",
        ":TRIG:COUN 3",
        ":SAMP:COUN 4",
        ":TRIG:DEL:AUTO OFF",
        ":TRIG:DEL 0.5",
    ):
        assert command in resource.written
    # The delay is set after auto delay is turned off.
    assert resource.written.index(":TRIG:DEL 0.5") > resource.written.index(
        ":TRIG:DEL:AUTO OFF"
    )


def test_trigger_state_reads_short_forms_and_scientific_counts() -> None:
    dmm, resource = meter()
    resource.answers.update(
        {
            ":TRIG:SOUR?": "EXT",
            ":TRIG:COUN?": "+2.00000000E+00",
            ":SAMP:COUN?": "+3",
            ":TRIG:DEL:AUTO?": "0",
            ":TRIG:DEL?": "+1.23460000E-02",
        }
    )
    assert dmm.trigger_state() == TriggerState(
        source=TriggerSource.EXTERNAL,
        count=2,
        samples=3,
        auto_delay=False,
        delay_s=0.012346,
    )


@pytest.mark.parametrize(
    "settings, match",
    [
        ({"count": 0}, "trigger count 0 not from 1 to"),
        ({"samples": 0}, "sample count 0 not from 1 to"),
        ({"delay_s": -1.0}, "trigger delay -1.0 s not from 0 to"),
    ],
)
def test_a_trigger_setting_out_of_range_raises_before_sending(
    settings: dict[str, Any], match: str
) -> None:
    dmm, resource = meter()
    sent = len(resource.written)
    with pytest.raises(ValueError, match=match):
        dmm.configure_trigger(**settings)
    assert len(resource.written) == sent


@pytest.mark.parametrize(
    "cls, settings",
    [
        (HP34401A, {"count": 50001}),
        (HP34401A, {"samples": 50001}),
        (HP34401A, {"delay_s": 3601.0}),
        (Keithley2015, {"count": 10000}),
        (Keithley2015, {"samples": 1025}),
        (Keithley2015, {"delay_s": 1e6}),
    ],
)
def test_a_model_refuses_a_trigger_setting_past_its_limits(
    cls: type[Dmm], settings: dict[str, Any]
) -> None:
    dmm, resource = opened(cls)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="not from"):
        dmm.configure_trigger(**settings)
    assert len(resource.written) == sent


@pytest.mark.parametrize(
    "cls, settings",
    [
        (HP34401A, {"count": 50000, "samples": 50000, "delay_s": 3600.0}),
        (Keithley2015, {"count": 9999, "samples": 1024, "delay_s": 999999.999}),
    ],
)
def test_a_model_takes_trigger_settings_at_its_limits(
    cls: type[Dmm], settings: dict[str, Any]
) -> None:
    dmm, _ = opened(cls)
    dmm.configure_trigger(**settings)


def test_keithley_2015_turns_continuous_initiation_off_first() -> None:
    k, resource = opened(Keithley2015)
    sent = len(resource.written)
    k.configure_trigger()
    assert resource.written[sent] == ":INIT:CONT OFF"


@pytest.mark.parametrize(
    "cls, header",
    [
        (Dmm, ":SENS:ZERO:AUTO"),
        (HP34401A, ":SENS:ZERO:AUTO"),
        (Keithley2015, ":SYST:AZER:STAT"),
    ],
)
@pytest.mark.parametrize("on, state", [(True, "ON"), (False, "OFF")])
def test_autozero(cls: type[Dmm], header: str, on: bool, state: str) -> None:
    dmm, resource = opened(
        cls, echo=lambda header, value: "1" if value == "ON" else "0"
    )
    dmm.set_autozero(on)
    assert f"{header} {state}" in resource.written
    assert dmm.autozero() is on
    assert resource.written[-1] == f"{header}?"


@pytest.mark.parametrize(
    "cls, query, answer, terminals",
    [
        (HP34401A, ":ROUT:TERM?", "FRON", Terminals.FRONT),
        (HP34401A, ":ROUT:TERM?", "REAR", Terminals.REAR),
        (Keithley2015, ":SYST:FRSW?", "1", Terminals.FRONT),
        (Keithley2015, ":SYST:FRSW?", "0", Terminals.REAR),
    ],
)
def test_terminals(
    cls: type[Dmm], query: str, answer: str, terminals: Terminals
) -> None:
    dmm, resource = opened(cls)
    resource.answers[query] = answer
    assert dmm.terminals() is terminals


@pytest.mark.parametrize(
    "cls, query", [(HP34401A, ":ROUT:TERM?"), (Keithley2015, ":SYST:FRSW?")]
)
def test_terminals_neither_raises(cls: type[Dmm], query: str) -> None:
    dmm, resource = opened(cls)
    resource.answers[query] = "SIDE"
    with pytest.raises(ValueError, match="SIDE"):
        dmm.terminals()


class Timed(FakeResource):
    """A FakeResource that keeps the timeout each message was written at."""

    def __init__(self) -> None:
        super().__init__(echo=short_forms)
        # Message -> the timeout, ms, when it was last written.
        self.timeouts: dict[str, float] = {}

    def write(self, message: str) -> int:
        self.timeouts[message] = self.timeout
        return super().write(message)


READERS: dict[str, tuple[Callable[..., object], str]] = {
    "read_value": (Dmm.read_value, ":READ?"),
    "read_values": (Dmm.read_values, ":READ?"),
    "fetch_values": (Dmm.fetch_values, ":FETC?"),
}


@pytest.mark.parametrize("reader", sorted(READERS))
def test_a_reading_is_waited_for_as_long_as_asked(reader: str) -> None:
    resource = Timed()
    dmm = Dmm(FakeManager(resource), RESOURCE).open()
    read, query = READERS[reader]
    resource.answers[query] = "+1.0E+00"
    read(dmm)
    assert resource.timeouts[query] == Dmm.TIMEOUT_S * 1000
    read(dmm, timeout_s=400.0)
    assert resource.timeouts[query] == 400.0 * 1000
    # As it was, for every query after.
    assert resource.timeout == Dmm.TIMEOUT_S * 1000


def test_a_reading_refuses_a_timeout_of_nothing() -> None:
    dmm, resource = meter()
    sent = len(resource.written)
    with pytest.raises(ValueError, match="Timeout"):
        dmm.read_values(timeout_s=0.0)
    assert resource.written[sent:] == []


@pytest.mark.parametrize("stalls", [False, True])
@pytest.mark.parametrize("reader", sorted(READERS))
def test_a_reading_that_does_not_come_times_out_and_its_late_answer_is_dropped(
    reader: str, stalls: bool, caplog: pytest.LogCaptureFixture
) -> None:
    dmm, resource = meter()
    read, query = READERS[reader]
    dmm.configure_trigger(delay_s=0.5)
    resource.stalls = stalls
    resource.silent.add(query)
    # The answer comes late, after the query has given up.
    resource.late = ["+9.9E+00"]
    resource.errors.append('-410,"Query INTERRUPTED"')
    clears = resource.clears
    with pytest.raises(TimeoutError, match=query.replace("?", "[?]")):
        read(dmm, timeout_s=30.0)
    assert resource.clears > clears
    assert "dropped stale output '+9.9E+00'" in caplog.text
    assert resource.timeout == Dmm.TIMEOUT_S * 1000
    # The next query gets its own answer, and no error is left for a set().
    assert dmm.trigger_state().count == 1
    dmm.set_autozero(True)


def test_several_readings() -> None:
    dmm, resource = meter()
    resource.answers[":READ?"] = "+1.0E+00,-2.5E-03,+3.0E+01"
    assert dmm.read_values() == pytest.approx([1.0, -2.5e-3, 30.0])


def test_bus_triggered_readings() -> None:
    dmm, resource = meter()
    resource.answers[":FETC?"] = "+1.5E+00"
    dmm.initiate()
    dmm.trigger()
    assert dmm.fetch_values() == pytest.approx([1.5])
    assert resource.written[-3:] == [":INIT", "*TRG", ":FETC?"]


def test_keithley_2015_distortion() -> None:
    k, resource = opened_2015()
    k.configure_distortion(Distortion.SINAD, high_cutoff_hz=8000.0)
    for command in (
        ":SENS:FUNC 'DISTortion'",
        ":SENS:DIST:TYPE SINAD",
        ":UNIT:DIST DB",
        ":SENS:DIST:SFIL NONE",
        ":SENS:DIST:LCO:STAT OFF",
        ":SENS:DIST:HCO 8000.0",
        ":SENS:DIST:HCO:STAT ON",
    ):
        assert command in resource.written
    # By default the fundamental is acquired once.
    assert ":SENS:DIST:FREQ:AUTO OFF" in resource.written
    assert ":SENS:DIST:FREQ:ACQ" in resource.written


def test_keithley_2015_checks_the_acquisition_for_errors() -> None:
    k, resource = opened(Keithley2015)
    resource.refused.add(":SENS:DIST:FREQ:AUTO")
    with pytest.raises(ScpiError):
        k.configure_distortion(Distortion.THD)
    # The acquisition has its own wait and check.
    k, resource = opened_2015()
    k.configure_distortion(Distortion.THD)
    assert resource.written[-4:] == [
        ":SENS:DIST:FREQ:ACQ",
        "*OPC?",
        "SYST:ERR?",
        ":SENS:DIST:FREQ?",
    ]


def test_keithley_2015_ranges_by_a_reading_before_it_acquires() -> None:
    k, resource = opened_2015()
    k.configure_trigger(source=TriggerSource.BUS, count=3)
    k.configure_distortion(Distortion.THD)
    assert k.fundamental_hz() == 1000.008
    # One reading, triggered at once whatever the triggering was.
    assert resource.written.count(":READ?") == 1
    triggering = resource.written[: resource.written.index(":READ?")][-8:]
    assert ":TRIG:SOUR IMMediate" in triggering
    assert ":TRIG:COUN 1" in triggering


@pytest.mark.parametrize("found_hz", [None, 20.0])
def test_keithley_2015_an_acquisition_that_finds_nothing_raises(
    found_hz: float | None,
) -> None:
    """The frequency left as it was, or at the meter's least."""
    k, _ = opened_2015(Fake2015(signal_hz=found_hz))
    with pytest.raises(NoFundamental, match="no fundamental found"):
        k.configure_distortion(Distortion.THD)


def test_keithley_2015_acquires_in_the_distortion_function_only() -> None:
    k, resource = opened_2015()
    k.configure(Function.DC_VOLTS)
    with pytest.raises(ValueError, match="distortion function only"):
        k.set_fundamental(Fundamental.ACQUIRE)
    assert ACQUIRE_FUNDAMENTAL not in resource.written


def test_keithley_2015_an_acquisition_that_queues_an_error_raises() -> None:
    class Refuses(Fake2015):
        """Queues an error when told to acquire the fundamental."""

        def _write(self, message: str) -> None:
            super()._write(message)
            if message == ":SENS:DIST:FREQ:ACQ":
                self.errors.append('+900,"Internal System Error"')

    k, _ = opened_2015(Refuses())
    with pytest.raises(ScpiError, match="900"):
        k.configure_distortion(Distortion.THD)
    # Nothing is left for the next setter to take for its own.
    k.set_autozero(True)


@pytest.mark.parametrize(
    ("settings", "match"),
    [
        ({"fundamental": 19.0}, "fundamental 19.0 not from"),
        ({"fundamental": 1e6}, "fundamental 1000000.0 not from"),
        ({"low_cutoff_hz": 10.0}, "low cutoff"),
        ({"high_cutoff_hz": 50001.0}, "high cutoff"),
        ({"highest_harmonic": 1}, "highest harmonic"),
        ({"highest_harmonic": 65}, "highest harmonic"),
    ],
)
def test_keithley_2015_refuses_distortion_settings_outside_its_limits(
    settings: dict[str, Any], match: str
) -> None:
    k, resource = opened(Keithley2015)
    sent = len(resource.written)
    with pytest.raises(ValueError, match=match):
        k.configure_distortion(Distortion.THD, **settings)
    assert resource.written[sent:] == []


def test_keithley_2015_refuses_sinad_in_percent() -> None:
    k, resource = opened(Keithley2015)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="SINAD is in DB only"):
        k.configure_distortion(Distortion.SINAD, unit=DistortionUnit.PERCENT)
    assert resource.written[sent:] == []


@pytest.mark.parametrize("kind", [Distortion.THD_N, Distortion.SINAD])
def test_keithley_2015_refuses_a_highest_harmonic_but_for_thd(
    kind: Distortion,
) -> None:
    k, resource = opened(Keithley2015)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="no highest harmonic"):
        k.configure_distortion(kind, highest_harmonic=5)
    assert resource.written[sent:] == []


@pytest.mark.parametrize("low", [1000.0, 2000.0])
def test_keithley_2015_refuses_a_low_cutoff_not_below_the_high_one(
    low: float,
) -> None:
    k, resource = opened(Keithley2015)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="not below the high cutoff"):
        k.configure_distortion(Distortion.THD, low_cutoff_hz=low, high_cutoff_hz=1000.0)
    assert resource.written[sent:] == []


def test_keithley_2015_sets_the_shaping_filter_and_the_highest_harmonic() -> None:
    k, resource = opened(Keithley2015)
    k.configure_distortion(
        Distortion.THD,
        fundamental=20e3,
        shaping=Shaping.A_WEIGHTING,
        low_cutoff_hz=20.0,
        high_cutoff_hz=50e3,
        highest_harmonic=64,
    )
    assert ":SENS:DIST:SFIL A" in resource.written
    assert ":SENS:DIST:HARM 64" in resource.written
    k.configure_distortion(Distortion.THD, fundamental=1000.0)
    assert resource.written.count(":SENS:DIST:HARM 64") == 1


def test_keithley_2015_at_a_given_frequency_in_percent() -> None:
    k, resource = opened(Keithley2015)
    k.configure_distortion(
        Distortion.THD, unit=DistortionUnit.PERCENT, fundamental=1000.0
    )
    assert ":SENS:DIST:FREQ 1000.0" in resource.written
    assert ":UNIT:DIST PERCent" in resource.written
    assert ":SENS:DIST:FREQ:AUTO OFF" in resource.written
    assert ":SENS:DIST:FREQ:ACQ" not in resource.written


def test_keithley_2015_acquires_the_fundamental_before_every_reading() -> None:
    k, resource = opened(Keithley2015)
    k.configure_distortion(Distortion.SINAD, fundamental=Fundamental.AUTO)
    assert ":SENS:DIST:FREQ:AUTO ON" in resource.written
    assert ":SENS:DIST:FREQ:ACQ" not in resource.written
    assert not any(c.startswith(":SENS:DIST:FREQ ") for c in resource.written)


def test_hp_34401a_takes_its_integration_times() -> None:
    dmm, resource = opened(HP34401A)
    dmm.configure(Function.DC_VOLTS, nplc=10.0)
    assert ":SENS:VOLT:DC:NPLC 10.0" in resource.written


def test_hp_34401a_refuses_an_integration_time_it_lacks() -> None:
    dmm, resource = opened(HP34401A)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="NPLC"):
        dmm.configure(Function.DC_VOLTS, nplc=5.0)
    assert len(resource.written) == sent


@pytest.mark.parametrize(
    "function", [Function.AC_VOLTS, Function.AC_CURRENT, Function.FREQUENCY]
)
def test_hp_34401a_refuses_an_integration_time_on_a_function_without_one(
    function: Function,
) -> None:
    dmm, resource = opened(HP34401A)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="no NPLC"):
        dmm.configure(function, nplc=10.0)
    assert len(resource.written) == sent


def test_hp_34401a_takes_its_apertures() -> None:
    dmm, resource = opened(HP34401A)
    dmm.configure(Function.FREQUENCY, aperture_s=1.0)
    assert ":SENS:FREQ:APER 1.0" in resource.written


def test_hp_34401a_refuses_an_aperture_it_lacks() -> None:
    dmm, resource = opened(HP34401A)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="Aperture"):
        dmm.configure(Function.FREQUENCY, aperture_s=0.5)
    assert len(resource.written) == sent


@pytest.mark.parametrize("nplc", [0.01, 10.0])
def test_keithley_2015_takes_integration_times_within_its_limits(nplc: float) -> None:
    k, resource = opened(Keithley2015)
    k.configure(Function.DC_VOLTS, nplc=nplc)
    assert f":SENS:VOLT:DC:NPLC {nplc}" in resource.written


@pytest.mark.parametrize(
    "function, settings, match",
    [
        (Function.DC_VOLTS, {"nplc": 0.005}, "NPLC"),
        (Function.DC_VOLTS, {"nplc": 20.0}, "NPLC"),
        (Function.FREQUENCY, {"aperture_s": 2.0}, "aperture"),
    ],
)
def test_keithley_2015_refuses_a_setting_outside_its_limits(
    function: Function, settings: dict[str, float], match: str
) -> None:
    k, resource = opened(Keithley2015)
    sent = len(resource.written)
    with pytest.raises(ValueError, match=match):
        k.configure(function, **settings)
    assert len(resource.written) == sent


# How a meter answers DC volts' range: auto ranged, and fixed at 10 V and
# at 100 V.
AUTO_RANGED = {":SENS:VOLT:DC:RANG:AUTO?": "1"}
FIXED_10_V = {":SENS:VOLT:DC:RANG:AUTO?": "0", ":SENS:VOLT:DC:RANG?": "+1.00000000E+01"}
FIXED_100_V = {
    ":SENS:VOLT:DC:RANG:AUTO?": "0",
    ":SENS:VOLT:DC:RANG?": "+1.00000000E+02",
}


@pytest.mark.parametrize(
    "on, state, answers",
    [
        (True, "ON", AUTO_RANGED),
        (True, "ON", FIXED_10_V),
        (False, "OFF", FIXED_100_V),
    ],
)
def test_hp_34401a_input_impedance(
    on: bool, state: str, answers: dict[str, str]
) -> None:
    dmm, resource = opened(
        HP34401A, echo=lambda header, value: "1" if value == "ON" else "0"
    )
    resource.answers.update(answers)
    dmm.set_high_impedance(on)
    assert f":INP:IMP:AUTO {state}" in resource.written
    assert dmm.high_impedance() is on


def test_hp_34401a_high_impedance_off_reads_nothing_first() -> None:
    dmm, resource = opened(HP34401A)
    sent = len(resource.written)
    dmm.set_high_impedance(False)
    assert resource.written[sent] == ":INP:IMP:AUTO OFF"


def test_hp_34401a_refuses_high_impedance_at_a_fixed_range_without_it() -> None:
    dmm, resource = opened(HP34401A)
    resource.answers.update(FIXED_100_V)
    with pytest.raises(ValueError, match="100 V range, 10 Mohm either way"):
        dmm.set_high_impedance(True)
    assert not any(w.startswith(":INP") for w in resource.written)


def test_hp_34401a_starts_statistics() -> None:
    dmm, resource = opened(HP34401A)
    sent = len(resource.written)
    dmm.start_statistics()
    assert resource.written[sent : sent + 2] == [":CALC:FUNC AVERage", ":CALC:STAT ON"]


def test_hp_34401a_statistics() -> None:
    dmm, resource = opened(HP34401A)
    resource.answers.update(
        {
            ":CALC:AVER:MIN?": "-1.00000000E-03",
            ":CALC:AVER:MAX?": "+2.00000000E-03",
            ":CALC:AVER:AVER?": "+5.00000000E-04",
            ":CALC:AVER:COUN?": "+1.09846000E+05",
        }
    )
    assert dmm.statistics() == Statistics(
        minimum=-1e-3, maximum=2e-3, mean=5e-4, count=109846
    )


@pytest.mark.parametrize(
    ("minimum", "maximum"), [(-1e-3, None), (None, 2e-3), (None, None)]
)
def test_hp_34401a_statistics_with_an_overload_have_no_mean(
    minimum: float | None, maximum: float | None
) -> None:
    dmm, resource = opened(HP34401A)
    resource.answers.update(
        {
            ":CALC:AVER:MIN?": "-9.9E+37" if minimum is None else repr(minimum),
            ":CALC:AVER:MAX?": "+9.9E+37" if maximum is None else repr(maximum),
            ":CALC:AVER:AVER?": "+9.90000000E+36",
            ":CALC:AVER:COUN?": "+1.00000000E+01",
        }
    )
    assert dmm.statistics() == Statistics(
        minimum=minimum, maximum=maximum, mean=None, count=10
    )


def test_hp_34401a_stops_statistics() -> None:
    dmm, resource = opened(HP34401A)
    sent = len(resource.written)
    dmm.stop_statistics()
    assert resource.written[sent] == ":CALC:STAT OFF"


@pytest.mark.parametrize(
    "state, function, on",
    [("1", "AVER", True), ("1", "NULL", False), ("0", "AVER", False)],
)
def test_hp_34401a_statistics_are_on_with_the_math_on_and_min_max(
    state: str, function: str, on: bool
) -> None:
    dmm, resource = opened(HP34401A)
    resource.answers.update({":CALC:STAT?": state, ":CALC:FUNC?": function})
    assert dmm.statistics_on() is on


def test_keithley_2015_distortion_reads_nothing_back() -> None:
    k, resource = opened(Keithley2015)
    k.configure_distortion(Distortion.SINAD, fundamental=1000.0)
    assert not any(w.endswith("?") and w.startswith(":") for w in resource.written)


def test_keithley_2015_fundamental() -> None:
    k, resource = opened(Keithley2015)
    resource.answers[":SENS:DIST:FREQ?"] = "+1.00000000E+03"
    assert k.fundamental_hz() == 1000.0


def initiated(idn: str, count: str, samples: str) -> tuple[HP34401A, FakeResource, int]:
    """A meter that answers `idn` and the trigger and sample counts, and
    how many messages it had been sent."""
    dmm, resource = opened(HP34401A)
    resource.idn = idn
    resource.answers[":TRIG:COUN?"] = count
    resource.answers[":SAMP:COUN?"] = samples
    return dmm, resource, len(resource.written)


HP_34401A_IDN = "HEWLETT-PACKARD,34401A,0,10-5-2"
# How a meter with the min-max math on answers.
STATISTICS_ON = {":CALC:STAT?": "1", ":CALC:FUNC?": "AVER"}
KEYSIGHT_34461A_IDN = "Keysight Technologies,34461A,MY00000000,A.03.03-03.15"


@pytest.mark.parametrize(
    "idn, count, samples",
    [
        (HP_34401A_IDN, "+1", "+512"),
        (HP_34401A_IDN, "+2", "+256"),
        (KEYSIGHT_34461A_IDN, "+1", "+513"),
        (KEYSIGHT_34461A_IDN, "+10", "+1000"),
        ("FAKE,34465A,0,1.0", "+9.9E+37", "+50000"),
    ],
)
def test_hp_34401a_initiates_what_the_model_stores(
    idn: str, count: str, samples: str
) -> None:
    dmm, resource, sent = initiated(idn, count, samples)
    dmm.initiate()
    assert resource.written[-1] == ":INIT"


@pytest.mark.parametrize(
    "idn, count, samples, readings",
    [
        (HP_34401A_IDN, "+1", "+513", 513),
        (HP_34401A_IDN, "+2", "+512", 1024),
        (KEYSIGHT_34461A_IDN, "+1", "+10001", 10001),
    ],
)
def test_hp_34401a_refuses_to_initiate_more_readings_than_the_model_stores(
    idn: str, count: str, samples: str, readings: int
) -> None:
    dmm, resource, sent = initiated(idn, count, samples)
    with pytest.raises(ValueError, match=f"{readings} readings"):
        dmm.initiate()
    assert ":INIT" not in resource.written[sent:]


def command(
    monkeypatch: pytest.MonkeyPatch,
    module: ModuleType,
    *argv: str,
    answers: dict[str, str] | None = None,
    resource: FakeResource | None = None,
) -> FakeResource:
    """Run a meter's command on a fake meter, or the one given; the meter,
    closed after."""
    if resource is None:
        resource = FakeResource(echo=short_forms)
    resource.answers.update(answers or {})
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert module.main(["--resource", RESOURCE, *argv]) == 0
    assert resource.closed
    return resource


def refused(
    monkeypatch: pytest.MonkeyPatch,
    module: ModuleType,
    *argv: str,
    match: str,
    answers: dict[str, str] | None = None,
) -> FakeResource:
    """Run a meter's command that raises ValueError like `match`; the fake
    meter, with nothing written if it was never opened."""
    resource = FakeResource(echo=short_forms)
    resource.answers.update(answers or {})
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match=match):
        module.main(["--resource", RESOURCE, *argv])
    return resource


def test_hp_34401a_cli_identify(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = command(monkeypatch, hp_34401a, "identify")
    assert capsys.readouterr().out == resource.idn + "\n"


def test_hp_34401a_cli_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    command(monkeypatch, hp_34401a, "errors")
    assert capsys.readouterr().out == ""


def test_hp_34401a_cli_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = command(
        monkeypatch,
        hp_34401a,
        "read",
        "--count",
        "2",
        answers={":READ?": "+1.0E+00,+2.0E+00"},
    )
    assert ":SAMP:COUN 2" in resource.written
    assert capsys.readouterr().out.splitlines() == ["1.0", "2.0"]


def test_hp_34401a_cli_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    command(
        monkeypatch,
        hp_34401a,
        "status",
        answers={
            ":SENS:FUNC?": '"RES"',
            ":SENS:RES:RANG?": "+1.00000000E+03",
            ":SENS:RES:RANG:AUTO?": "0",
            ":SENS:RES:NPLC?": "+1.00000000E+01",
            ":SENS:ZERO:AUTO?": "1",
            ":ROUT:TERM?": "FRON",
            ":TRIG:SOUR?": "BUS",
            ":TRIG:COUN?": "+2.00000000E+00",
            ":SAMP:COUN?": "+5",
            ":TRIG:DEL:AUTO?": "0",
            ":TRIG:DEL?": "+1.00000000E-02",
            ":INP:IMP:AUTO?": "0",
            **STATISTICS_ON,
        },
    )
    assert capsys.readouterr().out.splitlines() == [
        "function: resistance",
        "range: 1000 ohm",
        "auto range: off",
        "nplc: 10",
        "autozero: on",
        "terminals: front",
        "trigger source: bus",
        "trigger count: 2",
        "samples: 5",
        "auto delay: off",
        "trigger delay: 0.01 s",
        "high impedance: off",
        "statistics: on",
    ]


def test_hp_34401a_cli_high_impedance(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = command(
        monkeypatch, hp_34401a, "high-impedance", "on", answers=AUTO_RANGED
    )
    assert ":INP:IMP:AUTO ON" in resource.written
    resource = command(monkeypatch, hp_34401a, "high-impedance", "off")
    assert ":INP:IMP:AUTO OFF" in resource.written


def test_hp_34401a_cli_high_impedance_refuses_a_fixed_range_without_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError, match="100 V range"):
        command(monkeypatch, hp_34401a, "high-impedance", "on", answers=FIXED_100_V)


@pytest.mark.parametrize(
    "state, sent",
    [("on", [":CALC:FUNC AVERage", ":CALC:STAT ON"]), ("off", [":CALC:STAT OFF"])],
)
def test_hp_34401a_cli_statistics_on_and_off(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    state: str,
    sent: list[str],
) -> None:
    resource = command(monkeypatch, hp_34401a, "statistics", state)
    assert [w for w in resource.written if w.startswith(":CALC")] == sent
    assert capsys.readouterr().out == ""


def test_hp_34401a_cli_statistics_prints_them(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    command(
        monkeypatch,
        hp_34401a,
        "statistics",
        answers={
            **STATISTICS_ON,
            ":CALC:AVER:MIN?": "-1.00000000E-03",
            ":CALC:AVER:MAX?": "+2.00000000E-03",
            ":CALC:AVER:AVER?": "+5.00000000E-04",
            ":CALC:AVER:COUN?": "+3.00000000E+00",
        },
    )
    assert capsys.readouterr().out.splitlines() == [
        "minimum: -0.001",
        "maximum: 0.002",
        "mean: 0.0005",
        "count: 3",
    ]


@pytest.mark.parametrize(
    "answers",
    [{":CALC:STAT?": "0"}, {":CALC:STAT?": "1", ":CALC:FUNC?": "NULL"}],
)
def test_hp_34401a_cli_statistics_refuses_to_print_them_when_off(
    monkeypatch: pytest.MonkeyPatch, answers: dict[str, str]
) -> None:
    resource = refused(
        monkeypatch,
        hp_34401a,
        "statistics",
        match="statistics are off",
        answers=answers,
    )
    assert not any(w.startswith(":CALC:AVER") for w in resource.written)


def test_keithley_2015_cli_read_turns_continuous_initiation_off(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = command(
        monkeypatch, keithley_2015, "read", answers={":READ?": "-1.5E-01"}
    )
    assert ":INIT:CONT OFF" in resource.written
    assert resource.written[-1] == ":READ?"
    assert capsys.readouterr().out == "-0.15\n"


def test_keithley_2015_cli_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    command(
        monkeypatch,
        keithley_2015,
        "status",
        answers={
            ":SENS:FUNC?": '"PER"',
            ":SENS:PER:APER?": "+1.00000000E+00",
            ":SYST:AZER:STAT?": "0",
            ":SYST:FRSW?": "0",
            ":TRIG:SOUR?": "EXT",
            ":TRIG:COUN?": "+1",
            ":SAMP:COUN?": "+1",
            ":TRIG:DEL:AUTO?": "1",
            ":TRIG:DEL?": "+1.00000000E-03",
        },
    )
    assert capsys.readouterr().out.splitlines() == [
        "function: period",
        "aperture: 1 s",
        "autozero: off",
        "terminals: rear",
        "trigger source: external",
        "trigger count: 1",
        "samples: 1",
        "auto delay: on",
        "trigger delay: 0.001 s",
    ]


# How a 2015 answers status's queries in the distortion function: THD in
# percent on the 10 V range, the low cutoff on.
DISTORTION_ANSWERS = {
    ":SENS:FUNC?": '"DIST"',
    ":SENS:DIST:TYPE?": "THD",
    ":UNIT:DIST?": "PERC",
    ":SENS:DIST:RANG?": "+1.00000000E+01",
    ":SENS:DIST:RANG:AUTO?": "1",
    ":SENS:DIST:FREQ?": "+1.00012300E+03",
    ":SENS:DIST:FREQ:AUTO?": "0",
    ":SENS:DIST:HARM?": "5",
    ":SENS:DIST:SFIL?": "CCIRARM",
    ":SENS:DIST:LCO?": "+1.00000000E+02",
    ":SENS:DIST:LCO:STAT?": "1",
    ":SENS:DIST:HCO?": "+5.00000000E+04",
    ":SENS:DIST:HCO:STAT?": "0",
    ":SYST:AZER:STAT?": "1",
    ":SYST:FRSW?": "1",
    ":TRIG:SOUR?": "IMM",
    ":TRIG:COUN?": "+1",
    ":SAMP:COUN?": "+1",
    ":TRIG:DEL:AUTO?": "1",
    ":TRIG:DEL?": "+1.00000000E-03",
}


def test_keithley_2015_distortion_is_selected() -> None:
    k, resource = opened(Keithley2015)
    resource.answers[":SENS:FUNC?"] = '"DIST"'
    assert k.distortion_selected()
    resource.answers[":SENS:FUNC?"] = '"VOLT:AC"'
    assert not k.distortion_selected()


def test_keithley_2015_distortion_state() -> None:
    k, resource = opened(Keithley2015)
    resource.answers.update(DISTORTION_ANSWERS)
    assert k.distortion_state() == DistortionState(
        kind=Distortion.THD,
        unit=DistortionUnit.PERCENT,
        range_v=10.0,
        auto_range=True,
        fundamental_hz=1000.123,
        fundamental_auto=False,
        highest_harmonic=5,
        shaping=Shaping.CCIR_ARM,
        low_cutoff_hz=100.0,
        high_cutoff_hz=None,
    )
    assert ":SENS:DIST:HCO?" not in resource.written


def test_keithley_2015_cli_status_of_distortion(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = command(monkeypatch, keithley_2015, "status", answers=DISTORTION_ANSWERS)
    assert capsys.readouterr().out.splitlines() == [
        "function: distortion",
        "kind: thd",
        "unit: percent",
        "range: 10 V",
        "auto range: on",
        "fundamental: 1000.123 Hz",
        "fundamental auto: off",
        "highest harmonic: 5",
        "shaping: ccir_arm",
        "low cutoff: 100 Hz",
        "high cutoff: off",
        "autozero: on",
        "terminals: front",
        "trigger source: immediate",
        "trigger count: 1",
        "samples: 1",
        "auto delay: on",
        "trigger delay: 0.001 s",
    ]
    # status sets nothing.
    assert not any(" " in w for w in resource.written)


def test_keithley_2015_cli_status_of_sinad_with_the_fundamental_found_every_reading(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    command(
        monkeypatch,
        keithley_2015,
        "status",
        answers={
            **DISTORTION_ANSWERS,
            ":SENS:DIST:TYPE?": "SINAD",
            ":UNIT:DIST?": "DB",
            ":SENS:DIST:RANG:AUTO?": "0",
            ":SENS:DIST:FREQ:AUTO?": "1",
            ":SENS:DIST:SFIL?": "NONE",
            ":SENS:DIST:LCO:STAT?": "0",
            ":SENS:DIST:HCO:STAT?": "1",
        },
    )
    assert capsys.readouterr().out.splitlines()[:11] == [
        "function: distortion",
        "kind: sinad",
        "unit: db",
        "range: 10 V",
        "auto range: off",
        "fundamental: 1000.123 Hz",
        "fundamental auto: on",
        "highest harmonic: 5",
        "shaping: none",
        "low cutoff: off",
        "high cutoff: 50000 Hz",
    ]


def test_keithley_2015_cli_configure(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = command(
        monkeypatch, keithley_2015, "configure", "ac_volts", "--nplc", "0.1"
    )
    assert ":SENS:FUNC 'VOLTage:AC'" in resource.written
    assert ":SENS:VOLT:AC:NPLC 0.1" in resource.written


def test_keithley_2015_cli_configure_refuses_an_nplc_past_its_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError, match="NPLC"):
        command(monkeypatch, keithley_2015, "configure", "dc_volts", "--nplc", "20")


def test_keithley_2015_cli_distortion(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = command(
        monkeypatch,
        keithley_2015,
        "distortion",
        "thd",
        "--unit",
        "percent",
        "--fundamental",
        "1k",
        "--shaping",
        "a_weighting",
        "--low-cutoff",
        "100",
        "--high-cutoff",
        "10k",
        "--highest-harmonic",
        "5",
    )
    sent = [w for w in resource.written if w.startswith((":SENS", ":UNIT"))]
    assert sent == [
        ":SENS:FUNC 'DISTortion'",
        ":SENS:DIST:TYPE THD",
        ":UNIT:DIST PERCent",
        ":SENS:DIST:SFIL A",
        ":SENS:DIST:RANG:AUTO ON",
        ":SENS:DIST:FREQ:AUTO OFF",
        ":SENS:DIST:FREQ 1000.0",
        ":SENS:DIST:HARM 5",
        ":SENS:DIST:LCO 100.0",
        ":SENS:DIST:LCO:STAT ON",
        ":SENS:DIST:HCO 10000.0",
        ":SENS:DIST:HCO:STAT ON",
    ]


def test_keithley_2015_cli_distortion_by_default_acquires_the_fundamental(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = command(
        monkeypatch, keithley_2015, "distortion", "sinad", resource=Fake2015()
    )
    sent = [
        w
        for w in resource.written
        if w.startswith((":SENS", ":UNIT")) and not w.endswith("?")
    ]
    assert sent == [
        ":SENS:FUNC 'DISTortion'",
        ":SENS:DIST:TYPE SINAD",
        ":UNIT:DIST DB",
        ":SENS:DIST:SFIL NONE",
        ":SENS:DIST:RANG:AUTO ON",
        ":SENS:DIST:FREQ:AUTO OFF",
        ":SENS:DIST:LCO:STAT OFF",
        ":SENS:DIST:HCO:STAT OFF",
        *ACQUISITION,
    ]


def test_keithley_2015_cli_distortion_with_the_fundamental_found_every_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = command(
        monkeypatch, keithley_2015, "distortion", "thd_n", "--fundamental", "auto"
    )
    assert ":SENS:DIST:TYPE THDN" in resource.written
    assert ":SENS:DIST:FREQ:AUTO ON" in resource.written
    assert ":SENS:DIST:FREQ:ACQ" not in resource.written


@pytest.mark.parametrize(
    "argv, match",
    [
        (["sinad", "--unit", "percent"], "SINAD is in DB only"),
        (["thd", "--fundamental", "10"], "fundamental 10.0 not from"),
        (["thd", "--low-cutoff", "60k"], "low cutoff"),
        (["thd", "--high-cutoff", "10"], "high cutoff"),
        (["thd", "--highest-harmonic", "65"], "highest harmonic"),
        (["thd_n", "--highest-harmonic", "5"], "no highest harmonic"),
        (["thd", "--low-cutoff", "2k", "--high-cutoff", "1k"], "not below"),
    ],
)
def test_keithley_2015_cli_distortion_refuses_a_setting_before_opening_the_meter(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], match: str
) -> None:
    resource = refused(monkeypatch, keithley_2015, "distortion", *argv, match=match)
    assert resource.written == []


@pytest.mark.parametrize(
    "argv", [["thd", "--fundamental", "soon"], ["thd", "--shaping", "b"], ["ratio"]]
)
def test_keithley_2015_cli_distortion_takes_its_choices_only(
    argv: list[str],
) -> None:
    with pytest.raises(SystemExit):
        keithley_2015.main(["--resource", RESOURCE, "distortion", *argv])


@pytest.mark.parametrize(
    "fundamental, sent",
    [
        (1000.0, [":SENS:DIST:FREQ:AUTO OFF", ":SENS:DIST:FREQ 1000.0"]),
        (Fundamental.AUTO, [":SENS:DIST:FREQ:AUTO ON"]),
        (Fundamental.ACQUIRE, [":SENS:DIST:FREQ:AUTO OFF", *ACQUISITION]),
    ],
)
def test_keithley_2015_sets_the_fundamental(
    fundamental: float | Fundamental, sent: list[str]
) -> None:
    k, resource = opened_2015()
    resource.answers[":SENS:FUNC?"] = '"DIST"'
    before = len(resource.written)
    k.set_fundamental(fundamental)
    assert settings_sent(resource.written[before:]) == sent


@pytest.mark.parametrize("fundamental", [19.9, 20001.0])
def test_keithley_2015_refuses_a_fundamental_outside_its_limits(
    fundamental: float,
) -> None:
    k, resource = opened(Keithley2015)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="fundamental .* not from"):
        k.set_fundamental(fundamental)
    assert resource.written[sent:] == []


@pytest.mark.parametrize("fundamental", [20.0, 20e3])
def test_keithley_2015_takes_a_fundamental_at_its_limits(fundamental: float) -> None:
    k, resource = opened(Keithley2015)
    k.set_fundamental(fundamental)
    assert f":SENS:DIST:FREQ {fundamental}" in resource.written


def test_keithley_2015_cli_fundamental_prints_its_frequency(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = command(
        monkeypatch,
        keithley_2015,
        "fundamental",
        answers={":SENS:DIST:FREQ?": "+1.00012300E+03"},
    )
    assert capsys.readouterr().out == "1000.123\n"
    assert not any(w.startswith(":SENS:DIST:FREQ ") for w in resource.written)
    assert ":SENS:DIST:FREQ:AUTO OFF" not in resource.written


@pytest.mark.parametrize(
    "given, sent",
    [
        ("440", [":SENS:DIST:FREQ:AUTO OFF", ":SENS:DIST:FREQ 440.0"]),
        ("1k", [":SENS:DIST:FREQ:AUTO OFF", ":SENS:DIST:FREQ 1000.0"]),
        ("auto", [":SENS:DIST:FREQ:AUTO ON"]),
        ("acquire", [":SENS:DIST:FREQ:AUTO OFF", *ACQUISITION]),
    ],
)
def test_keithley_2015_cli_fundamental_sets_it(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    given: str,
    sent: list[str],
) -> None:
    resource = command(
        monkeypatch,
        keithley_2015,
        "fundamental",
        given,
        answers={":SENS:FUNC?": '"DIST"'},
        resource=Fake2015(),
    )
    assert settings_sent(resource.written) == sent
    assert capsys.readouterr().out == ""


def test_keithley_2015_cli_fundamental_refuses_a_frequency_before_opening_the_meter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = refused(
        monkeypatch, keithley_2015, "fundamental", "25k", match="fundamental 25000.0"
    )
    assert resource.written == []


def test_keithley_2015_cli_fundamental_takes_a_frequency_or_a_choice_only() -> None:
    with pytest.raises(SystemExit):
        keithley_2015.main(["--resource", RESOURCE, "fundamental", "soon"])


def test_a_34461a_is_preset_and_a_34401a_refused() -> None:
    resource = FakeResource("Keysight Technologies,34461A,MY1,A.03.03")
    HP34401A(FakeManager(resource), "GPIB0::22::INSTR").open().preset()
    assert "SYST:PRES" in resource.written
    resource = FakeResource("HEWLETT-PACKARD,34401A,0,10-5-2")
    with pytest.raises(ValueError, match="no SYSTem:PRESet"):
        HP34401A(FakeManager(resource), "GPIB0::22::INSTR").open().preset()
    assert "SYST:PRES" not in resource.written
