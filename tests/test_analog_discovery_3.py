import dataclasses
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fake_dwf import (
    DISCOVERY2,
    FUNC_RAMP_DOWN,
    ON_CLOSE_STOP,
    PARAM_ON_CLOSE,
    FakeDevice,
    FakeDwf,
)

from ee_instruments import analog_discovery_3
from ee_instruments.analog_discovery_3 import (
    Acquisition,
    AnalogDiscovery3,
    ChannelSetup,
    EdgeTrigger,
    Listed,
    Slope,
    Supply,
    chosen,
    connect,
    listed,
)
from ee_instruments.dwf import Dwf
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


def opened(fake: FakeDwf) -> AnalogDiscovery3:
    return connect(serial=None, dwf=Dwf(fake))


def test_open_turns_auto_configure_off_and_stops_the_outputs_on_close() -> None:
    fake = FakeDwf()
    opened(fake).close()
    assert fake.applied[:2] == [
        ("FDwfDeviceAutoConfigureSet", (1, 0)),
        ("FDwfDeviceParamSet", (1, PARAM_ON_CLOSE, ON_CLOSE_STOP)),
    ]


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
    assert fake.applied[2:] == [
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
        ("FDwfAnalogOutNodeEnableSet", (1, 1, 0, 1)),
        ("FDwfAnalogOutNodeFunctionSet", (1, 1, 0, 1)),
        ("FDwfAnalogOutNodeFrequencySet", (1, 1, 0, 1e3)),
        ("FDwfAnalogOutNodeAmplitudeSet", (1, 1, 0, 1.0)),
        ("FDwfAnalogOutNodeOffsetSet", (1, 1, 0, 0.5)),
        ("FDwfAnalogOutNodeSymmetrySet", (1, 1, 0, 50.0)),
        ("FDwfAnalogOutConfigure", (1, 1, 3)),
    ]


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
        wavegen.set_output(True)
        wavegen.set_output(False)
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
