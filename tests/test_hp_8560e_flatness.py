import dataclasses
import re
import time
from datetime import date
from pathlib import Path

import pytest
import pyvisa
from fake_hp_436a import FakeMeter
from fake_hp_8560e import RESOURCE, Fake8560E
from fake_hp_e4418b import FakeE4418B
from fake_scpi import FakeManager
from fake_signal_generator import FakeGenerator

from ee_instruments import (
    csv_comments,
    generators,
    hp_436a,
    hp_8560e,
    hp_8560e_flatness,
    hp_e4418b,
)
from ee_instruments.cal_backups import CAL_BACKUPS
from ee_instruments.config import Config, ConfigError
from ee_instruments.hp_8560e import HP8560E
from ee_instruments.hp_8560e_flatness import (
    ARM_COLUMNS,
    CHECKSUM,
    CONFIGURATION_MEMORY,
    ERROR_SIGN,
    FREQUENCIES_HZ,
    PEAK_OFFSET_HZ,
    READING_COLUMNS,
    REFERENCE_ENTRY,
    REFERENCE_HZ,
    RF_GAIN_SLOPE,
    SERIAL_NUMBER,
    TABLE_ADDRESS,
    USED,
    ArmReading,
    CalFactor,
    ImageError,
    Reading,
    arm_csv,
    arm_ratios,
    cal_factor,
    check_image,
    checksum,
    corrected_dac,
    dac_words,
    diff,
    diff_csv,
    dump_serial,
    flatness_image,
    measure,
    measure_arm,
    most_at_input_dBm,
    off,
    parse_arm,
    parse_readings,
    parse_splitter,
    readings_csv,
    reads,
    reduce,
    rf_gain_slope,
    splitter_csv,
    splitter_dB,
    table_csv,
    verify,
)
from ee_instruments.power_meter import CorrectionOn, Corrections
from ee_instruments.rf_sensor import CalPoint, SensorInfo, corrected_dBm

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

# This 8560E's configuration memory, dump-cal's.
DUMP = (
    Path(__file__).resolve().parents[1]
    / "cal_backups"
    / "8560E_SN3517A01898_20261202_eerom.bin"
).read_bytes()
# Its stored checksum and RF gain slope.
DUMP_CHECKSUM = 0x2975
DUMP_SLOPE = -952
# Its serial number.
SERIAL = "3517A01898"
# The day the flatness verbs are run on, and what their files are named.
TODAY = date(2026, 12, 8)
NAME = "8560E_SN3517A01898_20261208"
# The first DAC words of its flatness table.
DUMP_FIRST_DACS = [2586, 2575, 2578, 2576, 2582]
# The level each fake reads, dBm, and the error the analyzer is made to
# read with, dB.
LEVEL_DBM = -10.0
ERROR_DB = 0.1
# What an error of ERROR_DB moves this 8560E's DAC words by: -952 * 10 / 1000.
ERROR_STEP = -10
# A sensor file whose label gives 100% from 100 MHz to 3 GHz.
SENSOR_TOML = """\
model = "8481H"
serial = "1"
min_dBm = -10
max_dBm = 35
levels_dBm = [0]
[factory]
points = [{ mhz = 100, cf_percent = 100 }, { mhz = 3000, cf_percent = 100 }]
"""


@pytest.fixture(autouse=True)
def today(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hp_8560e, "_today", lambda: TODAY)


def test_the_files_go_to_cal_backups_unless_told() -> None:
    assert Path(__file__).resolve().parents[1] / "cal_backups" == CAL_BACKUPS


def offset(address: int) -> int:
    return address - CONFIGURATION_MEMORY.start


def a_sensor(*points: tuple[float, float]) -> SensorInfo:
    """A sensor whose label has (MHz, CF%) points."""
    return SensorInfo(
        model="8481H",
        serial="1",
        min_dBm=-10.0,
        max_dBm=35.0,
        cal_points=[CalPoint(mhz * 1e6, cf, 0.01) for mhz, cf in points],
    )


FLAT_SENSOR = a_sensor((100, 100.0), (3000, 100.0))
# A splitter whose arms are the same.
EVEN = [(0.0, 0.0)]


def readings(
    *,
    error_dB: float = ERROR_DB,
    reference_error_dB: float = 0.0,
    image: bytes = DUMP,
) -> list[Reading]:
    """At every frequency, the meter LEVEL_DBM and the analyzer `error_dB`
    below it, but at 300 MHz `reference_error_dB` below it; taken with
    `image` in the analyzer."""
    return [
        Reading(
            frequency_hz=f,
            meter_dBm=LEVEL_DBM,
            analyzer_dBm=LEVEL_DBM
            - (reference_error_dB if f == REFERENCE_HZ else error_dB),
            old_dac=dac,
        )
        for f, dac in zip(FREQUENCIES_HZ, dac_words(image), strict=True)
    ]


def corrected() -> list[int]:
    """The DUMP's words corrected for readings(): each moved by ERROR_STEP,
    but 300 MHz's."""
    return [
        word if entry == REFERENCE_ENTRY else word + ERROR_STEP
        for entry, word in enumerate(dac_words(DUMP))
    ]


def test_the_frequencies_are_the_8560e_s_88() -> None:
    assert len(FREQUENCIES_HZ) == 88
    assert FREQUENCIES_HZ[:8] == (2e6, 6e6, 10e6, 27e6, 44e6, 61e6, 78e6, 90e6)
    assert FREQUENCIES_HZ[-1] == 2890e6
    assert range(0xFF108A, 0xFF1192) == USED


def test_the_dump_s_checksum_is_the_one_stored() -> None:
    table = DUMP[offset(0xFF108A) : offset(0xFF18CD)]
    assert checksum(table) == DUMP_CHECKSUM
    assert DUMP[offset(CHECKSUM.start) : offset(CHECKSUM.stop)] == bytes([0x29, 0x75])
    check_image(DUMP)


def test_the_dump_s_slope_and_dac_words() -> None:
    assert rf_gain_slope(DUMP) == DUMP_SLOPE
    words = dac_words(DUMP)
    assert len(words) == len(FREQUENCIES_HZ)
    assert words[: len(DUMP_FIRST_DACS)] == DUMP_FIRST_DACS


def test_checksum_starts_at_one() -> None:
    assert checksum(b"") == 1
    assert checksum(b"\xfe") == 0xFF


def test_checksum_carries_into_the_next_byte_and_not_past_the_last() -> None:
    # 1 + 257 * 255 is 0x10000: the sum wraps to 0 and the carry waits.
    assert checksum(b"\xff" * 257) == 0
    assert checksum(b"\xff" * 257 + b"\x00") == 1
    # A plain sum, kept to 16 bits, would give 0 for both.
    assert (1 + 257 * 255) & 0xFFFF == 0


@pytest.mark.parametrize(
    ("old", "error_dB", "new"),
    [
        (2586, 0.0, 2586),
        (2586, 0.1, 2586 + ERROR_STEP),
        # -952 * 100 / 1000 is -95.2.
        (2586, 1.0, 2586 - 95),
        (2586, -1.0, 2586 + 95),
        # The ends of DAC_RANGE.
        (0x50 + 95, 1.0, 0x50),
        (0xFAF - 95, -1.0, 0xFAF),
    ],
)
def test_corrected_dac(old: int, error_dB: float, new: int) -> None:
    assert corrected_dac(old_dac=old, slope=DUMP_SLOPE, error_dB=error_dB) == new


@pytest.mark.parametrize(("old", "error_dB"), [(0x50 + 94, 1.0), (0xFAF - 94, -1.0)])
def test_a_corrected_word_past_the_firmware_s_range_is_refused(
    old: int, error_dB: float
) -> None:
    with pytest.raises(ValueError, match="dB, not from 80 to 4015"):
        corrected_dac(old_dac=old, slope=DUMP_SLOPE, error_dB=error_dB)


@pytest.mark.parametrize(
    ("mhz", "percent", "source"),
    [
        (2, 99.0, "nearest, label 100 MHz"),
        (100, 99.0, "label 100 MHz"),
        (1050, 98.0, "label 100 to 2000 MHz"),
        (2000, 97.0, "label 2000 MHz"),
        (2890, 97.0, "nearest, label 2000 MHz"),
    ],
)
def test_cal_factor(mhz: float, percent: float, source: str) -> None:
    sensor = a_sensor((2000, 97.0), (100, 99.0))
    assert cal_factor(sensor, mhz * 1e6) == CalFactor(percent=percent, source=source)


def test_one_splitter_ratio_is_at_every_frequency() -> None:
    assert splitter_dB([(0.0, 0.4)], 2890e6) == 0.4


def test_splitter_ratios_are_linear_between_rows() -> None:
    ratios = [(1e6, 0.0), (3e9, 1.0)]
    assert splitter_dB(ratios, 1e6) == 0.0
    assert splitter_dB(ratios, 1500.5e6) == pytest.approx(0.5)
    with pytest.raises(ValueError, match="outside the splitter's"):
        splitter_dB(ratios, 3.1e9)
    with pytest.raises(ValueError, match="no splitter ratio"):
        splitter_dB([], 1e6)


def test_parse_splitter() -> None:
    assert parse_splitter("frequency_hz,ratio_dB\n1e6,0.1\n3e9,0.2\n") == [
        (1e6, 0.1),
        (3e9, 0.2),
    ]
    assert parse_splitter("# a comment\nfrequency_hz,ratio_dB\n1e6,0.1\n") == [
        (1e6, 0.1)
    ]
    with pytest.raises(ValueError, match="do not rise"):
        parse_splitter("frequency_hz,ratio_dB\n3e9,0.1\n1e6,0.2\n")
    with pytest.raises(ValueError, match="not a splitter table"):
        parse_splitter("hz,dB\n1e6,0.1\n")
    with pytest.raises(ValueError, match="no splitter ratio"):
        parse_splitter("frequency_hz,ratio_dB\n")


def test_check_image_refuses_a_bad_size_or_checksum() -> None:
    with pytest.raises(ImageError, match="8191 bytes, not 8192"):
        check_image(DUMP[:-1])
    bad = bytearray(DUMP)
    bad[offset(TABLE_ADDRESS)] ^= 1
    with pytest.raises(ImageError, match="stored checksum 0x2975"):
        check_image(bytes(bad))


def with_slope(slope: int) -> bytes:
    """The DUMP with another RF gain slope, which its checksum is not over."""
    image = bytearray(DUMP)
    image[offset(RF_GAIN_SLOPE.start) : offset(RF_GAIN_SLOPE.stop)] = slope.to_bytes(
        len(RF_GAIN_SLOPE), "big", signed=True
    )
    return bytes(image)


@pytest.mark.parametrize("slope", [-1600, -530])
def test_check_image_takes_a_slope_at_the_firmware_s_limits(slope: int) -> None:
    check_image(with_slope(slope))


# The last two are an erased memory's and one of the other sign.
@pytest.mark.parametrize("slope", [-1601, -529, 0, -1, 952])
def test_check_image_refuses_a_slope_outside_the_firmware_s_limits(slope: int) -> None:
    with pytest.raises(ImageError, match=f"RF gain slope {slope}, not from -1600"):
        check_image(with_slope(slope))


def test_the_same_words_give_the_same_image() -> None:
    assert flatness_image(DUMP, dac_words(DUMP)) == DUMP


def test_a_new_image_keeps_the_aux_bytes_and_stores_its_checksum() -> None:
    words = [word + 1 for word in dac_words(DUMP)]
    new = flatness_image(DUMP, words)
    check_image(new)
    verify(DUMP, new)
    assert dac_words(new) == words
    for address in USED[2::3]:
        assert new[offset(address)] == DUMP[offset(address)]
    changed = {address for address, _, _ in diff(DUMP, new)}
    assert changed <= set(USED) | set(CHECKSUM)
    assert changed & set(CHECKSUM)
    # What follows the 8560E's entries is as it was.
    assert (
        new[offset(USED.stop) : offset(CHECKSUM.start)]
        == DUMP[offset(USED.stop) : offset(CHECKSUM.start)]
    )


@pytest.mark.parametrize("bad", [0x50 - 1, 0xFAF + 1])
def test_a_word_outside_the_dac_s_range_is_refused(bad: int) -> None:
    words = dac_words(DUMP)
    words[5] = bad
    with pytest.raises(ValueError, match="DAC words outside 80 to 4015"):
        flatness_image(DUMP, words)


def test_a_word_for_each_entry() -> None:
    with pytest.raises(ValueError, match="87 DAC words, not 88"):
        flatness_image(DUMP, dac_words(DUMP)[:-1])


def with_checksum(image: bytearray) -> bytes:
    """The image with its table's checksum stored."""
    table = image[offset(0xFF108A) : offset(0xFF18CD)]
    image[offset(CHECKSUM.start) : offset(CHECKSUM.stop)] = checksum(
        bytes(table)
    ).to_bytes(2, "big")
    return bytes(image)


@pytest.mark.parametrize(
    "address",
    [
        # Entry 88, another model's, in the checksum's range.
        USED.stop,
        # Before the table: the RF gain slope.
        0xFF1062,
        # The padding.
        0xFF18CD,
    ],
)
def test_verify_refuses_a_change_outside_the_entries(address: int) -> None:
    changed = bytearray(DUMP)
    changed[offset(address)] ^= 1
    with pytest.raises(ImageError, match=f"{address:#08x}"):
        verify(DUMP, with_checksum(changed))


def test_verify_refuses_a_checksum_that_does_not_recompute() -> None:
    changed = bytearray(flatness_image(DUMP, [w + 1 for w in dac_words(DUMP)]))
    changed[offset(CHECKSUM.start)] ^= 1
    with pytest.raises(ImageError, match="stored checksum"):
        verify(DUMP, bytes(changed))


def test_reduce() -> None:
    points = reduce(
        readings(),
        serial_number=SERIAL,
        image=DUMP,
        sensor=FLAT_SENSOR,
        splitter=[(0.0, 0.0)],
    )
    assert [p.reading.old_dac for p in points] == dac_words(DUMP)
    assert [p.new_dac for p in points] == corrected()
    first = points[0]
    assert first.cal_factor.source == "nearest, label 100 MHz"
    assert first.error_dB == pytest.approx(ERROR_DB)
    assert first.relative_error_dB == pytest.approx(ERROR_DB)
    assert points[REFERENCE_ENTRY].relative_error_dB == 0.0


def test_reduce_takes_the_errors_relative_to_300_mhz() -> None:
    """An error at 300 MHz is the reference level calibration's: every
    word is moved by the others' errors less it, and 300 MHz's not at all."""
    points = reduce(
        readings(error_dB=ERROR_DB + 0.5, reference_error_dB=0.5),
        serial_number=SERIAL,
        image=DUMP,
        sensor=FLAT_SENSOR,
        splitter=[(0.0, 0.0)],
    )
    assert points[0].error_dB == pytest.approx(ERROR_DB + 0.5)
    assert points[0].relative_error_dB == pytest.approx(ERROR_DB)
    assert points[REFERENCE_ENTRY].error_dB == pytest.approx(0.5)
    assert points[REFERENCE_ENTRY].relative_error_dB == 0.0
    assert [p.new_dac for p in points] == corrected()


def test_an_error_the_same_everywhere_changes_no_word() -> None:
    points = reduce(
        readings(reference_error_dB=ERROR_DB),
        serial_number=SERIAL,
        image=DUMP,
        sensor=FLAT_SENSOR,
        splitter=[(0.0, 0.0)],
    )
    assert [p.new_dac for p in points] == dac_words(DUMP)


def test_reduce_takes_the_cal_factor_and_the_splitter() -> None:
    # 10 log(0.5) is -3.01 dB, so the input is 3.01 dB above the reading,
    # less the splitter's 3.01: the analyzer reads the meter's level.
    sensor = a_sensor((100, 50.0), (3000, 50.0))
    ratio_dB = -3.0103
    points = reduce(
        readings(error_dB=0.0),
        serial_number=SERIAL,
        image=DUMP,
        sensor=sensor,
        splitter=[(0.0, ratio_dB)],
    )
    assert all(p.error_dB == pytest.approx(0.0, abs=1e-4) for p in points)
    assert [p.new_dac for p in points] == dac_words(DUMP)


def test_reduce_refuses_readings_at_other_frequencies() -> None:
    with pytest.raises(ValueError, match="88 frequencies, in order"):
        reduce(
            readings()[1:],
            serial_number=SERIAL,
            image=DUMP,
            sensor=FLAT_SENSOR,
            splitter=[(0.0, 0.0)],
        )


def test_reduce_refuses_a_relative_error_beyond_the_limit() -> None:
    with pytest.raises(
        ValueError,
        match="reads 4.00 dB low, 3.50 dB low relative to 300 MHz, beyond 3 dB",
    ):
        reduce(
            readings(error_dB=4.0, reference_error_dB=0.5),
            serial_number=SERIAL,
            image=DUMP,
            sensor=FLAT_SENSOR,
            splitter=[(0.0, 0.0)],
        )


def test_reduce_takes_a_raw_error_beyond_the_limit_within_it_from_300_mhz() -> None:
    """4 dB everywhere and 3.5 dB at 300 MHz: 0.5 dB relative, within."""
    points = reduce(
        readings(error_dB=4.0, reference_error_dB=3.5),
        serial_number=SERIAL,
        image=DUMP,
        sensor=FLAT_SENSOR,
        splitter=[(0.0, 0.0)],
    )
    assert points[0].error_dB == pytest.approx(4.0)
    assert points[0].relative_error_dB == pytest.approx(0.5)


def test_reduce_takes_a_relative_error_at_the_limit() -> None:
    points = reduce(
        readings(error_dB=-2.5, reference_error_dB=0.5),
        serial_number=SERIAL,
        image=DUMP,
        sensor=FLAT_SENSOR,
        splitter=[(0.0, 0.0)],
    )
    assert points[0].relative_error_dB == pytest.approx(-3.0)


def test_the_table_s_readings_read_back() -> None:
    points = reduce(
        readings(),
        serial_number=SERIAL,
        image=DUMP,
        sensor=FLAT_SENSOR,
        splitter=[(0.0, 0.0)],
    )
    text = table_csv(points, serial_number=SERIAL)
    assert text.splitlines()[:2] == [
        csv_comments.revision().rstrip(),
        (
            "# error_dB: the level at the input less the analyzer's reading;"
            " above zero the analyzer reads low, below zero high;"
            " relative_error_dB: error_dB less error_dB at 300 MHz"
        ),
    ]
    assert text.splitlines()[2] == (
        "serial_number,frequency_hz,meter_dBm,cal_factor_percent,cal_factor_source,splitter_dB,"
        "input_dBm,analyzer_dBm,error_dB,relative_error_dB,old_dac,new_dac"
    )
    assert text.splitlines()[3] == (
        "3517A01898,2000000.0,-10.0,100.000,"
        '"nearest, label 100 MHz",0.000,-10.000,-10.1,0.100,0.100,2586,2576'
    )
    assert parse_readings(text) == (SERIAL, readings())
    assert parse_readings(readings_csv(readings(), serial_number=SERIAL)) == (
        SERIAL,
        readings(),
    )
    # A table written before the comment line of ERROR_SIGN.
    without = "".join(
        line for line in text.splitlines(keepends=True) if ERROR_SIGN not in line
    )
    assert without != text
    assert parse_readings(without) == (SERIAL, readings())
    with pytest.raises(ValueError, match="not a table"):
        parse_readings("frequency_hz,meter_dBm\n1,2\n")


@pytest.mark.parametrize(
    ("error_dB", "words"),
    [
        (0.39, "0.39 dB low"),
        (-0.22, "0.22 dB high"),
        (0.005, "0.01 dB low"),
        (0.004, "0.00 dB off"),
        (-0.004, "0.00 dB off"),
        (0.0, "0.00 dB off"),
    ],
)
def test_an_error_in_words_says_which_way_the_analyzer_reads(
    error_dB: float, words: str
) -> None:
    assert off(error_dB) == words


def test_a_point_s_errors_in_words() -> None:
    assert reads(error_dB=0.05, relative_error_dB=-0.39) == (
        "the analyzer reads 0.05 dB low, 0.39 dB high relative to 300 MHz"
    )


@pytest.mark.parametrize(
    "rows", ["", "A,1,2,3,4\nB,1,2,3,4\n"], ids=["no row", "two serial numbers"]
)
def test_parse_readings_wants_one_serial_number(rows: str) -> None:
    with pytest.raises(ValueError, match="not one serial number"):
        parse_readings(",".join(READING_COLUMNS) + "\n" + rows)


def test_the_dump_s_serial_number() -> None:
    assert dump_serial(DUMP) == SERIAL


def test_a_dump_without_a_serial_number_is_refused() -> None:
    blank = bytearray(DUMP)
    blank[offset(SERIAL_NUMBER.start)] = 0
    with pytest.raises(ImageError, match="no serial number at 0xff1000"):
        dump_serial(bytes(blank))


def test_reduce_refuses_a_dump_of_another_analyzer() -> None:
    with pytest.raises(ValueError, match="dump is of serial number 3517A01898"):
        reduce(
            readings(),
            serial_number="3517A00001",
            image=DUMP,
            sensor=FLAT_SENSOR,
            splitter=[(0.0, 0.0)],
        )


def test_reduce_refuses_an_image_the_correction_is_in() -> None:
    """Readings reduced to a new image are not reduced again to it: only
    ones taken with it loaded are."""
    new = flatness_image(DUMP, corrected())
    with pytest.raises(
        ValueError,
        match="87 of the dump's DAC words, the first at 2e.06 Hz, are not those",
    ):
        reduce(
            readings(),
            serial_number=SERIAL,
            image=new,
            sensor=FLAT_SENSOR,
            splitter=EVEN,
        )
    points = reduce(
        readings(image=new),
        serial_number=SERIAL,
        image=new,
        sensor=FLAT_SENSOR,
        splitter=EVEN,
    )
    assert [p.reading.old_dac for p in points] == corrected()


def test_readings_without_the_dac_words_are_refused() -> None:
    with pytest.raises(ValueError, match="not a table with .*old_dac"):
        parse_readings(
            "serial_number,frequency_hz,meter_dBm,analyzer_dBm\n"
            f"{SERIAL},2000000.0,-10.0,-10.1\n"
        )


def test_the_table_of_2026_12_22_is_reduced_again() -> None:
    """The table holds its DAC words, so it binds to its dump."""
    serial_number, taken = parse_readings(
        (CAL_BACKUPS / "8560E_SN3517A01898_20261222_flatness_table.csv").read_text()
    )
    assert serial_number == SERIAL
    assert [r.old_dac for r in taken] == dac_words(DUMP)


def test_diff_csv() -> None:
    assert diff_csv([(0xFF108A, 0x0A, 0x09)]) == csv_comments.revision() + (
        "address,old,new\n0xff108a,0x0a,0x09\n"
    )


class Generator(FakeGenerator):
    """Short of nothing the flatness runs tune to."""

    FREQUENCY_RANGE_HZ = (100e3, 3.2e9)


class Meter(FakeMeter):
    """An HP436A that reads LEVEL_DBM."""

    def read_with_settling_dBm(self) -> float:
        return LEVEL_DBM


class Swept8560E(Fake8560E):
    """An 8560E whose peak is at the center frequency, `error_dB` below
    LEVEL_DBM, and whose configuration memory is DUMP."""

    def __init__(self) -> None:
        super().__init__()
        self.memory = dict(zip(CONFIGURATION_MEMORY, DUMP, strict=True))
        self.answers["SER?"] = SERIAL
        self.error_dB = ERROR_DB
        # How far the peak is from the center.
        self.offset_hz = 0.0

    def _answer(self, query: str) -> str:
        if query == "ST?":
            return "0.05"
        if query == "MKF?":
            center_hz = float(self.answers["CF?"].removesuffix("HZ"))
            return str(center_hz + self.offset_hz)
        if query == "MKA?":
            if float(self.answers["CF?"].removesuffix("HZ")) == REFERENCE_HZ:
                return str(LEVEL_DBM)
            return str(LEVEL_DBM - self.error_dB)
        if query == "AUNITS?":
            return "DBM"
        return super()._answer(query)


def no_write(written: list[str]) -> None:
    """Asserts that nothing written writes the configuration memory: no
    ZRDWR with a value, ZET, ZENTID or ZENTSER, and an address set only to
    the configuration memory's start."""
    for message in written:
        for command in filter(None, message.split(";")):
            assert re.fullmatch(r"ZRDWR\s*\S+", command) is None or command == "ZRDWR?"
            assert not command.startswith(("ZET", "ZENTID", "ZENTSER"))
            if command.startswith("ZSETADDR"):
                assert command == f"ZSETADDR {CONFIGURATION_MEMORY.start}"


def test_no_write_catches_each_write_command() -> None:
    for command in ("ZRDWR 5;", "ZET;", "ZENTID 1;", "ZENTSER 1;", "ZSETADDR 0;"):
        with pytest.raises(AssertionError):
            no_write([command])
    no_write(["ZSETADDR 16711680;", "ZRDWR?;ZRDWR?;"])


def test_measure_sweeps_each_frequency_and_reads_the_meter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    resource = Swept8560E()
    analyzer = HP8560E(FakeManager(resource), RESOURCE).open()
    generator = Generator()
    # What the analyzer was sent when the level was set, which is the
    # output on on a generator whose level turns it on.
    sent_by_level: list[list[str]] = []
    set_power = generator.set_power

    def power(power_dBm: float) -> None:
        sent_by_level.append(list(resource.written))
        set_power(power_dBm)

    monkeypatch.setattr(generator, "set_power", power)
    reported: list[Reading] = []
    measured = measure(
        analyzer,
        generator,
        Meter(),
        sensor=FLAT_SENSOR,
        splitter=EVEN,
        image=DUMP,
        report=reported.append,
    )
    (sent,) = sent_by_level
    assert "AT 10DB;" in sent[sent.index("IP;") :]
    assert measured == reported
    assert [r.frequency_hz for r in measured] == list(FREQUENCIES_HZ)
    assert measured[0] == Reading(
        frequency_hz=2e6,
        meter_dBm=LEVEL_DBM,
        analyzer_dBm=LEVEL_DBM - ERROR_DB,
        old_dac=DUMP_FIRST_DACS[0],
    )
    assert generator.calls[:4] == [
        ("preset",),
        ("frequency", 2e6),
        ("power", -4.0),
        ("output", True),
    ]
    assert generator.calls[-1] == ("output", False)
    assert "IP;" in resource.written
    for command in (
        "AT 10DB;",
        "RB 3000HZ;",
        "SP 100000.0HZ;",
        "RL -5.0DBM;",
        "LG 1DB;",
    ):
        assert command in resource.written
    assert "CF 2890000000.0HZ;" in resource.written
    assert not any(w.startswith("RLCAL") for w in resource.written)


class ShortGenerator(Generator):
    """An 8663A's frequencies."""

    FREQUENCY_RANGE_HZ = (100e3, 2.56e9)


def test_measure_refuses_a_generator_short_of_the_frequencies() -> None:
    resource = Swept8560E()
    analyzer = HP8560E(FakeManager(resource), RESOURCE).open()
    sent = len(resource.written)
    generator = ShortGenerator()
    with pytest.raises(ValueError, match="2560 MHz, not 2575, 2610"):
        measure(
            analyzer, generator, Meter(), sensor=FLAT_SENSOR, splitter=EVEN, image=DUMP
        )
    assert len(resource.written) == sent
    assert generator.calls == []


def test_measure_refuses_a_level_above_the_sensor_s_maximum() -> None:
    resource = Swept8560E()
    analyzer = HP8560E(FakeManager(resource), RESOURCE).open()
    sent = len(resource.written)
    generator = Generator()
    sensor = dataclasses.replace(FLAT_SENSOR, max_dBm=-20.0)
    with pytest.raises(ValueError, match="-4 dBm, is above the sensor's maximum, -20"):
        measure(analyzer, generator, Meter(), sensor=sensor, splitter=EVEN, image=DUMP)
    with pytest.raises(ValueError, match="nan dBm, is above"):
        measure(
            analyzer,
            generator,
            Meter(),
            sensor=sensor,
            splitter=EVEN,
            image=DUMP,
            power_dBm=float("nan"),
        )
    assert len(resource.written) == sent
    assert generator.calls == []


def test_measure_refuses_a_peak_above_the_reference_level(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    resource = Swept8560E()
    analyzer = HP8560E(FakeManager(resource), RESOURCE).open()
    generator = Generator()
    with pytest.raises(ValueError, match="above the reference level"):
        measure(
            analyzer,
            generator,
            Meter(),
            sensor=FLAT_SENSOR,
            splitter=EVEN,
            image=DUMP,
            power_dBm=-20.0,
            reference_level_dBm=-12.0,
        )
    assert generator.calls[-1] == ("output", False)


def measured_with_the_peak_off(offset_hz: float, generator: Generator) -> list[Reading]:
    """measure() with each peak `offset_hz` from the generator's
    frequency."""
    resource = Swept8560E()
    resource.offset_hz = offset_hz
    return measure(
        HP8560E(FakeManager(resource), RESOURCE).open(),
        generator,
        Meter(),
        sensor=FLAT_SENSOR,
        splitter=EVEN,
        image=DUMP,
    )


@pytest.mark.parametrize("offset_hz", [-PEAK_OFFSET_HZ, PEAK_OFFSET_HZ])
def test_measure_takes_a_peak_off_by_the_references(
    offset_hz: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    assert measured_with_the_peak_off(offset_hz, Generator()) == readings()


@pytest.mark.parametrize("offset_hz", [-PEAK_OFFSET_HZ - 1, PEAK_OFFSET_HZ + 1])
def test_measure_refuses_a_peak_away_from_the_generator_s_frequency(
    offset_hz: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    generator = Generator()
    with pytest.raises(ValueError, match="2e.06 Hz: the peak is at .* away"):
        measured_with_the_peak_off(offset_hz, generator)
    assert generator.calls[-1] == ("output", False)


@pytest.mark.parametrize(
    ("ratio_dB", "most_dBm"),
    # Even arms have half each; an arm 10 dB below the other an eleventh; one
    # far above the other all of it.
    [(0.0, -3.01), (-10.0, -10.41), (10.0, -0.41), (100.0, 0.0)],
)
def test_the_most_at_the_input_is_a_passive_splitter_s(
    ratio_dB: float, most_dBm: float
) -> None:
    assert most_at_input_dBm(power_dBm=0.0, ratio_dB=ratio_dB) == pytest.approx(
        most_dBm, abs=0.005
    )


@pytest.mark.parametrize(
    ("splitter", "refused"),
    [
        (EVEN, "2.89e.09 Hz: the generator at 0 dBm can put -3.01 dBm"),
        # The arm's loss least at 3 GHz, so the most is at the last frequency.
        ([(1e6, -20.0), (3e9, -5.0)], "2.89e.09 Hz: .* above the reference level, -7"),
        ([(0.0, float("nan"))], "nan dBm at the analyzer's input"),
        ([(1e6, -20.0), (1e9, float("nan")), (3e9, -20.0)], "nan dBm at the"),
        ([(1e6, -20.0), (2e9, -20.0)], "outside the splitter's"),
    ],
)
def test_measure_refuses_what_could_pass_the_reference_level_before_sending(
    splitter: list[tuple[float, float]], refused: str
) -> None:
    resource = Swept8560E()
    analyzer = HP8560E(FakeManager(resource), RESOURCE).open()
    sent = len(resource.written)
    generator = Generator()
    with pytest.raises(ValueError, match=refused):
        measure(
            analyzer,
            generator,
            Meter(),
            sensor=FLAT_SENSOR,
            splitter=splitter,
            image=DUMP,
            power_dBm=0.0,
            reference_level_dBm=-7.0,
        )
    assert len(resource.written) == sent
    assert generator.calls == []


@pytest.mark.parametrize("reference_level_dBm", [0.0, -0.05])
def test_measure_refuses_a_peak_not_above_the_bottom_of_the_display(
    reference_level_dBm: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    resource = Swept8560E()
    analyzer = HP8560E(FakeManager(resource), RESOURCE).open()
    generator = Generator()
    with pytest.raises(ValueError, match="not above the bottom of the display"):
        measure(
            analyzer,
            generator,
            Meter(),
            sensor=FLAT_SENSOR,
            splitter=EVEN,
            image=DUMP,
            reference_level_dBm=reference_level_dBm,
        )
    assert generator.calls[-1] == ("output", False)


def flatness_cli(
    monkeypatch: pytest.MonkeyPatch, resource: Fake8560E, *argv: str
) -> Generator:
    """Run the command against a fake analyzer, generator and meter."""
    generator = Generator()
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    monkeypatch.setattr(generators, "generator", lambda name, settings: generator)
    monkeypatch.setattr(hp_436a, "HP436A", Meter)
    assert hp_8560e.main(list(argv)) == 0
    return generator


def test_cli_measure_flatness_writes_the_dump_readings_table_image_and_diff(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    resource = Swept8560E()
    # dump-cal's backup of the same day is no flatness file.
    (tmp_path / f"{NAME}_eerom.bin").write_bytes(b"kept")
    flatness_cli(
        monkeypatch,
        resource,
        "measure-flatness",
        "--out-dir",
        str(tmp_path),
        "--siggen",
        "rssmb100a",
        "--sensor",
        str(sensor),
    )
    no_write(resource.written)
    assert (tmp_path / f"{NAME}_flatness_before_eerom.bin").read_bytes() == DUMP
    assert parse_readings((tmp_path / f"{NAME}_flatness_readings.csv").read_text()) == (
        SERIAL,
        readings(),
    )
    table = (tmp_path / f"{NAME}_flatness_table.csv").read_text()
    assert parse_readings(table) == (SERIAL, readings())
    new = (tmp_path / f"{NAME}_flatness_eerom.bin").read_bytes()
    verify(DUMP, new)
    assert dac_words(new) == corrected()
    rows = (tmp_path / f"{NAME}_flatness_diff.csv").read_text().splitlines()
    assert rows.pop(0) == csv_comments.revision().rstrip()
    assert rows[0] == "address,old,new"
    assert len(rows) - 1 == len(diff(DUMP, new))
    out = capsys.readouterr().out
    assert "2 MHz: meter -10.00 dBm, analyzer -10.10 dBm" in out
    assert (
        "2 MHz: the analyzer reads 0.10 dB low, 0.10 dB low relative to 300 MHz,"
        " DAC 2586 -> 2576"
    ) in out
    assert "87 of 88 DAC words changed" in out
    assert "nothing to the analyzer" in out


def test_cli_measure_flatness_refuses_another_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    resource = Swept8560E()
    resource.idn = "HP8561E,002"
    with pytest.raises(ValueError, match="HP8560E only, not HP8561E"):
        flatness_cli(
            monkeypatch,
            resource,
            "measure-flatness",
            "--out-dir",
            str(tmp_path),
            "--siggen",
            "hp8663a",
            "--sensor",
            str(sensor),
        )
    assert not any(w.startswith("ZSETADDR") for w in resource.written)


def test_cli_measure_flatness_refuses_a_meter_the_settings_lack_before_opening(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    settings = tmp_path / "instruments.toml"
    settings.write_text('[hp_8560e]\nresource = "GPIB0::18::INSTR"\n')
    resource = Swept8560E()
    with pytest.raises(ConfigError, match=rf"^no \[hp_436a\] resource in {settings}$"):
        flatness_cli(
            monkeypatch,
            resource,
            "--config",
            str(settings),
            "measure-flatness",
            "--out-dir",
            str(tmp_path),
            "--siggen",
            "hp8663a",
            "--sensor",
            str(sensor),
        )
    assert resource.written == []


def test_cli_measure_flatness_of_a_day_with_files_takes_the_next_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    kept = {
        tmp_path / f"{NAME}_flatness_diff.csv": "first",
        tmp_path / f"{NAME}_flatness_2_readings.csv": "second",
    }
    for path, text in kept.items():
        path.write_text(text)
    flatness_cli(
        monkeypatch,
        Swept8560E(),
        "measure-flatness",
        "--out-dir",
        str(tmp_path),
        "--siggen",
        "rssmb100a",
        "--sensor",
        str(sensor),
    )
    assert {path: path.read_text() for path in kept} == kept
    assert sorted(set(tmp_path.glob(f"{NAME}*")) - set(kept)) == [
        tmp_path / f"{NAME}_flatness_3_{kind}"
        for kind in (
            "before_eerom.bin",
            "diff.csv",
            "eerom.bin",
            "readings.csv",
            "table.csv",
        )
    ]


def test_cli_measure_flatness_failed_keeps_its_readings_and_is_run_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    argv = ["measure-flatness", "--out-dir", str(tmp_path)]
    argv += ["--siggen", "rssmb100a", "--sensor", str(sensor)]
    path = tmp_path / f"{NAME}_flatness_readings.csv"
    # The readings in the file when the third is asked for.
    in_file: list[int] = []

    class Failing(DeafMeter):
        def __init__(self, *args: object) -> None:
            super().__init__(TimeoutError)

        def read_with_settling_dBm(self) -> float:
            if self.asked == 2:
                in_file.append(len(parse_readings(path.read_text())[1]))
            return super().read_with_settling_dBm()

    with monkeypatch.context() as patch:
        patch.setattr(hp_436a, "HP436A", Failing)
        generator = Generator()
        patch.setattr(time, "sleep", lambda seconds: None)
        patch.setattr(
            pyvisa, "ResourceManager", lambda backend: FakeManager(Swept8560E())
        )
        patch.setattr(generators, "generator", lambda name, settings: generator)
        with pytest.raises(TimeoutError):
            hp_8560e.main(argv)
    assert ("output", False) in generator.calls
    assert in_file == [2]
    assert parse_readings(path.read_text()) == (SERIAL, readings()[:2])
    assert (tmp_path / f"{NAME}_flatness_before_eerom.bin").read_bytes() == DUMP
    flatness_cli(monkeypatch, Swept8560E(), *argv)
    assert parse_readings(
        (tmp_path / f"{NAME}_flatness_2_readings.csv").read_text()
    ) == (SERIAL, readings())
    assert parse_readings(path.read_text()) == (SERIAL, readings()[:2])


def test_cli_reduce_flatness_opens_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def refuse(backend: str) -> None:
        raise AssertionError("opened")

    monkeypatch.setattr(pyvisa, "ResourceManager", refuse)
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    (tmp_path / "readings.csv").write_text(
        readings_csv(readings(), serial_number=SERIAL)
    )
    (tmp_path / "dump.bin").write_bytes(DUMP)
    (tmp_path / "splitter.csv").write_text("frequency_hz,ratio_dB\n1e6,0\n3e9,0\n")
    assert (
        hp_8560e.main(
            [
                "reduce-flatness",
                str(tmp_path / "readings.csv"),
                str(tmp_path / "dump.bin"),
                "--out-dir",
                str(tmp_path),
                "--sensor",
                str(sensor),
                "--splitter-table",
                str(tmp_path / "splitter.csv"),
            ]
        )
        == 0
    )
    new = (tmp_path / f"{NAME}_flatness_reduced_eerom.bin").read_bytes()
    assert dac_words(new) == corrected()
    assert (tmp_path / f"{NAME}_flatness_reduced_table.csv").exists()
    assert (tmp_path / f"{NAME}_flatness_reduced_diff.csv").exists()
    assert sorted(p.name for p in tmp_path.glob(f"{NAME}*")) == [
        f"{NAME}_flatness_reduced_diff.csv",
        f"{NAME}_flatness_reduced_eerom.bin",
        f"{NAME}_flatness_reduced_table.csv",
    ]


def test_cli_reduce_flatness_is_not_stopped_by_a_measurement_of_the_day(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    flatness_cli(
        monkeypatch,
        Swept8560E(),
        "measure-flatness",
        "--out-dir",
        str(tmp_path),
        "--siggen",
        "rssmb100a",
        "--sensor",
        str(sensor),
    )
    measured = {p: p.read_bytes() for p in tmp_path.glob(f"{NAME}*")}
    assert len(measured) == 5
    assert (
        hp_8560e.main(
            [
                "reduce-flatness",
                str(tmp_path / f"{NAME}_flatness_readings.csv"),
                str(tmp_path / f"{NAME}_flatness_before_eerom.bin"),
                "--out-dir",
                str(tmp_path),
                "--sensor",
                str(sensor),
            ]
        )
        == 0
    )
    # The measurement's files are as they were, and the reduction is the
    # same.
    assert all(path.read_bytes() == data for path, data in measured.items())
    assert (tmp_path / f"{NAME}_flatness_reduced_eerom.bin").read_bytes() == (
        measured[tmp_path / f"{NAME}_flatness_eerom.bin"]
    )


def test_cli_reduce_flatness_writes_over_nothing(tmp_path: Path) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    (tmp_path / "readings.csv").write_text(
        readings_csv(readings(), serial_number=SERIAL)
    )
    (tmp_path / "dump.bin").write_bytes(DUMP)
    (tmp_path / f"{NAME}_flatness_reduced_table.csv").write_text("kept")
    with pytest.raises(FileExistsError, match="_flatness_reduced_table.csv"):
        hp_8560e.main(
            [
                "reduce-flatness",
                str(tmp_path / "readings.csv"),
                str(tmp_path / "dump.bin"),
                "--out-dir",
                str(tmp_path),
                "--sensor",
                str(sensor),
            ]
        )
    assert (tmp_path / f"{NAME}_flatness_reduced_table.csv").read_text() == "kept"
    assert not (tmp_path / f"{NAME}_flatness_reduced_eerom.bin").exists()


def reduce_argv(tmp_path: Path) -> list[str]:
    """reduce-flatness of readings() and DUMP, their files written."""
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    (tmp_path / "readings.csv").write_text(
        readings_csv(readings(), serial_number=SERIAL)
    )
    (tmp_path / "dump.bin").write_bytes(DUMP)
    argv = ["reduce-flatness", str(tmp_path / "readings.csv")]
    argv += [str(tmp_path / "dump.bin"), "--out-dir", str(tmp_path)]
    return [*argv, "--sensor", str(sensor)]


def test_cli_reduce_flatness_writes_nothing_of_an_image_not_verified(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def refuse(old: bytes, new: bytes) -> None:
        raise ImageError("not verified")

    monkeypatch.setattr(hp_8560e_flatness, "verify", refuse)
    with pytest.raises(ImageError, match="not verified"):
        hp_8560e.main(reduce_argv(tmp_path))
    assert not list(tmp_path.glob(f"{NAME}*"))


def test_cli_reduce_flatness_writes_over_no_file_made_meanwhile(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A file made after the check for one is kept as well."""
    table = tmp_path / f"{NAME}_flatness_reduced_table.csv"

    def meanwhile(old: bytes, new: bytes) -> None:
        table.write_text("kept")

    monkeypatch.setattr(hp_8560e_flatness, "verify", meanwhile)
    with pytest.raises(FileExistsError, match="_flatness_reduced_table.csv"):
        hp_8560e.main(reduce_argv(tmp_path))
    assert table.read_text() == "kept"


def test_cli_reduce_flatness_refuses_a_dump_with_a_bad_checksum(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    (tmp_path / "readings.csv").write_text(
        readings_csv(readings(), serial_number=SERIAL)
    )
    bad = bytearray(DUMP)
    bad[offset(TABLE_ADDRESS)] ^= 1
    (tmp_path / "dump.bin").write_bytes(bytes(bad))
    with pytest.raises(ImageError):
        hp_8560e.main(
            [
                "reduce-flatness",
                str(tmp_path / "readings.csv"),
                str(tmp_path / "dump.bin"),
                "--out-dir",
                str(tmp_path),
                "--sensor",
                str(sensor),
            ]
        )
    assert not (tmp_path / f"{NAME}_flatness_reduced_eerom.bin").exists()


def test_cli_reduce_flatness_refuses_a_dump_of_another_analyzer(
    tmp_path: Path,
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    (tmp_path / "readings.csv").write_text(
        readings_csv(readings(), serial_number="3517A00001")
    )
    (tmp_path / "dump.bin").write_bytes(DUMP)
    with pytest.raises(ValueError, match="dump is of serial number 3517A01898"):
        hp_8560e.main(
            [
                "reduce-flatness",
                str(tmp_path / "readings.csv"),
                str(tmp_path / "dump.bin"),
                "--out-dir",
                str(tmp_path),
                "--sensor",
                str(sensor),
            ]
        )
    assert not list(tmp_path.glob(f"{NAME}*"))


def test_cli_measure_flatness_refuses_a_memory_of_another_serial_number(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    resource = Swept8560E()
    resource.answers["SER?"] = "3517A00001"
    with pytest.raises(ValueError, match="holds serial number 3517A01898"):
        flatness_cli(
            monkeypatch,
            resource,
            "measure-flatness",
            "--out-dir",
            str(tmp_path),
            "--siggen",
            "rssmb100a",
            "--sensor",
            str(sensor),
        )
    # Nothing was measured.
    assert not any(w.startswith("IP") for w in resource.written)


# A sensor whose cal factor falls from 100% at 100 MHz to 90% at 3 GHz.
SLOPED_SENSOR = a_sensor((100, 100.0), (3000, 90.0))
# The pad on the analyzer's arm of the passes below, dB.
PAD_DB = 10.0


def test_measure_arm_reads_the_meter_at_each_frequency_and_corrects_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    generator = Generator()
    reported: list[ArmReading] = []
    measured = measure_arm(
        generator, Meter(), sensor=SLOPED_SENSOR, power_dBm=6.0, report=reported.append
    )
    assert measured == reported
    assert [r.frequency_hz for r in measured] == list(FREQUENCIES_HZ)
    assert measured[0] == ArmReading(
        frequency_hz=2e6,
        meter_dBm=LEVEL_DBM,
        cal_factor=CalFactor(percent=100.0, source="nearest, label 100 MHz"),
        level_dBm=LEVEL_DBM,
    )
    last = measured[-1]
    assert last.cal_factor == cal_factor(SLOPED_SENSOR, 2890e6)
    assert last.cal_factor.percent < 100.0
    assert last.level_dBm == corrected_dBm(LEVEL_DBM, last.cal_factor.percent)
    assert last.level_dBm > LEVEL_DBM
    assert generator.calls[:4] == [
        ("preset",),
        ("frequency", 2e6),
        ("power", 6.0),
        ("output", True),
    ]
    assert generator.calls[-2:] == [("frequency", 2890e6), ("output", False)]
    assert [c for c in generator.calls if c[0] == "output"] == [
        ("output", True),
        ("output", False),
    ]


def test_measure_arm_refuses_a_generator_short_of_the_frequencies() -> None:
    generator = ShortGenerator()
    with pytest.raises(ValueError, match="2560 MHz, not 2575, 2610"):
        measure_arm(generator, Meter(), sensor=FLAT_SENSOR)
    assert generator.calls == []


def test_measure_arm_refuses_a_level_the_generator_cannot_make() -> None:
    generator = Generator()
    with pytest.raises(ValueError, match="power 11.0 dBm not from -100.0 to 10.0"):
        measure_arm(generator, Meter(), sensor=FLAT_SENSOR, power_dBm=11.0)
    assert generator.calls == []


class LowTopGenerator(Generator):
    """Specified to 0 dBm above 1 GHz."""

    @classmethod
    def max_power_dBm(cls, frequency_hz: float) -> float:
        return 0.0 if frequency_hz > 1e9 else super().max_power_dBm(frequency_hz)


def test_measure_arm_refuses_a_level_above_the_generator_s_specified_maximum() -> None:
    generator = LowTopGenerator()
    with pytest.raises(ValueError, match="above the 0.0 dBm specified at"):
        measure_arm(generator, Meter(), sensor=FLAT_SENSOR, power_dBm=5.0)
    assert generator.calls == []


def test_measure_arm_refuses_a_level_above_the_sensor_s_maximum() -> None:
    generator = Generator()
    sensor = dataclasses.replace(FLAT_SENSOR, max_dBm=-20.0)
    with pytest.raises(ValueError, match="-4 dBm, is above the sensor's maximum, -20"):
        measure_arm(generator, Meter(), sensor=sensor)
    assert generator.calls == []


class DeafMeter(FakeMeter):
    """An HP436A whose third reading raises `error`."""

    def __init__(self, error: type[BaseException]) -> None:
        self.error = error
        self.asked = 0

    def read_with_settling_dBm(self) -> float:
        self.asked += 1
        if self.asked == 3:
            raise self.error
        return LEVEL_DBM


@pytest.mark.parametrize("error", [TimeoutError, KeyboardInterrupt])
def test_measure_arm_turns_the_output_off_when_a_reading_fails(
    error: type[BaseException], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    generator = Generator()
    with pytest.raises(error):
        measure_arm(generator, DeafMeter(error), sensor=FLAT_SENSOR)
    assert ("output", True) in generator.calls
    assert generator.calls[-1] == ("output", False)


def arm_readings(level_dBm: float) -> list[ArmReading]:
    """A pass that read `level_dBm` at every frequency, cal factor 100%."""
    return [
        ArmReading(
            frequency_hz=frequency_hz,
            meter_dBm=level_dBm,
            cal_factor=cal_factor(FLAT_SENSOR, frequency_hz),
            level_dBm=level_dBm,
        )
        for frequency_hz in FREQUENCIES_HZ
    ]


def test_a_pass_is_written_and_read_back() -> None:
    text = arm_csv(arm_readings(LEVEL_DBM))
    rows = text.splitlines()
    assert rows[0] == csv_comments.revision().rstrip()
    assert (
        rows[1]
        == "frequency_hz,meter_dBm,cal_factor_percent,cal_factor_source,level_dBm"
    )
    assert rows[2] == '2000000.0,-10.0,100.000,"nearest, label 100 MHz",-10.000'
    assert parse_arm(text) == [(hz, LEVEL_DBM) for hz in FREQUENCIES_HZ]


def test_parse_arm_refuses_what_is_not_a_pass() -> None:
    with pytest.raises(ValueError, match="not a pass with frequency_hz"):
        parse_arm("frequency_hz,ratio_dB\n1,2\n")
    with pytest.raises(ValueError, match="not a pass"):
        parse_arm("")
    with pytest.raises(ValueError, match="no reading"):
        parse_arm(",".join(ARM_COLUMNS) + "\n")


def test_arm_ratios_are_the_analyzer_s_arm_less_the_meter_s() -> None:
    assert arm_ratios([(1e6, -0.5), (2e6, -0.25)], [(1e6, -10.5), (2e6, -10.0)]) == [
        (1e6, -10.0),
        (2e6, -9.75),
    ]


@pytest.mark.parametrize(
    "analyzer_arm",
    [[(1e6, -10.0)], [(2e6, -10.0), (1e6, -10.0)], [(1e6, -10.0), (3e6, -10.0)], []],
    ids=["fewer", "another order", "another frequency", "none"],
)
def test_arm_ratios_refuse_passes_not_at_the_same_frequencies(
    analyzer_arm: list[tuple[float, float]],
) -> None:
    with pytest.raises(ValueError, match="not at the same frequencies"):
        arm_ratios([(1e6, 0.0), (2e6, 0.0)], analyzer_arm)


def test_a_splitter_table_written_is_one_parse_splitter_reads() -> None:
    text = splitter_csv([(2e6, -10.0125), (6e6, -9.98)])
    assert text == csv_comments.revision() + (
        "frequency_hz,ratio_dB\n2000000.0,-10.012\n6000000.0,-9.980\n"
    )
    assert parse_splitter(text) == [(2e6, -10.012), (6e6, -9.98)]
    assert splitter_dB(parse_splitter(text), 4e6) == pytest.approx(-9.996)


def arm_cli(monkeypatch: pytest.MonkeyPatch, *argv: str) -> Generator:
    """Run the command against a fake generator and meter; a VISA
    resource opened, as the analyzer's would be, fails."""

    def refuse(backend: str) -> None:
        raise AssertionError("opened")

    generator = Generator()
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr(pyvisa, "ResourceManager", refuse)
    monkeypatch.setattr(generators, "generator", lambda name, settings: generator)
    monkeypatch.setattr(hp_436a, "HP436A", Meter)
    assert hp_8560e.main(list(argv)) == 0
    return generator


def test_cli_measure_splitter_arm_writes_a_pass_and_opens_no_analyzer(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    generator = arm_cli(
        monkeypatch,
        "measure-splitter-arm",
        str(tmp_path / "arm.csv"),
        "--siggen",
        "rssmb100a",
        "--sensor",
        str(sensor),
        "--power",
        "6",
    )
    assert parse_arm((tmp_path / "arm.csv").read_text()) == [
        (hz, LEVEL_DBM) for hz in FREQUENCIES_HZ
    ]
    assert generator.calls[:4] == [
        ("open",),
        ("preset",),
        ("frequency", 2e6),
        ("power", 6.0),
    ]
    assert generator.calls[-2:] == [("output", False), ("close",)]
    out = capsys.readouterr().out
    assert "2 MHz: meter -10.00 dBm, level -10.00 dBm (cal factor nearest" in out
    assert f"88 readings written to {tmp_path / 'arm.csv'}" in out


def test_cli_measure_splitter_arm_writes_over_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    (tmp_path / "arm.csv").write_text("kept")
    generator = Generator()
    monkeypatch.setattr(generators, "generator", lambda name, settings: generator)
    with pytest.raises(FileExistsError, match="arm.csv: there already"):
        hp_8560e.main(
            [
                "measure-splitter-arm",
                str(tmp_path / "arm.csv"),
                "--siggen",
                "rssmb100a",
                "--sensor",
                str(sensor),
            ]
        )
    assert (tmp_path / "arm.csv").read_text() == "kept"
    assert generator.calls == []


def test_cli_measure_splitter_arm_refuses_a_level_before_the_generator_is_opened(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    generator = Generator()
    monkeypatch.setattr(generators, "generator", lambda name, settings: generator)
    with pytest.raises(ValueError, match="power 11.0 dBm not from"):
        hp_8560e.main(
            [
                "measure-splitter-arm",
                str(tmp_path / "arm.csv"),
                "--siggen",
                "rssmb100a",
                "--sensor",
                str(sensor),
                "--power",
                "11",
            ]
        )
    assert generator.calls == []
    assert not (tmp_path / "arm.csv").exists()


def passes(tmp_path: Path) -> tuple[Path, Path]:
    """A pass on the meter's arm at LEVEL_DBM and one on the analyzer's,
    PAD_DB below it."""
    meter_arm, analyzer_arm = tmp_path / "meter_arm.csv", tmp_path / "analyzer_arm.csv"
    meter_arm.write_text(arm_csv(arm_readings(LEVEL_DBM)))
    analyzer_arm.write_text(arm_csv(arm_readings(LEVEL_DBM - PAD_DB)))
    return meter_arm, analyzer_arm


def test_cli_reduce_splitter_writes_a_table_measure_flatness_reads(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def refuse(backend: str) -> None:
        raise AssertionError("opened")

    monkeypatch.setattr(pyvisa, "ResourceManager", refuse)
    meter_arm, analyzer_arm = passes(tmp_path)
    table = tmp_path / "splitter.csv"
    assert (
        hp_8560e.main(
            ["reduce-splitter", str(meter_arm), str(analyzer_arm), str(table)]
        )
        == 0
    )
    assert parse_splitter(table.read_text()) == [(hz, -PAD_DB) for hz in FREQUENCIES_HZ]
    out = capsys.readouterr().out
    assert "2 MHz: -10.00 dB" in out
    assert f"88 ratios, -10.00 to -10.00 dB, written to {table}" in out
    # The table, with readings the pad's loss higher at the meter, gives the
    # errors of the readings without either.
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    padded = [
        Reading(
            frequency_hz=r.frequency_hz,
            meter_dBm=r.meter_dBm + PAD_DB,
            analyzer_dBm=r.analyzer_dBm,
            old_dac=r.old_dac,
        )
        for r in readings()
    ]
    (tmp_path / "readings.csv").write_text(readings_csv(padded, serial_number=SERIAL))
    (tmp_path / "dump.bin").write_bytes(DUMP)
    assert (
        hp_8560e.main(
            [
                "reduce-flatness",
                str(tmp_path / "readings.csv"),
                str(tmp_path / "dump.bin"),
                "--out-dir",
                str(tmp_path),
                "--sensor",
                str(sensor),
                "--splitter-table",
                str(table),
            ]
        )
        == 0
    )
    new = (tmp_path / f"{NAME}_flatness_reduced_eerom.bin").read_bytes()
    assert dac_words(new) == corrected()


def test_cli_reduce_splitter_refuses_passes_at_other_frequencies(
    tmp_path: Path,
) -> None:
    meter_arm, analyzer_arm = passes(tmp_path)
    analyzer_arm.write_text(arm_csv(arm_readings(LEVEL_DBM)[:-1]))
    with pytest.raises(ValueError, match="not at the same frequencies"):
        hp_8560e.main(
            [
                "reduce-splitter",
                str(meter_arm),
                str(analyzer_arm),
                str(tmp_path / "splitter.csv"),
            ]
        )
    assert not (tmp_path / "splitter.csv").exists()


def test_cli_reduce_splitter_names_the_file_that_is_not_a_pass(tmp_path: Path) -> None:
    meter_arm, analyzer_arm = passes(tmp_path)
    analyzer_arm.write_text("frequency_hz,ratio_dB\n1,2\n")
    with pytest.raises(ValueError, match="analyzer_arm.csv: not a pass"):
        hp_8560e.main(
            [
                "reduce-splitter",
                str(meter_arm),
                str(analyzer_arm),
                str(tmp_path / "splitter.csv"),
            ]
        )


def test_cli_reduce_splitter_refuses_one_pass_given_for_both_arms(
    tmp_path: Path,
) -> None:
    meter_arm, _ = passes(tmp_path)
    with pytest.raises(ValueError, match="given for both arms"):
        hp_8560e.main(
            [
                "reduce-splitter",
                str(meter_arm),
                str(meter_arm),
                str(tmp_path / "splitter.csv"),
            ]
        )
    assert not (tmp_path / "splitter.csv").exists()


def test_cli_reduce_splitter_writes_over_nothing(tmp_path: Path) -> None:
    meter_arm, analyzer_arm = passes(tmp_path)
    kept = meter_arm.read_text()
    with pytest.raises(FileExistsError, match="meter_arm.csv: there already"):
        hp_8560e.main(
            ["reduce-splitter", str(meter_arm), str(analyzer_arm), str(meter_arm)]
        )
    assert meter_arm.read_text() == kept


class Correcting(Meter):
    """A meter with a channel offset on."""

    def corrections(self) -> Corrections:
        return Corrections(cal_factor_percent=100, channel_offset_dB=10)


def test_a_meter_that_corrects_is_refused_before_anything_is_sent() -> None:
    resource = Swept8560E()
    analyzer = HP8560E(FakeManager(resource), RESOURCE).open()
    sent = len(resource.written)
    generator = Generator()
    with pytest.raises(CorrectionOn):
        measure(
            analyzer,
            generator,
            Correcting(),
            sensor=FLAT_SENSOR,
            splitter=EVEN,
            image=DUMP,
        )
    with pytest.raises(CorrectionOn):
        measure_arm(generator, Correcting(), sensor=FLAT_SENSOR)
    assert len(resource.written) == sent
    assert generator.calls == []


def test_cli_measure_splitter_arm_reads_an_e4418b(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, site_settings: Config
) -> None:
    sensor = tmp_path / "sensor.toml"
    sensor.write_text(SENSOR_TOML)
    meter = FakeE4418B(*[str(LEVEL_DBM)] * (2 * len(FREQUENCIES_HZ)))
    manager = FakeManager(meter)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    monkeypatch.setattr(generators, "generator", lambda name, settings: Generator())
    out = tmp_path / "arm.csv"
    argv = ["measure-splitter-arm", str(out), "--siggen", "rssmb100a"]
    argv += ["--sensor", str(sensor), "--meter-model", "hpe4418b"]
    assert hp_8560e.main(argv) == 0
    assert parse_arm(out.read_text()) == [(hz, LEVEL_DBM) for hz in FREQUENCIES_HZ]
    assert [name for name, _ in manager.opened] == [
        site_settings.resource(hp_e4418b.CONFIG_SECTION)
    ]
