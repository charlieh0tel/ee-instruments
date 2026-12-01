from pathlib import Path

import pytest

from ee_instruments import measure_power
from ee_instruments.hp_436a import HP436A

SENSORS = Path(__file__).parent.parent / "rf_sensors" / "sensors"


class FakeMeter:
    """An HP436A that reads `readings` in turn."""

    Range = HP436A.Range
    Mode = HP436A.Mode
    CalFactor = HP436A.CalFactor
    readings: list[float] = []

    def __init__(self, resource_name):
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def set_range(self, range_):
        self.calls.append(range_)

    def set_mode(self, mode):
        self.calls.append(mode)

    def set_cal_factor(self, cal_factor):
        assert cal_factor == HP436A.CalFactor.Disable

    def zero_meter(self):
        pass

    def read_with_settling_dBm(self):
        return self.readings.pop(0)


@pytest.fixture
def meter(monkeypatch):
    monkeypatch.setattr(measure_power.hp_436a, "HP436A", FakeMeter)
    return FakeMeter


def measure(sensor, mhz, *more):
    return measure_power.main(
        ["--sensor", str(SENSORS / f"{sensor}.toml"), "--mhz", str(mhz), *more]
    )


def test_a_reading_is_corrected_by_the_interpolated_cf(meter, capsys):
    # 8482A: 97.1% at 1000 MHz, 96.0% at 2000 MHz, so 96.55% at 1500 MHz.
    meter.readings = [-10.0]
    assert measure("8482A_SN2652A12432", 1500) == 0
    out = capsys.readouterr().out
    assert "CF 96.55% from 1000 MHz 97.1% and 2000 MHz 96%" in out
    assert "1500 MHz: -9.85 dBm (read -10.00)" in out


def test_a_cf_not_fully_legible_is_warned_about(meter, capsys):
    meter.readings = [0.0]
    assert measure("8481H_SN2703A09730", 15500) == 0
    captured = capsys.readouterr()
    assert "94.9% (partial, consistent)" in captured.out
    assert "not fully legible" in captured.err


def test_a_reading_outside_the_sensor_is_warned_about(meter, capsys):
    meter.readings = [-40.0]
    assert measure("8481H_SN2703A13236", 100) == 0
    assert "outside the sensor's -10 to 35 dBm" in capsys.readouterr().err


def test_several_readings(meter, capsys):
    meter.readings = [-10.0, -10.1]
    assert measure("8482A_SN2652A12432", 1000, "--readings", "2") == 0
    assert capsys.readouterr().out.count("1000 MHz:") == 2


def test_a_frequency_off_the_label_is_refused(meter):
    with pytest.raises(SystemExit):
        measure("8481H_SN2703A13236", 50)


def test_strict_refuses_a_cf_not_fully_legible(meter):
    meter.readings = [0.0]
    with pytest.raises(SystemExit):
        measure("8481H_SN2703A09730", 15500, "--strict")


def test_strict_accepts_a_trusted_cf(meter):
    meter.readings = [0.0]
    assert measure("8481H_SN2703A13236", 1000, "--strict") == 0


def test_a_suspect_cf_is_warned_about(meter, capsys):
    meter.readings = [0.0]
    # check_sensors found 8481H 2703A13236's 17 GHz CF% suspect.
    assert measure("8481H_SN2703A13236", 17000) == 0
    captured = capsys.readouterr()
    assert "17000 MHz 87.3% (suspect)" in captured.out
    assert "suspect" in captured.err
