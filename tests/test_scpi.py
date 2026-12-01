import logging

import pytest
import pyvisa
from fake_scpi import UNDEFINED_HEADER, FakeManager, FakeResource
from pyvisa.constants import StatusCode

from ee_instruments.scpi import (
    MAX_ERRORS,
    Mismatch,
    Numeric,
    ScpiError,
    ScpiInstrument,
    Setting,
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


def test_open_clears_flushes_and_clears_errors(caplog):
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


def test_open_through_a_gateway_that_stalls_after_a_timeout(caplog):
    resource = FakeResource()
    resource.stalls = True
    with caplog.at_level(logging.INFO):
        instrument = opened(resource)
    # The first clear, and the one after the flush's timed-out read that
    # failed once.
    assert resource.clears == 2
    assert "clearing again" in caplog.text
    assert instrument.query("*IDN?") == resource.idn


def test_flush_settles_after_its_last_read():
    resource = FakeResource()
    instrument = opened(resource)
    resource.output.append("+1.0E-03")
    clears = resource.clears
    assert instrument.flush() == ["+1.0E-03"]
    assert resource.clears == clears + 1
    assert resource.timeout == ScpiInstrument.TIMEOUT_S * 1000


def test_settle_raises_when_the_second_clear_fails_too():
    class Stuck(FakeResource):
        def clear(self) -> None:
            raise pyvisa.errors.VisaIOError(StatusCode.error_io)

    instrument = ScpiInstrument(FakeManager(Stuck()), RESOURCE)
    with pytest.raises(pyvisa.errors.VisaIOError):
        instrument.open()


def test_open_without_clear():
    class Quiet(ScpiInstrument):
        CLEAR_ON_OPEN = False

    resource = FakeResource()
    Quiet(FakeManager(resource), RESOURCE).open()
    assert resource.clears == 0
    assert resource.written == []


def test_a_socket_gets_line_termination():
    manager = FakeManager(FakeResource())
    ScpiInstrument(manager, SOCKET).open()
    assert manager.opened == [
        (SOCKET, {"read_termination": "\n", "write_termination": "\n"})
    ]


def test_a_resource_that_is_not_message_based_is_refused():
    with pytest.raises(TypeError):
        ScpiInstrument(FakeManager(object()), RESOURCE).open()


def test_closed_instrument_refuses_io():
    resource = FakeResource()
    instrument = opened(resource)
    instrument.close()
    assert resource.closed
    with pytest.raises(RuntimeError):
        instrument.query("*IDN?")


@pytest.mark.parametrize("status", [StatusCode.error_timeout, StatusCode.error_io])
def test_no_answer_is_a_timeout(status):
    instrument = opened(FakeResource(timeout_status=status))
    instrument.write("READ")
    with pytest.raises(TimeoutError):
        instrument.read()


def test_another_visa_error_is_raised_as_it_is():
    resource = FakeResource()
    instrument = opened(resource)
    resource.timeout_status = StatusCode.error_resource_not_found
    with pytest.raises(pyvisa.errors.VisaIOError):
        instrument.read()


def test_errors_drains_the_queue():
    resource = FakeResource()
    instrument = opened(resource)
    resource.errors.extend([UNDEFINED_HEADER, UNDEFINED_HEADER])
    assert instrument.errors() == [UNDEFINED_HEADER, UNDEFINED_HEADER]
    assert instrument.errors() == []


def test_an_endless_error_queue_raises():
    resource = FakeResource()
    instrument = opened(resource)
    resource.errors.extend([UNDEFINED_HEADER] * (MAX_ERRORS + 1))
    with pytest.raises(ScpiError):
        instrument.errors()


SETTINGS = [
    Setting.scpi("impedance", "INP1:IMP", "1e6", Numeric()),
    Setting.scpi("coupling", "INP1:COUP", "DC", same_text),
    Setting.scpi("filter", "INP1:FILT", "OFF", same_boolean),
]


def instrument_echo(header, value):
    """How the instrument answers: numbers in scientific form, OFF as 0."""
    return {"INP1:IMP": SCIENTIFIC, "INP1:FILT": "0"}.get(header, value)


def test_apply_then_verify_matches():
    resource = FakeResource(echo=instrument_echo)
    instrument = opened(resource)
    instrument.apply(SETTINGS)
    assert [s.command for s in SETTINGS] == resource.written[-5:-2]
    assert instrument.verify(SETTINGS) == []


def test_verify_reports_a_mismatch():
    resource = FakeResource(echo=instrument_echo)
    instrument = opened(resource)
    instrument.apply(SETTINGS)
    resource.answers["INP1:COUP?"] = "AC"
    assert instrument.verify(SETTINGS) == [Mismatch("coupling", "DC", "AC")]


def test_apply_raises_on_a_refused_setting():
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
def test_comparisons(compare, expected, actual, same):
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
def test_same_keyword(expected, actual, same):
    assert same_keyword(expected, actual) is same


def test_set_and_verify_raises_on_a_mismatch():
    resource = FakeResource(echo=lambda header, value: "OFF")
    instrument = ScpiInstrument(FakeManager(resource), SOCKET).open()
    with pytest.raises(ScpiError, match="auto: expected ON, read OFF"):
        instrument.set_and_verify([Setting.scpi("auto", "AUTO", "ON", same_text)])
