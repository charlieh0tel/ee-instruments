import dataclasses
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fake_dwf import (
    DIGITAL_OUT_HZ,
    DIGITAL_OUT_IDLE_LOW,
    DIGITAL_OUT_TYPE_PULSE,
    DISCOVERY2,
    FUNC_RAMP_DOWN,
    ON_CLOSE_RUN,
    PARAM_ON_CLOSE,
    TRIGGER_SOURCE_PC,
    FakeDevice,
    FakeDwf,
)

from ee_instruments import (
    analog_discovery_3,
    config,
    function_generator_cli,
    sampled,
)
from ee_instruments.analog_discovery_3 import (
    Acquisition,
    AnalogDiscovery3,
    ChannelSetup,
    ClockDivision,
    EdgeTrigger,
    Listed,
    ScanDrive,
    Slope,
    Supply,
    chosen,
    clock_division,
    connect,
    from_settings,
    listed,
)
from ee_instruments.config import Config, ConfigError
from ee_instruments.dwf import Dwf, DwfError
from ee_instruments.function_generator import Function, Load, Unit, Waveform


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


def two() -> FakeDwf:
    """Two Analog Discovery 3s, A and B."""
    return FakeDwf(devices=[FakeDevice(serial="SN:A"), FakeDevice(serial="SN:B")])


def ad3_settings(tmp_path: Path, table: str) -> Path:
    path = tmp_path / "instruments.toml"
    path.write_text(f"[{analog_discovery_3.CONFIG_SECTION}]\n{table}")
    return path


def test_from_settings_opens_the_serial_of_the_settings(tmp_path: Path) -> None:
    fake = two()
    path = ad3_settings(tmp_path, 'serial = "B"\n')
    with from_settings(settings=Config.load(path), dwf=Dwf(fake)):
        assert [d.opened for d in fake.devices] == [False, True]


def test_from_settings_reads_the_default_file(xdg_config_home: Path) -> None:
    (xdg_config_home / config.DIRECTORY).mkdir()
    path = xdg_config_home / config.DIRECTORY / config.FILE_NAME
    path.write_text(f'[{analog_discovery_3.CONFIG_SECTION}]\nserial = "B"\n')
    fake = two()
    with from_settings(dwf=Dwf(fake)):
        assert [d.opened for d in fake.devices] == [False, True]


def test_a_serial_given_replaces_the_settings(tmp_path: Path) -> None:
    fake = two()
    path = ad3_settings(tmp_path, 'serial = "B"\n')
    with from_settings(settings=Config.load(path), serial="A", dwf=Dwf(fake)):
        assert [d.opened for d in fake.devices] == [True, False]


@pytest.mark.parametrize("table", ["", None])
def test_without_a_serial_from_settings_opens_the_only_one(
    tmp_path: Path, table: str | None
) -> None:
    path = None if table is None else ad3_settings(tmp_path, table)
    fake = FakeDwf()
    with from_settings(settings=Config.load(path), dwf=Dwf(fake)):
        assert fake.devices[0].opened


def test_without_a_serial_from_settings_refuses_more_than_one() -> None:
    with pytest.raises(ValueError, match="A, B: give --serial"):
        from_settings(settings=Config.load(), dwf=Dwf(two()))


def test_from_settings_refuses_a_serial_not_a_string(tmp_path: Path) -> None:
    path = ad3_settings(tmp_path, "serial = 210415\n")
    with pytest.raises(ConfigError) as raised:
        from_settings(settings=Config.load(path), dwf=Dwf(FakeDwf()))
    assert str(raised.value) == (
        f"{path}: [analog_discovery_3]: serial is not a string: 210415"
    )


def test_the_example_settings_have_a_serial(site_settings: Config) -> None:
    serial = site_settings.optional_string(
        analog_discovery_3.CONFIG_SECTION, config.SERIAL
    )
    assert serial is not None
    assert len(serial) == len("210415BFB128")


def cli(monkeypatch: pytest.MonkeyPatch, fake: FakeDwf, *argv: str) -> int:
    monkeypatch.setattr(Dwf, "load", classmethod(lambda cls: cls(fake)))
    monkeypatch.setattr(analog_discovery_3, "SETTLE_S", 0.0)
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


def test_cli_opens_the_serial_of_the_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = ad3_settings(tmp_path, 'serial = "B"\n')
    assert cli(monkeypatch, two(), "--config", str(path), "identify") == 0
    assert capsys.readouterr().out.startswith("Analog Discovery 3, serial B")


def test_cli_without_a_serial_or_settings_opens_the_only_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli(monkeypatch, FakeDwf(), "identify") == 0
    assert capsys.readouterr().out.startswith("Analog Discovery 3, serial 210415BFB128")


def opened(fake: FakeDwf) -> AnalogDiscovery3:
    return connect(serial=None, dwf=Dwf(fake))


def test_open_keeps_the_outputs_running_and_turns_auto_configure_off() -> None:
    fake = FakeDwf()
    opened(fake).close()
    assert fake.applied[:3] == [
        ("FDwfParamSet", (PARAM_ON_CLOSE, ON_CLOSE_RUN)),
        ("FDwfDeviceAutoConfigureSet", (1, 0)),
        ("FDwfDeviceParamSet", (1, PARAM_ON_CLOSE, ON_CLOSE_RUN)),
    ]
    assert fake.calls.index("FDwfParamSet") < fake.calls.index("FDwfDeviceOpen")


@pytest.mark.parametrize(
    ("make", "match"),
    [
        (lambda: ChannelSetup(range_v=10.0), "range 10 V: not one of"),
        (lambda: ChannelSetup(offset_v=25.5), r"offset 25.5 V: beyond \+-25 V"),
        (lambda: ChannelSetup(offset_v=math.nan), "offset nan V"),
        (lambda: Acquisition(rate_hz=3e6, samples=100), "not 1e\\+08 Hz divided"),
        (lambda: Acquisition(rate_hz=200e6, samples=100), "not 1e\\+08 Hz divided"),
        (lambda: Acquisition(rate_hz=0.0, samples=100), "not above 0"),
        (lambda: Acquisition(rate_hz=1e6, samples=15), "15 samples: not 16 to 16384"),
        (lambda: Acquisition(rate_hz=1e6, samples=16385), "not 16 to 16384"),
        (lambda: EdgeTrigger(channel=3, level_v=0.0), "channel 3: not one of"),
        (lambda: EdgeTrigger(channel=1, level_v=-26.0), "level -26 V"),
        (
            lambda: EdgeTrigger(channel=1, level_v=0.0, hysteresis_v=-0.1),
            "hysteresis -0.1 V",
        ),
        (
            lambda: EdgeTrigger(channel=1, level_v=0.0, hysteresis_v=26.0),
            "hysteresis 26 V",
        ),
        (lambda: EdgeTrigger(channel=1, level_v=0.0, position_s=21.0), "position 21 s"),
        (
            lambda: EdgeTrigger(channel=1, level_v=0.0, auto_timeout_s=-1.0),
            "auto timeout",
        ),
        (
            lambda: EdgeTrigger(channel=1, level_v=0.0, auto_timeout_s=22.0),
            "auto timeout",
        ),
    ],
)
def test_settings_beyond_the_device_s_are_refused(
    make: Callable[[], object], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        make()


def test_rates_the_clock_divides_to_are_taken() -> None:
    for rate_hz in (100e6, 50e6, 100e6 / 3, 1e6, 100e6 / 14286, 0.05):
        Acquisition(rate_hz=rate_hz, samples=16)


def test_an_untriggered_record() -> None:
    fake = FakeDwf(armed_polls=2)
    with opened(fake) as device:
        records = device.acquire(
            channels={1: ChannelSetup(), 2: ChannelSetup(range_v=50.0, offset_v=-1.0)},
            acquisition=Acquisition(rate_hz=1e6, samples=16),
            sleep=lambda s: None,
        )
    assert list(records) == [1, 2]
    np.testing.assert_allclose(records[1].times, np.arange(16) * 1e-6)
    np.testing.assert_allclose(records[2].volts, 1 + np.arange(16) / 1000)
    assert fake.applied[3:] == [
        ("FDwfAnalogInReset", (1,)),
        ("FDwfAnalogInChannelEnableSet", (1, 0, 1)),
        ("FDwfAnalogInChannelEnableSet", (1, 1, 1)),
        ("FDwfAnalogInChannelRangeSet", (1, 0, 5.0)),
        ("FDwfAnalogInChannelOffsetSet", (1, 0, 0.0)),
        ("FDwfAnalogInChannelRangeSet", (1, 1, 50.0)),
        ("FDwfAnalogInChannelOffsetSet", (1, 1, -1.0)),
        ("FDwfAnalogInAcquisitionModeSet", (1, 0)),
        ("FDwfAnalogInFrequencySet", (1, 1e6)),
        ("FDwfAnalogInBufferSizeSet", (1, 16)),
        ("FDwfAnalogInTriggerSourceSet", (1, 0)),
        ("FDwfAnalogInConfigure", (1, 1, 0)),
        ("FDwfAnalogInConfigure", (1, 0, 1)),
    ]
    assert fake.polls == 3


def test_a_whole_range_and_offset_go_to_the_library_as_doubles() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        device.acquire(
            channels={1: ChannelSetup(range_v=50, offset_v=-1)},
            acquisition=Acquisition(rate_hz=1e6, samples=16),
            sleep=lambda s: None,
        )
    sent = dict(fake.applied)
    for name in ("FDwfAnalogInChannelRangeSet", "FDwfAnalogInChannelOffsetSet"):
        assert type(sent[name][-1]) is float
    assert sent["FDwfAnalogInChannelRangeSet"] == (1, 0, 50.0)
    assert sent["FDwfAnalogInChannelOffsetSet"] == (1, 0, -1.0)


@pytest.mark.parametrize(
    ("name", "arguments", "refused"),
    [
        ("FDwfAnalogInChannelRangeSet", (1, 0, 50), "argument 2 is 50, not a c_double"),
        ("FDwfAnalogInBufferSizeSet", (1, 16.0), r"argument 1 is c_double\(16.0\)"),
        ("FDwfAnalogIOEnableSet", (1, True), "argument 1 is True, not a int"),
    ],
)
def test_the_fake_library_refuses_an_argument_of_another_c_type(
    name: str, arguments: tuple[int | float, ...], refused: str
) -> None:
    with pytest.raises(TypeError, match=refused):
        Dwf(FakeDwf()).apply(name, *arguments)


def test_a_triggered_record_is_timed_from_the_trigger() -> None:
    fake = FakeDwf()
    trigger = EdgeTrigger(
        channel=2, level_v=1.5, slope=Slope.FALLING, position_s=1e-5, auto_timeout_s=0.5
    )
    with opened(fake) as device:
        records = device.acquire(
            channels={2: ChannelSetup()},
            acquisition=Acquisition(rate_hz=1e6, samples=20),
            trigger=trigger,
            sleep=lambda s: None,
        )
    np.testing.assert_allclose(
        records[2].times, 1e-5 + (np.arange(20) - 10) * 1e-6, atol=1e-15
    )
    assert ("FDwfAnalogInChannelEnableSet", (1, 0, 0)) in fake.applied
    assert fake.applied[-10:] == [
        ("FDwfAnalogInTriggerSourceSet", (1, 2)),
        ("FDwfAnalogInTriggerTypeSet", (1, 0)),
        ("FDwfAnalogInTriggerChannelSet", (1, 1)),
        ("FDwfAnalogInTriggerLevelSet", (1, 1.5)),
        ("FDwfAnalogInTriggerConditionSet", (1, 1)),
        ("FDwfAnalogInTriggerHysteresisSet", (1, 0.05)),
        ("FDwfAnalogInTriggerPositionSet", (1, 1e-5)),
        ("FDwfAnalogInTriggerAutoTimeoutSet", (1, 0.5)),
        ("FDwfAnalogInConfigure", (1, 1, 0)),
        ("FDwfAnalogInConfigure", (1, 0, 1)),
    ]


def triggered_record(
    fake: FakeDwf, *, auto_timeout_s: float
) -> dict[int, sampled.Waveform]:
    trigger = EdgeTrigger(channel=2, level_v=1.5, auto_timeout_s=auto_timeout_s)
    with opened(fake) as device:
        return device.acquire(
            channels={2: ChannelSetup()},
            acquisition=Acquisition(rate_hz=1e6, samples=20),
            trigger=trigger,
            sleep=lambda s: None,
        )


def test_a_record_taken_untriggered_after_the_auto_timeout_is_warned_of(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakeDwf(auto_triggered=True)
    records = triggered_record(fake, auto_timeout_s=0.5)
    (warning,) = caplog.records
    assert warning.getMessage() == (
        "no edge on channel 2 in 0.5 s: the record is untriggered, and its"
        " t = 0 is no edge"
    )
    # Timed as a triggered record is.
    np.testing.assert_allclose(
        records[2].times, (np.arange(20) - 10) * 1e-6, atol=1e-15
    )
    done = fake.calls.index("FDwfAnalogInStatusAutoTriggered")
    assert fake.calls[done - 1] == "FDwfAnalogInStatus"
    assert fake.calls[done + 1] == "FDwfAnalogInStatusData"


def test_a_record_taken_on_its_edge_is_not_warned_of(
    caplog: pytest.LogCaptureFixture,
) -> None:
    triggered_record(FakeDwf(), auto_timeout_s=0.5)
    assert not caplog.records


def test_without_an_auto_timeout_the_library_is_not_asked(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakeDwf(auto_triggered=True)
    triggered_record(fake, auto_timeout_s=0.0)
    assert "FDwfAnalogInStatusAutoTriggered" not in fake.calls
    assert not caplog.records


def test_a_record_waits_for_an_input_s_new_range_or_offset() -> None:
    fake = FakeDwf()
    slept: list[float] = []
    device = opened(fake)

    def acquire(channels: dict[int, ChannelSetup]) -> None:
        device.acquire(
            channels=channels,
            acquisition=Acquisition(rate_hz=1e6, samples=16),
            sleep=slept.append,
        )

    acquire({1: ChannelSetup()})
    acquire({1: ChannelSetup()})
    assert slept == [analog_discovery_3.SETTLE_S]
    acquire({1: ChannelSetup(range_v=50.0)})
    acquire({1: ChannelSetup(range_v=50.0), 2: ChannelSetup()})
    acquire({1: ChannelSetup(range_v=50.0, offset_v=1.0)})
    acquire({2: ChannelSetup()})
    assert len(slept) == 4
    device.close()
    device.open()
    acquire({2: ChannelSetup()})
    assert len(slept) == 5
    device.close()


def test_a_record_not_taken_in_time_stops_the_scope() -> None:
    fake = FakeDwf(armed_polls=None)
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    with (
        opened(fake) as device,
        pytest.raises(TimeoutError, match="no record in 0.05 s"),
    ):
        device.acquire(
            channels={1: ChannelSetup()},
            acquisition=Acquisition(rate_hz=1e6, samples=16),
            timeout_s=0.05,
            sleep=sleep,
            clock=lambda: now[0],
        )
    assert fake.applied[-1] == ("FDwfAnalogInConfigure", (1, 0, 0))


@pytest.mark.parametrize(
    ("channels", "trigger", "match"),
    [
        ({}, None, "no channel"),
        ({3: ChannelSetup()}, None, "channel 3: not one of"),
        (
            {1: ChannelSetup()},
            EdgeTrigger(channel=2, level_v=0.0),
            "channel 2, not acquired",
        ),
    ],
)
def test_acquire_refuses_before_sending(
    channels: dict[int, ChannelSetup], trigger: EdgeTrigger | None, match: str
) -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        sent = len(fake.applied)
        with pytest.raises(ValueError, match=match):
            device.acquire(
                channels=channels,
                acquisition=Acquisition(rate_hz=1e6, samples=16),
                trigger=trigger,
            )
        assert len(fake.applied) == sent


def test_acquire_of_a_closed_device() -> None:
    fake = FakeDwf()
    device = opened(fake)
    device.close()
    with pytest.raises(ValueError, match="not open"):
        device.acquire(
            channels={1: ChannelSetup()},
            acquisition=Acquisition(rate_hz=1e6, samples=16),
        )


def test_cli_acquire_writes_csv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "record.csv"
    argv = ["acquire", str(out), "--channel", "1", "--channel", "2"]
    argv += ["--rate", "1M", "--samples", "16", "--trigger", "1", "--level", "-0.5"]
    assert cli(monkeypatch, FakeDwf(), *argv) == 0
    lines = out.read_text().splitlines()
    assert lines[:3] == [
        "# revision: abc1234",
        "time_s,channel1_v,channel2_v",
        "-8e-06,0.0,1.0",
    ]
    assert len(lines) == 2 + 16


def test_cli_acquire_takes_no_record_for_a_file_it_cannot_make(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeDwf()
    out = tmp_path / "none" / "record.csv"
    argv = ["acquire", str(out), "--rate", "1M", "--samples", "16"]
    with pytest.raises(FileNotFoundError):
        cli(monkeypatch, fake, *argv)
    assert "FDwfAnalogInReset" not in fake.calls


def test_cli_acquire_leaves_no_file_of_a_record_not_taken(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeDwf(armed_polls=None)
    out = tmp_path / "record.csv"
    argv = ["acquire", str(out), "--rate", "1M", "--samples", "16"]
    with pytest.raises(TimeoutError, match="no record in 0.01 s"):
        cli(monkeypatch, fake, *argv, "--timeout", "0.01")
    assert not out.exists()


def test_cli_acquire_sets_the_hysteresis(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeDwf()
    argv = ["acquire", "--rate", "1M", "--samples", "16", "--trigger", "1"]
    argv += ["--level", "0", "--hysteresis", "200m"]
    assert cli(monkeypatch, fake, *argv) == 0
    assert ("FDwfAnalogInTriggerHysteresisSet", (1, 0.2)) in fake.applied


def test_cli_acquire_trigger_needs_a_level(monkeypatch: pytest.MonkeyPatch) -> None:
    argv = ["acquire", "--rate", "1M", "--samples", "16", "--trigger", "1"]
    with pytest.raises(ValueError, match="--trigger needs --level"):
        cli(monkeypatch, FakeDwf(), *argv)


def sine(**changes: Any) -> Waveform:
    """A sine wave, 2 Vpp at 1 kHz into high impedance, with `changes`."""
    base = Waveform(
        function=Function.SINE,
        load=Load.HIGH_IMPEDANCE,
        frequency_hz=1e3,
        amplitude=2.0,
    )
    return dataclasses.replace(base, **changes)


def test_a_sine_on_w2_is_set_and_applied() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        sent = len(fake.applied)
        device.wavegen(channel=2).set_waveform(sine(offset_v=0.5))
    assert fake.applied[sent:] == [
        ("FDwfAnalogOutReset", (1, 1)),
        ("FDwfAnalogOutNodeEnableSet", (1, 1, 0, 1)),
        ("FDwfAnalogOutNodeFunctionSet", (1, 1, 0, 1)),
        ("FDwfAnalogOutNodeFrequencySet", (1, 1, 0, 1e3)),
        ("FDwfAnalogOutNodeAmplitudeSet", (1, 1, 0, 1.0)),
        ("FDwfAnalogOutNodeOffsetSet", (1, 1, 0, 0.5)),
        ("FDwfAnalogOutNodeSymmetrySet", (1, 1, 0, 50.0)),
        ("FDwfAnalogOutConfigure", (1, 1, 3)),
    ]


def test_only_a_channel_s_first_waveform_since_the_open_resets_it() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        wavegen = device.wavegen(channel=1)
        wavegen.set_waveform(sine())
        wavegen.set_output(True)
        wavegen.set_waveform(sine(offset_v=0.5))
        assert wavegen.output()
        device.wavegen(channel=2).set_waveform(sine())
    with opened(fake) as device:
        device.wavegen(channel=1).set_waveform(sine())
    resets = [
        arguments for name, arguments in fake.applied if name == "FDwfAnalogOutReset"
    ]
    assert resets == [(1, 0), (1, 1), (1, 0)]


def test_a_waveform_after_a_scan_drive_stopped_is_not_reset_again() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        device.stop_scan_drive()
        sent = len(fake.applied)
        device.wavegen(channel=1).set_waveform(sine())
    assert "FDwfAnalogOutReset" not in [name for name, _ in fake.applied[sent:]]


@pytest.mark.parametrize(
    ("waveform", "function", "frequency_set", "peak", "symmetry"),
    [
        (sine(function=Function.SQUARE, duty_cycle_pct=25.0), 2, True, 1.0, 25.0),
        (sine(function=Function.SQUARE), 2, True, 1.0, 50.0),
        (sine(function=Function.TRIANGLE), 3, True, 1.0, 50.0),
        (sine(function=Function.RAMP), 4, True, 1.0, 100.0),
        (sine(function=Function.NOISE, frequency_hz=None), 6, False, 1.0, 50.0),
        (
            Waveform(function=Function.DC, load=Load.FIFTY, offset_v=-1.5),
            0,
            False,
            0.0,
            50.0,
        ),
    ],
)
def test_each_function(
    waveform: Waveform, function: int, frequency_set: bool, peak: float, symmetry: float
) -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        device.wavegen(channel=1).set_waveform(waveform)
    sent = dict(fake.applied)
    assert sent["FDwfAnalogOutNodeFunctionSet"] == (1, 0, 0, function)
    assert ("FDwfAnalogOutNodeFrequencySet" in sent) is frequency_set
    assert sent["FDwfAnalogOutNodeAmplitudeSet"] == (1, 0, 0, peak)
    assert sent["FDwfAnalogOutNodeSymmetrySet"] == (1, 0, 0, symmetry)


@pytest.mark.parametrize(
    ("waveform", "match"),
    [
        (sine(function=Function.USER), "not a function of this model"),
        (sine(frequency_hz=101e6), "frequency"),
        (sine(frequency_hz=1e-7), "frequency"),
        (sine(amplitude=10.5), "amplitude"),
        (sine(amplitude=4.0, offset_v=3.5), "peaks beyond 5.0 V"),
        (sine(offset_v=float("nan")), "not finite"),
        (
            Waveform(
                function=Function.DC, load=Load.HIGH_IMPEDANCE, offset_v=float("nan")
            ),
            "not finite",
        ),
        (sine(amplitude=0.015, load=Load.FIFTY), "below 0.02 Vpp"),
        (sine(amplitude=2.0, offset_v=0.6, load=Load.FIFTY), "1.6 V into 50 ohm"),
        (
            Waveform(function=Function.DC, load=Load.FIFTY, offset_v=1.6),
            "into 50 ohm",
        ),
        (
            Waveform(function=Function.DC, load=Load.HIGH_IMPEDANCE, offset_v=5.5),
            "level",
        ),
        (sine(unit=Unit.VRMS, amplitude=0.5), "only VPP"),
        (sine(function=Function.SQUARE, duty_cycle_pct=101.0), "duty cycle"),
    ],
)
def test_a_waveform_beyond_the_wavegen_is_refused_before_sending(
    waveform: Waveform, match: str
) -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        sent = len(fake.applied)
        with pytest.raises(ValueError, match=match):
            device.wavegen(channel=1).set_waveform(waveform)
        assert len(fake.applied) == sent


def test_the_extremes_are_taken() -> None:
    with opened(FakeDwf()) as device:
        wavegen = device.wavegen(channel=1)
        wavegen.set_waveform(sine(amplitude=10.0))
        wavegen.set_waveform(sine(amplitude=0.02, frequency_hz=100e6))
        wavegen.set_waveform(sine(amplitude=1.0, offset_v=1.0, load=Load.FIFTY))
        wavegen.set_waveform(sine(amplitude=3.0, load=Load.FIFTY))


def test_wavegen_channels() -> None:
    with (
        opened(FakeDwf()) as device,
        pytest.raises(ValueError, match="W3: not one of"),
    ):
        device.wavegen(channel=3)


def test_set_output() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        wavegen = device.wavegen(channel=2)
        assert not wavegen.output()
        wavegen.set_output(True)
        assert wavegen.output()
        wavegen.set_output(False)
        assert not wavegen.output()
    assert fake.applied[-2:] == [
        ("FDwfAnalogOutConfigure", (1, 1, 1)),
        ("FDwfAnalogOutConfigure", (1, 1, 0)),
    ]


def test_waveform_reads_the_device() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        wavegen = device.wavegen(channel=1)
        assert wavegen.waveform().load is Load.HIGH_IMPEDANCE
        wavegen.set_waveform(
            sine(
                function=Function.SQUARE,
                load=Load.FIFTY,
                amplitude=1.0,
                offset_v=0.25,
                duty_cycle_pct=30.0,
            )
        )
        state = wavegen.waveform()
    assert state.function is Function.SQUARE
    assert state.load is Load.FIFTY
    assert state.frequency_hz == 1e3
    assert state.amplitude == 1.0 and state.unit is Unit.VPP
    assert state.offset_v == 0.25
    assert state.duty_cycle_pct == 30.0


def test_waveform_of_a_function_not_a_function_generator_s() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        fake.applied.append(("FDwfAnalogOutNodeFunctionSet", (1, 0, 0, FUNC_RAMP_DOWN)))
        with pytest.raises(ValueError, match="function 5"):
            device.wavegen(channel=1).waveform()


def test_set_supply() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        sent = len(fake.applied)
        device.set_supply(supply=Supply.NEGATIVE, voltage_v=-2.5, on=True)
        device.set_supply(supply=Supply.POSITIVE, voltage_v=5.0, on=False)
    assert fake.applied[sent:] == [
        ("FDwfAnalogIOChannelNodeSet", (1, 1, 1, -2.5)),
        ("FDwfAnalogIOChannelNodeSet", (1, 1, 0, 1.0)),
        ("FDwfAnalogIOConfigure", (1,)),
        ("FDwfAnalogIOChannelNodeSet", (1, 0, 1, 5.0)),
        ("FDwfAnalogIOChannelNodeSet", (1, 0, 0, 0.0)),
        ("FDwfAnalogIOConfigure", (1,)),
    ]


@pytest.mark.parametrize(
    ("supply", "voltage_v"),
    [
        (Supply.POSITIVE, 0.4),
        (Supply.POSITIVE, 5.1),
        (Supply.POSITIVE, -1.0),
        (Supply.NEGATIVE, -0.4),
        (Supply.NEGATIVE, -5.1),
        (Supply.NEGATIVE, 1.0),
    ],
)
def test_a_supply_voltage_beyond_the_supply_s_is_refused_before_sending(
    supply: Supply, voltage_v: float
) -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        sent = len(fake.applied)
        with pytest.raises(ValueError, match=f"{supply.name.lower()} supply"):
            device.set_supply(supply=supply, voltage_v=voltage_v, on=True)
        assert len(fake.applied) == sent


def test_set_supplies_on() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        device.set_supplies_on(True)
        device.set_supplies_on(False)
    assert fake.applied[-4:] == [
        ("FDwfAnalogIOEnableSet", (1, 1)),
        ("FDwfAnalogIOConfigure", (1,)),
        ("FDwfAnalogIOEnableSet", (1, 0)),
        ("FDwfAnalogIOConfigure", (1,)),
    ]


def test_supply_voltage_reads_the_status() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        device.set_supply(supply=Supply.POSITIVE, voltage_v=3.3, on=True)
        voltage = device.supply_voltage(supply=Supply.POSITIVE)
    assert voltage == pytest.approx(3.299)
    assert fake.calls[-3:-1] == ["FDwfAnalogIOStatus", "FDwfAnalogIOChannelNodeStatus"]


def test_set_dio_drives_the_lines_given() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        sent = len(fake.applied)
        device.set_dio(levels={0: True, 3: False, 15: True})
        device.set_dio(levels={})
    assert fake.applied[sent:] == [
        ("FDwfDigitalIOOutputEnableSet", (1, 0x8009)),
        ("FDwfDigitalIOOutputSet", (1, 0x8001)),
        ("FDwfDigitalIOConfigure", (1,)),
        ("FDwfDigitalIOOutputEnableSet", (1, 0)),
        ("FDwfDigitalIOOutputSet", (1, 0)),
        ("FDwfDigitalIOConfigure", (1,)),
    ]


@pytest.mark.parametrize("line", [-1, 16])
def test_set_dio_refuses_a_line_the_device_lacks(line: int) -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        sent = len(fake.applied)
        with pytest.raises(ValueError, match=f"DIO{line}: not DIO0 to DIO15"):
            device.set_dio(levels={0: True, line: True})
        assert len(fake.applied) == sent


def test_dio_reads_every_line() -> None:
    fake = FakeDwf(dio_inputs=0b1000_0000_0000_0110)
    with opened(fake) as device:
        device.set_dio(levels={0: True, 1: False})
        levels = device.dio()
    assert list(levels) == list(range(16))
    assert {line for line, high in levels.items() if high} == {0, 2, 15}


@pytest.mark.parametrize(
    ("ticks", "counter_max", "divider_max", "division"),
    [
        (100.0, 2**15, 2**31, ClockDivision(divider=1, low=50, high=50)),
        (101.0, 2**15, 2**31, ClockDivision(divider=1, low=50, high=51)),
        (2.0, 2**15, 2**31, ClockDivision(divider=1, low=1, high=1)),
        (100.4, 2**15, 2**31, ClockDivision(divider=1, low=50, high=50)),
        # Dividers 1 and 2 both make 100, 0.5 off: the smaller.
        (100.5, 2**15, 2**31, ClockDivision(divider=1, low=50, high=50)),
        # The counter allows no divider below 5, nor below 3, of which 5
        # comes nearest.
        (1000.0, 100, 2**31, ClockDivision(divider=5, low=100, high=100)),
        (10.5, 2, 2**31, ClockDivision(divider=5, low=1, high=1)),
        # The largest divider, 3, is the only one tried.
        (21.0, 5, 3, ClockDivision(divider=3, low=3, high=4)),
    ],
)
def test_clock_division(
    ticks: float, counter_max: int, divider_max: int, division: ClockDivision
) -> None:
    assert (
        clock_division(ticks=ticks, counter_max=counter_max, divider_max=divider_max)
        == division
    )


def test_clock_division_of_dividers_beyond_those_tried() -> None:
    ticks = 2.0 * (analog_discovery_3.DIVIDERS_TRIED + 10) + 1
    division = clock_division(ticks=ticks, counter_max=1, divider_max=2**31)
    assert division == ClockDivision(
        divider=analog_discovery_3.DIVIDERS_TRIED + 11, low=1, high=1
    )


@pytest.mark.parametrize(
    ("ticks", "counter_max", "divider_max", "match"),
    [
        (1.9, 2**15, 2**31, "1.9 clock ticks a scan: fewer than 2"),
        (math.nan, 2**15, 2**31, "fewer than 2"),
        (1e12, 10, 1000, "beyond a divider of 1000 and counts of 10"),
        (7.0, 1, 3, "beyond a divider of 3"),
    ],
)
def test_clock_division_refuses(
    ticks: float, counter_max: int, divider_max: int, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        clock_division(ticks=ticks, counter_max=counter_max, divider_max=divider_max)


def scan_drive(**changes: Any) -> ScanDrive:
    """1 kHz, 100 scans a period, at 100 kHz, with `changes`."""
    base = ScanDrive(
        sine_hz=1e3,
        scan_hz=1e5,
        division=ClockDivision(divider=1, low=500, high=500),
        scans_per_period=100,
    )
    return dataclasses.replace(base, **changes)


def test_scan_drive_mismatch() -> None:
    assert scan_drive().mismatch == 0.0
    assert scan_drive(sine_hz=1e3 * (1 + 1e-6)).mismatch == pytest.approx(1e-6)
    scan_drive(sine_hz=1e3 * (1 + 0.5e-7)).check()
    with pytest.raises(ValueError, match=r"-1e-06 from 100 scans .* beyond 1e-07"):
        scan_drive(sine_hz=1e3 * (1 - 1e-6)).check()
    scan_drive(sine_hz=1e3 * (1 - 1e-6)).check(limit=2e-6)


STOP_SCAN_DRIVE = [
    ("FDwfAnalogOutConfigure", (1, 0, 0)),
    ("FDwfAnalogOutReset", (1, 0)),
    ("FDwfAnalogOutConfigure", (1, 1, 0)),
    ("FDwfAnalogOutReset", (1, 1)),
    ("FDwfDigitalOutReset", (1,)),
    ("FDwfDigitalOutConfigure", (1, 0)),
]


def test_start_scan_drive_arms_both_on_the_pc_trigger_and_triggers_once() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        sent = len(fake.applied)
        drive = device.start_scan_drive(
            frequency_hz=1e3, scans_per_period=100, amplitude_vpp=1.0, offset_v=0.25
        )
    assert drive == scan_drive()
    assert fake.applied[sent : sent + len(STOP_SCAN_DRIVE)] == STOP_SCAN_DRIVE
    assert fake.applied[sent + len(STOP_SCAN_DRIVE) :] == [
        ("FDwfAnalogOutNodeEnableSet", (1, 0, 0, 1)),
        ("FDwfAnalogOutNodeFunctionSet", (1, 0, 0, 1)),
        ("FDwfAnalogOutNodeFrequencySet", (1, 0, 0, 1e3)),
        ("FDwfAnalogOutNodeAmplitudeSet", (1, 0, 0, 0.5)),
        ("FDwfAnalogOutNodeOffsetSet", (1, 0, 0, 0.25)),
        ("FDwfAnalogOutNodeSymmetrySet", (1, 0, 0, 50.0)),
        ("FDwfAnalogOutConfigure", (1, 0, 3)),
        ("FDwfAnalogOutNodePhaseSet", (1, 0, 0, 0.0)),
        ("FDwfAnalogOutTriggerSourceSet", (1, 0, TRIGGER_SOURCE_PC)),
        ("FDwfAnalogOutConfigure", (1, 0, 1)),
        ("FDwfDigitalOutEnableSet", (1, 0, 1)),
        ("FDwfDigitalOutTypeSet", (1, 0, DIGITAL_OUT_TYPE_PULSE)),
        ("FDwfDigitalOutDividerSet", (1, 0, 1)),
        ("FDwfDigitalOutCounterSet", (1, 0, 500, 500)),
        ("FDwfDigitalOutIdleSet", (1, 0, DIGITAL_OUT_IDLE_LOW)),
        ("FDwfDigitalOutCounterInitSet", (1, 0, 1, 500)),
        ("FDwfDigitalOutTriggerSourceSet", (1, TRIGGER_SOURCE_PC)),
        ("FDwfDigitalOutConfigure", (1, 1)),
        ("FDwfDeviceTriggerPC", (1,)),
    ]
    assert fake.calls.count("FDwfDeviceTriggerPC") == 1
    assert fake.calls.index("FDwfAnalogOutNodeFrequencyGet") < fake.calls.index(
        "FDwfDeviceTriggerPC"
    )


def test_start_scan_drive_with_antiphase_on_w2() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        device.start_scan_drive(
            frequency_hz=1e3,
            scans_per_period=100,
            amplitude_vpp=2.0,
            offset_v=0.5,
            antiphase=True,
            antiphase_offset_v=-0.5,
            clock_pin=7,
        )
    applied = fake.applied
    assert ("FDwfAnalogOutNodeOffsetSet", (1, 0, 0, 0.5)) in applied
    assert ("FDwfAnalogOutNodeOffsetSet", (1, 1, 0, -0.5)) in applied
    assert ("FDwfAnalogOutNodeAmplitudeSet", (1, 1, 0, 1.0)) in applied
    assert ("FDwfAnalogOutNodeFrequencySet", (1, 1, 0, 1e3)) in applied
    assert ("FDwfAnalogOutNodePhaseSet", (1, 1, 0, 180.0)) in applied
    assert ("FDwfAnalogOutTriggerSourceSet", (1, 1, TRIGGER_SOURCE_PC)) in applied
    w2_started = applied.index(("FDwfAnalogOutConfigure", (1, 1, 1)))
    assert w2_started < applied.index(("FDwfDeviceTriggerPC", (1,)))
    assert ("FDwfDigitalOutCounterInitSet", (1, 7, 1, 500)) in applied


def test_start_scan_drive_reports_the_rates_made() -> None:
    with opened(FakeDwf()) as device:
        drive = device.start_scan_drive(
            frequency_hz=3e3, scans_per_period=7, amplitude_vpp=1.0
        )
    # 100 MHz / 21 kHz is 4761.9 ticks a scan: 4762, low 2381 and high 2381.
    assert drive.division == ClockDivision(divider=1, low=2381, high=2381)
    assert drive.scan_hz == DIGITAL_OUT_HZ / 4762
    assert drive.sine_hz == drive.scan_hz / 7
    assert drive.mismatch == pytest.approx(0.0, abs=1e-15)


def test_start_scan_drive_refuses_a_sine_off_its_scans_after_stopping() -> None:
    fake = FakeDwf(frequency_scale=1 + 1e-6)
    with opened(fake) as device:
        with pytest.raises(ValueError, match="beyond 1e-07"):
            device.start_scan_drive(
                frequency_hz=1e3, scans_per_period=100, amplitude_vpp=1.0
            )
        assert fake.applied[-len(STOP_SCAN_DRIVE) :] == STOP_SCAN_DRIVE
    assert "FDwfDeviceTriggerPC" not in fake.calls


def test_start_scan_drive_stops_what_it_armed_when_a_call_fails() -> None:
    fake = FakeDwf(failing={"FDwfDigitalOutCounterSet"})
    with opened(fake) as device:
        with pytest.raises(DwfError, match="FDwfDigitalOutCounterSet"):
            device.start_scan_drive(
                frequency_hz=1e3, scans_per_period=100, amplitude_vpp=1.0
            )
        assert fake.applied[-len(STOP_SCAN_DRIVE) :] == STOP_SCAN_DRIVE
    assert "FDwfDeviceTriggerPC" not in fake.calls


def test_an_open_that_fails_part_way_closes_the_device() -> None:
    fake = FakeDwf(failing={"FDwfDeviceAutoConfigureSet"})
    with pytest.raises(DwfError, match="FDwfDeviceAutoConfigureSet"):
        opened(fake)
    assert fake.handles == {}
    assert not fake.devices[0].opened


def test_start_scan_drive_takes_a_sine_within_its_scans() -> None:
    fake = FakeDwf(frequency_scale=1 + 0.5e-7)
    with opened(fake) as device:
        drive = device.start_scan_drive(
            frequency_hz=1e3, scans_per_period=100, amplitude_vpp=1.0
        )
    assert drive.mismatch == pytest.approx(0.5e-7)
    assert fake.calls.count("FDwfDeviceTriggerPC") == 1


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"clock_pin": 16}, "DIO16: not DIO0 to DIO15"),
        ({"scans_per_period": 0}, "0 scans a period"),
        ({"frequency_hz": 0.0}, "frequency 0 Hz"),
        ({"frequency_hz": 1e7, "scans_per_period": 10}, "fewer than 2"),
        ({"amplitude_vpp": 10.5}, "amplitude"),
        (
            {"amplitude_vpp": 4.0, "antiphase": True, "antiphase_offset_v": 3.5},
            "peaks beyond 5.0 V",
        ),
        ({"amplitude_vpp": 4.0, "load": Load.FIFTY}, "into 50 ohm"),
    ],
)
def test_start_scan_drive_refuses_before_sending(
    changes: dict[str, Any], match: str
) -> None:
    fake = FakeDwf()
    arguments: dict[str, Any] = {
        "frequency_hz": 1e3,
        "scans_per_period": 100,
        "amplitude_vpp": 1.0,
    }
    with opened(fake) as device:
        sent = len(fake.applied)
        with pytest.raises(ValueError, match=match):
            device.start_scan_drive(**(arguments | changes))
        assert len(fake.applied) == sent


def test_stop_scan_drive_stops_each_wavegen_channel_then_the_clock() -> None:
    fake = FakeDwf()
    with opened(fake) as device:
        sent = len(fake.applied)
        device.stop_scan_drive()
    assert fake.applied[sent:] == STOP_SCAN_DRIVE


def test_cli_set_starts_the_output(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeDwf()
    argv = ["set", "sine", "--channel", "2", "--load", "inf", "--frequency", "1k"]
    assert cli(monkeypatch, fake, *argv, "--amplitude", "2") == 0
    sent = dict(fake.applied)
    assert sent["FDwfAnalogOutNodeFrequencySet"] == (1, 1, 0, 1e3)
    assert fake.applied[-1] == ("FDwfAnalogOutConfigure", (1, 1, 1))
    assert fake.calls[-1] == "FDwfDeviceClose"


def test_cli_set_refused_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeDwf()
    with pytest.raises(ValueError, match="only VPP"):
        cli(
            monkeypatch, fake, "set", "sine", "--load", "50", "--frequency", "1k",
            "--amplitude", "0", "--unit", "dbm",
        )  # fmt: skip
    assert "FDwfAnalogOutConfigure" not in fake.calls


def test_cli_output_on_is_refused_with_nothing_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeDwf()
    with pytest.raises(
        ValueError, match="W1: the library has no waveform from a run before"
    ):
        cli(monkeypatch, fake, "output", "on")
    assert "FDwfAnalogOutConfigure" not in fake.calls


def test_cli_output_off_stops_it(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeDwf()
    assert cli(monkeypatch, fake, "output", "off", "--channel", "2") == 0
    assert fake.applied[-1] == ("FDwfAnalogOutConfigure", (1, 1, 0))


def test_cli_help_says_set_turns_the_output_on(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        analog_discovery_3.main(["--help"])
    assert function_generator_cli.SET_STARTS_HELP in capsys.readouterr().out
