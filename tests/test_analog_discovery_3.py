import pytest
from fake_dwf import DISCOVERY2, FakeDevice, FakeDwf

from ee_instruments import analog_discovery_3
from ee_instruments.analog_discovery_3 import Listed, chosen, connect, listed
from ee_instruments.dwf import Dwf


def devices(*fakes: FakeDevice) -> list[Listed]:
    return listed(Dwf(FakeDwf(devices=list(fakes))))


def test_listed_drops_the_serial_number_s_prefix() -> None:
    (device,) = devices(FakeDevice())
    assert device.serial == "210415BFB128"
    assert str(device) == (
        "0: Analog Discovery 3, serial 210415BFB128, user name 'Discovery3', revision 3"
    )


def test_chosen_is_the_only_discovery_3() -> None:
    found = devices(FakeDevice(device_id=DISCOVERY2, serial="SN:A"), FakeDevice())
    assert chosen(found, serial=None).index == 1


def test_chosen_by_serial_number() -> None:
    found = devices(FakeDevice(serial="SN:A"), FakeDevice(serial="SN:B"))
    assert chosen(found, serial="B").index == 1


@pytest.mark.parametrize(
    ("fakes", "serial", "match"),
    [
        ((), None, "no Analog Discovery 3 connected"),
        ((FakeDevice(device_id=DISCOVERY2),), None, "no Analog Discovery 3 connected"),
        ((FakeDevice(),), "C", "no Analog Discovery 3 of serial C connected"),
        (
            (FakeDevice(serial="SN:A"), FakeDevice(serial="SN:B")),
            None,
            "A, B: give --serial",
        ),
        ((FakeDevice(opened=True),), None, "open in another process"),
    ],
)
def test_chosen_refuses(
    fakes: tuple[FakeDevice, ...], serial: str | None, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        chosen(devices(*fakes), serial=serial)


def test_connect_opens_and_closes() -> None:
    fake = FakeDwf()
    with connect(serial=None, dwf=Dwf(fake)) as device:
        assert fake.devices[0].opened
        assert device.identity() == (
            "Analog Discovery 3, serial 210415BFB128, revision 3, user name"
            " 'Discovery3'; WaveForms library 3.25.1"
        )
    assert not fake.devices[0].opened
    assert fake.calls[-1] == "FDwfDeviceClose"


def cli(monkeypatch: pytest.MonkeyPatch, fake: FakeDwf, *argv: str) -> int:
    monkeypatch.setattr(Dwf, "load", classmethod(lambda cls: cls(fake)))
    return analog_discovery_3.main(list(argv))


def test_cli_list(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli(monkeypatch, FakeDwf(devices=[FakeDevice(opened=True)]), "list") == 0
    assert capsys.readouterr().out == (
        "0: Analog Discovery 3, serial 210415BFB128, user name 'Discovery3',"
        " revision 3, open\n"
    )


def test_cli_list_of_none(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli(monkeypatch, FakeDwf(devices=[]), "list") == 0
    assert capsys.readouterr().out == "no device found\n"


def test_cli_identify(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeDwf()
    assert cli(monkeypatch, fake, "--serial", "210415BFB128", "identify") == 0
    assert capsys.readouterr().out.startswith("Analog Discovery 3, serial 210415BFB128")
    assert not fake.devices[0].opened
