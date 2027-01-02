"""Peak Atlas DCA Pro (DCA75) semiconductor analyzer, by USB.

    peak_dca75 [--config FILE] [--serial SN] identify
    peak_dca75 ... status
    peak_dca75 ... test
    peak_dca75 ... dump-cal FILE

`test` has the unit test what is on its leads, about 3.5 s, and prints the
part, its leads and what was measured (peak_dca75_results).  `dump-cal`
writes the 40 bytes of calibration constants to FILE, which must not be
there.  `identify` and `dump-cal` work on any firmware.  The rest need
firmware 0029, whose frames this decodes: an older one is refused.

Source: the PC software of Peak Electronic Design, V1.1.25.147
(https://www.peakelec.co.uk), whose commands, structures and limits these
are.  Nothing here writes the calibration, the serial number or the
display's contrast.

The unit is USB 04d8:f8ca, interface 0, bulk endpoints 0x01 out and 0x81
in.  A command is a frame of 64 bytes, the command first and a status
second; the reply is another of the same command.  On Linux a user other
than root needs a udev rule:

    SUBSYSTEM=="usb", ATTR{idVendor}=="04d8", ATTR{idProduct}=="f8ca", \\
        MODE="0660", GROUP="plugdev", TAG+="uaccess"

The unit turns itself off when idle and leaves the bus: its `on` button
brings it back, with a test first.  It answers nothing while it tests, so
`connect()` tries for CONTACT_TIMEOUT_S.

A serial number is text, leading zeros and all: `--serial`, else the
settings' `[peak_dca75] serial` (ee_instruments.config), else the only
unit connected.

`PeakDca75.analog()` gives a program the unit's supply, its three voltage
DACs, its gate drive and its ADCs while it lasts, and no longer: on any way
out, Ctrl-C included, the leads are made safe and the unit's own mode comes
back.  The leads reach the DACs through a resistor of about 560 ohm at
main terminal 2 and GateResistor at the gate, so a current is a difference
of two `Voltages`.

# Testing

.. include:: ../../docs/testing/peak_dca75.md
   :start-line: 2
"""

import argparse
import contextlib
import errno
import struct
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from enum import IntEnum, IntFlag
from pathlib import Path
from types import TracebackType
from typing import Any, NamedTuple, Protocol, Self

import usb.core
import usb.util

from ee_instruments import cli, memory_dump, peak_dca75_results
from ee_instruments.config import SERIAL
from ee_instruments.config import Config as Settings
from ee_instruments.peak_dca75_results import FRAME_BYTES, Config, Result
from ee_instruments.units import check_range

CONFIG_SECTION = "peak_dca75"
NAME = "Peak Atlas DCA Pro DCA75"

USB_VENDOR, USB_PRODUCT = 0x04D8, 0xF8CA
INTERFACE = 0
ENDPOINT_OUT, ENDPOINT_IN = 0x01, 0x81
# The language of its strings, US English, and how often one is asked for.
LANGUAGE = 0x0409
STRING_TRIES = 20
# The firmware whose frames this module decodes.
FIRMWARE = 0x0029

# How long a reply is waited for, and how often a command is sent without
# one.  Every command but START_TEST can be sent twice.
REPLY_TIMEOUT_S = 0.5
TRIES = 3
# How long a reply left unread from before is waited for.
STALE_TIMEOUT_S = 0.02
# How long a unit just turned on, which tests first, may take to answer.
CONTACT_TIMEOUT_S = 10.0
# How long a test may take, and how often the unit is asked.
TEST_TIMEOUT_S = 20.0
TEST_POLL_S = 0.1

# Peak's BOOST_MAX_VOLTS, MAX_V and MAX_CURRENT (mA).
SUPPLY_RANGE_V = (0.0, 15.0)
GATE_RANGE_V = (-12.0, 12.0)
GATE_RANGE_MA = (-12.0, 12.0)
# A DAC's full scale: 2.048 V by the lowest gain of a unit's calibration,
# nominally 6.667.
DAC_RANGE_V = (0.0, 13.6)
# A gate drive's timeout is an unsigned 16-bit number of ms.
GATE_TIMEOUT_RANGE_MS = (0, 0xFFFF)
# Peak's BOOST_TIMEOUT: how long the supply may take to come up.
SUPPLY_TIMEOUT_S = 0.3


class Command(IntEnum):
    """The first byte of a frame.  Peak's software has others, which write
    the serial number or the contrast, or make its self test."""

    ADCS = 0x83
    CALIBRATION = 0x84
    TEST = 0x85
    STATE = 0x86
    BOOTLOADER = 0x88
    SUPPLY = 0x8A
    SUPPLY_UP = 0x8B
    SUPPLY_OFF = 0x8C
    LEADS_SAFE = 0x8D
    GATE_RESISTOR = 0x8E
    VOLTS = 0x8F
    ALL_VOLTS = 0x90
    LEAD_DRIVES = 0x91
    CONNECT = 0x92
    MODE = 0x93
    GATE_CURRENT = 0x94
    GATE_VOLTAGE = 0x95
    BRIDGE_GATE = 0x97


# The status byte of a TEST command.
_START_TEST = 1
_READ_RESULT = 2


class TestState(IntEnum):
    """What the unit does."""

    # Not a test of pytest's.
    __test__ = False

    IDLE = 0
    TESTING = 1
    TESTED = 2


# Set in the state byte once the result is acknowledged.
_ACKNOWLEDGED = 0x80


class Mode(IntEnum):
    """Who has the unit's analog circuits."""

    OWN = 0
    USB = 3


class Channel(IntEnum):
    """A voltage DAC: main terminal 1's (emitter, source), main terminal
    2's (collector, drain) or the gate's."""

    MT1 = 0
    MT2 = 1
    GATE = 2


class GateResistor(IntEnum):
    """The resistor in series with the gate."""

    R_1K = 1
    R_8K2 = 2
    R_68K = 3
    R_470K = 4


class Terminal(IntFlag):
    """The terminals connect() joins to their leads, and the gate clamps."""

    MT1 = 1
    MT2 = 2
    GATE = 4
    GATE_TO_MT1 = 16
    GATE_TO_MT2 = 32


ALL_TERMINALS = Terminal.MT1 | Terminal.MT2 | Terminal.GATE


class Drive(IntEnum):
    """What drives a lead."""

    NONE = 0
    MT1 = 1
    MT2 = 2
    GATE = 3


class Lead(IntEnum):
    NONE = 0
    RED = 1
    GREEN = 2
    BLUE = 3


class GateMode(IntEnum):
    """Peak's CxMODE: how a gate current or voltage is set, or what is asked
    of it."""

    OFF = 0
    ON = 1
    READ = 3
    SHOT = 5
    SHOT_BURST = 6
    ON_TARGET = 7
    ON_STEP = 8


class GateStatus(IntFlag):
    """Peak's CxSTATE, whose RUNNING has RUN's bit too."""

    RUN = 1
    RUNNING = 2
    ACQUIRED = 4
    FAILED = 8
    TRIGGERED = 16
    TRIGGERED_BURST = 32
    TIMED_OUT = 64


class Adc(IntFlag):
    """The multiplexed voltages read_voltages() can have converted."""

    SET_GATE = 1
    GATE = 2
    SET_MT1 = 4
    SET_MT2 = 8
    MT2 = 16
    RED = 32
    GREEN = 64
    BLUE = 128


NO_ADC = Adc(0)


class Voltages(NamedTuple):
    """An ADCS reply's floats, V, in its order."""

    battery: float
    battery_test: float
    rail_12v: float
    supply: float
    reference: float
    # Either side of the gate's resistor.
    set_gate: float
    gate: float
    set_mt1: float
    # Either side of main terminal 2's resistor.
    set_mt2: float
    mt2: float
    # At the leads.
    red: float
    green: float
    blue: float


@dataclass(frozen=True)
class GateReading:
    """A gate drive's answer: its status and its current, mA, or voltage,
    V."""

    status: GateStatus
    value: float


@dataclass(frozen=True)
class State:
    """A STATE reply."""

    state: TestState
    # Whether the result held has been acknowledged.
    acknowledged: bool
    # Peak's HardType and FirmType; the firmware is shown in hex.
    hardware: int
    firmware: int
    serial: str
    # Main terminal 2's resistor, as calibrated.
    mt2_ohm: float


@dataclass(frozen=True)
class Calibration:
    """The calibration constants, in their order in the unit (Peak's
    stROMCalDataValues)."""

    gate_1k_ohm: float
    gate_8k2_ohm: float
    gate_68k_ohm: float
    gate_470k_ohm: float
    mt2_ohm: float
    mt1_gain: float
    mt2_gain: float
    gate_gain: float
    read_gain: float
    mt1_offset: int
    mt2_offset: int
    gate_offset: int
    read_offset: int


# Bodies, after a frame's command and status: a STATE reply's (state,
# hardware, firmware, serial, main terminal 2's ohms), the calibration, an
# ADCS reply's floats after the three masks asked with, and the gate drives'
# (mode, current, timeout ms, status), (mode, config, voltage, ...).
_STATE = struct.Struct("<BHH12sf")
CALIBRATION = struct.Struct("<9f4b")
_ADC_MASKS = struct.Struct("<3B")
_ADC_VOLTS = struct.Struct("<13f")
_GATE_CURRENT = struct.Struct("<BfHB")
_GATE_VOLTAGE = struct.Struct("<BBfHB")
_GATE_RESISTOR = struct.Struct("<Bf")
_BODY = 2


class NotFound(OSError):
    """No such unit is connected."""


class WrongFirmware(RuntimeError):
    """The unit's firmware is not the one whose frames are known."""


class Transport(Protocol):
    """Exchanges frames with a unit."""

    def exchange(self, frame: bytes, *, timeout_s: float) -> bytes:
        """The reply to a frame.  Raises TimeoutError for none."""
        ...

    def send(self, frame: bytes, *, timeout_s: float) -> None:
        """Sends a frame that has no reply.  Raises TimeoutError."""
        ...

    def close(self) -> None: ...


class UsbTransport:
    """A unit's two bulk endpoints, its interface claimed."""

    def __init__(self, device: Any) -> None:
        """Raises OSError if the device cannot be opened, or another
        program has it."""
        self._device = device
        # Whether an exchange did not end: its reply may still come.
        self._stale = True
        try:
            usb.util.claim_interface(device, INTERFACE)
        except usb.core.USBError as error:
            usb.util.dispose_resources(device)
            raise denied(error) from error

    def exchange(self, frame: bytes, *, timeout_s: float) -> bytes:
        if self._stale:
            self._drop_stale()
        self._stale = True
        try:
            self._device.write(ENDPOINT_OUT, frame, _ms(timeout_s))
            reply = bytes(self._device.read(ENDPOINT_IN, FRAME_BYTES, _ms(timeout_s)))
        except usb.core.USBTimeoutError as error:
            raise TimeoutError(f"no answer in {timeout_s} s") from error
        self._stale = False
        return reply

    def send(self, frame: bytes, *, timeout_s: float) -> None:
        try:
            self._device.write(ENDPOINT_OUT, frame, _ms(timeout_s))
        except usb.core.USBTimeoutError as error:
            raise TimeoutError(f"not sent in {timeout_s} s") from error

    def _drop_stale(self) -> None:
        with contextlib.suppress(usb.core.USBTimeoutError):
            while True:
                self._device.read(ENDPOINT_IN, FRAME_BYTES, _ms(STALE_TIMEOUT_S))

    def close(self) -> None:
        """Nothing is raised for a unit that has left the bus."""
        try:
            usb.util.release_interface(self._device, INTERFACE)
        except usb.core.USBError as error:
            if error.errno != errno.ENODEV:
                raise
        finally:
            usb.util.dispose_resources(self._device)


def _ms(seconds: float) -> int:
    return round(seconds * 1000)


def _persistently(step: Callable[[], None]) -> None:
    """Does `step`, again if Ctrl-C lands in it, which is then raised."""
    try:
        step()
    except KeyboardInterrupt:
        step()
        raise


class PeakDca75:
    """A DCA75 through `transport`.  Use as a context manager, which closes
    it."""

    def __init__(self, transport: Transport, *, any_firmware: bool = False) -> None:
        """Waits for the unit to answer.  Raises TimeoutError if it does not,
        and WrongFirmware for one other than FIRMWARE unless `any_firmware`,
        with which only the identity, the state and the calibration may be
        read."""
        self._transport = transport
        self._analog = False
        # What the gate was last set to, which its later frames repeat.
        self._gate_ma = 0.0
        self._gate_v = 0.0
        self._gate_config = Config.N_12G
        self._first = self._contact()
        if not any_firmware:
            self._check_firmware()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._transport.close()

    def _exchange(
        self,
        command: Command,
        body: bytes = b"",
        *,
        status: int = 0,
        tries: int = TRIES,
    ) -> bytes:
        """The reply to a command, sent again, `tries` times in all, if none
        or another's comes."""
        frame = (bytes([command, status]) + body).ljust(FRAME_BYTES, b"\0")
        failure = ""
        for _ in range(tries):
            try:
                reply = self._transport.exchange(frame, timeout_s=REPLY_TIMEOUT_S)
            except TimeoutError as error:
                failure = str(error)
                continue
            if len(reply) == FRAME_BYTES and reply[0] == command:
                return reply
            failure = f"answered {reply[:4].hex(' ')!r}"
        raise TimeoutError(f"{NAME}: {command.name}: {failure}")

    def _contact(self) -> State:
        deadline = time.monotonic() + CONTACT_TIMEOUT_S
        while True:
            try:
                return self._state(tries=1)
            except TimeoutError:
                if time.monotonic() > deadline:
                    raise

    def _check_firmware(self) -> None:
        if self._first.firmware != FIRMWARE:
            raise WrongFirmware(
                f"{NAME}: firmware {self._first.firmware:04X}, whose frames are"
                f" not known: {FIRMWARE:04X} is needed"
            )

    # Identity, state and calibration.

    def identity(self) -> str:
        """The model, serial number, firmware and hardware."""
        return (
            f"{NAME}, serial {self._first.serial},"
            f" firmware {self._first.firmware:04X},"
            f" hardware {self._first.hardware:04X}"
        )

    def _state(self, *, tries: int = TRIES) -> State:
        reply = self._exchange(Command.STATE, tries=tries)
        state, hardware, firmware, serial, mt2_ohm = _STATE.unpack_from(reply, _BODY)
        return State(
            state=TestState(state & ~_ACKNOWLEDGED),
            acknowledged=bool(state & _ACKNOWLEDGED),
            hardware=hardware,
            firmware=firmware,
            serial=serial.decode("utf-16-le").rstrip("\0"),
            mt2_ohm=mt2_ohm,
        )

    def state(self) -> State:
        """What the unit does now.  Raises TimeoutError while it tests, when
        it mostly does not answer."""
        return self._state()

    def calibration_bytes(self) -> bytes:
        """The calibration constants as the unit has them."""
        reply = self._exchange(Command.CALIBRATION)
        return reply[_BODY : _BODY + CALIBRATION.size]

    def enter_bootloader(self) -> None:
        """Leave the firmware for the bootloader, another USB device
        (peak_dca75_flash): all that is left to do here is close()."""
        frame = bytes([Command.BOOTLOADER]).ljust(FRAME_BYTES, b"\0")
        self._transport.send(frame, timeout_s=REPLY_TIMEOUT_S)

    def calibration(self) -> Calibration:
        """The calibration constants."""
        return Calibration(*CALIBRATION.unpack(self.calibration_bytes()))

    # The test.

    def acknowledge(self) -> None:
        """Mark the result held as read, so that the next is seen to be
        new."""
        self._exchange(Command.STATE, bytes([TestState.TESTED | _ACKNOWLEDGED]))

    def start_test(self) -> None:
        """Start a test, as the unit's button does."""
        self._check_firmware()
        self._exchange(Command.TEST, status=_START_TEST, tries=1)

    def wait_tested(self, *, timeout_s: float = TEST_TIMEOUT_S) -> None:
        """Wait for a result not acknowledged.  Raises TimeoutError."""
        deadline = time.monotonic() + timeout_s
        while True:
            with contextlib.suppress(TimeoutError):
                now = self._state(tries=1)
                if now.state is TestState.TESTED and not now.acknowledged:
                    return
            if time.monotonic() > deadline:
                raise TimeoutError(f"{NAME}: no result in {timeout_s} s")
            time.sleep(TEST_POLL_S)

    def result(self) -> Result:
        """The result the unit holds."""
        self._check_firmware()
        return peak_dca75_results.decode(
            self._exchange(Command.TEST, status=_READ_RESULT)
        )

    def test(self, *, timeout_s: float = TEST_TIMEOUT_S) -> Result:
        """Test what is on the leads, and acknowledge the result."""
        self.acknowledge()
        self.start_test()
        self.wait_tested(timeout_s=timeout_s)
        result = self.result()
        self.acknowledge()
        return result

    # The analog circuits, in analog() only.

    @contextlib.contextmanager
    def analog(self) -> Iterator[None]:
        """The analog circuits given to the program, the leads safe.  On the
        way out, whatever it is, the leads are made safe and the circuits
        given back."""
        self._check_firmware()
        if self._analog:
            raise RuntimeError(f"{NAME}: analog() is in use")
        with contextlib.ExitStack() as restoring:
            # Done last first.
            restoring.callback(setattr, self, "_analog", False)
            restoring.callback(_persistently, lambda: self._set_mode(Mode.OWN))
            restoring.callback(_persistently, self._make_leads_safe)
            self._set_mode(Mode.USB)
            self._make_leads_safe()
            self._analog = True
            yield

    def _set_mode(self, mode: Mode) -> None:
        self._exchange(Command.MODE, bytes([mode]))

    def _make_leads_safe(self) -> None:
        self._exchange(Command.LEADS_SAFE)

    def _drive(self, command: Command, body: bytes = b"") -> bytes:
        """An analog command's reply.  Raises RuntimeError outside
        analog()."""
        if not self._analog:
            raise RuntimeError(f"{NAME}: {command.name} outside analog()")
        return self._exchange(command, body)

    def leads_safe(self) -> None:
        """Take every drive off the leads."""
        self._drive(Command.LEADS_SAFE)

    def set_supply(self, volts: float) -> None:
        """Start the supply of the DACs' amplifiers; wait_supply() waits for
        it."""
        check_range("supply", volts, SUPPLY_RANGE_V, unit="V")
        self._drive(Command.SUPPLY, struct.pack("<f", volts))

    def supply_off(self) -> None:
        self._drive(Command.SUPPLY_OFF)

    def wait_supply(self, *, timeout_s: float = SUPPLY_TIMEOUT_S) -> None:
        """Wait for the supply to be up.  Raises TimeoutError."""
        deadline = time.monotonic() + timeout_s
        # The reply's status byte is whether it is.
        while not self._drive(Command.SUPPLY_UP)[1]:
            if time.monotonic() > deadline:
                raise TimeoutError(f"{NAME}: the supply is not up in {timeout_s} s")

    def set_volts(self, channel: Channel, volts: float) -> None:
        """Set one DAC."""
        check_range(f"{channel.name} voltage", volts, DAC_RANGE_V, unit="V")
        self._drive(Command.VOLTS, struct.pack("<fB", volts, channel))

    def set_all_volts(self, *, mt1: float, mt2: float, gate: float) -> None:
        """Set the three DACs at once."""
        for channel, volts in zip(Channel, (mt1, mt2, gate), strict=True):
            check_range(f"{channel.name} voltage", volts, DAC_RANGE_V, unit="V")
        self._drive(Command.ALL_VOLTS, struct.pack("<3f", mt1, mt2, gate))

    def connect_terminals(
        self, config: Config, *, terminals: Terminal = ALL_TERMINALS
    ) -> None:
        """Join `terminals` to the leads `config` has them on."""
        self._drive(Command.CONNECT, bytes([config, terminals]))

    def connect_leads(self, *, red: Drive, green: Drive, blue: Drive) -> None:
        """Join each lead to a drive."""
        self._drive(Command.LEAD_DRIVES, bytes([red, green, blue]))

    def bridge_gate(self, lead: Lead) -> None:
        """Bridge the gate's lead to another, or to none."""
        self._drive(Command.BRIDGE_GATE, bytes([lead]))

    def set_gate_resistor(self, resistor: GateResistor) -> float:
        """Choose the gate's resistor; returns its ohms, as calibrated."""
        reply = self._drive(Command.GATE_RESISTOR, bytes([resistor]))
        ohms: float = _GATE_RESISTOR.unpack_from(reply, _BODY)[1]
        return ohms

    def set_gate_current(self, ma: float, *, mode: GateMode = GateMode.ON) -> None:
        """Hold the gate's current, by the gate's DAC."""
        check_range("gate current", ma, GATE_RANGE_MA, unit="mA")
        self._gate_ma = ma
        self._gate_current(mode)

    def set_gate_voltage(
        self, volts: float, *, config: Config, mode: GateMode = GateMode.ON
    ) -> None:
        """Hold the voltage from the gate to main terminal 1 of `config`, by
        the gate's DAC."""
        check_range("gate voltage", volts, GATE_RANGE_V, unit="V")
        self._gate_v, self._gate_config = volts, config
        self._gate_voltage(mode)

    def _gate_current(self, mode: GateMode, *, timeout_ms: int = 0) -> GateReading:
        reply = self._drive(
            Command.GATE_CURRENT,
            _GATE_CURRENT.pack(mode, self._gate_ma, timeout_ms, 0),
        )
        _, ma, _, status = _GATE_CURRENT.unpack_from(reply, _BODY)
        return GateReading(GateStatus(status), ma)

    def _gate_voltage(self, mode: GateMode, *, timeout_ms: int = 0) -> GateReading:
        reply = self._drive(
            Command.GATE_VOLTAGE,
            _GATE_VOLTAGE.pack(mode, self._gate_config, self._gate_v, timeout_ms, 0),
        )
        _, _, volts, _, status = _GATE_VOLTAGE.unpack_from(reply, _BODY)
        return GateReading(GateStatus(status), volts)

    def start_gate_current_shot(self, *, timeout_ms: int, burst: bool) -> None:
        """Have every voltage converted once, or in a burst that is averaged,
        when the gate's current is next as set; read_voltages() has them."""
        check_range("gate timeout", timeout_ms, GATE_TIMEOUT_RANGE_MS, unit="ms")
        mode = GateMode.SHOT_BURST if burst else GateMode.SHOT
        self._gate_current(mode, timeout_ms=timeout_ms)

    def start_gate_voltage_shot(self, *, timeout_ms: int, burst: bool) -> None:
        """start_gate_current_shot(), for the gate's voltage."""
        check_range("gate timeout", timeout_ms, GATE_TIMEOUT_RANGE_MS, unit="ms")
        mode = GateMode.SHOT_BURST if burst else GateMode.SHOT
        self._gate_voltage(mode, timeout_ms=timeout_ms)

    def gate_current(self) -> GateReading:
        """The gate current drive's status, and its current."""
        return self._gate_current(GateMode.READ)

    def gate_voltage(self) -> GateReading:
        """The gate voltage drive's status, and its voltage."""
        return self._gate_voltage(GateMode.READ)

    def gate_current_off(self) -> None:
        self._gate_current(GateMode.OFF)

    def gate_voltage_off(self) -> None:
        self._gate_voltage(GateMode.OFF)

    def read_voltages(self, *, once: Adc = NO_ADC, burst: Adc = NO_ADC) -> Voltages:
        """The voltages last converted, those of `once` converted now and
        those of `burst` in an averaged burst."""
        reply = self._drive(Command.ADCS, _ADC_MASKS.pack(0, once, burst))
        return Voltages(*_ADC_VOLTS.unpack_from(reply, _BODY + _ADC_MASKS.size))


def denied(error: OSError) -> OSError:
    """The error to raise for one of pyusb's: one that names the udev rule,
    for no permission."""
    if error.errno != errno.EACCES:
        return error
    return PermissionError(
        f"{NAME}: no permission for its USB device; the udev rule is in"
        " peak_dca75's documentation, its bootloader's in peak_dca75_flash's"
    )


def usb_serial(device: Any) -> str:
    """A USB device's serial number.  The unit stalls about half of the
    requests for it, so each is made up to STRING_TRIES times."""
    for left in reversed(range(STRING_TRIES)):
        try:
            return str(usb.util.get_string(device, device.iSerialNumber, LANGUAGE))
        except usb.core.USBError as error:
            if error.errno != errno.EPIPE or not left:
                raise denied(error) from error
    raise AssertionError("no tries")


def find_device(*, serial: str | None, product: int = USB_PRODUCT) -> Any:
    """The USB device of `serial`, or the only one.  Raises NotFound for
    none, and ValueError for more than one."""
    devices = list(
        usb.core.find(find_all=True, idVendor=USB_VENDOR, idProduct=product) or ()
    )
    if serial is not None:
        devices = [device for device in devices if usb_serial(device) == serial]
    if not devices:
        which = "" if serial is None else f" of serial {serial}"
        raise NotFound(
            f"no DCA75{which} is connected: turned off, it is not on the bus"
        )
    if len(devices) > 1:
        serials = ", ".join(usb_serial(device) for device in devices)
        raise ValueError(f"DCA75s {serials}: give --serial")
    return devices[0]


def connect(*, serial: str | None, any_firmware: bool = False) -> PeakDca75:
    """The DCA75 of `serial`, or the only one.  Raises NotFound for none,
    ValueError for more than one, and as PeakDca75 does."""
    transport = UsbTransport(find_device(serial=serial))
    with contextlib.ExitStack() as closing:
        closing.callback(transport.close)
        unit = PeakDca75(transport, any_firmware=any_firmware)
        closing.pop_all()
    return unit


def from_settings(
    *,
    settings: Settings | None = None,
    serial: str | None = None,
    any_firmware: bool = False,
) -> PeakDca75:
    """The DCA75 connect() opens of `serial`, or if that is None, of the
    `serial` of the table CONFIG_SECTION in `settings`, by default the file
    at config.default_path(), or without one, the only one."""
    if serial is None:
        if settings is None:
            settings = Settings.load()
        serial = settings.optional_string(CONFIG_SECTION, SERIAL)
    return connect(serial=serial, any_firmware=any_firmware)


def _status(unit: PeakDca75, args: argparse.Namespace) -> None:
    now = unit.state()
    read = ", result read" if now.acknowledged else ""
    print(f"state: {now.state.name.lower()}{read}")


def _test(unit: PeakDca75, args: argparse.Namespace) -> None:
    print("\n".join(unit.test().report()))


def _dump_cal(unit: PeakDca75, args: argparse.Namespace) -> None:
    memory_dump.dump(
        args.file,
        lambda span: unit.calibration_bytes()[span.start : span.stop],
        name="calibration",
        units=CALIBRATION.size,
        chunk=CALIBRATION.size,
    )


def add_serial_argument(parser: argparse.ArgumentParser) -> None:
    """The option that names the unit."""
    parser.add_argument(
        "--serial",
        metavar="SN",
        help="the unit's serial number (default:"
        f" [{CONFIG_SECTION}] {SERIAL} in --config, or the only one)",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A Peak Atlas DCA Pro (DCA75).")
    cli.add_config_argument(parser)
    add_serial_argument(parser)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("identify", help="serial number, firmware and hardware")
    verb.set_defaults(act=cli.print_identity, any_firmware=True)
    verb = verbs.add_parser("status", help="idle, testing or tested")
    verb.set_defaults(act=_status, any_firmware=True)
    verb = verbs.add_parser("test", help="test the part on the leads")
    verb.set_defaults(act=_test, any_firmware=False)
    verb = verbs.add_parser(
        "dump-cal", help="write the calibration constants to a file"
    )
    verb.add_argument("file", type=Path, metavar="FILE")
    verb.set_defaults(act=_dump_cal, any_firmware=True)
    args = parser.parse_args(argv)
    with from_settings(
        settings=Settings.load(args.config),
        serial=args.serial,
        any_firmware=args.any_firmware,
    ) as unit:
        args.act(unit, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
