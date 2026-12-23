"""A fake WaveForms library, for tests: the functions ee_instruments.dwf
calls, taking the ctypes pointers and buffers it passes, over a list of
devices.  A failing call sets the error code and message as the library
does.  A setter's arguments are checked for the C types the library takes
(`check_types()`).  Constants are written out here, not taken from dwf, so that its
are checked against another reading of the manual."""

import ctypes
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
# FUNC: DC, sine, square, triangle, ramp up, ramp down, noise.
FUNC_DC = 0
FUNC_SINE = 1
FUNC_SQUARE = 2
FUNC_TRIANGLE = 3
FUNC_RAMP_UP = 4
FUNC_RAMP_DOWN = 5
FUNC_NOISE = 6
# DwfParam: what a device does on close; its value that keeps the
# outputs running.
PARAM_ON_CLOSE = 4
ON_CLOSE_RUN = 0
# The DigitalOut internal clock, Hz, and each line's divider and counter
# ranges, least and most: assumed, not read from a device.
DIGITAL_OUT_HZ = 100e6
DIGITAL_OUT_DIVIDERS = (1, 2**31 - 1)
DIGITAL_OUT_COUNTS = (0, 2**15)
# TRIGSRC: the PC's.  DwfDigitalOutType: pulse.  DwfDigitalOutIdle: low.
TRIGGER_SOURCE_PC = 1
DIGITAL_OUT_TYPE_PULSE = 0
DIGITAL_OUT_IDLE_LOW = 1
# The setters and configures the fake takes and records, whatever their
# arguments.
APPLIED = (
    "FDwfDeviceAutoConfigureSet",
    "FDwfParamSet",
    "FDwfDeviceParamSet",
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
    "FDwfAnalogOutConfigure",
    "FDwfAnalogOutNodeEnableSet",
    "FDwfAnalogOutNodeFunctionSet",
    "FDwfAnalogOutNodeFrequencySet",
    "FDwfAnalogOutNodeAmplitudeSet",
    "FDwfAnalogOutNodeOffsetSet",
    "FDwfAnalogOutNodeSymmetrySet",
    "FDwfAnalogIOChannelNodeSet",
    "FDwfAnalogIOEnableSet",
    "FDwfAnalogIOConfigure",
    "FDwfAnalogIOStatus",
    "FDwfDigitalIOOutputEnableSet",
    "FDwfDigitalIOOutputSet",
    "FDwfDigitalIOConfigure",
    "FDwfDigitalIOStatus",
    "FDwfAnalogOutNodePhaseSet",
    "FDwfAnalogOutTriggerSourceSet",
    "FDwfAnalogOutReset",
    "FDwfDigitalOutReset",
    "FDwfDigitalOutConfigure",
    "FDwfDigitalOutEnableSet",
    "FDwfDigitalOutTypeSet",
    "FDwfDigitalOutDividerSet",
    "FDwfDigitalOutCounterSet",
    "FDwfDigitalOutIdleSet",
    "FDwfDigitalOutCounterInitSet",
    "FDwfDigitalOutTriggerSourceSet",
    "FDwfDeviceTriggerPC",
)
# The setters whose last argument the library takes as a double (dwf.h);
# every other argument of an APPLIED call is an int.
DOUBLE_SETTERS = frozenset(
    {
        "FDwfAnalogInChannelRangeSet",
        "FDwfAnalogInChannelOffsetSet",
        "FDwfAnalogInFrequencySet",
        "FDwfAnalogInTriggerLevelSet",
        "FDwfAnalogInTriggerHysteresisSet",
        "FDwfAnalogInTriggerPositionSet",
        "FDwfAnalogInTriggerAutoTimeoutSet",
        "FDwfAnalogOutNodeFrequencySet",
        "FDwfAnalogOutNodeAmplitudeSet",
        "FDwfAnalogOutNodeOffsetSet",
        "FDwfAnalogOutNodeSymmetrySet",
        "FDwfAnalogOutNodePhaseSet",
        "FDwfAnalogIOChannelNodeSet",
    }
)
# The getters the fake takes, each answering what its setter last set for
# the same channel and node, or else its value here.
GOTTEN = {
    "FDwfAnalogOutNodeFunctionGet": FUNC_DC,
    "FDwfAnalogOutNodeFrequencyGet": 1000.0,
    "FDwfAnalogOutNodeAmplitudeGet": 1.0,
    "FDwfAnalogOutNodeOffsetGet": 0.0,
    "FDwfAnalogOutNodeSymmetryGet": 50.0,
}


def plain(value: Any) -> Any:
    """A ctypes value's Python value; any other as it is."""
    return getattr(value, "value", value)


def check_types(name: str, arguments: tuple[Any, ...]) -> None:
    """Raises TypeError for an argument of an APPLIED call not of the C
    type the library takes: a double last for one of DOUBLE_SETTERS, an
    int anywhere else.  The library itself would read the wrong register
    and say nothing."""
    doubles = {len(arguments) - 1} if name in DOUBLE_SETTERS else set()
    for at, argument in enumerate(arguments):
        wanted = ctypes.c_double if at in doubles else int
        if type(argument) is not wanted:
            raise TypeError(
                f"{name}: argument {at} is {argument!r}, not a {wanted.__name__}"
            )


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
    # The digital lines' levels where not driven, a bit each.
    dio_inputs: int = 0
    # FDwfAnalogOutNodeFrequencyGet answers what was set times this.
    frequency_scale: float = 1.0
    # The APPLIED calls that fail.
    failing: set[str] = field(default_factory=set)
    # Whether the last record was taken untriggered, after the trigger's
    # auto timeout.
    auto_triggered: bool = False

    def __getattr__(self, name: str) -> Any:
        if name in GOTTEN:
            return self._getter(name)
        if name not in APPLIED:
            raise AttributeError(name)

        def apply(*arguments: Any) -> int:
            self.calls.append(name)
            check_types(name, arguments)
            if name in self.failing:
                return self._fail(INVALID_PARAMETER0, f"{name} failed\n")
            self.applied.append((name, tuple(map(plain, arguments))))
            return 1

        return apply

    def _getter(self, name: str) -> Any:
        setter = name.removesuffix("Get") + "Set"

        def get(*arguments: Any) -> int:
            self.calls.append(name)
            *where, out = arguments
            where = list(map(plain, where))
            value = GOTTEN[name]
            for applied, given in self.applied:
                if applied == setter and list(given[:-1]) == where:
                    value = given[-1]
            if name == "FDwfAnalogOutNodeFrequencyGet":
                value *= self.frequency_scale
            out.contents.value = value
            return 1

        return get

    def FDwfDigitalOutInternalClockInfo(self, handle: int, hz: Any) -> int:
        self.calls.append("FDwfDigitalOutInternalClockInfo")
        hz.contents.value = DIGITAL_OUT_HZ
        return 1

    def _range(self, function: str, values: tuple[int, int], *out: Any) -> int:
        self.calls.append(function)
        least, most = out
        least.contents.value, most.contents.value = values
        return 1

    def FDwfDigitalOutDividerInfo(self, handle: int, line: int, *out: Any) -> int:
        return self._range("FDwfDigitalOutDividerInfo", DIGITAL_OUT_DIVIDERS, *out)

    def FDwfDigitalOutCounterInfo(self, handle: int, line: int, *out: Any) -> int:
        return self._range("FDwfDigitalOutCounterInfo", DIGITAL_OUT_COUNTS, *out)

    def FDwfAnalogIOChannelNodeStatus(
        self, handle: int, channel: int, node: int, value: Any
    ) -> int:
        """What the node was last set to, 1 mV low; 0 V if never."""
        self.calls.append("FDwfAnalogIOChannelNodeStatus")
        reading = 0.0
        for applied, given in self.applied:
            if applied == "FDwfAnalogIOChannelNodeSet" and given[:3] == (
                handle,
                channel,
                node,
            ):
                reading = given[3] - 1e-3
        value.contents.value = reading
        return 1

    def FDwfDigitalIOInputStatus(self, handle: int, read: Any) -> int:
        """The lines driven high; `dio_inputs` for the rest."""
        self.calls.append("FDwfDigitalIOInputStatus")
        enabled = high = 0
        for applied, given in self.applied:
            if applied == "FDwfDigitalIOOutputEnableSet":
                enabled = given[1]
            elif applied == "FDwfDigitalIOOutputSet":
                high = given[1]
        read.contents.value = (high & enabled) | (self.dio_inputs & ~enabled)
        return 1

    def FDwfAnalogInStatus(self, handle: int, read_data: int, state: Any) -> int:
        self.calls.append("FDwfAnalogInStatus")
        self.polls += 1
        done = self.armed_polls is not None and self.polls > self.armed_polls
        state.contents.value = DONE if done else ARMED
        return 1

    def FDwfAnalogInStatusAutoTriggered(self, handle: int, auto: Any) -> int:
        self.calls.append("FDwfAnalogInStatusAutoTriggered")
        auto.contents.value = int(self.auto_triggered)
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
