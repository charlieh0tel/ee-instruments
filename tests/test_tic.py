import dataclasses
from collections.abc import Callable

import pytest
from fake_scpi import FACTORY_TIMEBASE, FakeManager, FakeResource, like_a_counter

from ee_instruments.hp_53132a import HP53132A
from ee_instruments.keysight_53230a import Keysight53230A
from ee_instruments.scpi import ScpiError, SettingsMismatch
from ee_instruments.tic import (
    MEASUREMENT_TIMEOUT_S,
    Arm,
    ArmSource,
    Attenuation,
    Channel,
    Coupling,
    Measurement,
    NoExternalReference,
    Reference,
    Slope,
    TimeIntervalCounter,
)

RESOURCE = "TCPIP::gateway::gpib0,3::INSTR"
HIGH_IMPEDANCE_OHM = 1e6
FIFTY_OHM = 50.0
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


def like_these_counters(header: str, value: str) -> str:
    """like_a_counter, and the 53132A's :FUNC? leaves out the channels."""
    return '"TINT"' if header == ":FUNC" else like_a_counter(header, value)


def counter(
    cls: type[TimeIntervalCounter],
    echo: Callable[[str, str], str] = like_these_counters,
) -> tuple[TimeIntervalCounter, FakeResource]:
    resource = FakeResource(idn=IDN[cls], echo=echo)
    # The 53230A's CONF? describes the measurement CONF:TINT set up.
    resource.answers["CONF?"] = '"TINT (@1),(@2)"'
    resource.answers.update(FACTORY_TIMEBASE)
    return cls(FakeManager(resource), RESOURCE).open(), resource


@pytest.mark.parametrize("cls", COUNTERS)
def test_configure_resets_sets_and_verifies(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    measurement = Measurement(START, STOP)
    instrument.configure(measurement)
    settings = instrument.settings(measurement)
    commands = [s.command for s in settings]
    first = resource.written.index("ABOR")
    assert resource.written[first : first + 3] == ["ABOR", "*RST", "*CLS"]
    assert all(c in resource.written for c in commands)
    assert resource.written[-len(settings) :] == [s.query for s in settings]


@pytest.mark.parametrize("cls", COUNTERS)
def test_both_channels_get_every_setting(cls: type[TimeIntervalCounter]) -> None:
    instrument, _ = counter(cls)
    names = [s.name for s in instrument.settings(MEASUREMENT)]
    ch1 = [n.removeprefix("CH1 ") for n in names if n.startswith("CH1 ")]
    ch2 = [n.removeprefix("CH2 ") for n in names if n.startswith("CH2 ")]
    assert ch1 == ch2
    assert {"impedance", "coupling", "slope", "level", "auto level"} <= set(ch1)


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
    assert "IMP 1e+06" in written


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


def test_the_53132a_refuses_another_function() -> None:
    def frequency(header: str, value: str) -> str:
        return '"FREQ 1"' if header == ":FUNC" else like_a_counter(header, value)

    instrument, _ = counter(HP53132A, echo=frequency)
    with pytest.raises(SettingsMismatch, match="function"):
        instrument.configure(MEASUREMENT)


@pytest.mark.parametrize("cls", COUNTERS)
def test_a_rounded_level_still_verifies(cls: type[TimeIntervalCounter]) -> None:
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


@pytest.mark.parametrize("cls", COUNTERS)
def test_a_setting_that_did_not_take_is_a_mismatch(
    cls: type[TimeIntervalCounter],
) -> None:
    def stuck(header: str, value: str) -> str:
        return "DC" if header.endswith(":COUP") else like_these_counters(header, value)

    instrument, _ = counter(cls, echo=stuck)
    with pytest.raises(SettingsMismatch, match="CH2 coupling: expected AC, read DC"):
        instrument.configure(MEASUREMENT)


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
    with pytest.raises(SettingsMismatch, match=f"not a {cls.MODEL}"):
        instrument.configure(MEASUREMENT)
    assert "*RST" not in resource.written


@pytest.mark.parametrize("cls", COUNTERS)
def test_read_ti(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    resource.answers["READ?"] = TI_S
    assert instrument.read_ti() == pytest.approx(1.23456789012e-6)


@pytest.mark.parametrize("cls", COUNTERS)
def test_no_measurement_is_none(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    resource.answers["READ?"] = "+9.91000000000E+037"
    resource.errors.append('+321,"Measurement timeout occurred"')
    assert instrument.read_ti() is None
    # Left queued, the error would make the next apply() fail.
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
    # One after the READ? timed out and one after the flush's last read.
    assert resource.clears == clears + 2
    assert "ABOR" in resource.written[-3:]
    assert "recovered after" in caplog.text
    resource.silent.clear()
    resource.answers["READ?"] = "+2.0E-006"
    assert instrument.read_ti() == pytest.approx(2e-6)


@pytest.mark.parametrize("cls", COUNTERS)
def test_set_channel_sets_and_verifies_that_channel_alone(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    instrument.configure(MEASUREMENT)
    first = len(resource.written)
    changed = dataclasses.replace(STOP, level_v=0.75)
    instrument.set_channel(2, changed)
    written = resource.written[first:]
    settings = instrument.channel_settings(2, changed)
    commands = [w for w in written if not w.split(" ", 1)[0].endswith("?")]
    assert commands == [s.command for s in settings]
    assert written[-len(settings) :] == [s.query for s in settings]
    assert all(s.name.startswith("CH2 ") for s in settings)


@pytest.mark.parametrize("cls", COUNTERS)
def test_set_channel_raises_on_a_mismatch(cls: type[TimeIntervalCounter]) -> None:
    def stuck(header: str, value: str) -> str:
        return "DC" if header.endswith(":COUP") else like_these_counters(header, value)

    instrument, _ = counter(cls, echo=stuck)
    with pytest.raises(SettingsMismatch, match="CH2 coupling: expected AC, read DC"):
        instrument.set_channel(2, STOP)


@pytest.mark.parametrize("cls", COUNTERS)
def test_set_channel_refuses_another_model(cls: type[TimeIntervalCounter]) -> None:
    instrument, resource = counter(cls)
    resource.idn = "FAKE,34401A,0,1"
    first = len(resource.written)
    with pytest.raises(SettingsMismatch, match=f"not a {cls.MODEL}"):
        instrument.set_channel(1, START)
    assert resource.written[first:] == ["*IDN?"]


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
    auto, source = (
        resource.written.index("ROSC:SOUR:AUTO OFF"),
        resource.written.index("ROSC:SOUR EXT"),
    )
    # The source first: turning auto off first goes to the last selection.
    assert resource.written.index("*RST") < source < auto
    assert "ROSC:SOUR?" in resource.written
    assert "ROSC:SOUR:AUTO?" in resource.written
    assert instrument.reference() is Reference.EXTERNAL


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
    settings = [
        *instrument.settings(MEASUREMENT),
        *instrument.reference_settings(Reference.EXTERNAL),
    ]
    assert check > max(resource.written.index(s.query) for s in settings)
    assert resource.written[check + 1 : check + 3] == ["*OPC?", "SYST:ERR?"]
    assert instrument.reference() is Reference.EXTERNAL


@pytest.mark.parametrize("cls", COUNTERS)
def test_no_reference_leaves_the_timebase_alone(
    cls: type[TimeIntervalCounter],
) -> None:
    instrument, resource = counter(cls)
    instrument.configure(dataclasses.replace(MEASUREMENT, reference=None))
    assert not any(w.startswith("ROSC") for w in resource.written)
    assert Measurement(START, STOP).reference is None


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


@pytest.mark.parametrize("cls", COUNTERS)
def test_automatic_selection_left_on_is_a_mismatch(
    cls: type[TimeIntervalCounter],
) -> None:
    def stuck(header: str, value: str) -> str:
        return "1" if header == "ROSC:SOUR:AUTO" else like_these_counters(header, value)

    instrument, _ = counter(cls, echo=stuck)
    with pytest.raises(SettingsMismatch, match="reference auto"):
        instrument.configure(MEASUREMENT)


def test_the_53132a_checks_the_reference_at_each_measurement_again() -> None:
    instrument, resource = counter(HP53132A)
    instrument.configure(MEASUREMENT)
    check = resource.written.index("ROSC:EXT:CHEC ONCE")
    assert resource.written.index("ROSC:EXT:CHEC ON") > check
    assert resource.written[-1] == "ROSC:EXT:CHEC?"


def test_the_53230a_sets_the_external_reference_frequency() -> None:
    instrument, resource = counter(Keysight53230A)
    resource.answers["ROSC:EXT:FREQ?"] = "+5.00000000E+006"
    instrument.configure(MEASUREMENT)
    assert "ROSC:EXT:FREQ 10000000.0" in resource.written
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
    assert "ROSC:SOUR?" in written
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
def test_input_settings_are_sent_and_read_back(cls: type[TimeIntervalCounter]) -> None:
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
        assert f"{command.split(' ', 1)[0]}?" in resource.written


@pytest.mark.parametrize("cls", COUNTERS)
def test_a_level_rounded_at_x10_still_verifies(cls: type[TimeIntervalCounter]) -> None:
    def rounding(header: str, value: str) -> str:
        # Channel 2's level, the one at x10, to a 50 mV step.
        if header.endswith("2:LEV"):
            return f"{round(float(value) / 0.05) * 0.05:+.11E}"
        return like_these_counters(header, value)

    instrument, _ = counter(cls, echo=rounding)
    stop = dataclasses.replace(STOP, level_v=12.02, attenuation=Attenuation.X10)
    instrument.configure(dataclasses.replace(INTERNAL, stop=stop))


def test_the_53230a_sets_the_probe_factor_before_the_range() -> None:
    instrument, resource = counter(Keysight53230A)
    instrument.configure(INTERNAL)
    probe = resource.written.index("INP1:PROB 1")
    assert probe < resource.written.index("INP1:RANG 5")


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
def test_arming_is_set_and_read_back(
    cls: type[TimeIntervalCounter], external: bool
) -> None:
    instrument, resource = counter(cls)
    arm = Arm(ArmSource.EXTERNAL, Slope.NEGATIVE) if external else Arm()
    instrument.configure(dataclasses.replace(INTERNAL, arm=arm))
    for command in (EXTERNAL_ARM if external else IMMEDIATE_ARM)[cls]:
        assert command in resource.written
        assert f"{command.split(' ', 1)[0]}?" in resource.written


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
    assert "SYST:TIM?" in resource.written
    assert resource.timeout > 20.0 * 1000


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
    for query in FACTORY_TIMEBASE:
        assert resource.written.count(query) == 2


def test_the_53230a_writes_only_the_timebase_setting_that_differs() -> None:
    instrument, resource = counter(Keysight53230A)
    resource.answers["ROSC:SOUR:AUTO?"] = "0"
    instrument.configure(MEASUREMENT)
    commands = [
        w for w in resource.written if w.startswith("ROSC:") and not w.endswith("?")
    ]
    assert commands == ["ROSC:SOUR EXT", "ROSC:EXT:CHEC ONCE"]


def test_the_53132a_writes_every_timebase_setting() -> None:
    instrument, resource = counter(HP53132A)
    resource.answers.update({"ROSC:SOUR:AUTO?": "0", "ROSC:SOUR?": "EXT"})
    instrument.configure(MEASUREMENT)
    assert "ROSC:SOUR:AUTO OFF" in resource.written
    assert "ROSC:SOUR EXT" in resource.written
