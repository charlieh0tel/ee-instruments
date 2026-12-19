import ctypes
from typing import Any

import fake_dwf
import pytest
from fake_dwf import ALREADY_OPENED, DISCOVERY3, FakeDevice, FakeDwf

from ee_instruments import dwf
from ee_instruments.dwf import Dwf, DwfError


def test_the_constants_are_the_manual_s() -> None:
    assert dwf.DEVICE_ID_DISCOVERY3 == DISCOVERY3
    assert (dwf.ANALOG_IO_POSITIVE, dwf.ANALOG_IO_NEGATIVE) == (0, 1)
    assert (dwf.ANALOG_IO_NODE_ENABLE, dwf.ANALOG_IO_NODE_VOLTAGE) == (0, 1)
    assert dwf.DEVICE_PARAM_ON_CLOSE == fake_dwf.PARAM_ON_CLOSE
    assert dwf.ON_CLOSE_STOP == fake_dwf.ON_CLOSE_STOP
    assert dwf.TRIGGER_SOURCE_PC == fake_dwf.TRIGGER_SOURCE_PC
    assert dwf.DIGITAL_OUT_TYPE_PULSE == fake_dwf.DIGITAL_OUT_TYPE_PULSE
    assert dwf.DIGITAL_OUT_IDLE_LOW == fake_dwf.DIGITAL_OUT_IDLE_LOW
    functions = ("DC", "SINE", "SQUARE", "TRIANGLE", "RAMP_UP", "NOISE")
    for name in functions:
        assert getattr(dwf, f"FUNC_{name}") == getattr(fake_dwf, f"FUNC_{name}")


def test_enumeration_reads_each_device() -> None:
    library = Dwf(FakeDwf(devices=[FakeDevice(), FakeDevice(serial="SN:X")]))
    assert library.enumerate() == 2
    assert library.device_name(0) == "Analog Discovery 3"
    assert library.serial_number(1) == "SN:X"
    assert library.user_name(0) == "Discovery3"
    assert library.device_type(0) == (DISCOVERY3, 3)
    assert library.is_opened(0) is False
    assert library.version() == "3.25.1"


def test_unsigneds_reads_an_info_function_s_range() -> None:
    library = Dwf(FakeDwf())
    assert library.unsigneds("FDwfDigitalOutCounterInfo", 1, 0) == (
        fake_dwf.DIGITAL_OUT_COUNTS
    )
    assert library.unsigneds("FDwfDigitalOutDividerInfo", 1, 0) == (
        fake_dwf.DIGITAL_OUT_DIVIDERS
    )


def test_open_and_close() -> None:
    fake = FakeDwf()
    library = Dwf(fake)
    library.enumerate()
    handle = library.open(0)
    assert library.is_opened(0)
    library.close(handle)
    assert not library.is_opened(0)


def test_a_failure_raises_with_the_library_s_code_and_message() -> None:
    fake = FakeDwf(devices=[FakeDevice(opened=True)])
    with pytest.raises(DwfError) as raised:
        Dwf(fake).open(0)
    assert raised.value.function == "FDwfDeviceOpen"
    assert raised.value.code == ALREADY_OPENED
    assert str(raised.value) == "FDwfDeviceOpen: error 3: Device already opened"


def test_a_message_of_several_lines_is_one() -> None:
    with pytest.raises(
        DwfError, match="error 16: Device handle out of range / FDwfDeviceClose$"
    ):
        Dwf(FakeDwf()).close(12345)


def test_load_without_the_library(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ctypes.util.find_library", lambda name: None)
    with pytest.raises(OSError, match="install Digilent WaveForms"):
        Dwf.load()


class Recording:
    """A library whose one function keeps the arguments it was given."""

    def __init__(self) -> None:
        self.arguments: tuple[object, ...] = ()

    def FDwfSomething(self, *arguments: object) -> int:
        self.arguments = arguments
        return 1


def test_a_float_is_passed_as_a_double_and_an_int_as_it_is() -> None:
    library = Recording()
    Dwf(library).apply("FDwfSomething", 1, 2.5, True)
    handle, value, flag = library.arguments
    assert handle == 1 and flag is True
    assert isinstance(value, ctypes.c_double) and value.value == 2.5


class Writing:
    """A library whose one function writes 7 through its last argument."""

    def FDwfSomethingGet(self, *arguments: object) -> int:
        pointer: Any = arguments[-1]
        pointer.contents.value = 7
        return 1


def test_a_getter_s_int_and_double() -> None:
    library = Dwf(Writing())
    assert library.integer("FDwfSomethingGet", 1, 0) == 7
    value = library.double("FDwfSomethingGet", 1, 0)
    assert value == 7.0 and isinstance(value, float)
