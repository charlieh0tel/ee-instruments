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
    CALIBRATION_ADDRESS,
    CALIBRATION_HEX,
    INTERNAL_FLASH_READ,
    INTERNAL_FLASH_READ_POINTER,
    SERIAL,
    FakeDiscovery,
    FakeT7,
    float_words,
    stream_packet,
    uint32_words,
)
from fake_modbus import LOOPBACK

from ee_instruments import config, labjack_t7, labjack_t7_modbus
from ee_instruments.config import Config, ConfigError
from ee_instruments.labjack_t7 import (
    SINGLE_ENDED,
    AinCalibration,
    AinConfig,
    AinRange,
    AlignedScan,
    Calibration,
    LabJackT7,
    Scan,
    Stream,
    StreamConfig,
    WrongDevice,
    aligned,
    connect,
    from_settings,
    main,
    sample_offsets_us,
)
from ee_instruments.labjack_t7_modbus import ModbusBackend, discover, discovered_serial
from ee_instruments.labjack_t7_registers import DeviceError
from ee_instruments.labjack_t7_stream import (
    AUTO_RECOVERY_END,
    BURST_COMPLETE,
    SEPARATOR,
    Packet,
    ScanOverlap,
    SkippedScans,
)

# AIN_RANGE_INVALID, and a short wait for discovery, s.
AIN_RANGE_INVALID = 2370
DISCOVERY_WAIT_S = 0.3


@pytest.fixture
def fake() -> Iterator[FakeT7]:
    with FakeT7() as server:
        yield server


def opened(fake: FakeT7) -> LabJackT7:
    return LabJackT7(
        ModbusBackend(LOOPBACK, port=fake.port, stream_port=fake.stream_port)
    )


@pytest.fixture
def t7(fake: FakeT7) -> Iterator[LabJackT7]:
    with opened(fake) as device:
        yield device


@pytest.fixture
def on_fake(fake: FakeT7, monkeypatch: pytest.MonkeyPatch) -> FakeT7:
    """The command's backend opens the fake, whatever the host."""

    def backend(host: str, *, timeout_s: float) -> ModbusBackend:
        return ModbusBackend(
            LOOPBACK, port=fake.port, stream_port=fake.stream_port, timeout_s=timeout_s
        )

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


# DAC0's address; DAC1's is 2 more.
DAC0 = 1000


@pytest.mark.parametrize(("dac", "volts"), [(0, 0.0), (1, 5.0), (0, 2.5)])
def test_write_dac_writes_volts(
    fake: FakeT7, t7: LabJackT7, dac: int, volts: float
) -> None:
    t7.write_dac(dac=dac, volts=volts)
    assert fake.writes == [(DAC0 + 2 * dac, float_words(volts))]


@pytest.mark.parametrize(
    ("dac", "volts", "message"),
    [(2, 1.0, "DAC 2"), (-1, 1.0, "DAC -1"), (0, 5.01, "5.01"), (1, -0.1, "-0.1")],
)
def test_write_dac_refuses_what_is_out_of_range(
    fake: FakeT7, t7: LabJackT7, dac: int, volts: float, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        t7.write_dac(dac=dac, volts=volts)
    assert fake.writes == []


def test_a_dac_is_set_while_a_stream_runs(calibrated: FakeT7, t7: LabJackT7) -> None:
    calibrated.stream_packets = [stream_packet(0, [1]), stream_packet(1, [2])]
    with t7.start_stream(StreamConfig(channels=(0,), scan_rate_hz=10)) as stream:
        assert [scan.number for scan in stream.read()] == [0]
        t7.write_dac(dac=1, volts=1.5)
        assert [scan.number for scan in stream.read()] == [1]
    assert (DAC0 + 2, float_words(1.5)) in calibrated.writes


def test_write_dac_verb(on_fake: FakeT7) -> None:
    assert main(["--host", "t7", "write-dac", "1", "3.3"]) == 0
    assert on_fake.writes == [(DAC0 + 2, float_words(3.3))]


def test_status_verb(on_fake: FakeT7, capsys: pytest.CaptureFixture[str]) -> None:
    on_fake.set_words(DAC0 + 2, float_words(3.3))
    assert main(["--host", "t7", "status"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "stream: stopped",
        "DAC0: 0 V",
        "DAC1: 3.3 V",
    ]
    assert on_fake.writes == []


def test_status_verb_says_a_stream_runs(
    on_fake: FakeT7, capsys: pytest.CaptureFixture[str]
) -> None:
    on_fake.set_words(STREAM_ENABLE, uint32_words(1))
    assert main(["--host", "t7", "status"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "stream: running"


# FIO0's address; FIO1's is 1 more.
FIO0 = 2000


@pytest.mark.parametrize(("line", "high"), [(0, True), (0, False), (7, True)])
def test_write_fio_writes_the_level(
    fake: FakeT7, t7: LabJackT7, line: int, high: bool
) -> None:
    t7.write_fio(line=line, high=high)
    assert fake.writes == [(FIO0 + line, (int(high),))]


@pytest.mark.parametrize("line", [8, -1])
def test_write_fio_refuses_another_line(fake: FakeT7, t7: LabJackT7, line: int) -> None:
    with pytest.raises(ValueError, match=f"FIO {line}"):
        t7.write_fio(line=line, high=True)
    assert fake.writes == []


@pytest.mark.parametrize(("level", "word"), [("high", 1), ("low", 0)])
def test_write_fio_verb(on_fake: FakeT7, level: str, word: int) -> None:
    assert main(["--host", "t7", "write-fio", "0", level]) == 0
    assert on_fake.writes == [(FIO0, (word,))]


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


@pytest.fixture
def hosts(fake: FakeT7, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The hosts the command's backend is opened at, each opening the fake."""
    opened_at: list[str] = []

    def recorded(host: str, *, timeout_s: float) -> ModbusBackend:
        opened_at.append(host)
        return ModbusBackend(
            LOOPBACK, port=fake.port, stream_port=fake.stream_port, timeout_s=timeout_s
        )

    monkeypatch.setattr(labjack_t7, "ModbusBackend", recorded)
    return opened_at


@pytest.fixture
def discovered(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The serial numbers discovery is asked for, each found at the fake's
    host."""
    serials: list[int] = []

    def found(serial: int) -> str:
        serials.append(serial)
        return LOOPBACK

    monkeypatch.setattr(labjack_t7, "discover", found)
    return serials


def t7_settings(tmp_path: Path, table: str) -> Path:
    path = tmp_path / "instruments.toml"
    path.write_text(f"[{labjack_t7.CONFIG_SECTION}]\n{table}")
    return path


def test_from_settings_opens_the_host_of_the_settings(
    hosts: list[str], tmp_path: Path
) -> None:
    path = t7_settings(tmp_path, f'host = "t7.example"\nserial = {SERIAL}\n')
    with from_settings(settings=Config.load(path)) as t7:
        assert t7.identify().serial == SERIAL
    assert hosts == ["t7.example"]


def test_from_settings_checks_the_serial_of_the_settings(
    hosts: list[str], tmp_path: Path
) -> None:
    path = t7_settings(tmp_path, 'host = "t7.example"\nserial = 1\n')
    with pytest.raises(WrongDevice, match=f"serial {SERIAL}, not 1"):
        from_settings(settings=Config.load(path))


def test_from_settings_finds_the_serial_of_the_settings(
    hosts: list[str], discovered: list[int], tmp_path: Path
) -> None:
    path = t7_settings(tmp_path, f"serial = {SERIAL}\n")
    with from_settings(settings=Config.load(path)):
        pass
    assert (discovered, hosts) == ([SERIAL], [LOOPBACK])


def test_from_settings_reads_the_default_file(
    hosts: list[str], xdg_config_home: Path
) -> None:
    (xdg_config_home / config.DIRECTORY).mkdir()
    path = xdg_config_home / config.DIRECTORY / config.FILE_NAME
    path.write_text(f'[{labjack_t7.CONFIG_SECTION}]\nhost = "t7.example"\n')
    with from_settings():
        pass
    assert hosts == ["t7.example"]


def test_a_host_given_replaces_the_settings_address(
    hosts: list[str], tmp_path: Path
) -> None:
    path = t7_settings(tmp_path, 'host = "t7.example"\nserial = 1\n')
    with from_settings(settings=Config.load(path), host="t7") as t7:
        assert t7.identify().serial == SERIAL
    assert hosts == ["t7"]


def test_a_serial_given_replaces_the_settings_address(
    hosts: list[str], discovered: list[int], tmp_path: Path
) -> None:
    path = t7_settings(tmp_path, 'host = "t7.example"\n')
    with from_settings(settings=Config.load(path), serial=SERIAL):
        pass
    assert (discovered, hosts) == ([SERIAL], [LOOPBACK])


def test_an_address_given_reads_no_settings(hosts: list[str]) -> None:
    with from_settings(host="t7"):
        pass
    assert hosts == ["t7"]


def test_from_settings_without_an_address_is_refused(
    hosts: list[str], tmp_path: Path
) -> None:
    path = t7_settings(tmp_path, "")
    with pytest.raises(ConfigError) as raised:
        from_settings(settings=Config.load(path))
    assert str(raised.value) == f"no [labjack_t7] host or serial in {path}"
    with pytest.raises(ConfigError) as raised:
        from_settings(settings=Config.load())
    assert str(raised.value) == (
        f"no [labjack_t7] host or serial: {config.default_path()} does not exist"
    )
    assert hosts == []


def test_from_settings_refuses_a_serial_not_an_integer(tmp_path: Path) -> None:
    path = t7_settings(tmp_path, 'serial = "470035215"\n')
    with pytest.raises(ConfigError, match="serial is not a whole number"):
        from_settings(settings=Config.load(path))


def test_the_example_settings_have_a_host_and_a_serial(site_settings: Config) -> None:
    section = labjack_t7.CONFIG_SECTION
    assert site_settings.optional_string(section, config.HOST) == "t7.example"
    assert isinstance(site_settings.optional_whole(section, config.SERIAL), int)


def test_the_command_opens_the_settings_address(
    hosts: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = t7_settings(tmp_path, f'host = "t7.example"\nserial = {SERIAL}\n')
    assert main(["--config", str(path), "identify"]) == 0
    assert hosts == ["t7.example"]
    assert "serial 470035215" in capsys.readouterr().out


def test_the_command_needs_a_host_a_serial_or_the_settings(
    hosts: list[str],
) -> None:
    with pytest.raises(ConfigError, match=r"^no \[labjack_t7\] host or serial: "):
        main(["identify"])
    assert hosts == []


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
    on_fake: FakeT7, discovered: list[int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--serial", str(SERIAL), "identify"]) == 0
    assert discovered == [SERIAL]
    assert "serial 470035215" in capsys.readouterr().out


def test_the_discovery_port_is_labjacks() -> None:
    assert labjack_t7_modbus.DISCOVERY_PORT == 52362


@pytest.fixture
def calibrated(fake: FakeT7) -> FakeT7:
    fake.calibrate()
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


# Stream registers' addresses, as the datasheet has them.
STREAM_SCANRATE_HZ = 4002
STREAM_NUM_ADDRESSES = 4004
STREAM_SAMPLES_PER_PACKET = 4006
STREAM_SETTLING_US = 4008
STREAM_RESOLUTION_INDEX = 4010
STREAM_CLOCK_SOURCE = 4014
STREAM_AUTO_TARGET = 4016
STREAM_DATATYPE = 4018
STREAM_NUM_SCANS = 4020
STREAM_AUTORECOVER_DISABLE = 4028
STREAM_SCANLIST_ADDRESS = 4100
STREAM_ENABLE = 4990
# The calibration's +-10 V high speed Center and slopes, as read.
CENTER = 33523.625


def stream_writes(fake: FakeT7) -> list[tuple[int, tuple[int, ...]]]:
    """The writes other than the flash pointer's."""
    return [each for each in fake.writes if each[0] != INTERNAL_FLASH_READ_POINTER]


def test_a_stream_starts_with_its_settings_and_enable_last(
    calibrated: FakeT7, t7: LabJackT7
) -> None:
    with t7.start_stream(StreamConfig(channels=(0, 15), scan_rate_hz=1000)):
        assert stream_writes(calibrated) == [
            (STREAM_SCANRATE_HZ, float_words(1000)),
            (STREAM_NUM_ADDRESSES, (0, 2)),
            (STREAM_SAMPLES_PER_PACKET, (0, 200)),
            (STREAM_SETTLING_US, float_words(0)),
            (STREAM_RESOLUTION_INDEX, (0, 0)),
            (STREAM_CLOCK_SOURCE, (0, 0)),
            (STREAM_AUTO_TARGET, (0, 1)),
            (STREAM_DATATYPE, (0, 0)),
            (STREAM_NUM_SCANS, (0, 0)),
            (STREAM_AUTORECOVER_DISABLE, (0, 0)),
            (STREAM_SCANLIST_ADDRESS, (0, 0)),
            (STREAM_SCANLIST_ADDRESS + 2, (0, 30)),
            (STREAM_ENABLE, (0, 1)),
        ]
        assert calibrated.stream_connection is not None
    assert stream_writes(calibrated)[-1] == (STREAM_ENABLE, (0, 0))


def test_a_stream_reads_nothing_back(calibrated: FakeT7, t7: LabJackT7) -> None:
    with t7.start_stream(StreamConfig(channels=(0,), scan_rate_hz=100)):
        reads = [
            struct.unpack_from(">H", request, 8)[0]
            for request in calibrated.requests
            if request[7] == 3
        ]
    assert set(reads) == {
        STREAM_ENABLE,
        AIN_RANGE,
        AIN_NEGATIVE_CH,
        INTERNAL_FLASH_READ,
    }


def test_a_stream_left_running_is_stopped_and_logged(
    calibrated: FakeT7, t7: LabJackT7, caplog: pytest.LogCaptureFixture
) -> None:
    calibrated.set_words(STREAM_ENABLE, (0, 1))
    with t7.start_stream(StreamConfig(channels=(0,), scan_rate_hz=100)):
        assert stream_writes(calibrated)[0] == (STREAM_ENABLE, (0, 0))
    assert "one was running; stopped" in caplog.text


def test_scans_are_read_in_volts_by_each_channels_range(
    calibrated: FakeT7, t7: LabJackT7
) -> None:
    calibrated.set_words(AIN_RANGE + 2, float_words(1.0))
    calibrated.stream_packets = [
        stream_packet(0, [33524, 33523]),
        stream_packet(1, [40000, 30000, 33524]),
    ]
    with t7.start_stream(StreamConfig(channels=(0, 1), scan_rate_hz=100)) as stream:
        (first,) = stream.read()
        (second,) = stream.read()
    calibration = Calibration.from_bytes(bytes.fromhex(CALIBRATION_HEX))
    ten, one = calibration.high_speed[0], calibration.high_speed[1]
    assert first == Scan(0, (ten.volts(33524), one.volts(33523)))
    assert second == Scan(1, (ten.volts(40000), one.volts(30000)))
    assert first.volts[0] == pytest.approx((33524 - CENTER) * ten.p_slope)


def test_skipped_scans_are_raised_and_the_stream_reads_on_in_step(
    calibrated: FakeT7, t7: LabJackT7
) -> None:
    calibrated.stream_packets = [
        stream_packet(0, [1, 2]),
        stream_packet(1, [3, SEPARATOR, 5], status=AUTO_RECOVERY_END, additional=10),
    ]
    with t7.start_stream(StreamConfig(channels=(0,), scan_rate_hz=100)) as stream:
        assert [scan.number for scan in stream.read()] == [0, 1]
        assert [scan.number for scan in stream.read()] == [2]
        with pytest.raises(SkippedScans) as raised:
            stream.read()
        assert raised.value.count == 10
        assert [scan.number for scan in stream.read()] == [13]


def test_a_stream_that_ends_reads_no_more(calibrated: FakeT7, t7: LabJackT7) -> None:
    calibrated.stream_packets = [stream_packet(0, [1, 2], status=2944, additional=1)]
    with t7.start_stream(StreamConfig(channels=(0,), scan_rate_hz=100)) as stream:
        assert [scan.number for scan in stream.read()] == [0]
        assert stream.read() == []


def test_a_stream_that_sends_nothing_times_out_stopped(
    calibrated: FakeT7, t7: LabJackT7
) -> None:
    with t7.start_stream(StreamConfig(channels=(0,), scan_rate_hz=1000)) as stream:
        with pytest.raises(TimeoutError, match="stream: no reply in 1.1 s"):
            stream.read()
        assert not stream.running
        assert not calibrated.streaming
        assert stream_writes(calibrated)[-1] == (STREAM_ENABLE, (0, 0))
    assert stream_writes(calibrated).count((STREAM_ENABLE, (0, 0))) == 1


@pytest.mark.parametrize("divisor", [None, 1])
def test_a_read_timeout_is_kept_on_either_clock(
    calibrated: FakeT7, t7: LabJackT7, divisor: int | None
) -> None:
    config = StreamConfig(
        channels=(0,), scan_rate_hz=1000, clock_divisor=divisor, read_timeout_s=0.2
    )
    with t7.start_stream(config) as stream:
        with pytest.raises(TimeoutError, match="no reply in 0.2 s"):
            stream.read()
        assert not calibrated.streaming


def test_a_read_timeout_lets_packets_that_come_be_read(
    calibrated: FakeT7, t7: LabJackT7
) -> None:
    calibrated.stream_packets = [stream_packet(0, [1, 2])]
    config = StreamConfig(
        channels=(0,), scan_rate_hz=1, clock_divisor=1, read_timeout_s=0.2
    )
    with t7.start_stream(config) as stream:
        assert [scan.number for scan in stream.read()] == [0, 1]
        assert calibrated.streaming


@pytest.mark.parametrize("timeout", [0.0, -1.0])
def test_a_read_timeout_not_above_0_is_refused(
    calibrated: FakeT7, t7: LabJackT7, timeout: float
) -> None:
    config = StreamConfig(channels=(0,), scan_rate_hz=1, read_timeout_s=timeout)
    with pytest.raises(ValueError, match="read timeout"):
        t7.start_stream(config)
    assert calibrated.writes == []


@pytest.mark.parametrize(
    ("config", "message"),
    [
        (StreamConfig(channels=(), scan_rate_hz=1), "scan list 0"),
        (StreamConfig(channels=(0,) * 129, scan_rate_hz=1), "scan list 129"),
        (StreamConfig(channels=(255,), scan_rate_hz=1), "AIN255"),
        (StreamConfig(channels=(0,), scan_rate_hz=1, resolution_index=9), "index 9"),
        (StreamConfig(channels=(0,), scan_rate_hz=1, settling_us=4401), "4401"),
        (StreamConfig(channels=(0,), scan_rate_hz=0), "not above 0"),
        (
            StreamConfig(channels=(0,), scan_rate_hz=1, samples_per_packet=513),
            "samples per packet 513",
        ),
    ],
)
def test_a_stream_the_device_would_refuse_is_refused_before_setup(
    calibrated: FakeT7, t7: LabJackT7, config: StreamConfig, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        t7.start_stream(config)
    assert calibrated.writes == []


def test_a_scan_rate_is_left_to_the_device(calibrated: FakeT7, t7: LabJackT7) -> None:
    calibrated.set_words(AIN_RANGE + 2, float_words(1.0))
    with t7.start_stream(StreamConfig(channels=(0, 1, 2), scan_rate_hz=1220)):
        assert stream_writes(calibrated)[0] == (STREAM_SCANRATE_HZ, float_words(1220))


@pytest.mark.parametrize(
    ("channels", "index", "span", "limit"),
    [
        (1, 0, AinRange.V10, 100e3),
        (1, 8, AinRange.V0_01, 600),
        (3, 1, AinRange.V10, 25e3),
        (5, 1, AinRange.V10, 12.5e3),
        (16, 1, AinRange.V10, 6.25e3),
        (2, 4, AinRange.V1, 1.3e3),
    ],
)
def test_scan_rate_limits_follow_table_a_1_7(
    channels: int, index: int, span: AinRange, limit: float
) -> None:
    assert (
        LabJackT7.scan_rate_limit_hz(
            channels=channels, resolution_index=index, range=span
        )
        == limit
    )


def test_a_scan_rate_limit_the_table_has_as_not_supported() -> None:
    with pytest.raises(ValueError, match="2 channels at \\+-0.01 V.*not supported"):
        LabJackT7.scan_rate_limit_hz(
            channels=2, resolution_index=1, range=AinRange.V0_01
        )


@pytest.mark.parametrize(
    ("ranges", "index", "rate", "delay"),
    [
        ((AinRange.V10, AinRange.V10), 0, 1000, 15),
        ((AinRange.V10, AinRange.V10), 1, 30001, 8),
        ((AinRange.V10, AinRange.V10), 1, 30000, 15),
        ((AinRange.V10, AinRange.V1, AinRange.V0_1), 1, 100, 1040),
        ((AinRange.V1, AinRange.V10, AinRange.V1), 8, 100, 3415),
        ((AinRange.V0_1,) * 4, 2, 10, 2105),
        ((AinRange.V10,), 5, 10, 170),
    ],
)
def test_sample_offsets_step_by_the_highest_gains_delay(
    ranges: tuple[AinRange, ...], index: int, rate: float, delay: float
) -> None:
    assert sample_offsets_us(
        ranges=ranges, resolution_index=index, scan_rate_hz=rate
    ) == tuple(at * delay for at in range(len(ranges)))


@pytest.mark.parametrize(("span", "index"), [(AinRange.V0_1, 3), (AinRange.V0_01, 1)])
def test_sample_offsets_refuse_what_the_table_does_not_hold(
    span: AinRange, index: int
) -> None:
    with pytest.raises(ValueError, match="no interchannel delay"):
        sample_offsets_us(
            ranges=(AinRange.V10, span), resolution_index=index, scan_rate_hz=1
        )


def test_a_streams_sample_offsets_are_its_ranges(
    calibrated: FakeT7, t7: LabJackT7
) -> None:
    calibrated.set_words(AIN_RANGE + 2, float_words(0.1))
    with t7.start_stream(StreamConfig(channels=(0, 1, 2), scan_rate_hz=100)) as stream:
        assert stream.sample_offsets_us() == (0, 1040, 2080)
    config = StreamConfig(channels=(0,), scan_rate_hz=100, settling_us=5)
    with t7.start_stream(config) as stream, pytest.raises(ValueError, match="5"):
        stream.sample_offsets_us()


def test_a_packet_holds_a_tenth_of_a_second_unless_told() -> None:
    assert StreamConfig(channels=(0, 1), scan_rate_hz=1000).packet_samples == 200
    assert StreamConfig(channels=(0,), scan_rate_hz=1).packet_samples == 1
    assert StreamConfig(channels=(0,), scan_rate_hz=1e5).packet_samples == 512
    config = StreamConfig(channels=(0,), scan_rate_hz=1, samples_per_packet=7)
    assert config.packet_samples == 7


def test_stream_stop_says_whether_one_was_running(
    on_fake: FakeT7, capsys: pytest.CaptureFixture[str]
) -> None:
    on_fake.set_words(STREAM_ENABLE, (0, 1))
    assert main(["--host", "t7", "stream-stop"]) == 0
    assert main(["--host", "t7", "stream-stop"]) == 0
    assert capsys.readouterr().out == "stopped\nno stream was running\n"


@pytest.mark.parametrize("span", list(AinRange))
def test_a_range_reads_back_from_its_float32(span: AinRange) -> None:
    (held,) = struct.unpack(">f", struct.pack(">f", span.value))
    assert AinRange.read(held, channel=0) is span


def test_a_range_register_holding_no_range_is_refused() -> None:
    with pytest.raises(ValueError, match="AIN3_RANGE 5.0: not a range"):
        AinRange.read(5.0, channel=3)


STREAM_EXTERNAL_CLOCK_DIVISOR = 4022


def test_an_external_clock_is_set_on_cio3_with_its_divisor(
    calibrated: FakeT7, t7: LabJackT7
) -> None:
    config = StreamConfig(channels=(0,), scan_rate_hz=1000, clock_divisor=10)
    with t7.start_stream(config):
        writes = stream_writes(calibrated)
    assert (STREAM_CLOCK_SOURCE, (0, 2)) in writes
    assert (STREAM_EXTERNAL_CLOCK_DIVISOR, (0, 10)) in writes
    assert writes[-1] == (STREAM_ENABLE, (0, 1))


def test_an_internal_clock_writes_no_divisor(calibrated: FakeT7, t7: LabJackT7) -> None:
    with t7.start_stream(StreamConfig(channels=(0,), scan_rate_hz=1000)):
        addresses = [address for address, _ in stream_writes(calibrated)]
    assert STREAM_EXTERNAL_CLOCK_DIVISOR not in addresses


def test_a_divisor_below_1_is_refused_before_setup(
    calibrated: FakeT7, t7: LabJackT7
) -> None:
    with pytest.raises(ValueError, match="external clock divisor 0"):
        t7.start_stream(StreamConfig(channels=(0,), scan_rate_hz=1, clock_divisor=0))
    assert calibrated.writes == []


def test_an_external_clocks_packets_are_waited_for_without_limit(
    calibrated: FakeT7, t7: LabJackT7, monkeypatch: pytest.MonkeyPatch
) -> None:
    timeouts: list[float | None] = []
    read_packet = t7.backend.read_packet

    def recorded(*, timeout_s: float | None) -> Packet:
        timeouts.append(timeout_s)
        return read_packet(timeout_s=timeout_s)

    monkeypatch.setattr(t7.backend, "read_packet", recorded)
    calibrated.stream_packets = [stream_packet(0, [1])]
    config = StreamConfig(channels=(0,), scan_rate_hz=1000, clock_divisor=1)
    with t7.start_stream(config) as stream:
        stream.read()
    with t7.start_stream(StreamConfig(channels=(0,), scan_rate_hz=1000)) as stream:
        stream.read()
    assert timeouts == [None, pytest.approx(1.1)]


class Scripted:
    """A scan source that reads, in turn, the scans with these numbers or
    raises these errors, then none."""

    def __init__(self, reads: list[list[int] | Exception], *, volts: float) -> None:
        self.reads = reads
        self.volts = volts

    def read(self) -> list[Scan]:
        if not self.reads:
            return []
        next_read = self.reads.pop(0)
        if isinstance(next_read, Exception):
            raise next_read
        return [Scan(number, (self.volts,)) for number in next_read]


def test_aligned_joins_streams_by_scan_number() -> None:
    first = Scripted([[0, 1], [2]], volts=1.0)
    second = Scripted([[0], [1, 2, 3]], volts=2.0)
    assert list(aligned([first, second])) == [
        AlignedScan(number, ((1.0,), (2.0,))) for number in (0, 1, 2)
    ]


def test_aligned_drops_scans_another_stream_skipped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    first = Scripted([[0, 1], SkippedScans(3, 5), [5, 6]], volts=1.0)
    second = Scripted([[0, 1, 2, 3, 4, 5, 6]], volts=2.0)
    assert [scan.number for scan in aligned([first, second])] == [0, 1, 5, 6]
    assert "stream 0: stream: 3 scans skipped; the next is scan 5" in caplog.text
    assert "stream 1: 3 scans before scan 5 dropped" in caplog.text


def test_aligned_raises_what_is_not_skipped_scans() -> None:
    first = Scripted([[0], ScanOverlap("overlap")], volts=1.0)
    second = Scripted([[0, 1]], volts=2.0)
    joined = aligned([first, second])
    assert next(joined).number == 0
    with pytest.raises(ScanOverlap):
        next(joined)


def test_aligned_ends_when_a_stream_ends() -> None:
    assert list(aligned([Scripted([], volts=1.0), Scripted([[0]], volts=2.0)])) == []


# The +-10 V high speed calibration, as a stream's header shows it.
TEN_VOLT_CALIBRATION = (
    "PSlope 0.0003161327 NSlope -0.0003160849 Center 33523.62 Offset -10.59631"
)


def test_stream_writes_a_header_and_a_row_a_scan(
    on_fake: FakeT7, capsys: pytest.CaptureFixture[str]
) -> None:
    on_fake.calibrate()
    samples = [33524, 33523, 33524, 33523]
    on_fake.stream_packets = [
        stream_packet(0, samples, status=BURST_COMPLETE, additional=len(samples))
    ]
    assert main(["--host", "t7", "stream", "0", "15", "--rate", "1000"]) == 0
    calibration = Calibration.from_bytes(bytes.fromhex(CALIBRATION_HEX))
    ten = calibration.high_speed[0]
    up, down = ten.volts(33524), ten.volts(33523)
    assert capsys.readouterr().out.splitlines() == [
        "# device: LabJack T7-Pro, serial 470035215, firmware 1.0299, hardware 1.35",
        "# scan rate: 1000 Hz",
        "# clock: internal",
        "# resolution index: 0",
        "# settling: 0 us",
        "# samples per packet: 200",
        f"# AIN0: +-10 V, single-ended, high speed calibration {TEN_VOLT_CALIBRATION}",
        f"# AIN15: +-10 V, single-ended, high speed calibration {TEN_VOLT_CALIBRATION}",
        "scan,AIN0,AIN15",
        f"0,{up!r},{down!r}",
        f"1,{up!r},{down!r}",
    ]
    assert stream_writes(on_fake)[-1] == (STREAM_ENABLE, (0, 0))


def test_stream_writes_the_devices_scan_rate_and_the_one_asked(
    on_fake: FakeT7, capsys: pytest.CaptureFixture[str]
) -> None:
    on_fake.calibrate()
    on_fake.scan_rate_hz = 50251.0
    on_fake.stream_packets = [stream_packet(0, [1, 2], status=BURST_COMPLETE)]
    assert main(["--host", "t7", "stream", "0", "1", "--rate", "50001"]) == 0
    assert "# scan rate: 50251 Hz (50001 asked)\n" in capsys.readouterr().out


def test_stream_writes_a_rate_a_float32_does_not_hold_once(
    on_fake: FakeT7, capsys: pytest.CaptureFixture[str]
) -> None:
    on_fake.calibrate()
    on_fake.stream_packets = [stream_packet(0, [1], status=BURST_COMPLETE)]
    assert main(["--host", "t7", "stream", "0", "--rate", "0.1"]) == 0
    assert "# scan rate: 0.1 Hz\n" in capsys.readouterr().out


def test_stream_names_a_differential_channels_negative(
    on_fake: FakeT7, capsys: pytest.CaptureFixture[str]
) -> None:
    on_fake.calibrate()
    on_fake.set_words(AIN_NEGATIVE_CH + 2, (3,))
    on_fake.stream_packets = [stream_packet(0, [1, 2], status=BURST_COMPLETE)]
    assert main(["--host", "t7", "stream", "0", "2", "--rate", "100"]) == 0
    out = capsys.readouterr().out
    assert "# AIN0: +-10 V, single-ended, high speed" in out
    assert "# AIN2: +-10 V, differential to AIN3, high speed" in out


def test_a_stream_has_each_channels_negative_channel(
    calibrated: FakeT7, t7: LabJackT7
) -> None:
    calibrated.set_words(AIN_NEGATIVE_CH + 2, (3,))
    with t7.start_stream(StreamConfig(channels=(2, 0), scan_rate_hz=100)) as stream:
        assert stream.negative_channels == (3, SINGLE_ENDED)


def test_the_scan_rate_is_read_as_the_device_has_it(
    calibrated: FakeT7, t7: LabJackT7
) -> None:
    calibrated.scan_rate_hz = 50251.0
    with t7.start_stream(StreamConfig(channels=(0, 1), scan_rate_hz=50001)):
        assert t7.stream_scan_rate_hz() == 50251.0


def test_stream_names_an_external_clock(
    on_fake: FakeT7, capsys: pytest.CaptureFixture[str]
) -> None:
    on_fake.calibrate()
    on_fake.stream_packets = [stream_packet(0, [1], status=BURST_COMPLETE)]
    arguments = ["stream", "0", "--rate", "10", "--external-clock", "4"]
    assert main(["--host", "t7", *arguments]) == 0
    out = capsys.readouterr().out
    assert "# clock: external on CIO3, divisor 4" in out
    # The rate is the config's: none is read from the device.
    assert "# scan rate: 10 Hz\n" in out
    reads = [
        struct.unpack_from(">H", request, 8)[0]
        for request in on_fake.requests
        if request[7] == 3
    ]
    assert STREAM_SCANRATE_HZ not in reads


def test_stream_takes_a_read_timeout(on_fake: FakeT7) -> None:
    on_fake.calibrate()
    arguments = ["stream", "0", "--rate", "10", "--external-clock", "1"]
    with pytest.raises(TimeoutError, match="no reply in 0.2 s"):
        main(["--host", "t7", *arguments, "--read-timeout", "0.2"])
    assert not on_fake.streaming


def test_stream_stops_after_scans(
    on_fake: FakeT7, capsys: pytest.CaptureFixture[str]
) -> None:
    on_fake.calibrate()
    on_fake.stream_packets = [stream_packet(0, [1, 2, 3])]
    assert main(["--host", "t7", "stream", "0", "--rate", "100", "--scans", "2"]) == 0
    rows = capsys.readouterr().out.splitlines()
    assert [row.split(",")[0] for row in rows[-2:]] == ["0", "1"]
    assert stream_writes(on_fake)[-1] == (STREAM_ENABLE, (0, 0))


def test_stream_logs_skipped_scans_and_reads_on(
    on_fake: FakeT7,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    on_fake.calibrate()
    on_fake.stream_packets = [
        stream_packet(0, [1, SEPARATOR, 3], status=AUTO_RECOVERY_END, additional=7)
    ]
    assert main(["--host", "t7", "stream", "0", "--rate", "100", "--scans", "2"]) == 0
    rows = capsys.readouterr().out.splitlines()
    assert [row.split(",")[0] for row in rows[-2:]] == ["0", "8"]
    assert "7 scans skipped; the next is scan 8" in caplog.text


@pytest.mark.parametrize("error", [KeyboardInterrupt, ScanOverlap])
def test_stream_is_stopped_however_it_ends(
    on_fake: FakeT7, monkeypatch: pytest.MonkeyPatch, error: type[BaseException]
) -> None:
    on_fake.calibrate()

    def interrupted(self: Stream) -> list[Scan]:
        raise error("stream: overlap")

    monkeypatch.setattr(Stream, "read", interrupted)
    with pytest.raises(error):
        main(["--host", "t7", "stream", "0", "--rate", "100"])
    assert stream_writes(on_fake)[-1] == (STREAM_ENABLE, (0, 0))
