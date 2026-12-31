from pathlib import Path
from typing import ClassVar

import pytest
import pyvisa
from fake_hp_436a import FakeMeter
from fake_hp_e4418b import FakeE4418B
from fake_scpi import FakeManager

from ee_instruments import hp_436a, measure_power
from ee_instruments.check_sensors import check_path
from ee_instruments.hp_436a import (
    CalFactor,
    Code,
    Mode,
    ModeOutput,
    Range,
    Status,
)
from ee_instruments.hp_e4418b import HPE4418B
from ee_instruments.power_meter import CorrectionOn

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


# The 8482A's minimum is -30 dBm, and its cal factor at 50 MHz raises a
# reading by less than 0.1 dB.
@pytest.mark.parametrize(
    ("readings", "warnings"),
    [([-20.2], 1), ([-19.9], 0), ([-40.0], 1), ([-10.0, -25.0, -25.0], 1)],
)
def test_a_reading_near_the_minimum_with_no_zero_is_warned_about_once(
    meter: type[FakeMeter],
    capsys: pytest.CaptureFixture[str],
    readings: list[float | Exception],
    warnings: int,
) -> None:
    meter.readings = readings
    count = str(len(readings))
    assert measure("8482A_SN2652A12432", 50, "--readings", count) == 0
    assert capsys.readouterr().err.count("no --zero") == warnings


def test_a_reading_near_the_minimum_after_zero_is_not_warned_about(
    meter: type[FakeMeter],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    meter.readings = [-25.0]
    assert measure("8482A_SN2652A12432", 50, "--zero") == 0
    assert "no --zero" not in capsys.readouterr().err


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


@pytest.fixture
def copied(tmp_path: Path) -> Path:
    """A copy of a sensor's file, with no check file."""
    path = tmp_path / "8481H_SN2703A13236.toml"
    path.write_text((SENSORS / path.name).read_text())
    return path


def checked(copied: Path, text: str) -> None:
    """Write the copied sensor's check file."""
    file = check_path(copied)
    file.parent.mkdir()
    file.write_text(text)


def test_no_check_file_is_warned_about(
    meter: type[FakeMeter], capsys: pytest.CaptureFixture[str], copied: Path
) -> None:
    meter.readings = [0.0]
    assert measure_power.main(["--sensor", str(copied), "--mhz", "1000"]) == 0
    err = capsys.readouterr().err
    assert "warning: no verdict on the CF%: check_sensors has not checked" in err
    assert str(check_path(copied)) in err


def test_strict_refuses_a_sensor_with_no_check_file(
    meter: type[FakeMeter], capsys: pytest.CaptureFixture[str], copied: Path
) -> None:
    with pytest.raises(SystemExit):
        measure_power.main(["--sensor", str(copied), "--mhz", "1000", "--strict"])
    assert "check_sensors has not checked the sensor" in capsys.readouterr().err


def test_another_sensors_check_file_is_warned_about_and_refused_by_strict(
    meter: type[FakeMeter], capsys: pytest.CaptureFixture[str], copied: Path
) -> None:
    other = SENSORS / "checks" / "8482A_SN2652A12432.toml"
    checked(copied, other.read_text())
    meter.readings = [0.0]
    arguments = ["--sensor", str(copied), "--mhz", "2000"]
    assert measure_power.main(arguments) == 0
    captured = capsys.readouterr()
    assert "the checks of 8482A_SN2652A12432, not 8481H_SN2703A13236" in captured.err
    assert "CF 97.30% from 2000 MHz 97.3%\n" in captured.out
    with pytest.raises(SystemExit):
        measure_power.main([*arguments, "--strict"])


def test_a_point_the_check_file_lacks_is_warned_about_and_refused_by_strict(
    meter: type[FakeMeter], capsys: pytest.CaptureFixture[str], copied: Path
) -> None:
    own = (SENSORS / "checks" / copied.name).read_text()
    kept = [line for line in own.splitlines() if "mhz = 2000.0" not in line]
    assert len(kept) == len(own.splitlines()) - 1
    checked(copied, "\n".join(kept) + "\n")
    meter.readings = [0.0, 0.0]
    # Between 2000 MHz, not in the file, and 3000 MHz, in it.
    arguments = ["--sensor", str(copied), "--mhz", "2500"]
    assert measure_power.main(arguments) == 0
    assert "has no point at 2000 MHz; run check_sensors" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        measure_power.main([*arguments, "--strict"])
    # A frequency whose points the file has is as before.
    assert (
        measure_power.main(["--sensor", str(copied), "--mhz", "3000", "--strict"]) == 0
    )


def e4418b(monkeypatch: pytest.MonkeyPatch, *readings: str) -> FakeE4418B:
    """The E4418B of the settings, in place of every VISA resource."""
    resource = FakeE4418B(*readings)
    manager = FakeManager(resource)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    return resource


def test_an_e4418b_is_read_and_corrected_as_the_436a_is(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    e4418b(monkeypatch, "-10.0", "-10.0")
    assert measure("8482A_SN2652A12432", 1500, "--meter-model", "hpe4418b") == 0
    assert "1500 MHz: -9.85 dBm (read -10.00)" in capsys.readouterr().out


def test_an_e4418b_with_a_sensor_table_on_is_read_at_100_percent_and_put_back(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = e4418b(monkeypatch, "-10.0", "-10.0")
    with HPE4418B(FakeManager(resource), "GPIB::1") as meter:
        meter.select_sensor_table("HP8482A")
        meter.set_sensor_table_on(True)
        before = meter.corrections(), meter.reference_cal_factor()
        assert measure("8482A_SN2652A12432", 1500, "--meter-model", "hpe4418b") == 0
        assert "1500 MHz: -9.85 dBm (read -10.00)" in capsys.readouterr().out
        assert (meter.corrections(), meter.reference_cal_factor()) == before
    assert not [m for m in resource.written if m.startswith("SENS1:FREQ ")]


def test_an_e4418b_with_an_offset_on_is_refused_and_left_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = e4418b(monkeypatch)
    resource.answers["SENS1:CORR:GAIN2:STAT?"] = "1"
    with pytest.raises(CorrectionOn, match="a channel offset of 0 dB is on"):
        measure("8482A_SN2652A12432", 1500, "--meter-model", "hpe4418b", "--zero")
    assert {m for m in resource.written if not m.endswith("?")} == {"*CLS"}


def test_an_e4418b_s_reading_that_is_not_valid_is_reported_and_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    e4418b(monkeypatch, "9.91E37")
    assert measure("8482A_SN2652A12432", 1000, "--meter-model", "hpe4418b") == 1
    assert "not a valid measurement" in capsys.readouterr().err
