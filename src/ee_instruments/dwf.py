"""Digilent's WaveForms library (libdwf), by ctypes: the functions this
package uses, each raising `DwfError` when it fails.

Source: the WaveForms SDK Reference Manual, revised March 4, 2026
(third_party/digilent/dwfsdk.pdf), and the dwf.h of WaveForms 3.25.1.  A
function returns 1 if it succeeds and 0 if not, and then
FDwfGetLastError and FDwfGetLastErrorMsg say why.  A string comes back
in a buffer of 32 characters (512 for the error message).  An `index` is
of the list FDwfEnum last built, zero based; a `handle` is an open
device's.  No function's `argtypes` are set: a `float` is passed as a C
double (`_argument()`) and an `int` as ctypes passes one, a C int; a
DwfState is read into an unsigned char.

An instrument's functions are called by name with `apply()` (each `int`
passed as a C int, each `float` as a C double; an unsigned int or a byte
is passed the same, the library taking its low bits), `integer()`,
`double()` and `unsigneds()` (what a getter or an Info function writes),
`state()` (the DwfState a status function gives) and `doubles()` (an
array of doubles filled).  The
device functions (enumerate, open, close) have methods of their own.

The library is WaveForms' own: install WaveForms, which has it; nothing
from PyPI is needed.  `Dwf.load()` finds it by `ctypes.util.find_library`.
`Dwf` takes any object with the functions, so tests give it a fake.
"""

import ctypes
import ctypes.util
from typing import Any, Self

# The library's name, as find_library() takes it.
LIBRARY = "dwf"
# A string's buffer, and the error message's.
STRING_LENGTH = 32
ERROR_MESSAGE_LENGTH = 512
# FDwfEnum's filter: every device, USB, network and embedded.
ENUM_FILTER_ALL = 0
# A device's DEVID, as FDwfEnumDeviceType gives it.
DEVICE_ID_DISCOVERY3 = 10
# TRIGSRC: none, the PC's (FDwfDeviceTriggerPC), and the Analog In
# trigger detector.
TRIGGER_SOURCE_NONE = 0
TRIGGER_SOURCE_PC = 1
TRIGGER_SOURCE_ANALOG_IN = 2
# TRIGTYPE: an edge.
TRIGGER_TYPE_EDGE = 0
# DwfTriggerSlope.
SLOPE_RISE = 0
SLOPE_FALL = 1
SLOPE_EITHER = 2
# ACQMODE: one buffer.
ACQUISITION_SINGLE = 0
# DwfState: an acquisition done.
STATE_DONE = 2
# AnalogOutNode: the carrier, which makes the waveform.
NODE_CARRIER = 0
# FUNC: the waveforms a node makes.
FUNC_DC = 0
FUNC_SINE = 1
FUNC_SQUARE = 2
FUNC_TRIANGLE = 3
FUNC_RAMP_UP = 4
FUNC_NOISE = 6
# FDwfAnalogOutConfigure's fStart: stop, start, and apply the settings
# leaving the output started or stopped.
CONFIGURE_STOP = 0
CONFIGURE_START = 1
CONFIGURE_APPLY = 3
# The Analog Discovery 3's AnalogIO channels: the supplies, V+ and V-;
# and a supply's nodes, its enable and its voltage.
ANALOG_IO_POSITIVE = 0
ANALOG_IO_NEGATIVE = 1
ANALOG_IO_NODE_ENABLE = 0
ANALOG_IO_NODE_VOLTAGE = 1
# DwfDigitalOutType: a pulse, the internal clock divided by the divider
# and by the low and high counts.
DIGITAL_OUT_TYPE_PULSE = 0
# DwfDigitalOutIdle: low while not running.
DIGITAL_OUT_IDLE_LOW = 1
# DwfParam: what a device does when it closes; and its value that keeps
# the outputs running.  Tried on an Analog Discovery 3: set by
# FDwfParamSet before a device opens, ON_CLOSE_RUN keeps the open from
# resetting the device; set by FDwfDeviceParamSet after, it keeps the
# close from stopping the outputs.  Each needs the other.
PARAM_ON_CLOSE = 4
ON_CLOSE_RUN = 0


class DwfError(RuntimeError):
    """A library function failed: its name, the library's error code
    (DWFERC) and message."""

    def __init__(self, function: str, code: int, message: str) -> None:
        self.function = function
        self.code = code
        self.message = message
        said = " / ".join(line for line in message.splitlines() if line)
        super().__init__(f"{function}: error {code}: {said}")


class Dwf:
    """The library's functions this package uses."""

    def __init__(self, library: Any) -> None:
        self._library = library

    @classmethod
    def load(cls) -> Self:
        """The installed library.  Raises OSError if there is none."""
        found = ctypes.util.find_library(LIBRARY)
        if found is None:
            raise OSError(f"no lib{LIBRARY}: install Digilent WaveForms, which has it")
        return cls(ctypes.cdll.LoadLibrary(found))

    def _call(self, function: str, *arguments: object) -> None:
        if not getattr(self._library, function)(*arguments):
            code = ctypes.c_int()
            self._library.FDwfGetLastError(ctypes.pointer(code))
            message = ctypes.create_string_buffer(ERROR_MESSAGE_LENGTH)
            self._library.FDwfGetLastErrorMsg(message)
            raise DwfError(function, code.value, message.value.decode("ascii"))

    def _string(self, function: str, *arguments: object) -> str:
        buffer = ctypes.create_string_buffer(STRING_LENGTH)
        self._call(function, *arguments, buffer)
        return buffer.value.decode("ascii")

    def apply(self, function: str, *arguments: int | float) -> None:
        """Call an instrument's function, as a set or a configure."""
        self._call(function, *map(_argument, arguments))

    def integer(self, function: str, *arguments: int | float) -> int:
        """The int a function writes, after `arguments`."""
        value = ctypes.c_int()
        self._call(function, *map(_argument, arguments), ctypes.pointer(value))
        return value.value

    def double(self, function: str, *arguments: int | float) -> float:
        """The double a function writes, after `arguments`."""
        value = ctypes.c_double()
        self._call(function, *map(_argument, arguments), ctypes.pointer(value))
        return value.value

    def unsigneds(self, function: str, *arguments: int | float) -> tuple[int, int]:
        """The two unsigned ints a function writes, after `arguments`: an
        Info function's least and most."""
        least, most = ctypes.c_uint(), ctypes.c_uint()
        self._call(
            function,
            *map(_argument, arguments),
            ctypes.pointer(least),
            ctypes.pointer(most),
        )
        return least.value, most.value

    def state(self, function: str, *arguments: int | float) -> int:
        """A status function's DwfState."""
        value = ctypes.c_ubyte()
        self._call(function, *map(_argument, arguments), ctypes.pointer(value))
        return value.value

    def doubles(
        self, function: str, *arguments: int | float, count: int
    ) -> list[float]:
        """`count` doubles a function writes to an array, which it takes
        after `arguments` and before `count`."""
        values = (ctypes.c_double * count)()
        self._call(function, *map(_argument, arguments), values, count)
        return list(values)

    def version(self) -> str:
        """The library's version, as "3.25.1"."""
        return self._string("FDwfGetVersion")

    def enumerate(self) -> int:
        """List the devices connected; how many there are."""
        return self.integer("FDwfEnum", ENUM_FILTER_ALL)

    def device_type(self, index: int) -> tuple[int, int]:
        """A device's DEVID and revision."""
        device_id, revision = ctypes.c_int(), ctypes.c_int()
        self._call(
            "FDwfEnumDeviceType",
            index,
            ctypes.pointer(device_id),
            ctypes.pointer(revision),
        )
        return device_id.value, revision.value

    def is_opened(self, index: int) -> bool:
        """Whether a device is open, by this process or another."""
        return bool(self.integer("FDwfEnumDeviceIsOpened", index))

    def device_name(self, index: int) -> str:
        return self._string("FDwfEnumDeviceName", index)

    def user_name(self, index: int) -> str:
        return self._string("FDwfEnumUserName", index)

    def serial_number(self, index: int) -> str:
        """A device's serial number, as the library has it: "SN:" and 12
        characters."""
        return self._string("FDwfEnumSN", index)

    def open(self, index: int) -> int:
        """Open a device; its handle."""
        return self.integer("FDwfDeviceOpen", index)

    def close(self, handle: int) -> None:
        self._call("FDwfDeviceClose", handle)


def _argument(value: int | float) -> int | ctypes.c_double:
    """A value as the library takes it: a float as a C double."""
    return ctypes.c_double(value) if isinstance(value, float) else value
