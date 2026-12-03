"""The drivers on an 82357 adapter: a driver given pyvisa's resource manager
for the backend, on the fake adapter, a fake instrument on its GPIB."""

import logging
from collections.abc import Iterator
from weakref import WeakValueDictionary

import pytest
import pyvisa
from fake_agilent_82357 import (
    GO_TO_LOCAL,
    LISTEN,
    SELECTED_DEVICE_CLEAR,
    TALK,
    UNLISTEN,
    FakeBus,
    FakeInstrument,
)
from fake_scpi import FACTORY_TIMEBASE, FakeResource
from pyvisa.highlevel import VisaLibraryBase
from pyvisa.resources import GPIBInstrument
from test_hp_8560e import Fake8560E
from test_tic import IDN, Counter, like_these_counters

from ee_instruments.hp_436a import HP436A
from ee_instruments.hp_8560e import HP8560E
from ee_instruments.hp_53132a import HP53132A
from ee_instruments.keithley_2015 import Keithley2015
from ee_instruments.scpi import Connection, ScpiInstrument, resource_manager
from pyvisa_agilent82357 import adapter, highlevel
from pyvisa_agilent82357.adapter import DEFAULT_ADDRESS, MODEL_B
from pyvisa_agilent82357.highlevel import BOARDS_VARIABLE

BACKEND = "@agilent82357"
ADDRESS = 22
RESOURCE = f"GPIB0::{ADDRESS}::INSTR"
# Bus commands that address the instrument to listen.
TO_LISTEN = bytes([UNLISTEN, TALK | DEFAULT_ADDRESS, LISTEN | ADDRESS])
# What pyvisa ends a written message with unless told otherwise.
CR_LF = b"\r\n"


def on_gpib(resource: FakeResource, ending: bytes = CR_LF) -> FakeInstrument:
    """A fake pyvisa resource's instrument as an instrument on the fake
    GPIB: each message heard goes to it without the `ending` its writer
    ended it with, pyvisa's CR LF unless given, and what it then has to
    say is said, a line feed after it; a device clear is its clear().
    Messages not so ended, a driver's write_bytes(), are kept in its
    `written_raw`."""

    def answer(message: bytes) -> bytes | None:
        if not message.endswith(ending):
            resource.write_raw(message)
            return None
        resource.write(message.removesuffix(ending).decode())
        return resource.output.popleft().encode() + b"\n" if resource.output else None

    instrument = FakeInstrument(answer)
    instrument.clear = resource.clear  # type: ignore[method-assign]
    return instrument


@pytest.fixture
def usb(monkeypatch: pytest.MonkeyPatch) -> FakeBus:
    """A fake USB bus with a ready 82357B, for the backend to find."""
    monkeypatch.setattr(adapter, "INTERFACE_CLEAR_S", 0.0)
    monkeypatch.setattr(adapter, "BUS_SETTLE_S", 0.0)
    monkeypatch.delenv(BOARDS_VARIABLE, raising=False)
    # pyvisa keeps one library, and its manager, for each library path.
    monkeypatch.setattr(VisaLibraryBase, "_registry", WeakValueDictionary())
    bus = FakeBus(MODEL_B)
    monkeypatch.setattr(highlevel, "LibusbBus", lambda: bus)
    return bus


@pytest.fixture
def rm(usb: FakeBus) -> Iterator[pyvisa.ResourceManager]:
    manager = pyvisa.ResourceManager(BACKEND)
    try:
        yield manager
    finally:
        manager.close()


def test_a_gpib_resources_manager_is_the_backends(
    usb: FakeBus, rm: pyvisa.ResourceManager
) -> None:
    assert resource_manager(RESOURCE) is rm
    assert resource_manager("GPIB1::5::INSTR") is rm


def test_a_scpi_instrument_opens_and_is_spoken_to(
    usb: FakeBus, rm: pyvisa.ResourceManager
) -> None:
    scpi = FakeResource(idn="KEITHLEY INSTRUMENTS INC.,MODEL 2015,0,B15")
    scpi.errors.append('-113,"Undefined header"')
    device = usb.instruments[ADDRESS] = on_gpib(scpi)
    with ScpiInstrument(rm, RESOURCE) as instrument:
        assert isinstance(instrument.inst, GPIBInstrument)
        assert instrument.inst.timeout == ScpiInstrument.TIMEOUT_S * 1000
        # A device clear, the flush's read timed out and its device clear,
        # then the error queue read empty.
        assert scpi.clears == 2
        assert scpi.written == ["SYST:ERR?", "SYST:ERR?", "*CLS"]
        assert instrument.identity() == "KEITHLEY INSTRUMENTS INC.,MODEL 2015,0,B15"
        # pyvisa ends each message with CR LF, EOI on the line feed.
        assert device.heard[-1] == b"*IDN?\r\n"
        assert usb.adapter.sent[-1] == (b"*IDN?\r\n", True)
        instrument.set("VOLT:RANG 10")
        assert instrument.query("VOLT:RANG?") == "10"
    assert usb.adapter.unread == 0
    # The resource closed; the adapter stays up for the manager.
    assert usb.released == []


def test_a_query_not_answered_is_the_driver_s_timeout_and_settle_recovers(
    usb: FakeBus, rm: pyvisa.ResourceManager
) -> None:
    scpi = FakeResource()
    usb.instruments[ADDRESS] = on_gpib(scpi)
    with ScpiInstrument(rm, RESOURCE) as instrument:
        scpi.silent.add("READ?")
        clears, aborts = scpi.clears, len(usb.adapter.aborts)
        with pytest.raises(TimeoutError, match="GPIB0::22::INSTR: READ?"):
            instrument.query("READ?")
        # The backend aborted the read; settle() is a device clear.
        assert len(usb.adapter.aborts) == aborts + 1
        instrument.settle()
        assert scpi.clears == clears + 1
        assert usb.adapter.commands[-1] == TO_LISTEN + bytes([SELECTED_DEVICE_CLEAR])
        assert instrument.identity() == "FAKE,MODEL,0,1.0"
    assert usb.adapter.unread == 0


def test_a_write_nobody_takes_is_pyvisa_s_timeout(
    usb: FakeBus, rm: pyvisa.ResourceManager
) -> None:
    usb.instruments[ADDRESS] = on_gpib(FakeResource())
    with Connection(rm, "GPIB0::5::INSTR") as connection:
        with pytest.raises(pyvisa.errors.VisaIOError) as raised:
            connection.write("*RST")
        assert raised.value.error_code == pyvisa.constants.StatusCode.error_timeout
    assert usb.adapter.unread == 0


def test_keithley_2015(usb: FakeBus, rm: pyvisa.ResourceManager) -> None:
    scpi = FakeResource(idn="KEITHLEY INSTRUMENTS INC.,MODEL 2015,0,B15")
    usb.instruments[ADDRESS] = on_gpib(scpi)
    with Keithley2015(rm, RESOURCE) as meter:
        assert meter.identity().startswith("KEITHLEY")
        meter.reset()
        scpi.answers[":READ?"] = "+1.23456789E+00"
        assert meter.read_value() == pytest.approx(1.23456789)
        assert scpi.written[-1] == ":READ?"
    assert usb.adapter.unread == 0


def test_hp_53132a(usb: FakeBus, rm: pyvisa.ResourceManager) -> None:
    scpi = Counter(idn=IDN[HP53132A], echo=like_these_counters)
    scpi.answers.update(FACTORY_TIMEBASE)
    usb.instruments[ADDRESS] = on_gpib(scpi)
    with HP53132A(rm, RESOURCE) as counter:
        assert counter.identity() == IDN[HP53132A]
        assert scpi.clears == 2
    assert usb.adapter.unread == 0


def test_hp_8560e_whose_language_is_not_scpi(
    usb: FakeBus, rm: pyvisa.ResourceManager
) -> None:
    analyzer = Fake8560E()
    device = usb.instruments[ADDRESS] = on_gpib(analyzer)
    device.status_byte = 0x10
    with HP8560E(rm, RESOURCE) as spectrum:
        # No device clear, which would preset the analyzer.
        assert analyzer.clears == 0
        # Its terminator, then pyvisa's CR LF.
        assert analyzer.written == ["ID?;", "ERR?;"]
        assert device.heard == [b"ID?;\r\n", b"ERR?;\r\n"]
        assert spectrum.errors_at_open == []
        assert spectrum.serial_poll() == 0x10
    assert usb.adapter.unread == 0


def test_bytes_written_and_read_by_count_as_the_436a_does(
    usb: FakeBus, rm: pyvisa.ResourceManager
) -> None:
    heard: list[bytes] = []
    device = usb.instruments[ADDRESS] = FakeInstrument(heard.append)
    with HP436A(rm, RESOURCE) as meter:
        assert device.clears == 1
        meter.write_bytes(b"9D+V")
        # As they are: no termination, EOI on the last.
        assert usb.adapter.sent[-1] == (b"9D+V", True)
        device.output.append(b"PIA 0123E-02\r\n")
        assert meter.read_bytes(14) == b"PIA 0123E-02\r\n"
        assert heard == [b"9D+V"]
    # Its close returns the meter to its front panel.
    assert device.locals == 1
    assert usb.adapter.unread == 0


def test_local_is_go_to_local_through_control_ren(
    usb: FakeBus, rm: pyvisa.ResourceManager, caplog: pytest.LogCaptureFixture
) -> None:
    device = usb.instruments[ADDRESS] = FakeInstrument()
    with Connection(rm, RESOURCE) as connection, caplog.at_level(logging.WARNING):
        connection.local()
        assert usb.adapter.commands == [TO_LISTEN + bytes([GO_TO_LOCAL])]
        assert device.locals == 1
        # REN stays: the next command puts the instrument in remote again.
        assert usb.adapter.ren
    assert "cannot go to local" not in caplog.text
    assert usb.adapter.unread == 0
