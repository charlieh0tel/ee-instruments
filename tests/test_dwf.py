import ctypes

import pytest
from fake_dwf import ALREADY_OPENED, DISCOVERY3, FakeDevice, FakeDwf

from ee_instruments import dwf
from ee_instruments.dwf import Dwf, DwfError


def test_the_constants_are_the_manual_s() -> None:
    assert dwf.DEVICE_ID_DISCOVERY3 == DISCOVERY3


def test_enumeration_reads_each_device() -> None:
    library = Dwf(FakeDwf(devices=[FakeDevice(), FakeDevice(serial="SN:X")]))
    assert library.enumerate() == 2
    assert library.device_name(0) == "Analog Discovery 3"
    assert library.serial_number(1) == "SN:X"
    assert library.user_name(0) == "Discovery3"
    assert library.device_type(0) == (DISCOVERY3, 3)
    assert library.is_opened(0) is False
    assert library.version() == "3.25.1"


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
