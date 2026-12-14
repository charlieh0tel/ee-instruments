"""Tests for labjack_t7 and labjack_t7_modbus, against a fake T7."""

import struct
from collections.abc import Iterator
from pathlib import Path

import pytest
from fake_labjack_t7 import (
    AIN0,
    AIN_NEGATIVE_CH,
    AIN_RANGE,
    AIN_RESOLUTION_INDEX,
    AIN_SETTLING_US,
    INTERNAL_FLASH_READ,
    INTERNAL_FLASH_READ_POINTER,
    SERIAL,
    FakeDiscovery,
    FakeT7,
    float_words,
)
from fake_modbus import LOOPBACK

from ee_instruments import labjack_t7, labjack_t7_modbus
from ee_instruments.labjack_t7 import (
    AinCalibration,
    AinConfig,
    AinRange,
    Calibration,
    LabJackT7,
    WrongDevice,
    connect,
    main,
)
from ee_instruments.labjack_t7_modbus import ModbusBackend, discover, discovered_serial
from ee_instruments.labjack_t7_registers import DeviceError

# AIN_RANGE_INVALID, and a short wait for discovery, s.
AIN_RANGE_INVALID = 2370
DISCOVERY_WAIT_S = 0.3


@pytest.fixture
def fake() -> Iterator[FakeT7]:
    with FakeT7() as server:
        yield server


def opened(fake: FakeT7) -> LabJackT7:
    return LabJackT7(ModbusBackend(LOOPBACK, port=fake.port))


@pytest.fixture
def t7(fake: FakeT7) -> Iterator[LabJackT7]:
    with opened(fake) as device:
        yield device


@pytest.fixture
def on_fake(fake: FakeT7, monkeypatch: pytest.MonkeyPatch) -> FakeT7:
    """The command's backend opens the fake, whatever the host."""

    def backend(host: str, *, timeout_s: float) -> ModbusBackend:
        return ModbusBackend(LOOPBACK, port=fake.port, timeout_s=timeout_s)

    monkeypatch.setattr(labjack_t7, "ModbusBackend", backend)
    return fake


def test_identify_reads_a_t7_pro(t7: LabJackT7) -> None:
    identity = t7.identify()
    assert (identity.serial, identity.pro) == (SERIAL, True)
    assert (
        t7.identity()
        == "LabJack T7-Pro, serial 470035215, firmware 1.0299, hardware 1.35"
    )


def test_identify_reads_a_t7_without_the_high_resolution_adc() -> None:
    with FakeT7(pro=False) as fake, opened(fake) as t7:
        assert t7.identity().startswith("LabJack T7, ")


def test_registers_are_read_and_written_by_name(fake: FakeT7, t7: LabJackT7) -> None:
    assert t7.read_register("TEST") == 0x00112233
    t7.write_register("AIN2_RANGE", 0.1)
    assert fake.writes == [(AIN_RANGE + 4, float_words(0.1))]


def test_a_read_only_register_is_not_written(fake: FakeT7, t7: LabJackT7) -> None:
    with pytest.raises(ValueError, match="read-only"):
        t7.write_register("SERIAL_NUMBER", 1)
    assert fake.writes == []


def test_a_modbus_exception_reads_and_names_the_device_error(
    fake: FakeT7, t7: LabJackT7
) -> None:
    fake.faults.exceptions[AIN_RANGE] = 3
    fake.error_code = AIN_RANGE_INVALID
    with pytest.raises(DeviceError) as raised:
        t7.write_register("AIN0_RANGE", 5)
    assert raised.value.code == AIN_RANGE_INVALID
    assert str(raised.value) == (
        f"{LOOPBACK}: AIN0_RANGE: Modbus exception 3 (illegal data value),"
        " device error 2370 (AIN_RANGE_INVALID)"
    )


def test_configure_ain_writes_each_setting_once_and_reads_nothing_back(
    fake: FakeT7, t7: LabJackT7
) -> None:
    t7.identify()
    reads = len(fake.requests)
    t7.configure_ain(
        AinConfig(
            channel=2,
            range=AinRange.V0_01,
            resolution_index=12,
            negative_channel=3,
            settling_us=500,
        )
    )
    assert fake.writes == [
        (AIN_NEGATIVE_CH + 2, (3,)),
        (AIN_RANGE + 4, float_words(0.01)),
        (AIN_RESOLUTION_INDEX + 2, (12,)),
        (AIN_SETTLING_US + 4, float_words(500)),
    ]
    assert len(fake.requests) == reads + len(fake.writes)


def test_configure_ain_writes_only_the_settings_given(
    fake: FakeT7, t7: LabJackT7
) -> None:
    t7.configure_ain(AinConfig(channel=13, range=AinRange.V1))
    t7.configure_ain(AinConfig(channel=13, settling_us=0))
    t7.configure_ain(AinConfig(channel=13, negative_channel=199, resolution_index=0))
    assert fake.writes == [
        (AIN_RANGE + 26, float_words(1)),
        (AIN_SETTLING_US + 26, float_words(0)),
        (AIN_NEGATIVE_CH + 13, (199,)),
        (AIN_RESOLUTION_INDEX + 13, (0,)),
    ]


def test_configure_ain_with_nothing_given_writes_nothing(
    fake: FakeT7, t7: LabJackT7
) -> None:
    t7.configure_ain(AinConfig(channel=13))
    assert fake.writes == []
    assert fake.requests == []


@pytest.mark.parametrize(
    ("config", "message"),
    [
        (AinConfig(channel=1, negative_channel=2), "negative channel 2"),
        (AinConfig(channel=0, negative_channel=2), "negative channel 2"),
        (AinConfig(channel=14, negative_channel=15), "negative channel 15"),
        (AinConfig(channel=0, resolution_index=13), "resolution index 13"),
        (AinConfig(channel=0, resolution_index=-1), "resolution index -1"),
        (AinConfig(channel=0, settling_us=50001), "settling 50001"),
        (AinConfig(channel=0, settling_us=-1), "settling -1"),
        (AinConfig(channel=255), "AIN255"),
    ],
)
def test_configure_ain_refuses_what_the_device_would_before_writing(
    fake: FakeT7, t7: LabJackT7, config: AinConfig, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        t7.configure_ain(config)
    assert fake.writes == []


def test_differential_pairs_are_even_channels_below_13_with_the_next(
    fake: FakeT7, t7: LabJackT7
) -> None:
    for channel in range(0, 13, 2):
        t7.configure_ain(AinConfig(channel=channel, negative_channel=channel + 1))
    assert [
        w for w in fake.writes if AIN_NEGATIVE_CH <= w[0] < AIN_RESOLUTION_INDEX
    ] == [(AIN_NEGATIVE_CH + channel, (channel + 1,)) for channel in range(0, 13, 2)]


def test_the_pro_resolution_indexes_are_refused_on_a_t7() -> None:
    with FakeT7(pro=False) as fake, opened(fake) as t7:
        t7.configure_ain(AinConfig(channel=0, resolution_index=8))
        with pytest.raises(ValueError, match="T7-Pro's only"):
            t7.configure_ain(AinConfig(channel=0, resolution_index=9))


def test_read_ain_reads_the_channels_volts(fake: FakeT7, t7: LabJackT7) -> None:
    fake.set_words(AIN0 + 6, float_words(1.25))
    assert t7.read_ain(3) == 1.25
    assert struct.unpack_from(">BHH", fake.requests[-1], 7) == (3, AIN0 + 6, 2)


def test_the_timeout_covers_the_slowest_reading() -> None:
    assert labjack_t7.TIMEOUT_S > labjack_t7.HIGHEST_RESOLUTION_SAMPLE_S + 0.05


def test_connect_by_host_and_serial_checks_the_serial(on_fake: FakeT7) -> None:
    with connect(host="t7", serial=SERIAL) as t7:
        assert t7.identify().serial == SERIAL
    with pytest.raises(WrongDevice, match=f"serial {SERIAL}, not 1"):
        connect(host="t7", serial=1)


def test_connect_needs_a_host_or_a_serial() -> None:
    with pytest.raises(ValueError, match="host or a serial"):
        connect(host=None, serial=None)


def test_discovery_finds_the_serial_and_drops_what_is_not_an_answer(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with FakeDiscovery(junk=1) as responder:
        assert discover(SERIAL, address=(LOOPBACK, responder.port)) == LOOPBACK
    assert responder.requests == [bytes.fromhex("4c4a 0000 0006 01 03 ea7c 0002")]
    assert "dropped a datagram" in caplog.text


def test_discovery_times_out_without_the_serial() -> None:
    with FakeDiscovery(serial=1) as responder, pytest.raises(TimeoutError):
        discover(SERIAL, address=(LOOPBACK, responder.port), timeout_s=DISCOVERY_WAIT_S)


@pytest.mark.parametrize(
    ("data", "serial"),
    [
        ("4c4a 0000 0007 01 03 04 1c04 2b0f", SERIAL),
        ("4c4b 0000 0007 01 03 04 1c04 2b0f", None),
        ("4c4a 0000 0003 01 83 02", None),
        ("4c4a 0000 0005 01 03 02 1c04", None),
        ("6a75 6e6b", None),
    ],
)
def test_a_discovery_answer_is_parsed(data: str, serial: int | None) -> None:
    assert discovered_serial(bytes.fromhex(data)) == serial


def test_the_command_needs_a_host_or_a_serial(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        main(["identify"])
    assert "give --host, --serial or both" in capsys.readouterr().err


def test_the_commands_verbs(
    on_fake: FakeT7, capsys: pytest.CaptureFixture[str]
) -> None:
    on_fake.set_words(AIN0 + 2, float_words(-0.5))
    assert main(["--host", "t7", "--serial", str(SERIAL), "identify"]) == 0
    assert main(["--host", "t7", "read-register", "TEST", "FIRMWARE_VERSION"]) == 0
    assert main(["--host", "t7", "read-ain", "1"]) == 0
    assert capsys.readouterr().out == (
        "LabJack T7-Pro, serial 470035215, firmware 1.0299, hardware 1.35\n"
        "TEST 1122867 (0x00112233)\nFIRMWARE_VERSION 1.0299\nAIN1 -0.5\n"
    )
    assert main(["--host", "t7", "write-register", "AIN0_NEGATIVE_CH", "0xc7"]) == 0
    assert main(["--host", "t7", "configure-ain", "4", "--range", "0.1"]) == 0
    assert main(["--host", "t7", "configure-ain", "4"]) == 0
    assert on_fake.writes == [
        (AIN_NEGATIVE_CH, (199,)),
        (AIN_RANGE + 8, float_words(0.1)),
    ]


def test_the_command_finds_a_t7_by_serial(
    on_fake: FakeT7, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hosts: list[int] = []

    def found(serial: int) -> str:
        hosts.append(serial)
        return LOOPBACK

    monkeypatch.setattr(labjack_t7, "discover", found)
    assert main(["--serial", str(SERIAL), "identify"]) == 0
    assert hosts == [SERIAL]
    assert "serial 470035215" in capsys.readouterr().out


def test_the_discovery_port_is_labjacks() -> None:
    assert labjack_t7_modbus.DISCOVERY_PORT == 52362


# The calibration block read from a T7-Pro, serial 470035215.
CALIBRATION_HEX = (
    "39a5be9db9a5b8334702f3a0c1298a7e38048ffcb8048c0f4702f2dabf8799ba"
    "365415d4b6540d944702ed5dbdd8e70534a9cd35b4a9847d4702adc2bc2d10ad"
    "39a5bdd9b9a5b6314702f44fc129895438048fb3b8048a804702f392bf8798e0"
    "36541546b6540a394702eeacbdd8e5c134a9bec1b4a986d04702b02ebc2d1641"
    "464cd1024181114b464c976bc2914306c2b9333343e9cccd37283aa8395009e3"
    "33212aa5"
)
CALIBRATION_ADDRESS = 0x3C4000


@pytest.fixture
def calibrated(fake: FakeT7) -> FakeT7:
    data = bytes.fromhex(CALIBRATION_HEX)
    fake.flash.update({CALIBRATION_ADDRESS + n: byte for n, byte in enumerate(data)})
    return fake


def test_the_calibration_is_read_in_chunks_each_after_setting_the_pointer(
    calibrated: FakeT7, t7: LabJackT7
) -> None:
    calibration = t7.calibration()
    pointers = [
        CALIBRATION_ADDRESS + at for at in range(0, 164, labjack_t7.FLASH_CHUNK_BYTES)
    ]
    assert calibrated.writes == [
        (INTERNAL_FLASH_READ_POINTER, (pointer >> 16, pointer & 0xFFFF))
        for pointer in pointers
    ]
    assert [
        struct.unpack_from(">BHH", request, 7)
        for request in calibrated.requests
        if struct.unpack_from(">B", request, 7)[0] == 3
    ] == [(3, INTERNAL_FLASH_READ, 26)] * 3 + [(3, INTERNAL_FLASH_READ, 4)]
    ten_volts = calibration.high_speed[0]
    assert ten_volts.center == 33523.625
    assert calibration.high_resolution[3].center == pytest.approx(33456.18)
    assert calibration.dac[1].offset == pytest.approx(-72.63091)
    assert calibration.i_bias == pytest.approx(3.752452e-08)


def test_a_raw_reading_converts_by_the_slope_on_its_side_of_center() -> None:
    ain = AinCalibration(p_slope=2.0, n_slope=-3.0, center=100.0, offset=-300.0)
    assert ain.volts(100) == 0
    assert ain.volts(110) == 20
    assert ain.volts(90) == -30
    assert ain.volts(0) == ain.offset


def test_the_calibration_prints_a_line_a_set(calibrated: FakeT7, t7: LabJackT7) -> None:
    lines = t7.calibration().lines()
    assert lines[0] == (
        "high speed +-10 V: PSlope 0.0003161327 NSlope -0.0003160849"
        " Center 33523.62 Offset -10.59631"
    )
    assert lines[7].startswith("high resolution +-0.01 V: ")
    assert lines[8:] == [
        "DAC0: Slope 13108.25 Offset 16.13344",
        "DAC1: Slope 13093.85 Offset -72.63091",
        "Temp_Slope -92.6",
        "Temp_Offset 467.6",
        "ISource_10u 1.002724e-05",
        "ISource_200u 0.0001984011",
        "I_Bias 3.752452e-08",
    ]


def test_a_calibration_block_of_another_size_is_refused() -> None:
    with pytest.raises(ValueError, match="163 bytes"):
        Calibration.from_bytes(bytes(163))


def test_flash_is_read_in_whole_values_only(t7: LabJackT7) -> None:
    with pytest.raises(ValueError, match="whole"):
        t7.read_flash(address=CALIBRATION_ADDRESS + 2, size=4)
    with pytest.raises(ValueError, match="whole"):
        t7.read_flash(address=CALIBRATION_ADDRESS, size=6)


def test_dump_calibration_writes_the_block_to_a_new_file(
    calibrated: FakeT7,
    on_fake: FakeT7,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    file = tmp_path / "calibration.bin"
    assert main(["--host", "t7", "dump-calibration", str(file)]) == 0
    assert file.read_bytes() == bytes.fromhex(CALIBRATION_HEX)
    assert "calibration of 164 bytes" in capsys.readouterr().out
    with pytest.raises(FileExistsError):
        main(["--host", "t7", "dump-calibration", str(file)])


def test_the_calibration_verb(
    calibrated: FakeT7, on_fake: FakeT7, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--host", "t7", "calibration"]) == 0
    assert capsys.readouterr().out.startswith("high speed +-10 V: PSlope")
