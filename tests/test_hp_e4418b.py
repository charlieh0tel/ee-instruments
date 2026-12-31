import logging
from collections.abc import Callable

import pytest
import pyvisa
from fake_hp_e4418b import FakeE4418B
from fake_scpi import FakeManager
from pyvisa.constants import StatusCode

from ee_instruments import hp_e4418b, power_meter
from ee_instruments.hp_e4418b import (
    CALIBRATE_COMMAND,
    HPE4418B,
    ZERO_COMMAND,
    InvalidReading,
    Limits,
    LimitSet,
    Status,
    Versions,
    WindowUnit,
)
from ee_instruments.power_meter import Corrections, NoReading
from ee_instruments.scpi import ScpiError

# The command's instrument is at the example settings' resource.
pytestmark = pytest.mark.usefixtures("site_settings")

RESOURCE = "TCPIP::gateway::gpib0,13::INSTR"
ERRORS = "SYST:ERR?"
OVERLOAD = '-231,"Data questionable;Input Overload"'
ZERO_ERROR = '-231,"Data questionable; ZERO ERROR"'
# Free run turned off, and on again.
OFF, ON = ["INIT1:CONT?", "INIT1:CONT OFF"], ["INIT1:CONT ON"]


def opened(resource: FakeE4418B) -> HPE4418B:
    """The meter open, with what opening wrote forgotten."""
    meter = HPE4418B(FakeManager(resource), RESOURCE).open()
    resource.written.clear()
    return meter


def test_opening_changes_no_setting_and_closing_goes_to_local() -> None:
    resource = FakeE4418B()
    with HPE4418B(FakeManager(resource), RESOURCE) as meter:
        assert meter.identity().startswith("HEWLETT-PACKARD,E4418B")
        assert set(resource.written) == {ERRORS, "*CLS", "*IDN?"}
        assert resource.locals == 0
    assert (resource.locals, resource.closed) == (1, True)


def test_opening_clears_the_meter_and_reads_nothing_unasked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeE4418B()
    read = resource.read

    def asked() -> str:
        assert resource.output, "read with nothing asked"
        return read()

    monkeypatch.setattr(resource, "read", asked)
    meter = HPE4418B(FakeManager(resource), RESOURCE).open()
    assert resource.clears == 1
    assert meter.errors_at_open == []


def test_a_meter_that_cannot_go_to_local_is_closed_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Remote(FakeE4418B):
        def local(self) -> None:
            raise pyvisa.errors.VisaIOError(StatusCode.error_io)

    resource = Remote()
    with caplog.at_level(logging.WARNING):
        opened(resource).close()
    assert resource.closed
    assert "not returned to local" in caplog.text


def test_a_triggered_reading_turns_free_run_off_and_on_again() -> None:
    resource = FakeE4418B("-1.00200000E+001")
    assert opened(resource).triggered_dBm() == -10.02
    assert resource.written == ["UNIT1:POW DBM", *OFF, "READ1?", *ON, ERRORS]


def test_a_triggered_reading_leaves_free_run_off_if_it_was() -> None:
    resource = FakeE4418B("-1.00200000E+001")
    resource.answers["INIT1:CONT?"] = "0"
    assert opened(resource).triggered_dBm() == -10.02
    assert resource.written == ["UNIT1:POW DBM", "INIT1:CONT?", "READ1?", ERRORS]


def test_the_latest_reading_triggers_nothing() -> None:
    resource = FakeE4418B("+3.10000000E+000")
    assert opened(resource).latest_dBm() == 3.1
    assert resource.written == ["UNIT1:POW DBM", "FETC1?", ERRORS]


@pytest.mark.parametrize("read", [HPE4418B.triggered_dBm, HPE4418B.latest_dBm])
def test_a_reading_with_an_error_queued_is_not_valid(
    read: Callable[[HPE4418B], float],
) -> None:
    meter = opened(FakeE4418B((OVERLOAD, "+2.30000000E+001")))
    with pytest.raises(InvalidReading, match="Input Overload") as raised:
        read(meter)
    assert raised.value.errors == [OVERLOAD]
    assert isinstance(raised.value, power_meter.InvalidReading)
    assert meter.free_run()


@pytest.mark.parametrize(
    "answer", ["+9.91000000E+037", "+9.90000000E+037", "-9.90000000E+037", "nan"]
)
def test_an_answer_that_is_no_number_is_not_returned(answer: str) -> None:
    with pytest.raises(InvalidReading, match="read "):
        opened(FakeE4418B(answer)).triggered_dBm()


def test_an_answer_that_does_not_parse_raises() -> None:
    with pytest.raises(ValueError, match=r"READ1\? answered 'what'"):
        opened(FakeE4418B("what")).triggered_dBm()


def test_no_answer_raises_the_meter_s_error_or_no_reading() -> None:
    class Locked(FakeE4418B):
        """Zero/cal lockout: no result, and an error."""

        def _write(self, message: str) -> None:
            super()._write(message)
            if message == "READ1?":
                self.errors.append('-230,"Data corrupt or stale;Please zero and Cal"')

    locked = Locked()
    locked.silent.add("READ1?")
    with pytest.raises(InvalidReading, match="Please zero and Cal"):
        opened(locked).triggered_dBm()
    silent = FakeE4418B()
    silent.silent.add("READ1?")
    with pytest.raises(NoReading, match="READ1"):
        opened(silent).triggered_dBm()


def test_a_meter_that_stops_answering_is_no_reading_not_a_timeout(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    resource.silent |= {"READ1?", ERRORS}
    with caplog.at_level(logging.WARNING), pytest.raises(NoReading):
        meter.triggered_dBm()
    assert "no answer for its errors" in caplog.text


def test_a_settled_reading_is_the_second_of_two_within_the_limit() -> None:
    resource = FakeE4418B("-12.0", "-10.5", "-10.02", "-10.013", "-9.0")
    assert opened(resource).read_with_settling_dBm() == -10.013
    assert resource.readings == ["-9.0"]


def test_a_reading_that_does_not_settle_times_out() -> None:
    resource = FakeE4418B("-12.0", "-10.5")
    with pytest.raises(TimeoutError, match="not settled in 0 s"):
        opened(resource).read_with_settling_dBm(timeout_s=0)
    assert resource.readings == ["-10.5"]


@pytest.mark.parametrize(
    ("act", "command"),
    [(HPE4418B.zero_meter, ZERO_COMMAND), (HPE4418B.calibrate, CALIBRATE_COMMAND)],
)
def test_a_zero_and_a_calibration_wait_out_of_free_run(
    act: Callable[[HPE4418B], None], command: str
) -> None:
    resource = FakeE4418B()
    act(opened(resource))
    assert resource.written == [*OFF, command, "*OPC?", *ON, ERRORS]

    failing = FakeE4418B()
    failing.fails[command] = ZERO_ERROR
    with pytest.raises(ScpiError, match="ZERO ERROR"):
        act(opened(failing))
    assert failing.answers["INIT1:CONT?"] == "1"

    silent = FakeE4418B()
    silent.silent.add("*OPC?")
    meter = opened(silent)
    with pytest.raises(TimeoutError, match=f"{command} not done in 40 s"):
        act(meter)


@pytest.mark.parametrize(
    ("act", "command"),
    [
        (lambda m: m.set_dBm(), "UNIT1:POW DBM"),
        (lambda m: m.set_frequency(1e9), "SENS1:FREQ 1000000000.0"),
        (lambda m: m.set_cal_factor(97.1), "SENS1:CORR:CFAC 97.1"),
        (lambda m: m.set_reference_cal_factor(98), "CAL1:RCF 98.0"),
        (lambda m: m.set_reference_output(True), "OUTP:ROSC ON"),
        (lambda m: m.set_averaging(1024), "SENS1:AVER:COUN 1024"),
        (lambda m: m.set_averaging(None), "SENS1:AVER:COUN:AUTO ON"),
        (lambda m: m.set_resolution(4), "DISP:WIND1:RES 4"),
        (lambda m: m.set_channel_gain_dB(-10), "SENS1:CORR:GAIN2 -10.0"),
        (lambda m: m.set_channel_gain_on(False), "SENS1:CORR:GAIN2:STAT OFF"),
        (lambda m: m.set_duty_cycle(0.001), "SENS1:CORR:DCYC 0.001"),
        (lambda m: m.set_duty_cycle_on(False), "SENS1:CORR:DCYC:STAT OFF"),
        (lambda m: m.set_limits_on(LimitSet.CHANNEL, on=True), "SENS1:LIM:STAT ON"),
        (lambda m: m.set_limits_on(LimitSet.WINDOW, on=False), "CALC1:LIM:STAT OFF"),
        (
            lambda m: m.set_limits_auto_clear(LimitSet.CHANNEL, on=False),
            "SENS1:LIM:CLE:AUTO OFF",
        ),
        (lambda m: m.clear_limit_failures(LimitSet.WINDOW), "CALC1:LIM:CLE:IMM"),
        (lambda m: m.preset(), "SYST:PRES"),
    ],
)
def test_a_setting_is_sent_and_its_errors_read_with_no_opc(
    act: Callable[[HPE4418B], None], command: str
) -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    act(meter)
    assert resource.written == [command, ERRORS]
    resource.refused.add(command.split(" ", maxsplit=1)[0])
    with pytest.raises(ScpiError):
        act(meter)


@pytest.mark.parametrize(
    "act",
    [
        lambda m: m.set_frequency(999.0),
        lambda m: m.set_cal_factor(0.9),
        lambda m: m.set_cal_factor(float("nan")),
        lambda m: m.set_reference_cal_factor(150.1),
        lambda m: m.set_averaging(0),
        lambda m: m.set_averaging(1025),
        lambda m: m.set_resolution(5),
        lambda m: m.set_channel_gain_dB(-100.1),
        lambda m: m.set_duty_cycle(0.0009),
        lambda m: m.set_duty_cycle(100),
        lambda m: m.set_limits(LimitSet.CHANNEL, lower=-150.1, upper=0),
        lambda m: m.set_limits(LimitSet.CHANNEL, lower=0, upper=230.1),
        lambda m: m.set_limits(LimitSet.CHANNEL, lower=float("nan"), upper=0),
    ],
)
def test_a_value_out_of_range_is_refused_before_sending(
    act: Callable[[HPE4418B], None],
) -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    with pytest.raises(ValueError, match="not from"):
        act(meter)
    assert resource.written == []


def test_a_duty_cycle_set_is_on_and_a_correction_until_turned_off() -> None:
    meter = opened(FakeE4418B())
    meter.set_duty_cycle(10)
    assert (meter.duty_cycle(), meter.duty_cycle_on()) == (10, True)
    assert meter.corrections().duty_cycle_percent == 10
    meter.set_duty_cycle_on(False)
    assert (meter.duty_cycle(), meter.duty_cycle_on()) == (10, False)
    assert meter.corrections().described() == []


def test_the_channel_limits_are_in_dbm_whatever_the_window_shows() -> None:
    resource = FakeE4418B()
    resource.answers["UNIT1:POW?"] = "W"
    meter = opened(resource)
    meter.set_limits(LimitSet.CHANNEL, lower=-150, upper=230)
    assert resource.written == ["SENS1:LIM:LOW -150.0", "SENS1:LIM:UPP 230.0", ERRORS]
    assert meter.limits(LimitSet.CHANNEL) == Limits(
        lower=-150,
        upper=230,
        unit=WindowUnit.DBM,
        on=False,
        auto_clear=True,
        failures=0,
    )


@pytest.mark.parametrize(
    ("unit", "relative", "shown", "taken", "refused"),
    [
        ("DBM", "0", WindowUnit.DBM, (-150, 230), (-150.1, 0)),
        ("W", "0", WindowUnit.W, (1e-18, 1e20), (0, 1)),
        ("DBM", "1", WindowUnit.DB, (-180, 200), (0, 200.1)),
        ("W", "1", WindowUnit.PERCENT, (1e-16, 9.999e20), (-1, 1)),
    ],
)
def test_the_window_limits_are_in_the_window_s_unit(
    unit: str,
    relative: str,
    shown: WindowUnit,
    taken: tuple[float, float],
    refused: tuple[float, float],
) -> None:
    resource = FakeE4418B()
    resource.answers |= {"UNIT1:POW?": unit, "CALC1:REL:STAT?": relative}
    meter = opened(resource)
    lower, upper = taken
    meter.set_limits(LimitSet.WINDOW, lower=lower, upper=upper)
    assert resource.written[2:] == [
        f"CALC1:LIM:LOW {float(lower)}",
        f"CALC1:LIM:UPP {float(upper)}",
        ERRORS,
    ]
    limits = meter.limits(LimitSet.WINDOW)
    assert (limits.lower, limits.upper, limits.unit) == (lower, upper, shown)
    resource.written.clear()
    lower, upper = refused
    with pytest.raises(ValueError, match="window limit"):
        meter.set_limits(LimitSet.WINDOW, lower=lower, upper=upper)
    assert all(message.endswith("?") for message in resource.written)


def test_a_lower_limit_above_the_upper_is_refused_and_an_equal_one_taken() -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    with pytest.raises(ValueError, match="above the upper"):
        meter.set_limits(LimitSet.CHANNEL, lower=1, upper=0)
    assert resource.written == []
    meter.set_limits(LimitSet.CHANNEL, lower=0, upper=0)


def test_the_limit_failures_are_counted_by_set() -> None:
    resource = FakeE4418B()
    resource.answers["SENS1:LIM:FCO?"] = "+2"
    meter = opened(resource)
    assert meter.limit_failures(LimitSet.CHANNEL) == 2
    assert meter.limit_failures(LimitSet.WINDOW) == 0


def test_averaging_is_auto_a_count_or_off() -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    assert meter.averaging() is None
    resource.answers["SENS1:AVER:COUN:AUTO?"] = "0"
    assert meter.averaging() == 4
    resource.answers["SENS1:AVER?"] = "0"
    assert meter.averaging() == 1


@pytest.mark.parametrize(
    ("answers", "corrections", "said"),
    [
        (
            {"SENS1:CORR:CSET1:STAT?": "1", "SENS1:CORR:CSET1:SEL?": '"HP8482A"'},
            Corrections(cal_factor_percent=100, sensor_table="HP8482A"),
            "the sensor calibration table HP8482A is on",
        ),
        (
            {"SENS1:CORR:CSET2:STAT?": "1", "SENS1:CORR:CSET2:SEL?": '"CUSTOM_A"'},
            Corrections(cal_factor_percent=100, offset_table="CUSTOM_A"),
            "the frequency dependent offset table CUSTOM_A is on",
        ),
        (
            {"SENS1:CORR:GAIN2:STAT?": "1", "SENS1:CORR:GAIN2?": "-1.0E+001"},
            Corrections(cal_factor_percent=100, channel_offset_dB=-10),
            "a channel offset of -10 dB is on",
        ),
        (
            {"SENS1:CORR:DCYC:STAT?": "1", "SENS1:CORR:DCYC?": "+5.0E+001"},
            Corrections(cal_factor_percent=100, duty_cycle_percent=50),
            "a duty cycle of 50% is on",
        ),
        (
            {"CALC1:GAIN:STAT?": "1"},
            Corrections(cal_factor_percent=100, display_offset_dB=0),
            "a display offset of 0 dB is on",
        ),
        (
            {"SENS1:CORR:CFAC?": "+9.80000000E+001"},
            Corrections(cal_factor_percent=98),
            "the cal factor is 98%, not 100%",
        ),
    ],
)
def test_each_correction_is_found_and_none_changed(
    answers: dict[str, str], corrections: Corrections, said: str
) -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    assert meter.corrections().described() == []
    resource.answers.update(answers)
    assert meter.corrections() == corrections
    assert meter.corrections().described() == [said]
    assert all(message.endswith("?") for message in resource.written)


def test_status_is_the_condition_registers_bits() -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    assert meter.status() == Status(
        sensor_connected=True,
        sensor_error=False,
        power_questionable=False,
        please_zero=False,
        calibration_failed=False,
    )
    resource.answers |= {
        "STAT:DEV:COND?": "+8",
        "STAT:QUES:POW:COND?": "+34",
        "STAT:QUES:CAL:COND?": "+2",
    }
    assert meter.status() == Status(
        sensor_connected=False,
        sensor_error=True,
        power_questionable=True,
        please_zero=True,
        calibration_failed=True,
    )


def run(monkeypatch: pytest.MonkeyPatch, resource: FakeE4418B, *argv: str) -> None:
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_e4418b.main(list(argv)) == 0


@pytest.mark.parametrize(
    ("argv", "command"),
    [
        (["zero"], ZERO_COMMAND),
        (["calibrate"], CALIBRATE_COMMAND),
        (["reference", "on"], "OUTP:ROSC ON"),
        (["reference-cal-factor", "98"], "CAL1:RCF 98.0"),
        (["cal-factor", "100"], "SENS1:CORR:CFAC 100.0"),
        (["frequency", "50M"], "SENS1:FREQ 50000000.0"),
        (["averaging", "auto"], "SENS1:AVER:COUN:AUTO ON"),
        (["averaging", "16"], "SENS1:AVER:COUN 16"),
        (["resolution", "4"], "DISP:WIND1:RES 4"),
        (["preset"], "SYST:PRES"),
        (["channel-gain", "-10"], "SENS1:CORR:GAIN2 -10.0"),
        (["channel-gain-use", "off"], "SENS1:CORR:GAIN2:STAT OFF"),
        (["duty-cycle", "10"], "SENS1:CORR:DCYC 10.0"),
        (["duty-cycle-use", "off"], "SENS1:CORR:DCYC:STAT OFF"),
        (["limits", "channel", "-30", "-10"], "SENS1:LIM:LOW -30.0"),
        (["limits", "window", "-30", "-10"], "CALC1:LIM:UPP -10.0"),
        (["limits-use", "channel", "on"], "SENS1:LIM:STAT ON"),
        (["limits-auto-clear", "window", "off"], "CALC1:LIM:CLE:AUTO OFF"),
        (["limits-clear", "channel"], "SENS1:LIM:CLE:IMM"),
    ],
)
def test_a_verb_sends_its_command(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], command: str
) -> None:
    resource = FakeE4418B()
    run(monkeypatch, resource, *argv)
    assert command in resource.written


def test_cli_read_prints_each_reading(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, FakeE4418B("-10.0204", "-10.02"), "read", "--count", "2")
    run(monkeypatch, FakeE4418B("-9", "-8", "-8"), "read", "--how", "settled")
    assert capsys.readouterr().out == "-10.020\n-10.020\n-8.000\n"


def test_cli_status_prints_the_flags_and_the_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, FakeE4418B(), "status")
    assert capsys.readouterr().out.splitlines() == [
        "sensor connected: yes",
        "sensor error: no",
        "last reading questionable: no",
        "zero wanted: no",
        "zero or calibration failed: no",
        "frequency: 5e+07 Hz",
        "cal factor: 100%",
        "reference cal factor: 100%",
        "sensor table: none selected",
        "offset table: none selected",
        "channel gain: 0 dB, off",
        "duty cycle: 1%, off",
        "corrects its readings: no",
        "channel limits: -90 to 90 dBm, off, 0 failures, auto-clear on",
        "window limits: -90 to 90 dBm, off, 0 failures, auto-clear on",
        "averaging: auto",
        "resolution: 3",
        "POWER REF: off",
        "free run: on",
    ]


def test_the_versions_are_read_by_queries_alone() -> None:
    resource = FakeE4418B()
    assert opened(resource).versions() == Versions(
        firmware="A1.07.00",
        dsp="A.01.11",
        gate_array="A.01.03",
        boot_rom="A.02.00",
        firmware_built="May 12 2009 10:15:44",
    )
    asked = [m for m in resource.written if m.startswith("DIAG:")]
    assert asked == [
        *(f"DIAG:DSP? {address}" for address in range(14343, 14348)),
        "DIAG:VERS:BOOT?",
        "DIAG:VERS:FW?",
    ]


def test_a_firmware_without_the_boot_rom_s_query_is_asked_the_rest() -> None:
    resource = FakeE4418B()
    resource.unsupported.add("DIAG:VERS:BOOT?")
    versions = opened(resource).versions()
    assert versions.boot_rom is None
    assert versions.firmware_built == "May 12 2009 10:15:44"
    assert not resource.errors


def test_no_answer_and_no_error_for_a_version_raises() -> None:
    resource = FakeE4418B()
    resource.silent.add("DIAG:VERS:BOOT?")
    with pytest.raises(TimeoutError, match="BOOT"):
        opened(resource).versions()


@pytest.mark.parametrize("word", ["+14464", "+1", "-1"])
def test_words_that_are_not_versions_raise(word: str) -> None:
    resource = FakeE4418B()
    resource.answers["DIAG:DSP? 14343"] = word
    with pytest.raises(ValueError, match="not its and the gate array's revisions"):
        opened(resource).versions()


def test_cli_prints_the_versions(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeE4418B()
    resource.unsupported.add("DIAG:VERS:FW?")
    run(monkeypatch, resource, "version")
    assert capsys.readouterr().out.splitlines() == [
        "firmware: A1.07.00",
        "DSP: A.01.11",
        "gate array: A.01.03",
        "boot ROM: A.02.00",
        "firmware built: not supported by this firmware",
        "options: none",
        "processor board version: C",
        "system version: 2",
    ]
