import logging
import math
from enum import StrEnum

import pytest
import pyvisa
from fake_scpi import UNDEFINED_HEADER, FakeManager, FakeResource
from pyvisa.constants import StatusCode

from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INT,
    MAX_ERRORS,
    Comparison,
    Mismatch,
    Numeric,
    Parameter,
    ScpiError,
    ScpiInstrument,
    Setting,
    SettingsMismatch,
    keyword,
    on_off,
    same_boolean,
    same_fields,
    same_keyword,
    same_text,
    starts_with,
)

RESOURCE = "TCPIP::instrument::inst0::INSTR"
SOCKET = "TCPIP::instrument::5025::SOCKET"
SCIENTIFIC = "+1.00000E+006"


def opened(resource: FakeResource, name: str = RESOURCE) -> ScpiInstrument:
    return ScpiInstrument(FakeManager(resource), name).open()


def test_open_clears_flushes_and_clears_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resource = FakeResource()
    resource.late = ["+1.0E-03"]
    resource.errors.append(UNDEFINED_HEADER)
    with caplog.at_level(logging.INFO):
        instrument = opened(resource)
    # Before the flush, and after its last read timed out.
    assert resource.clears == 2
    assert "+1.0E-03" in caplog.text
    assert UNDEFINED_HEADER in caplog.text
    assert resource.written[-1] == "*CLS"
    assert instrument.query("*IDN?") == resource.idn
    assert resource.timeout == ScpiInstrument.TIMEOUT_S * 1000


def test_reset_waits_for_rst_to_finish() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    instrument.reset()
    assert resource.written[-2:] == ["*RST", "*OPC?"]


def test_open_through_a_gateway_that_stalls_after_a_timeout(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resource = FakeResource()
    resource.stalls = True
    with caplog.at_level(logging.INFO):
        instrument = opened(resource)
    # The first clear, and the one after the flush's timed-out read that
    # failed once.
    assert resource.clears == 2
    assert "clearing again" in caplog.text
    assert instrument.query("*IDN?") == resource.idn


def test_flush_settles_after_its_last_read() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.output.append("+1.0E-03")
    clears = resource.clears
    assert instrument.flush() == ["+1.0E-03"]
    assert resource.clears == clears + 1
    assert resource.timeout == ScpiInstrument.TIMEOUT_S * 1000


def test_settle_raises_when_the_second_clear_fails_too() -> None:
    class Stuck(FakeResource):
        def clear(self) -> None:
            raise pyvisa.errors.VisaIOError(StatusCode.error_io)

    instrument = ScpiInstrument(FakeManager(Stuck()), RESOURCE)
    with pytest.raises(pyvisa.errors.VisaIOError):
        instrument.open()


def test_open_without_clear() -> None:
    class Quiet(ScpiInstrument):
        CLEAR_ON_OPEN = False

    resource = FakeResource()
    Quiet(FakeManager(resource), RESOURCE).open()
    assert resource.clears == 0
    assert resource.written == []


def test_a_socket_gets_line_termination() -> None:
    manager = FakeManager(FakeResource())
    ScpiInstrument(manager, SOCKET).open()
    assert manager.opened == [
        (SOCKET, {"read_termination": "\n", "write_termination": "\n"})
    ]


def test_a_resource_that_is_not_message_based_is_refused() -> None:
    with pytest.raises(TypeError):
        ScpiInstrument(FakeManager(object()), RESOURCE).open()


def test_closed_instrument_refuses_io() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    instrument.close()
    assert resource.closed
    with pytest.raises(RuntimeError):
        instrument.query("*IDN?")


@pytest.mark.parametrize("status", [StatusCode.error_timeout, StatusCode.error_io])
def test_no_answer_is_a_timeout(status: StatusCode) -> None:
    instrument = opened(FakeResource(timeout_status=status))
    instrument.write("READ")
    with pytest.raises(TimeoutError):
        instrument.read()


def test_another_visa_error_is_raised_as_it_is() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.timeout_status = StatusCode.error_resource_not_found
    with pytest.raises(pyvisa.errors.VisaIOError):
        instrument.read()


def test_errors_drains_the_queue() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.errors.extend([UNDEFINED_HEADER, UNDEFINED_HEADER])
    assert instrument.errors() == [UNDEFINED_HEADER, UNDEFINED_HEADER]
    assert instrument.errors() == []


def test_an_endless_error_queue_raises() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.errors.extend([UNDEFINED_HEADER] * (MAX_ERRORS + 1))
    with pytest.raises(ScpiError):
        instrument.errors()


def test_check_errors_raises_with_its_context() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.errors.append(UNDEFINED_HEADER)
    with pytest.raises(ScpiError, match="setup failed: -113") as raised:
        instrument.check_errors("setup failed")
    assert raised.value.errors == [UNDEFINED_HEADER]
    instrument.check_errors("setup failed")


def test_check_errors_raises_the_error_it_is_given() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.errors.append(UNDEFINED_HEADER)
    with pytest.raises(SettingsMismatch, match="setup failed: -113"):
        instrument.check_errors("setup failed", SettingsMismatch)


def test_clear_errors_logs_what_it_drops(caplog: pytest.LogCaptureFixture) -> None:
    resource = FakeResource()
    instrument = opened(resource)
    resource.errors.append(UNDEFINED_HEADER)
    with caplog.at_level(logging.INFO):
        instrument.clear_errors()
    assert UNDEFINED_HEADER in caplog.text
    assert not resource.errors


SETTINGS = [
    Setting.scpi("impedance", "INP1:IMP", "1e6", Numeric()),
    Setting.scpi("coupling", "INP1:COUP", "DC", same_text),
    Setting.scpi("filter", "INP1:FILT", "OFF", same_boolean),
]


def instrument_echo(header: str, value: str) -> str:
    """How the instrument answers: numbers in scientific form, OFF as 0."""
    return {"INP1:IMP": SCIENTIFIC, "INP1:FILT": "0"}.get(header, value)


def test_set_sends_waits_and_checks_errors() -> None:
    resource = FakeResource()
    instrument = opened(resource)
    instrument.set("INP1:COUP DC", "INP1:FILT OFF")
    assert resource.written[-4:] == [
        "INP1:COUP DC",
        "INP1:FILT OFF",
        "*OPC?",
        "SYST:ERR?",
    ]


def test_set_raises_on_a_refused_command() -> None:
    resource = FakeResource()
    resource.refused.add("INP1:FILT")
    instrument = opened(resource)
    with pytest.raises(ScpiError, match="Undefined header"):
        instrument.set("INP1:COUP DC", "INP1:FILT OFF")


def test_apply_then_verify_matches() -> None:
    resource = FakeResource(echo=instrument_echo)
    instrument = opened(resource)
    instrument.apply(SETTINGS)
    assert [s.command for s in SETTINGS] == resource.written[-5:-2]
    assert instrument.verify(SETTINGS) == []


def test_verify_reports_a_mismatch() -> None:
    resource = FakeResource(echo=instrument_echo)
    instrument = opened(resource)
    instrument.apply(SETTINGS)
    resource.answers["INP1:COUP?"] = "AC"
    assert instrument.verify(SETTINGS) == [Mismatch("coupling", "DC", "AC")]


def test_apply_raises_on_a_refused_setting() -> None:
    resource = FakeResource()
    resource.refused.add("INP1:FILT")
    instrument = opened(resource)
    with pytest.raises(ScpiError, match="Undefined header"):
        instrument.apply(SETTINGS)


@pytest.mark.parametrize(
    ("compare", "expected", "actual", "same"),
    [
        (Numeric(), "1e6", SCIENTIFIC, True),
        (Numeric(), "1e6", "50", False),
        (Numeric(), "1e6", "fast", False),
        (Numeric(abs_tol=0.0025), "1.437", "+1.43500E+000", True),
        (Numeric(abs_tol=0.0025), "1.437", "+1.44000E+000", False),
        (same_text, "POS", "pos\n", True),
        (same_text, "TINT 1,2", '"TINT 1,2"', True),
        (same_text, "POS", "NEG", False),
        (same_boolean, "OFF", "0", True),
        (same_boolean, "ON", "0", False),
        (same_boolean, "OFF", "maybe", False),
        (starts_with, "TINT", '"TINT (@1),(@2)"', True),
        (starts_with, "TINT", '"FREQ (@1)"', False),
        (same_fields, "THR,PERC,90,50,10", "THR,PERC,+90.0,+50.0,+10.0", True),
        (same_fields, "THR,PERC,90,50,10", "THR,PERC,+80.0,+50.0,+20.0", False),
        (same_fields, "THR,PERC,90,50,10", "THR,ABS,+90.0,+50.0,+10.0", False),
        (same_fields, "THR,PERC,90,50,10", "THR,PERC,+90.0,+50.0", False),
    ],
)
def test_comparisons(
    compare: Comparison, expected: str, actual: str, same: bool
) -> None:
    assert compare(expected, actual) == same


@pytest.mark.parametrize(
    "expected, actual, same",
    [
        ("VOLTage:DC", '"VOLT:DC"', True),
        ("VOLTage:DC", "voltage:dc", True),
        ("DISTortion", "DIST", True),
        ("SINAD", "SINAD", True),
        ("PERCent", "PERC", True),
        ("VOLTage:DC", "VOLT:AC", False),
        ("DISTortion", "DISTO", False),
        ("THD", "THDN", False),
    ],
)
def test_same_keyword(expected: str, actual: str, same: bool) -> None:
    assert same_keyword(expected, actual) is same


# A setting of each kind, as the instrument already has them: AUTO ON,
# MODE FAST.
AUTO_ON = Setting.scpi("auto", "AUTO", "ON", same_boolean)
MODE_FAST = Setting.scpi("mode", "MODE", "FAST", same_text)


def test_set_changed_and_verify_writes_nothing_already_set() -> None:
    resource = FakeResource()
    resource.answers.update({"AUTO?": "1", "MODE?": "fast"})
    instrument = opened(resource)
    first = len(resource.written)
    instrument.set_changed_and_verify([AUTO_ON, MODE_FAST])
    assert resource.written[first:] == ["AUTO?", "MODE?", "AUTO?", "MODE?"]


def test_set_changed_and_verify_writes_only_what_differs() -> None:
    resource = FakeResource()
    resource.answers.update({"AUTO?": "0", "MODE?": "FAST"})
    instrument = opened(resource)
    first = len(resource.written)
    instrument.set_changed_and_verify([AUTO_ON, MODE_FAST])
    commands = [w for w in resource.written[first:] if not w.endswith("?")]
    assert commands == ["AUTO ON"]
    # Read first, then written, then the queue checked, then all verified.
    assert resource.written[first : first + 2] == ["AUTO?", "AUTO ON"]
    assert resource.written[-2:] == ["AUTO?", "MODE?"]


def test_set_changed_and_verify_raises_on_a_mismatch() -> None:
    resource = FakeResource(echo=lambda header, value: "OFF")
    resource.answers["AUTO?"] = "OFF"
    instrument = opened(resource)
    with pytest.raises(SettingsMismatch, match="auto: expected ON, read OFF"):
        instrument.set_changed_and_verify([AUTO_ON])


def test_set_changed_and_verify_raises_on_a_refusal() -> None:
    resource = FakeResource()
    resource.answers["AUTO?"] = "0"
    resource.refused.add("AUTO")
    instrument = opened(resource)
    with pytest.raises(ScpiError, match="settings refused"):
        instrument.set_changed_and_verify([AUTO_ON])


def test_set_and_verify_raises_on_a_mismatch() -> None:
    resource = FakeResource(echo=lambda header, value: "OFF")
    instrument = ScpiInstrument(FakeManager(resource), SOCKET).open()
    with pytest.raises(SettingsMismatch, match="auto: expected ON, read OFF"):
        instrument.set_and_verify([Setting.scpi("auto", "AUTO", "ON", same_text)])


@pytest.mark.parametrize("on", [False, True])
def test_on_off_is_a_boolean_the_instrument_reads_back(on: bool) -> None:
    assert on_off(on) == ("ON" if on else "OFF")
    assert same_boolean(on_off(on), str(int(on)))


class Coupling(StrEnum):
    """An input's coupling, as SCPI names it in mixed case."""

    AC = "AC"
    DC = "DC"
    GROUND = "GROund"


LEVEL = Parameter(header="INP1:LEV", codec=FLOAT)
COUNT = Parameter(header="SAMP:COUN", codec=INT)
FILTER = Parameter(header="INP1:FILT", codec=BOOL)
COUPLING = Parameter(header="INP1:COUP", codec=keyword(Coupling))


def test_a_parameter_makes_its_command_and_query() -> None:
    assert LEVEL.command(1e9) == "INP1:LEV 1000000000.0"
    assert LEVEL.command(2) == "INP1:LEV 2.0"
    assert COUNT.command(3) == "SAMP:COUN 3"
    assert FILTER.command(True) == "INP1:FILT ON"
    assert FILTER.command(False) == "INP1:FILT OFF"
    assert COUPLING.command(Coupling.GROUND) == "INP1:COUP GROund"
    assert LEVEL.query() == "INP1:LEV?"


@pytest.mark.parametrize("value", [True, math.nan, math.inf])
def test_a_float_that_is_not_a_finite_number_is_refused(value: float) -> None:
    with pytest.raises(ValueError, match="finite"):
        LEVEL.command(value)


def test_a_bool_is_refused_as_an_integer() -> None:
    with pytest.raises(ValueError, match="integer"):
        COUNT.command(True)


@pytest.mark.parametrize(
    ("answer", "value"),
    [("1", True), ("ON", True), ("0", False), ("off", False)],
)
def test_get_reads_a_boolean(answer: str, value: bool) -> None:
    resource = FakeResource()
    resource.answers["INP1:FILT?"] = answer
    assert opened(resource).get(FILTER) is value


@pytest.mark.parametrize(
    ("answer", "value"),
    [("GRO", Coupling.GROUND), ("ground", Coupling.GROUND), ("DC", Coupling.DC)],
)
def test_get_reads_a_keyword_long_or_short(answer: str, value: Coupling) -> None:
    resource = FakeResource()
    resource.answers["INP1:COUP?"] = answer
    assert opened(resource).get(COUPLING) is value


def test_get_reads_numbers_in_scientific_form() -> None:
    resource = FakeResource()
    resource.answers["INP1:LEV?"] = SCIENTIFIC
    resource.answers["SAMP:COUN?"] = "+1.00000000000E+000"
    instrument = opened(resource)
    assert instrument.get(LEVEL) == 1e6
    count = instrument.get(COUNT)
    assert count == 1
    assert isinstance(count, int)


@pytest.mark.parametrize(
    ("parameter", "answer"),
    [(LEVEL, "fast"), (COUNT, "1.9"), (FILTER, "2"), (COUPLING, "GROU")],
)
def test_get_raises_on_an_answer_of_another_type(
    parameter: Parameter[object], answer: str
) -> None:
    resource = FakeResource()
    resource.answers[parameter.query()] = answer
    with pytest.raises(ValueError, match=f"{parameter.header}. answered"):
        opened(resource).get(parameter)


def test_expect_passes_on_the_value_and_raises_on_another() -> None:
    resource = FakeResource()
    resource.answers["INP1:COUP?"] = "GRO"
    instrument = opened(resource)
    instrument.expect(COUPLING, Coupling.GROUND)
    with pytest.raises(SettingsMismatch, match="INP1:COUP: expected DC, read GRO"):
        instrument.expect(COUPLING, Coupling.DC)
