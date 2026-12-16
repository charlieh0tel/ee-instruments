from pathlib import Path
from typing import ClassVar

import pytest
import pyvisa
from fake_hp_436a import FakeMeter

from ee_instruments import hp_436a, measure_power
from ee_instruments.hp_436a import (
    CalFactor,
    Code,
    Mode,
    ModeOutput,
    Range,
    Status,
)

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

SENSORS = Path(__file__).parent.parent / "rf_sensors" / "sensors"


@pytest.fixture
def meter(monkeypatch: pytest.MonkeyPatch) -> type[FakeMeter]:
    class Meter(FakeMeter):
        readings: ClassVar[list[float | Exception]] = []
        settings: ClassVar[list[Code]] = []

    monkeypatch.setattr(hp_436a, "HP436A", Meter)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: object())
    return Meter


def measure(sensor: str, mhz: float, *more: str) -> int:
    return measure_power.main(
        ["--sensor", str(SENSORS / f"{sensor}.toml"), "--mhz", str(mhz), *more]
    )


def test_a_reading_is_corrected_by_the_interpolated_cf(
    meter: type[FakeMeter], capsys: pytest.CaptureFixture[str]
) -> None:
    # 8482A: 97.1% at 1000 MHz, 96.0% at 2000 MHz, so 96.55% at 1500 MHz.
    meter.readings = [-10.0]
    assert measure("8482A_SN2652A12432", 1500) == 0
    out = capsys.readouterr().out
    assert "CF 96.55% from 1000 MHz 97.1% and 2000 MHz 96%" in out
    assert "1500 MHz: -9.85 dBm (read -10.00)" in out
    assert meter.settings == [Range.AUTO, Mode.DBM, CalFactor.DISABLED]


def test_a_cf_not_fully_legible_is_warned_about(
    meter: type[FakeMeter], capsys: pytest.CaptureFixture[str]
) -> None:
    meter.readings = [0.0]
    assert measure("8481H_SN2703A09730", 15500) == 0
    captured = capsys.readouterr()
    assert "94.9% (partial, consistent)" in captured.out
    assert "not fully legible" in captured.err


def test_a_reading_outside_the_sensor_is_warned_about(
    meter: type[FakeMeter], capsys: pytest.CaptureFixture[str]
) -> None:
    meter.readings = [-40.0]
    assert measure("8481H_SN2703A13236", 100) == 0
    assert "outside the sensor's -10 to 35 dBm" in capsys.readouterr().err


def test_several_readings(
    meter: type[FakeMeter], capsys: pytest.CaptureFixture[str]
) -> None:
    meter.readings = [-10.0, -10.1]
    assert measure("8482A_SN2652A12432", 1000, "--readings", "2") == 0
    assert capsys.readouterr().out.count("1000 MHz:") == 2


def test_a_frequency_off_the_label_is_refused(meter: type[FakeMeter]) -> None:
    with pytest.raises(SystemExit):
        measure("8481H_SN2703A13236", 50)


def test_strict_refuses_a_cf_not_fully_legible(meter: type[FakeMeter]) -> None:
    meter.readings = [0.0]
    with pytest.raises(SystemExit):
        measure("8481H_SN2703A09730", 15500, "--strict")


def test_strict_accepts_a_trusted_cf(meter: type[FakeMeter]) -> None:
    meter.readings = [0.0]
    assert measure("8481H_SN2703A13236", 1000, "--strict") == 0


def test_a_suspect_cf_is_warned_about(
    meter: type[FakeMeter], capsys: pytest.CaptureFixture[str]
) -> None:
    meter.readings = [0.0]
    # check_sensors found 8481H 2703A13236's 17 GHz CF% suspect.
    assert measure("8481H_SN2703A13236", 17000) == 0
    captured = capsys.readouterr()
    assert "17000 MHz 87.3% (suspect)" in captured.out
    assert "suspect" in captured.err


def test_a_reading_that_is_not_valid_is_reported_and_fails(
    meter: type[FakeMeter], capsys: pytest.CaptureFixture[str]
) -> None:
    under = hp_436a.InvalidReading("meter", Status.DB_UNDER_RANGE, ModeOutput.DBM, None)
    meter.readings = [-10.0, under]
    assert measure("8482A_SN2652A12432", 1000, "--readings", "2") == 1
    captured = capsys.readouterr()
    assert captured.out.count("1000 MHz:") == 1
    assert "not a valid measurement" in captured.err
    assert "DB_UNDER_RANGE" in captured.err
