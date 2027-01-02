import contextlib
import errno
import struct
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import usb.core
import usb.util
from fake_peak_dca75 import (
    ACKNOWLEDGED,
    CALIBRATION,
    MT2_OHM,
    SERIAL,
    TESTED,
    FakeDca75,
)

from ee_instruments import peak_dca75
from ee_instruments.config import Config as Settings
from ee_instruments.peak_dca75 import (
    Adc,
    Channel,
    Command,
    Drive,
    GateMode,
    GateResistor,
    GateStatus,
    Lead,
    NotFound,
    PeakDca75,
    Terminal,
    TestState,
    UsbTransport,
    WrongFirmware,
)
from ee_instruments.peak_dca75_results import Bjt, Config


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(peak_dca75, "TEST_POLL_S", 0.0)


def test_the_identity_and_state() -> None:
    unit = PeakDca75(FakeDca75())
    assert unit.identity() == (
        "Peak Atlas DCA Pro DCA75, serial 097139, firmware 0029, hardware 0001"
    )
    now = unit.state()
    assert (now.state, now.acknowledged) == (TestState.IDLE, False)
    assert now.mt2_ohm == pytest.approx(MT2_OHM)


def test_a_unit_testing_as_it_is_connected_to_is_waited_for() -> None:
    fake = FakeDca75()
    fake.silent = 5
    PeakDca75(fake)
    assert len(fake.sent) == 6


def test_a_unit_that_does_not_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(peak_dca75, "CONTACT_TIMEOUT_S", -1.0)
    fake = FakeDca75()
    fake.silent = 100
    with pytest.raises(TimeoutError, match="STATE: no answer"):
        PeakDca75(fake)


def test_an_older_firmware_gives_its_identity_and_calibration_only() -> None:
    with pytest.raises(WrongFirmware, match="firmware 0014, .* 0029 is needed"):
        PeakDca75(FakeDca75(firmware=0x0014))
    unit = PeakDca75(FakeDca75(firmware=0x0014), any_firmware=True)
    assert "firmware 0014" in unit.identity()
    assert unit.calibration_bytes() == CALIBRATION
    for refused in (unit.start_test, unit.result, unit.test):
        with pytest.raises(WrongFirmware):
            refused()
    with pytest.raises(WrongFirmware), unit.analog():
        pass


def test_the_calibration() -> None:
    constants = PeakDca75(FakeDca75()).calibration()
    assert constants.gate_1k_ohm == pytest.approx(1056.7806, abs=1e-4)
    assert constants.mt2_ohm == pytest.approx(559.06567, abs=1e-4)
    assert constants.read_gain == pytest.approx(4.5311193, abs=1e-6)
    assert (constants.gate_offset, constants.read_offset) == (9, -33)


def test_a_test_waits_for_a_result_not_acknowledged() -> None:
    fake = FakeDca75()
    fake.state = TESTED
    found = PeakDca75(fake).test()
    assert isinstance(found, Bjt)
    assert fake.state == TESTED | ACKNOWLEDGED
    started = fake.commands().index(Command.TEST)
    # Acknowledged first, and started once though nothing else answers.
    assert fake.sent[started - 1][:3] == bytes([Command.STATE, 0, 0x82])
    assert [frame[1] for frame in fake.sent if frame[0] == Command.TEST] == [1, 2]


def test_a_start_is_not_sent_twice() -> None:
    fake = FakeDca75()
    unit = PeakDca75(fake)
    fake.silent = 2
    with pytest.raises(TimeoutError, match="TEST"):
        unit.start_test()
    assert fake.commands().count(Command.TEST) == 1


@pytest.mark.parametrize("state", [0, TESTED | ACKNOWLEDGED])
def test_no_new_result(state: int) -> None:
    fake = FakeDca75()
    fake.state = state
    with pytest.raises(TimeoutError, match="no result in 0"):
        PeakDca75(fake).wait_tested(timeout_s=0)


def test_a_command_is_sent_again_for_another_commands_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeDca75()
    unit = PeakDca75(fake)
    answers = [b"\x86".ljust(64, b"\0"), None]
    reply = fake.reply

    def once_wrong(command: Command, frame: bytes) -> bytes:
        return answers.pop(0) or reply(command, frame)

    monkeypatch.setattr(fake, "reply", once_wrong)
    assert unit.calibration_bytes() == CALIBRATION


def test_the_analog_circuits_are_given_back() -> None:
    fake = FakeDca75()
    unit = PeakDca75(fake)
    with unit.analog():
        unit.set_supply(12.5)
    assert fake.commands()[1:] == [
        Command.MODE,
        Command.LEADS_SAFE,
        Command.SUPPLY,
        Command.LEADS_SAFE,
        Command.MODE,
    ]
    assert [frame[2] for frame in fake.sent if frame[0] == Command.MODE] == [3, 0]
    with pytest.raises(RuntimeError, match="SUPPLY outside analog"):
        unit.set_supply(1.0)


@pytest.mark.parametrize("error", [KeyboardInterrupt(), OSError("gone")])
def test_the_leads_are_made_safe_after_any_error(error: BaseException) -> None:
    fake = FakeDca75()
    unit = PeakDca75(fake)
    with pytest.raises(type(error)), unit.analog():
        fake.failures[Command.VOLTS] = error
        unit.set_volts(Channel.MT2, 1.0)
    assert fake.commands()[-2:] == [Command.LEADS_SAFE, Command.MODE]
    assert fake.sent[-1][2] == 0


def test_ctrl_c_as_the_leads_are_made_safe_does_not_stop_it() -> None:
    fake = FakeDca75()
    unit = PeakDca75(fake)
    with pytest.raises(KeyboardInterrupt), unit.analog():
        fake.failures[Command.LEADS_SAFE] = KeyboardInterrupt()
        fake.failures[Command.MODE] = KeyboardInterrupt()
    assert fake.commands()[-4:] == [Command.LEADS_SAFE] * 2 + [Command.MODE] * 2


def test_the_mode_is_given_back_if_the_leads_command_fails() -> None:
    fake = FakeDca75()
    unit = PeakDca75(fake)
    with pytest.raises(OSError, match="gone"), unit.analog():
        fake.failures[Command.LEADS_SAFE] = OSError("gone")
    assert fake.sent[-1][:3] == bytes([Command.MODE, 0, 0])


def test_analog_within_analog_is_refused() -> None:
    unit = PeakDca75(FakeDca75())
    with unit.analog():
        with pytest.raises(RuntimeError, match="in use"), unit.analog():
            pass
        unit.leads_safe()


# Each call, and the frame it sends, without its zeros at the end.
CALLS: list[tuple[Callable[[PeakDca75], object], bytes]] = [
    (lambda unit: unit.set_supply(12.5), b"\x8a\0" + struct.pack("<f", 12.5)),
    (lambda unit: unit.supply_off(), b"\x8c"),
    (
        lambda unit: unit.set_volts(Channel.GATE, 1.5),
        b"\x8f\0" + struct.pack("<fB", 1.5, 2),
    ),
    (
        lambda unit: unit.set_all_volts(mt1=0.5, mt2=12.5, gate=1.0),
        b"\x90\0" + struct.pack("<3f", 0.5, 12.5, 1.0),
    ),
    (lambda unit: unit.connect_terminals(Config.N_21G), b"\x92\0\x03\x07"),
    (
        lambda unit: unit.connect_terminals(
            Config.P_21G, terminals=Terminal.MT1 | Terminal.GATE_TO_MT1
        ),
        b"\x92\0\x09\x11",
    ),
    (
        lambda unit: unit.connect_leads(
            red=Drive.MT1, green=Drive.NONE, blue=Drive.GATE
        ),
        b"\x91\0\x01\0\x03",
    ),
    (lambda unit: unit.bridge_gate(Lead.BLUE), b"\x97\0\x03"),
    (
        lambda unit: unit.set_gate_current(-0.04),
        b"\x94\0\x01" + struct.pack("<f", -0.04),
    ),
    (lambda unit: unit.gate_current_off(), b"\x94"),
    (
        lambda unit: unit.start_gate_current_shot(timeout_ms=200, burst=True),
        b"\x94\0\x06" + struct.pack("<fH", 0, 200),
    ),
    (
        lambda unit: unit.set_gate_voltage(
            0.7, config=Config.N_12G, mode=GateMode.ON_TARGET
        ),
        b"\x95\0\x07\x01" + struct.pack("<f", 0.7),
    ),
    (
        lambda unit: unit.start_gate_voltage_shot(timeout_ms=500, burst=False),
        b"\x95\0\x05\x01" + struct.pack("<fH", 0, 500),
    ),
    (lambda unit: unit.gate_voltage_off(), b"\x95\0\0\x01"),
    (
        lambda unit: unit.read_voltages(once=Adc.RED, burst=Adc.MT2 | Adc.SET_MT2),
        b"\x83\0\0\x20\x18",
    ),
]


@pytest.mark.parametrize("call, frame", CALLS)
def test_an_analog_command(call: Callable[[PeakDca75], object], frame: bytes) -> None:
    fake = FakeDca75()
    unit = PeakDca75(fake)
    with unit.analog():
        call(unit)
        assert fake.sent[-1] == frame.ljust(64, b"\0")


@pytest.mark.parametrize(
    "call",
    [
        lambda unit: unit.set_supply(15.1),
        lambda unit: unit.set_supply(-0.1),
        lambda unit: unit.set_volts(Channel.MT1, 13.7),
        lambda unit: unit.set_all_volts(mt1=0, mt2=0, gate=-0.1),
        lambda unit: unit.set_gate_current(12.1),
        lambda unit: unit.set_gate_voltage(-12.1, config=Config.N_12G),
        lambda unit: unit.start_gate_current_shot(timeout_ms=65536, burst=True),
        lambda unit: unit.start_gate_voltage_shot(timeout_ms=-1, burst=True),
    ],
)
def test_out_of_range_is_refused_before_anything_is_sent(
    call: Callable[[PeakDca75], None],
) -> None:
    fake = FakeDca75()
    unit = PeakDca75(fake)
    with unit.analog():
        sent = len(fake.sent)
        with pytest.raises(ValueError):
            call(unit)
        assert len(fake.sent) == sent


def test_what_the_analog_circuits_answer() -> None:
    fake = FakeDca75()
    fake.supply_delay = 2
    fake.volts = [float(index) for index in range(13)]
    unit = PeakDca75(fake)
    with unit.analog():
        unit.wait_supply()
        assert fake.commands().count(Command.SUPPLY_UP) == 3
        fake.supply_delay = 1000000
        with pytest.raises(TimeoutError, match="supply is not up"):
            unit.wait_supply(timeout_s=0)
        ohms = unit.set_gate_resistor(GateResistor.R_68K)
        assert ohms == pytest.approx(59174.19)
        volts = unit.read_voltages()
        assert (volts.battery, volts.set_mt2, volts.blue) == (0, 8, 12)
        unit.set_gate_current(0.5)
        reading = unit.gate_current()
        assert (reading.status, reading.value) == (GateStatus(0), 0.5)
        unit.set_gate_voltage(0.75, config=Config.N_12G)
        assert unit.gate_voltage().value == 0.75


class FakeUsb:
    """A pyusb device: its reads in turn, None for a timeout."""

    iSerialNumber = 3

    def __init__(self, *reads: bytes | None, serial: str = SERIAL) -> None:
        self.reads = list(reads)
        self.serial = serial
        self.written: list[bytes] = []
        # Errors its serial number's requests meet first.
        self.errors: list[int] = []

    def read(self, endpoint: int, size: int, timeout: int) -> bytes:
        assert (endpoint, size) == (0x81, 64)
        answer = self.reads.pop(0) if self.reads else None
        if answer is None:
            raise usb.core.USBTimeoutError("timeout", errno=errno.ETIMEDOUT)
        return answer

    def write(self, endpoint: int, data: bytes, timeout: int) -> int:
        assert endpoint == 0x01
        self.written.append(data)
        return len(data)


@pytest.fixture
def usb_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """pyusb's own functions, recorded."""
    calls: list[str] = []
    for name in ("claim_interface", "release_interface"):
        monkeypatch.setattr(
            usb.util, name, lambda device, interface, name=name: calls.append(name)
        )
    monkeypatch.setattr(
        usb.util, "dispose_resources", lambda device: calls.append("dispose")
    )

    def get_string(device: FakeUsb, index: int, langid: int) -> str:
        assert (index, langid) == (3, 0x409)
        if device.errors:
            raise usb.core.USBError("failed", errno=device.errors.pop(0))
        return device.serial

    monkeypatch.setattr(usb.util, "get_string", get_string)
    return calls


def connected(monkeypatch: pytest.MonkeyPatch, *devices: FakeUsb) -> None:
    def find(*, find_all: bool, idVendor: int, idProduct: int) -> list[FakeUsb]:
        assert (find_all, idVendor, idProduct) == (True, 0x04D8, 0xF8CA)
        return list(devices)

    monkeypatch.setattr(usb.core, "find", find)


def test_the_transport_drops_a_reply_left_from_before(usb_calls: list[str]) -> None:
    device = FakeUsb(b"old", None, b"first", b"second", None, b"late", None, b"fourth")
    transport = UsbTransport(device)
    assert transport.exchange(b"1", timeout_s=0.5) == b"first"
    assert transport.exchange(b"2", timeout_s=0.5) == b"second"
    with pytest.raises(TimeoutError, match=r"no answer in 0\.5 s"):
        transport.exchange(b"3", timeout_s=0.5)
    assert transport.exchange(b"4", timeout_s=0.5) == b"fourth"
    transport.close()
    assert usb_calls == ["claim_interface", "release_interface", "dispose"]


def test_no_permission_names_the_udev_rule(
    usb_calls: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(device: object, interface: int) -> None:
        raise usb.core.USBError("denied", errno=errno.EACCES)

    monkeypatch.setattr(usb.util, "claim_interface", denied)
    with pytest.raises(PermissionError, match="udev rule"):
        UsbTransport(FakeUsb())
    assert usb_calls == ["dispose"]


def test_the_unit_isfind_device_by_serial_number(
    usb_calls: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    one, other = FakeUsb(), FakeUsb(serial="100000")
    other.errors = [errno.EPIPE] * 5
    connected(monkeypatch, one, other)
    assert peak_dca75.find_device(serial="100000") is other
    with pytest.raises(ValueError, match="DCA75s 097139, 100000: give --serial"):
        peak_dca75.find_device(serial=None)
    with pytest.raises(NotFound, match="no DCA75 of serial 1 is connected"):
        peak_dca75.find_device(serial="1")
    connected(monkeypatch, one)
    assert peak_dca75.find_device(serial=None) is one
    connected(monkeypatch)
    with pytest.raises(NotFound, match="no DCA75 is connected"):
        peak_dca75.find_device(serial=None)


@pytest.mark.parametrize(
    "errors, raised",
    [([errno.EACCES], PermissionError), ([errno.EPIPE] * 20, usb.core.USBError)],
)
def test_a_serial_number_that_cannot_be_read(
    errors: list[int],
    raised: type[Exception],
    usb_calls: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = FakeUsb()
    device.errors = errors
    connected(monkeypatch, device)
    with pytest.raises(raised):
        peak_dca75.find_device(serial=SERIAL)


def test_a_unit_that_is_refused_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeDca75(firmware=0x0014)
    monkeypatch.setattr(peak_dca75, "find_device", lambda *, serial: None)
    monkeypatch.setattr(peak_dca75, "UsbTransport", lambda device: fake)
    with pytest.raises(WrongFirmware):
        peak_dca75.connect(serial=None)
    assert fake.closed


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeDca75:
    """The unit the command opens."""
    fake = FakeDca75()
    monkeypatch.setattr(peak_dca75, "find_device", lambda *, serial: serial)
    monkeypatch.setattr(peak_dca75, "UsbTransport", lambda device: fake)
    return fake


def test_the_serial_number_is_the_settings(
    site_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[Any] = []
    monkeypatch.setattr(
        peak_dca75, "connect", lambda **options: opened.append(options["serial"])
    )
    peak_dca75.from_settings(settings=site_settings)
    peak_dca75.from_settings(settings=site_settings, serial="1")
    assert opened == ["000000", "1"]


def test_identify_and_status(
    fake: FakeDca75, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.firmware = 0x0014
    assert peak_dca75.main(["identify"]) == 0
    assert "serial 097139, firmware 0014" in capsys.readouterr().out
    assert fake.closed
    fake.closed = False
    fake.state = TESTED | ACKNOWLEDGED
    assert peak_dca75.main(["status"]) == 0
    assert capsys.readouterr().out == "state: tested, result read\n"


def test_test_prints_the_part(
    fake: FakeDca75, capsys: pytest.CaptureFixture[str]
) -> None:
    assert peak_dca75.main(["test"]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[0] == "PNP silicon transistor: red C, green E, blue B"
    assert "  hFE 59" in printed


def test_dump_cal(fake: FakeDca75, tmp_path: Path) -> None:
    file = tmp_path / "cal.bin"
    assert peak_dca75.main(["dump-cal", str(file)]) == 0
    assert file.read_bytes() == CALIBRATION
    fake.closed = False
    with pytest.raises(FileExistsError):
        peak_dca75.main(["dump-cal", str(file)])


def test_the_bootloader_is_entered_with_no_reply_awaited() -> None:
    fake = FakeDca75(firmware=0x0014)
    PeakDca75(fake, any_firmware=True).enter_bootloader()
    assert fake.sent[-1] == bytes([0x88]).ljust(64, b"\0")


def test_a_frame_with_no_reply(usb_calls: list[str]) -> None:
    device = FakeUsb()
    UsbTransport(device).send(bytes(64), timeout_s=1.0)
    assert device.written == [bytes(64)]


@pytest.mark.parametrize("error, raised", [(errno.ENODEV, False), (errno.EIO, True)])
def test_closing_a_unit_that_has_left_the_bus(
    error: int, raised: bool, usb_calls: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def gone(device: object, interface: int) -> None:
        raise usb.core.USBError("gone", errno=error)

    transport = UsbTransport(FakeUsb())
    monkeypatch.setattr(usb.util, "release_interface", gone)
    with pytest.raises(usb.core.USBError) if raised else contextlib.nullcontext():
        transport.close()
    assert usb_calls[-1].startswith("dispose")
