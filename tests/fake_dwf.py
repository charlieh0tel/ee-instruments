"""A fake WaveForms library, for tests: the functions ee_instruments.dwf
calls, taking the ctypes pointers and buffers it passes, over a list of
devices.  A failing call sets the error code and message as the library
does.  Constants are written out here, not taken from dwf, so that its
are checked against another reading of the manual."""

from dataclasses import dataclass, field
from typing import Any

# DEVIDs: Analog Discovery 2 and 3.
DISCOVERY2 = 3
DISCOVERY3 = 10
# DWFERC: no error; already opened; invalid parameter 0.
NO_ERROR = 0
ALREADY_OPENED = 3
INVALID_PARAMETER0 = 0x10
# The handle the first open gives.
FIRST_HANDLE = 1
# DwfState: armed, done.
ARMED = 1
DONE = 2
# The setters and configures the fake takes and records, whatever their
# arguments.
APPLIED = (
    "FDwfDeviceAutoConfigureSet",
    "FDwfAnalogInReset",
    "FDwfAnalogInConfigure",
    "FDwfAnalogInChannelEnableSet",
    "FDwfAnalogInChannelRangeSet",
    "FDwfAnalogInChannelOffsetSet",
    "FDwfAnalogInAcquisitionModeSet",
    "FDwfAnalogInFrequencySet",
    "FDwfAnalogInBufferSizeSet",
    "FDwfAnalogInTriggerSourceSet",
    "FDwfAnalogInTriggerTypeSet",
    "FDwfAnalogInTriggerChannelSet",
    "FDwfAnalogInTriggerLevelSet",
    "FDwfAnalogInTriggerConditionSet",
    "FDwfAnalogInTriggerHysteresisSet",
    "FDwfAnalogInTriggerPositionSet",
    "FDwfAnalogInTriggerAutoTimeoutSet",
)


def plain(value: Any) -> Any:
    """A ctypes value's Python value; any other as it is."""
    return getattr(value, "value", value)


@dataclass
class FakeDevice:
    name: str = "Analog Discovery 3"
    serial: str = "SN:210415BFB128"
    user_name: str = "Discovery3"
    device_id: int = DISCOVERY3
    revision: int = 3
    opened: bool = False


@dataclass
class FakeDwf:
    """The library, its devices, and each call's name in order."""

    devices: list[FakeDevice] = field(default_factory=lambda: [FakeDevice()])
    version: str = "3.25.1"
    calls: list[str] = field(default_factory=list)
    # Open handle -> index of its device.
    handles: dict[int, int] = field(default_factory=dict)
    error_code: int = NO_ERROR
    error_message: str = ""
    # Each APPLIED call: its name and arguments, ctypes values made plain.
    applied: list[tuple[str, tuple[Any, ...]]] = field(default_factory=list)
    # How many FDwfAnalogInStatus calls answer ARMED before one answers
    # DONE; None, never DONE.
    armed_polls: int | None = 0
    polls: int = 0

    def __getattr__(self, name: str) -> Any:
        if name not in APPLIED:
            raise AttributeError(name)

        def apply(*arguments: Any) -> int:
            self.calls.append(name)
            self.applied.append((name, tuple(map(plain, arguments))))
            return 1

        return apply

    def FDwfAnalogInStatus(self, handle: int, read_data: int, state: Any) -> int:
        self.calls.append("FDwfAnalogInStatus")
        self.polls += 1
        done = self.armed_polls is not None and self.polls > self.armed_polls
        state.contents.value = DONE if done else ARMED
        return 1

    def FDwfAnalogInStatusData(
        self, handle: int, channel: int, values: Any, count: int
    ) -> int:
        """Channel c's sample i is c + i / 1000 V."""
        self.calls.append("FDwfAnalogInStatusData")
        for at in range(count):
            values[at] = channel + at / 1000
        return 1

    def _fail(self, code: int, message: str) -> int:
        self.error_code, self.error_message = code, message
        return 0

    def _device(self, index: int) -> FakeDevice | None:
        return self.devices[index] if 0 <= index < len(self.devices) else None

    def FDwfGetLastError(self, code: Any) -> int:
        code.contents.value = self.error_code
        return 1

    def FDwfGetLastErrorMsg(self, buffer: Any) -> int:
        buffer.value = self.error_message.encode("ascii")
        return 1

    def FDwfGetVersion(self, buffer: Any) -> int:
        self.calls.append("FDwfGetVersion")
        buffer.value = self.version.encode("ascii")
        return 1

    def FDwfEnum(self, enum_filter: int, count: Any) -> int:
        self.calls.append("FDwfEnum")
        count.contents.value = len(self.devices)
        return 1

    def _string(self, function: str, index: int, buffer: Any, value: str) -> int:
        self.calls.append(function)
        if self._device(index) is None:
            return self._fail(
                INVALID_PARAMETER0, f"Device index out of range\n{function}\n"
            )
        buffer.value = value.encode("ascii")
        return 1

    def FDwfEnumDeviceName(self, index: int, buffer: Any) -> int:
        device = self._device(index)
        return self._string(
            "FDwfEnumDeviceName", index, buffer, device.name if device else ""
        )

    def FDwfEnumUserName(self, index: int, buffer: Any) -> int:
        device = self._device(index)
        return self._string(
            "FDwfEnumUserName", index, buffer, device.user_name if device else ""
        )

    def FDwfEnumSN(self, index: int, buffer: Any) -> int:
        device = self._device(index)
        return self._string(
            "FDwfEnumSN", index, buffer, device.serial if device else ""
        )

    def FDwfEnumDeviceType(self, index: int, device_id: Any, revision: Any) -> int:
        self.calls.append("FDwfEnumDeviceType")
        device = self._device(index)
        if device is None:
            return self._fail(INVALID_PARAMETER0, "Device index out of range\n")
        device_id.contents.value = device.device_id
        revision.contents.value = device.revision
        return 1

    def FDwfEnumDeviceIsOpened(self, index: int, opened: Any) -> int:
        self.calls.append("FDwfEnumDeviceIsOpened")
        device = self._device(index)
        if device is None:
            return self._fail(INVALID_PARAMETER0, "Device index out of range\n")
        opened.contents.value = int(device.opened)
        return 1

    def FDwfDeviceOpen(self, index: int, handle: Any) -> int:
        self.calls.append("FDwfDeviceOpen")
        device = self._device(index)
        if device is None or device.opened:
            return self._fail(ALREADY_OPENED, "Device already opened\n")
        device.opened = True
        new = FIRST_HANDLE + len(self.handles)
        self.handles[new] = index
        handle.contents.value = new
        return 1

    def FDwfDeviceClose(self, handle: int) -> int:
        self.calls.append("FDwfDeviceClose")
        if handle not in self.handles:
            return self._fail(
                INVALID_PARAMETER0, "Device handle out of range\nFDwfDeviceClose\n"
            )
        self.devices[self.handles.pop(handle)].opened = False
        return 1
