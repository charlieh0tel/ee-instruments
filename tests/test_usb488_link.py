import inspect
import logging
import subprocess
import sys

import pytest
import pyvisa
import usb.core
from fake_scpi import FakeManager, FakeResource
from fake_usb488 import (
    FAILED,
    GET_CAPABILITIES,
    GO_TO_LOCAL,
    READ_STATUS_BYTE,
    FakeLibrary,
    FakeSession,
    FakeUsbResource,
    FakeUsbtmc,
    Transfer,
)
from pyvisa.constants import StatusCode

from ee_instruments import usb488_link
from ee_instruments.scpi import USB488_LINK, Connection, ScpiInstrument
from ee_instruments.usb488_link import (
    CAPABILITY_REN_CONTROL,
    CAPABILITY_USB488,
    DRAIN_TIMEOUT_MS,
    MAX_STALE,
    NOTIFY_TIMEOUT_MS,
    STATUS_TRIES,
    Request,
    local,
    status_byte,
)

RESOURCE = "USB0::0x0AAD::0x0054::000000::0::INSTR"
# What the fake USBTMC object has for its timeout, ms.
TIMEOUT_MS = 2000
# A status byte with EAV (bit 2) and MSS (bit 6).
STATUS_BYTE = 0x44
# bmRequestType of a class request to an interface, device to host.
CLASS_INTERFACE_IN = 0xA1


def test_local_is_go_to_local_after_the_capabilities() -> None:
    interface = FakeUsbtmc(interface_number=1)
    assert local(FakeUsbResource(interface)) is True
    assert interface.usb_dev.remote is False
    assert interface.usb_dev.transfers == [
        Transfer(CLASS_INTERFACE_IN, GET_CAPABILITIES, 0, 1, 0x18, TIMEOUT_MS),
        Transfer(CLASS_INTERFACE_IN, GO_TO_LOCAL, 0, 1, 1, TIMEOUT_MS),
    ]


def test_the_capabilities_are_read_once_for_a_resource() -> None:
    interface = FakeUsbtmc()
    resource = FakeUsbResource(interface)
    local(resource)
    status_byte(resource)
    local(resource)
    assert interface.usb_dev.requests() == [
        GET_CAPABILITIES,
        GO_TO_LOCAL,
        READ_STATUS_BYTE,
        GO_TO_LOCAL,
    ]
    other = FakeUsbtmc()
    local(FakeUsbResource(other))
    assert other.usb_dev.requests() == [GET_CAPABILITIES, GO_TO_LOCAL]


def test_local_is_not_sent_without_the_capability(
    caplog: pytest.LogCaptureFixture,
) -> None:
    interface = FakeUsbtmc(capabilities=CAPABILITY_USB488)
    assert local(FakeUsbResource(interface)) is False
    assert interface.usb_dev.requests() == [GET_CAPABILITIES]
    assert interface.usb_dev.remote is True
    assert "capabilities 0x04: no GO_TO_LOCAL" in caplog.text


def test_local_raises_for_an_answer_that_is_not_success() -> None:
    interface = FakeUsbtmc()
    resource = FakeUsbResource(interface)
    status_byte(resource)
    interface.usb_dev.status = FAILED
    with pytest.raises(OSError, match="GO_TO_LOCAL answered '80'"):
        local(resource)


def test_capabilities_that_are_not_success_raise_and_are_asked_again() -> None:
    interface = FakeUsbtmc()
    resource = FakeUsbResource(interface)
    interface.usb_dev.status = FAILED
    with pytest.raises(OSError, match="GET_CAPABILITIES answered '80 "):
        local(resource)
    interface.usb_dev.status = 0x01
    assert local(resource) is True
    assert interface.usb_dev.requests() == [
        GET_CAPABILITIES,
        GET_CAPABILITIES,
        GO_TO_LOCAL,
    ]


def test_the_status_byte_comes_on_the_interrupt_endpoint() -> None:
    interface = FakeUsbtmc(interface_number=1)
    interface.usb_dev.status_byte = STATUS_BYTE
    assert status_byte(FakeUsbResource(interface)) == STATUS_BYTE
    assert interface.usb_dev.transfers[1:] == [
        Transfer(CLASS_INTERFACE_IN, READ_STATUS_BYTE, 2, 1, 3, TIMEOUT_MS)
    ]
    assert interface.usb_intr_in is not None
    # The drain, which found nothing, then the packet.
    assert interface.usb_intr_in.timeouts == [DRAIN_TIMEOUT_MS, NOTIFY_TIMEOUT_MS]
    assert not interface.usb_intr_in.packets


def test_the_tags_go_from_2_to_127_and_around() -> None:
    interface = FakeUsbtmc()
    resource = FakeUsbResource(interface)
    for _ in range(127):
        assert status_byte(resource) == 0
    tags = [transfer.value for transfer in interface.usb_dev.transfers[1:]]
    assert tags == [*range(2, 128), 2]


def test_stale_interrupt_packets_are_dropped_before_the_request(
    caplog: pytest.LogCaptureFixture,
) -> None:
    interface = FakeUsbtmc()
    interface.usb_dev.status_byte = STATUS_BYTE
    assert interface.usb_intr_in is not None
    # A service request's packet and an older answer, for the tag to come.
    interface.usb_intr_in.packets.extend([b"\x81\x40", b"\x82\x00"])
    with caplog.at_level(logging.INFO):
        assert status_byte(FakeUsbResource(interface)) == STATUS_BYTE
    assert interface.usb_dev.requests() == [GET_CAPABILITIES, READ_STATUS_BYTE]
    assert "stale USB488 interrupt packet '81 40'" in caplog.text
    assert "stale USB488 interrupt packet '82 00'" in caplog.text


def test_a_busy_interrupt_endpoint_is_drained_and_asked_again() -> None:
    interface = FakeUsbtmc()
    interface.usb_dev.status_byte = STATUS_BYTE
    interface.usb_dev.busy = STATUS_TRIES - 1
    assert status_byte(FakeUsbResource(interface)) == STATUS_BYTE
    asked = interface.usb_dev.transfers[1:]
    assert [transfer.request for transfer in asked] == [READ_STATUS_BYTE] * 3
    assert [transfer.value for transfer in asked] == [2, 3, 4]
    assert interface.usb_intr_in is not None
    assert interface.usb_intr_in.timeouts == [
        *[DRAIN_TIMEOUT_MS] * 3,
        NOTIFY_TIMEOUT_MS,
    ]


def test_an_interrupt_endpoint_that_stays_busy_raises() -> None:
    interface = FakeUsbtmc()
    interface.usb_dev.busy = STATUS_TRIES
    with pytest.raises(OSError, match="interrupt endpoint busy"):
        status_byte(FakeUsbResource(interface))
    assert interface.usb_dev.requests() == [
        GET_CAPABILITIES,
        *[READ_STATUS_BYTE] * STATUS_TRIES,
    ]


def test_a_packet_of_another_tag_after_the_request_is_dropped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    interface = FakeUsbtmc()
    interface.usb_dev.status_byte = STATUS_BYTE
    # A service request's packet, come since the drain.
    interface.usb_dev.ahead = [b"\x81\x40"]
    with caplog.at_level(logging.INFO):
        assert status_byte(FakeUsbResource(interface)) == STATUS_BYTE
    assert "interrupt packet '81 40', not tag 2's" in caplog.text
    assert interface.usb_intr_in is not None
    assert not interface.usb_intr_in.packets


def test_packets_of_other_tags_without_end_raise() -> None:
    interface = FakeUsbtmc()
    interface.usb_dev.ahead = [b"\x81\x40"] * MAX_STALE
    with pytest.raises(OSError, match="no USB488 interrupt packet for tag 2"):
        status_byte(FakeUsbResource(interface))


def test_no_interrupt_packet_raises_the_timeout() -> None:
    interface = FakeUsbtmc()
    interface.usb_dev.silent = True
    with pytest.raises(usb.core.USBTimeoutError):
        status_byte(FakeUsbResource(interface))


def test_an_answer_with_another_tag_raises() -> None:
    interface = FakeUsbtmc()
    interface.usb_dev.wrong_tag = 1
    with pytest.raises(OSError, match="answered tag 3 to 2"):
        status_byte(FakeUsbResource(interface))


def test_without_an_interrupt_endpoint_the_status_byte_is_in_the_answer() -> None:
    interface = FakeUsbtmc(interrupt=False)
    interface.usb_dev.status_byte = STATUS_BYTE
    assert status_byte(FakeUsbResource(interface)) == STATUS_BYTE
    assert interface.usb_dev.requests() == [GET_CAPABILITIES, READ_STATUS_BYTE]


def test_the_status_byte_is_not_asked_of_an_interface_that_is_not_488_2(
    caplog: pytest.LogCaptureFixture,
) -> None:
    interface = FakeUsbtmc(capabilities=CAPABILITY_REN_CONTROL)
    assert status_byte(FakeUsbResource(interface)) is None
    assert interface.usb_dev.requests() == [GET_CAPABILITIES]
    assert "capabilities 0x02: no READ_STATUS_BYTE" in caplog.text


def test_a_transfer_that_fails_raises_usberror() -> None:
    interface = FakeUsbtmc()
    resource = FakeUsbResource(interface)
    interface.usb_dev.fails = True
    with pytest.raises(usb.core.USBError):
        local(resource)
    with pytest.raises(usb.core.USBError):
        status_byte(resource)
    interface.usb_dev.fails = False
    assert status_byte(resource) == 0
    interface.usb_dev.fails = True
    with pytest.raises(usb.core.USBError):
        local(resource)
    with pytest.raises(usb.core.USBError):
        status_byte(resource)


@pytest.mark.parametrize("missing", ["usb_dev", "usb_intf", "usb_intr_in", "timeout"])
def test_a_session_that_is_not_as_expected_is_logged_and_not_served(
    missing: str, caplog: pytest.LogCaptureFixture
) -> None:
    interface = FakeUsbtmc()
    delattr(interface, missing)
    resource = FakeUsbResource(interface)
    assert status_byte(resource) is None
    assert "USB session is not as expected" in caplog.text
    assert missing in caplog.text
    if missing != "usb_intr_in":
        caplog.clear()
        assert local(resource) is False
        assert "USB session is not as expected" in caplog.text


def test_a_session_with_no_interface_is_logged_and_not_served(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resource = FakeUsbResource(FakeUsbtmc())
    session = resource.visalib.sessions[resource.session]
    assert isinstance(session, FakeSession)
    del session.interface
    assert local(resource) is False
    assert status_byte(resource) is None
    assert caplog.text.count("USB session is not as expected") == 2


def test_another_resource_is_not_served() -> None:
    not_usb = FakeUsbResource(FakeUsbtmc())
    not_usb.visalib = FakeLibrary(object())
    unknown = FakeUsbResource(FakeUsbtmc())
    unknown.session += 1
    for resource in (FakeResource(), object(), not_usb, unknown):
        assert local(resource) is False
        assert status_byte(resource) is None


def test_no_request_is_a_clear() -> None:
    """INITIATE_CLEAR (5) left an SMB100A deaf until it was replugged."""
    assert {request.value for request in Request} == {
        GET_CAPABILITIES,
        READ_STATUS_BYTE,
        GO_TO_LOCAL,
    }
    # Every control transfer is _request()'s, which takes a Request.
    source = inspect.getsource(usb488_link)
    assert source.count("ctrl_transfer") == 1
    assert "ctrl_transfer" in inspect.getsource(usb488_link._request)


def connected(interface: FakeUsbtmc) -> Connection:
    return Connection(FakeManager(FakeUsbResource(interface)), RESOURCE).open()


def test_connection_local_is_go_to_local() -> None:
    interface = FakeUsbtmc()
    connection = connected(interface)
    connection.local()
    assert interface.usb_dev.requests() == [GET_CAPABILITIES, GO_TO_LOCAL]
    assert interface.usb_dev.remote is False


def test_connection_local_logs_that_an_interface_without_it_cannot(
    caplog: pytest.LogCaptureFixture,
) -> None:
    interface = FakeUsbtmc(capabilities=CAPABILITY_USB488)
    connected(interface).local()
    assert interface.usb_dev.requests() == [GET_CAPABILITIES]
    assert "no GO_TO_LOCAL" in caplog.text
    assert f"{RESOURCE}: the resource cannot go to local" in caplog.text


def test_connection_local_raises_a_transfer_s_error() -> None:
    interface = FakeUsbtmc()
    interface.usb_dev.fails = True
    with pytest.raises(usb.core.USBError):
        connected(interface).local()


def test_connection_serial_poll_is_read_status_byte() -> None:
    interface = FakeUsbtmc()
    interface.usb_dev.status_byte = STATUS_BYTE
    connection = connected(interface)
    resource = connection.inst
    assert isinstance(resource, FakeUsbResource)
    assert connection.serial_poll() == STATUS_BYTE
    assert interface.usb_dev.requests() == [GET_CAPABILITIES, READ_STATUS_BYTE]
    assert resource.written == []


def test_connection_serial_poll_of_status_byte_zero() -> None:
    assert connected(FakeUsbtmc(interrupt=False)).serial_poll() == 0


def test_connection_serial_poll_raises_a_transfer_s_error() -> None:
    interface = FakeUsbtmc()
    interface.usb_dev.fails = True
    with pytest.raises(usb.core.USBError):
        connected(interface).serial_poll()


def test_connection_serial_poll_is_not_supported_where_usb488_cannot(
    caplog: pytest.LogCaptureFixture,
) -> None:
    not_488_2 = FakeUsbtmc(capabilities=CAPABILITY_REN_CONTROL)
    unexpected = FakeUsbtmc()
    del unexpected.usb_dev
    for interface in (not_488_2, unexpected):
        with pytest.raises(pyvisa.errors.VisaIOError) as raised:
            connected(interface).serial_poll()
        assert raised.value.error_code == StatusCode.error_nonsupported_operation
    assert "no READ_STATUS_BYTE" in caplog.text
    assert "USB session is not as expected" in caplog.text


def test_connection_serial_poll_raises_another_error_as_it_is() -> None:
    class Failing(FakeUsbResource):
        def read_stb(self) -> int:
            raise pyvisa.errors.VisaIOError(StatusCode.error_io)

    interface = FakeUsbtmc()
    connection = Connection(FakeManager(Failing(interface)), RESOURCE).open()
    with pytest.raises(pyvisa.errors.VisaIOError) as raised:
        connection.serial_poll()
    assert raised.value.error_code == StatusCode.error_io
    assert interface.usb_dev.transfers == []


def test_a_resource_with_a_serial_poll_is_asked_nothing_over_usb() -> None:
    class Polled(FakeUsbResource):
        def read_stb(self) -> int:
            return STATUS_BYTE

    interface = FakeUsbtmc()
    connection = Connection(FakeManager(Polled(interface)), RESOURCE).open()
    assert connection.serial_poll() == STATUS_BYTE
    assert interface.usb_dev.transfers == []


def test_a_usb_instrument_opens_settles_and_closes_without_a_clear(
    caplog: pytest.LogCaptureFixture,
) -> None:
    interface = FakeUsbtmc()
    with (
        caplog.at_level(logging.INFO),
        ScpiInstrument(FakeManager(FakeUsbResource(interface)), RESOURCE) as instrument,
    ):
        instrument.settle()
        assert instrument.serial_poll() == 0
        instrument.local()
    assert "the resource has no device clear" in caplog.text
    assert interface.usb_dev.requests() == [
        GET_CAPABILITIES,
        READ_STATUS_BYTE,
        GO_TO_LOCAL,
    ]


def test_without_usb488_link_there_is_no_local_and_no_serial_poll(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # None in sys.modules makes the import raise ImportError.
    monkeypatch.setitem(sys.modules, USB488_LINK, None)
    interface = FakeUsbtmc()
    connection = connected(interface)
    connection.local()
    with pytest.raises(pyvisa.errors.VisaIOError) as raised:
        connection.serial_poll()
    assert raised.value.error_code == StatusCode.error_nonsupported_operation
    assert interface.usb_dev.transfers == []
    assert caplog.text.count(f"{USB488_LINK} cannot be imported") == 2
    assert "cannot go to local" in caplog.text


def test_scpi_imports_without_usb488_link() -> None:
    code = (
        "import sys; sys.modules['pyvisa_py'] = None; sys.modules['usb'] = None;"
        " import ee_instruments.scpi;"
        f" assert {USB488_LINK!r} not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
