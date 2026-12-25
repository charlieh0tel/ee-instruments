"""The 8560E's flatness (frequency response) correction: measured, and a new
configuration memory image computed.  Nothing is written to the analyzer.

The configuration memory (an EEPROM, 0xFF0000 to 0xFF1FFF as the processor
addresses it) holds a flatness table at 0xFF108A: 705 entries of 3 bytes, a
big-endian 16-bit DAC word then an auxiliary byte, through 0xFF18CC.
0xFF18CD is padding; the checksum is a big-endian 16-bit word at 0xFF18CE.
The 8560E uses entries 0 to 87 (0xFF108A to 0xFF1191), at
`FREQUENCIES_HZ`: 2, 6, 10, 27, 44, 61 and 78 MHz, then 90 to 2890 MHz in
35 MHz steps.  The rest of the table is another model's, and is left as it
is, as are the auxiliary bytes.  The layout is from an analysis of the
8560E's firmware; the checksum and the table's entries match this
8560E's dump, cal_backups/8560E_SN3517A01898_20261202_eerom.bin.

The checksum (`checksum()`) runs over 0xFF108A to 0xFF18CC: from 1, each
byte is added with the carry out of the last addition, kept to 16 bits.

The RF gain slope, a signed big-endian 16-bit word at 0xFF1062 (-952 on
this 8560E), is 1000 times the DAC counts per 0.01 dB of level.  No
checksum covers it, so `check_image()` refuses one outside
`RF_GAIN_SLOPES`; a wrong one within them is not caught.  An error
e, the true level less the analyzer's in 0.01 dB, takes a DAC word to the
word plus `round(slope * e / 1000)` (Python's `round()`, half to even),
which `corrected_dac()` refuses outside `DAC_RANGE`.  The firmware (971024)
steps the word the same way in its own adjustment (ta_rf_gain_converge,
0x10DCE2), but truncates toward zero: one count apart at most.

`measure()`: a signal generator into a power splitter, one arm to a power
sensor on a power meter, the other to the analyzer's input.  First it checks
the generator, the level against it and the sensor's maximum, the sweeps,
and that no more than the reference level can reach the analyzer's input
(`check_input()`: the splitter is passive, so its arms carry no more between
them than the generator gives), and has the meter not correct its readings,
or refuses it if it cannot (`meter_correction.uncorrected()`); presets the
analyzer and the generator, whose output the preset turns off; zeroes the
meter; turns the output on at the generator's level; then at each frequency
sets the generator, waits `SETTLE_S`, sweeps `SPAN_HZ` about it with 10 dB
of attenuation, a `RESOLUTION_BANDWIDTH_HZ` resolution bandwidth, the log
display at `DIVISION_DB` dB a division and the reference level given, reads
the peak marker, then the meter (settled, its cal factor at 100%).  It raises
if the peak is more than `PEAK_OFFSET_HZ` from the generator's frequency,
above the reference level or not above the bottom of the display,
`DIVISION_DB * DIVISIONS` dB below it.  REF LVL CAL is not touched.  The
generator's output is turned off after.

`reduce()` corrects each meter reading by the sensor's cal factor at the
frequency (`cal_factor()`: linear between the label's points; outside them
the nearest point's, which the table records) and adds the splitter's arm
ratio (`splitter_dB()`: the analyzer's arm less the meter's, in dB, one
ratio for every frequency or linear between a table's), which gives the
level at the analyzer's input.  The error is that less the analyzer's
reading: above zero the analyzer reads low, below zero high, which
`off()` and `reads()` put in words.  The DAC words correct each error less
the error at 300 MHz
(entry 13), whose word so stays as it is: the level there is the
reference level calibration's (RLCAL), adjusted on the 300 MHz
calibrator.  A relative error beyond `MAX_ERROR_DB` raises, as a cable or
a setting gone wrong would make it.  `flatness_image()` writes the new DAC words into a
copy of the image and stores its checksum; `verify()` raises
`ImageError` unless the checksum recomputes and only the 8560E's entries
and the checksum differ.

The splitter's table is made from two passes of `measure_arm()`, the
same sensor on the meter's arm and then on the end of the analyzer's arm
(its pad and cable with it), the other arm terminated: the generator
checked (`check_generator()`), then the meter as above, the generator
preset, the meter zeroed, the output on at the level, then at each of
`FREQUENCIES_HZ` the meter read and corrected by the sensor's cal factor.
No analyzer is used.  `arm_csv()` writes a
pass and `parse_arm()` reads it; `arm_ratios()` is the analyzer's arm
less the meter's at each frequency, and refuses passes not at the same
frequencies; `splitter_csv()` writes what `parse_splitter()` reads.

Each CSV file begins with a comment line of the revision that wrote it
(`csv_comments`), which the parsers skip; the table's second comment line is
`ERROR_SIGN`, which way its errors are.  The readings file
(`readings_writer()`, a row at a time) and the table file (`table_csv()`)
start each row with the analyzer's serial number.  The table has a row for
each frequency: the meter's reading, the cal factor and where it came from,
the splitter ratio, the level at the input, the analyzer's reading, the
error, the error less the error at 300 MHz, the old and the new DAC word.  A
reading holds the DAC word its entry had when it was taken, `old_dac` in
both files.  `parse_readings()` reads back the serial number, the frequency,
the meter's and the analyzer's readings and the DAC word of a table or a
readings file, so the reduction can be done again from them and a dump;
`parse_table()` reads back a table's points, to 0.001 dB, which
`hp_8560e_flatness_report` draws.  `reduce()` refuses a dump whose serial
number (at 0xFF1000, ASCII, `dump_serial()`) is not the readings', and one
whose DAC words are not: the errors are of those words, and would be
corrected twice in an image that has the correction.  The diff
(`diff_csv()`) is a row for each byte that changed: its address, the old
byte and the new.
"""

import contextlib
import csv
import io
import math
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import TextIO

from ee_instruments import csv_comments
from ee_instruments.meter_correction import uncorrected
from ee_instruments.power_meter import PowerMeter
from ee_instruments.rf_sensor import SensorInfo, check_power, corrected_dBm
from ee_instruments.signal_generator import SignalGenerator
from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    CenterSpan,
    Detector,
    SpectrumAnalyzer,
    Sweep,
)
from ee_instruments.units import HZ_PER_MHZ

# The configuration memory, as the processor addresses it: the serial
# number, the model and options, and the calibration constants (the
# flatness table among them).  The first
# half holds the addresses, a saved state and three copies of the elapsed
# time, whose low byte changes from one reading to the next; the serial
# number is halfway.
CONFIGURATION_MEMORY = range(0xFF0000, 0xFF2000)
# The flatness table: entries of a big-endian DAC word and an auxiliary
# byte.
TABLE_ADDRESS = 0xFF108A
ENTRY_BYTES = 3
DAC_BYTES = 2
TABLE_ENTRIES = 705
# What the checksum runs over: the whole table.
CHECKED = range(TABLE_ADDRESS, TABLE_ADDRESS + TABLE_ENTRIES * ENTRY_BYTES)
# The checksum, a big-endian word, and what it starts from.
CHECKSUM = range(0xFF18CE, 0xFF18D0)
CHECKSUM_START = 1
WORD_BITS = 16
WORD_MASK = (1 << WORD_BITS) - 1
# The serial number, ASCII, ended by a NUL where it is shorter (this
# 8560E's dump, decoded: cal_backups/8560E_SN3517A01898_20261202_eerom.txt).
SERIAL_NUMBER = range(0xFF1000, 0xFF100C)
SERIAL_END = b"\x00"
# The RF gain slope, a signed big-endian word: 1000 times the DAC counts
# per 0.01 dB of level.
RF_GAIN_SLOPE = range(0xFF1062, 0xFF1064)
SLOPE_SCALE = 1000
# What the slope can be: what the firmware (971024) takes when it measures
# one (rf_gain_slope_cal, 0x28EB0; the limits, cal_limits_8560e, 0x765C).  It
# does not check one it loads.
# About -1000 is expected: a count is about 0.01 dB (service guide,
# 08560-90157, p. 100).
RF_GAIN_SLOPES = range(-1600, -530 + 1)
# The error's unit in the slope: 0.01 dB.
ERROR_UNITS_PER_DB = 100
# The frequencies of the 8560E's entries, 0 to 87, in order.
FIRST_FREQUENCIES_MHZ = (2, 6, 10, 27, 44, 61, 78)
STEPPED_MHZ = range(90, 2891, 35)
FREQUENCIES_HZ = tuple(
    mhz * HZ_PER_MHZ for mhz in (*FIRST_FREQUENCIES_MHZ, *STEPPED_MHZ)
)
# The entry the errors are taken relative to: 300 MHz, the frequency of
# the calibrator the reference level is adjusted on (RLCAL).
REFERENCE_HZ = 300 * HZ_PER_MHZ
REFERENCE_ENTRY = FREQUENCIES_HZ.index(REFERENCE_HZ)
# The bytes of the 8560E's entries.
USED = range(TABLE_ADDRESS, TABLE_ADDRESS + len(FREQUENCIES_HZ) * ENTRY_BYTES)
# What a new image may differ from the old in.
CHANGEABLE = (USED, CHECKSUM)
# What a corrected DAC word may be: what the firmware's own adjustment keeps
# to (971024: ta_rf_gain_converge, 0x10DCE2), of the DAC's 0 to 4095.
DAC_RANGE = range(0x50, 0xFAF + 1)
# An error less the error at REFERENCE_HZ larger than this, dB, is taken
# for a fault of the setup.
MAX_ERROR_DB = 3.0
# The log display of a sweep, dB a division: the finest there is (LG, user's
# guide, 08560-90158, p. 498).  The marker's amplitude is in steps of 0.017
# dB at it and 0.17 dB at the preset's 10 dB (p. 59), where a DAC count is
# 0.0105 dB at a slope of -952.  The peak has to be
# within the display's DIVISIONS of the reference level.
DIVISION_DB = 1
DIVISIONS = 10

# The sweep at each frequency: span, attenuation, resolution bandwidth.
SPAN_HZ = 100e3
ATTENUATION_DB = 10
RESOLUTION_BANDWIDTH_HZ = 3e3
# How far from the generator's frequency the peak may be read: the
# analyzer's readout, 1% of the span, 15% of the bandwidth and 10 Hz
# (calibration guide, 08560-90171, pp. 65 and 66), 1.5 kHz, and its
# reference's part of the frequency, 12 kHz at 2.89 GHz for Option 103 a
# year after it was set (4e-6), less without it.  Both instruments run on
# their own references.
PEAK_OFFSET_HZ = 15e3
# How long the generator is given at a new frequency before a reading.
SETTLE_S = 1.0
# The generator's level and the reference level unless told: about -10 dBm
# at the input through a resistive splitter's 6 dB.
POWER_DBM = -4.0
REFERENCE_LEVEL_DBM = -5.0

# A readings file's columns, and the table's, which has them too.
READING_COLUMNS = (
    "serial_number",
    "frequency_hz",
    "meter_dBm",
    "analyzer_dBm",
    "old_dac",
)
TABLE_COLUMNS = (
    "serial_number",
    "frequency_hz",
    "meter_dBm",
    "cal_factor_percent",
    "cal_factor_source",
    "splitter_dB",
    "input_dBm",
    "analyzer_dBm",
    "error_dB",
    "relative_error_dB",
    "old_dac",
    "new_dac",
)
# Which way the table's errors are: its second comment line.
ERROR_SIGN = (
    "error_dB: the level at the input less the analyzer's reading; above zero"
    " the analyzer reads low, below zero high; relative_error_dB: error_dB"
    " less error_dB at 300 MHz"
)
DIFF_COLUMNS = ("address", "old", "new")
# A splitter ratio table's columns.
SPLITTER_COLUMNS = ("frequency_hz", "ratio_dB")
# The columns of one pass of a sensor on a splitter's arm.
ARM_COLUMNS = (
    "frequency_hz",
    "meter_dBm",
    "cal_factor_percent",
    "cal_factor_source",
    "level_dBm",
)


class ImageError(RuntimeError):
    """An image is not what it must be: its checksum does not recompute,
    its RF gain slope cannot be one, or it differs from the old where it must not."""


@dataclass(frozen=True, kw_only=True)
class Reading:
    """What was read at one frequency."""

    frequency_hz: float
    # The meter's reading, its cal factor at 100%.
    meter_dBm: float
    # The analyzer's peak marker.
    analyzer_dBm: float
    # The entry's DAC word in the analyzer's memory as it was read.
    old_dac: int


@dataclass(frozen=True, kw_only=True)
class CalFactor:
    """A sensor's cal factor at a frequency, and which label points it is
    from."""

    percent: float
    source: str


@dataclass(frozen=True, kw_only=True)
class ArmReading:
    """What a sensor on a splitter's arm read at one frequency."""

    frequency_hz: float
    # The meter's reading, its cal factor at 100%.
    meter_dBm: float
    cal_factor: CalFactor
    # The reading corrected by the cal factor: the level at the sensor.
    level_dBm: float


@dataclass(frozen=True, kw_only=True)
class Point:
    """A row of the table: a reading reduced."""

    reading: Reading
    cal_factor: CalFactor
    splitter_dB: float
    # The level at the analyzer's input; that less the analyzer's reading;
    # and that less the error at REFERENCE_HZ, which the DAC word corrects.
    input_dBm: float
    error_dB: float
    relative_error_dB: float
    new_dac: int


def _word(image: bytes, addresses: range, *, signed: bool = False) -> int:
    offset = addresses.start - CONFIGURATION_MEMORY.start
    return int.from_bytes(image[offset : offset + len(addresses)], "big", signed=signed)


def checksum(data: bytes) -> int:
    """The flatness table's checksum of `data`: from CHECKSUM_START, each
    byte added with the carry out of the addition before, kept to 16
    bits."""
    total, carry = CHECKSUM_START, 0
    for byte in data:
        added = total + byte + carry
        carry = added >> WORD_BITS
        total = added & WORD_MASK
    return total


def _checked(image: bytes) -> bytes:
    offset = CHECKED.start - CONFIGURATION_MEMORY.start
    return image[offset : offset + len(CHECKED)]


def check_image(image: bytes) -> None:
    """Raises ImageError for an image that is not the configuration
    memory's size, whose stored checksum is not its table's, or whose RF
    gain slope, which no checksum covers, is not in RF_GAIN_SLOPES."""
    if len(image) != len(CONFIGURATION_MEMORY):
        raise ImageError(f"{len(image)} bytes, not {len(CONFIGURATION_MEMORY)}")
    stored, computed = _word(image, CHECKSUM), checksum(_checked(image))
    if stored != computed:
        raise ImageError(
            f"stored checksum {stored:#06x}, and the table's is {computed:#06x}"
        )
    if (slope := rf_gain_slope(image)) not in RF_GAIN_SLOPES:
        raise ImageError(
            f"RF gain slope {slope}, not from {RF_GAIN_SLOPES[0]} to"
            f" {RF_GAIN_SLOPES[-1]}"
        )


def dump_serial(image: bytes) -> str:
    """The serial number an image holds.  Raises ImageError for one that is
    empty or not printable ASCII."""
    offset = SERIAL_NUMBER.start - CONFIGURATION_MEMORY.start
    raw = image[offset : offset + len(SERIAL_NUMBER)].partition(SERIAL_END)[0]
    if not raw or not raw.isascii() or not raw.decode("ascii").isprintable():
        raise ImageError(f"no serial number at {SERIAL_NUMBER.start:#08x}: {raw!r}")
    return raw.decode("ascii")


def rf_gain_slope(image: bytes) -> int:
    """1000 times the DAC counts per 0.01 dB of level."""
    return _word(image, RF_GAIN_SLOPE, signed=True)


def dac_words(image: bytes) -> list[int]:
    """The DAC word of each of the 8560E's entries."""
    return [
        _word(image, range(address, address + DAC_BYTES))
        for address in USED[::ENTRY_BYTES]
    ]


def corrected_dac(*, old_dac: int, slope: int, error_dB: float) -> int:
    """The DAC word that corrects an error, the true level less the
    analyzer's.  Raises ValueError for one outside DAC_RANGE, which would
    leave part of the error."""
    dac = old_dac + round(slope * error_dB * ERROR_UNITS_PER_DB / SLOPE_SCALE)
    if dac not in DAC_RANGE:
        raise ValueError(
            f"DAC word {dac} for an error of {error_dB:+.2f} dB, not from"
            f" {DAC_RANGE[0]} to {DAC_RANGE[-1]}"
        )
    return dac


def cal_factor(sensor: SensorInfo, frequency_hz: float) -> CalFactor:
    """The sensor's cal factor at a frequency: linear between its label's
    points, and outside them the nearest point's."""
    points = sorted(sensor.cal_points)
    low, high = points[0], points[-1]
    if not low.hz <= frequency_hz <= high.hz:
        nearest = low if frequency_hz < low.hz else high
        return CalFactor(
            percent=nearest.cf_percent,
            source=f"nearest, label {nearest.hz / HZ_PER_MHZ:g} MHz",
        )
    below, above = sensor.bracket(frequency_hz)
    source = (
        f"label {below.hz / HZ_PER_MHZ:g} MHz"
        if below == above
        else f"label {below.hz / HZ_PER_MHZ:g} to {above.hz / HZ_PER_MHZ:g} MHz"
    )
    return CalFactor(percent=sensor.cf_at(frequency_hz), source=source)


def splitter_dB(ratios: Sequence[tuple[float, float]], frequency_hz: float) -> float:
    """The splitter's arm ratio at a frequency, the analyzer's arm less the
    meter's, from (frequency in Hz, dB) in rising frequency: with one, its
    ratio at every frequency; with more, linear between them.  Raises
    ValueError outside them, or for none."""
    if not ratios:
        raise ValueError("no splitter ratio")
    if len(ratios) == 1:
        return ratios[0][1]
    for (low_hz, low_dB), (high_hz, high_dB) in zip(ratios, ratios[1:], strict=False):
        if low_hz <= frequency_hz <= high_hz:
            fraction = (frequency_hz - low_hz) / (high_hz - low_hz)
            return low_dB + fraction * (high_dB - low_dB)
    raise ValueError(
        f"{frequency_hz:g} Hz is outside the splitter's {ratios[0][0]:g} to"
        f" {ratios[-1][0]:g} Hz"
    )


def parse_splitter(text: str) -> list[tuple[float, float]]:
    """A splitter ratio table: CSV with SPLITTER_COLUMNS, frequencies
    rising.  Raises ValueError for any other."""
    reader = csv.DictReader(csv_comments.uncommented(io.StringIO(text)))
    if reader.fieldnames is None or not set(SPLITTER_COLUMNS) <= set(reader.fieldnames):
        raise ValueError(f"not a splitter table with {', '.join(SPLITTER_COLUMNS)}")
    ratios = [(float(row["frequency_hz"]), float(row["ratio_dB"])) for row in reader]
    if not ratios:
        raise ValueError("no splitter ratio")
    if any(b[0] <= a[0] for a, b in zip(ratios, ratios[1:], strict=False)):
        raise ValueError("the splitter table's frequencies do not rise")
    return ratios


def off(error_dB: float) -> str:
    """An error in words, to 0.01 dB: how far the analyzer reads low (an
    error above zero) or high (below zero)."""
    size = f"{abs(error_dB):.2f} dB"
    if float(size.split(maxsplit=1)[0]) == 0:
        return f"{size} off"
    return f"{size} {'low' if error_dB > 0 else 'high'}"


def reads(*, error_dB: float, relative_error_dB: float) -> str:
    """A point's two errors in words."""
    return (
        f"the analyzer reads {off(error_dB)}, {off(relative_error_dB)} relative"
        " to 300 MHz"
    )


def reduce(
    readings: Sequence[Reading],
    *,
    serial_number: str,
    image: bytes,
    sensor: SensorInfo,
    splitter: Sequence[tuple[float, float]],
) -> list[Point]:
    """Each reading corrected, and the DAC word that corrects its entry's
    error less the error at REFERENCE_HZ.
    Raises ImageError as check_image() or dump_serial() does; ValueError
    for an image of another serial number than the readings', readings not
    at FREQUENCIES_HZ, in order, an image whose DAC words are not those the
    readings were taken with, an error less the error at REFERENCE_HZ
    beyond MAX_ERROR_DB, or a DAC word corrected_dac() refuses."""
    check_image(image)
    if (dumped := dump_serial(image)) != serial_number:
        raise ValueError(
            f"the dump is of serial number {dumped}, the readings of {serial_number}"
        )
    if [r.frequency_hz for r in readings] != list(FREQUENCIES_HZ):
        raise ValueError(
            f"readings not at the 8560E's {len(FREQUENCIES_HZ)} frequencies, in order"
        )
    if changed := [
        r.frequency_hz
        for r, dac in zip(readings, dac_words(image), strict=True)
        if r.old_dac != dac
    ]:
        raise ValueError(
            f"{len(changed)} of the dump's DAC words, the first at"
            f" {changed[0]:g} Hz, are not those the readings were taken with"
        )
    # Each reading's cal factor, splitter ratio, input level and error.
    corrected = []
    for reading in readings:
        factor = cal_factor(sensor, reading.frequency_hz)
        ratio_dB = splitter_dB(splitter, reading.frequency_hz)
        input_dBm = corrected_dBm(reading.meter_dBm, factor.percent) + ratio_dB
        error_dB = input_dBm - reading.analyzer_dBm
        corrected.append((reading, factor, ratio_dB, input_dBm, error_dB))
    reference_dB = corrected[REFERENCE_ENTRY][-1]
    for reading, *_, error_dB in corrected:
        if abs(error_dB - reference_dB) > MAX_ERROR_DB:
            raise ValueError(
                f"{reading.frequency_hz:g} Hz: "
                + reads(error_dB=error_dB, relative_error_dB=error_dB - reference_dB)
                + f", beyond {MAX_ERROR_DB:g} dB; check the setup"
            )
    slope = rf_gain_slope(image)
    return [
        Point(
            reading=reading,
            cal_factor=factor,
            splitter_dB=ratio_dB,
            input_dBm=input_dBm,
            error_dB=error_dB,
            relative_error_dB=error_dB - reference_dB,
            new_dac=corrected_dac(
                old_dac=reading.old_dac,
                slope=slope,
                error_dB=error_dB - reference_dB,
            ),
        )
        for reading, factor, ratio_dB, input_dBm, error_dB in corrected
    ]


def flatness_image(image: bytes, dacs: Sequence[int]) -> bytes:
    """A copy of the image with the 8560E's entries' DAC words, their
    auxiliary bytes kept, and the table's checksum stored.  Raises
    ValueError, for a word outside DAC_RANGE or not one for each entry;
    ImageError as check_image() does."""
    check_image(image)
    if len(dacs) != len(FREQUENCIES_HZ):
        raise ValueError(f"{len(dacs)} DAC words, not {len(FREQUENCIES_HZ)}")
    if outside := [dac for dac in dacs if dac not in DAC_RANGE]:
        raise ValueError(
            f"DAC words outside {DAC_RANGE[0]} to {DAC_RANGE[-1]}: {outside}"
        )
    new = bytearray(image)
    for address, dac in zip(USED[::ENTRY_BYTES], dacs, strict=True):
        offset = address - CONFIGURATION_MEMORY.start
        new[offset : offset + DAC_BYTES] = dac.to_bytes(DAC_BYTES, "big")
    offset = CHECKSUM.start - CONFIGURATION_MEMORY.start
    new[offset : offset + len(CHECKSUM)] = checksum(_checked(bytes(new))).to_bytes(
        len(CHECKSUM), "big"
    )
    return bytes(new)


def diff(old: bytes, new: bytes) -> list[tuple[int, int, int]]:
    """Each byte that differs: its address, the old byte and the new.
    Raises ImageError for images of different sizes."""
    if len(old) != len(new):
        raise ImageError(f"images of {len(old)} and {len(new)} bytes")
    return [
        (address, a, b)
        for address, a, b in zip(CONFIGURATION_MEMORY, old, new, strict=False)
        if a != b
    ]


def verify(old: bytes, new: bytes) -> None:
    """Raises ImageError unless the new image's checksum recomputes and it
    differs from the old only in CHANGEABLE."""
    check_image(new)
    if strays := [
        address
        for address, _, _ in diff(old, new)
        if not any(address in changeable for changeable in CHANGEABLE)
    ]:
        raise ImageError(
            "changed outside the 8560E's flatness entries and the checksum: "
            + ", ".join(f"{address:#08x}" for address in strays)
        )


def most_at_input_dBm(*, power_dBm: float, ratio_dB: float) -> float:
    """The most that can reach the analyzer's input, the generator at a
    level into a passive splitter of an arm ratio (`splitter_dB()`): the
    two arms carry no more between them than the generator gives."""
    return power_dBm - 10 * math.log10(1 + 10 ** (-ratio_dB / 10))


def check_input(
    *,
    splitter: Sequence[tuple[float, float]],
    power_dBm: float,
    reference_level_dBm: float,
) -> None:
    """Raises ValueError unless what can reach the analyzer's input
    (`most_at_input_dBm()`) is at most the reference level at each of
    FREQUENCIES_HZ, or for a frequency outside the splitter's table.
    Nothing is sent."""
    most = [
        (most_at_input_dBm(power_dBm=power_dBm, ratio_dB=splitter_dB(splitter, f)), f)
        for f in FREQUENCIES_HZ
    ]
    if over := [each for each in most if not each[0] <= reference_level_dBm]:
        most_dBm, frequency_hz = max(over)
        raise ValueError(
            f"{frequency_hz:g} Hz: the generator at {power_dBm:g} dBm can put"
            f" {most_dBm:.2f} dBm at the analyzer's input, above the reference"
            f" level, {reference_level_dBm:g} dBm"
        )


def check(
    analyzer: SpectrumAnalyzer,
    generator: SignalGenerator,
    *,
    sensor: SensorInfo,
    splitter: Sequence[tuple[float, float]],
    power_dBm: float,
    reference_level_dBm: float,
) -> None:
    """Raises ValueError for a frequency or a level the generator cannot
    make, a level above the sensor's maximum (the splitter's loss is not
    counted), a level `check_input()` refuses, or a sweep the analyzer
    cannot.  Nothing is sent."""
    check_generator(generator, sensor=sensor, power_dBm=power_dBm)
    check_input(
        splitter=splitter,
        power_dBm=power_dBm,
        reference_level_dBm=reference_level_dBm,
    )
    for frequency_hz in FREQUENCIES_HZ:
        analyzer.check_sweep(
            sweep(frequency_hz=frequency_hz, reference_level_dBm=reference_level_dBm)
        )


def check_generator(
    generator: SignalGenerator, *, sensor: SensorInfo, power_dBm: float
) -> None:
    """Raises ValueError for a frequency of FREQUENCIES_HZ the generator
    cannot make, a level it is not specified for at one of them
    (`check_power_at()`), or a level above the sensor's maximum (the
    splitter's loss is not counted).  Nothing is sent."""
    check_power(sensor, power_dBm, "the generator's level")
    low_hz, high_hz = generator.FREQUENCY_RANGE_HZ
    if beyond := [f for f in FREQUENCIES_HZ if not low_hz <= f <= high_hz]:
        raise ValueError(
            f"the generator makes {low_hz / HZ_PER_MHZ:g} to"
            f" {high_hz / HZ_PER_MHZ:g} MHz, not"
            f" {', '.join(f'{f / HZ_PER_MHZ:g}' for f in beyond)} MHz"
        )
    for frequency_hz in FREQUENCIES_HZ:
        generator.check_power_at(power_dBm=power_dBm, frequency_hz=frequency_hz)


def sweep(*, frequency_hz: float, reference_level_dBm: float) -> Sweep:
    """The sweep about one frequency."""
    return Sweep(
        frequency=CenterSpan(center_hz=frequency_hz, span_hz=SPAN_HZ),
        reference_level_dBm=reference_level_dBm,
        detector=Detector.NORMAL,
        attenuation_dB=ATTENUATION_DB,
        resolution_bandwidth_hz=RESOLUTION_BANDWIDTH_HZ,
        division_dB=DIVISION_DB,
    )


@contextlib.contextmanager
def _source(generator: SignalGenerator, meter: PowerMeter) -> Iterator[None]:
    """The generator preset (output off, no modulation), the meter zeroed,
    then the first of FREQUENCIES_HZ set, for a block that turns the
    output on (`_start()`); the output is off after it, whatever happens.
    No level is set here: on a generator whose level turns the output on
    (hp_8662a) that would be the output on."""
    generator.system_preset()
    meter.zero_meter()
    try:
        generator.set_frequency(FREQUENCIES_HZ[0])
        yield
    finally:
        generator.set_output(False)


def _start(generator: SignalGenerator, *, power_dBm: float) -> None:
    """Set the level, then turn the output on."""
    generator.set_power(power_dBm)
    generator.set_output(True)


def _tune(generator: SignalGenerator, frequency_hz: float) -> None:
    """Set the generator's frequency and give it SETTLE_S."""
    generator.set_frequency(frequency_hz)
    time.sleep(SETTLE_S)


def measure(
    analyzer: SpectrumAnalyzer,
    generator: SignalGenerator,
    meter: PowerMeter,
    *,
    sensor: SensorInfo,
    splitter: Sequence[tuple[float, float]],
    image: bytes,
    power_dBm: float = POWER_DBM,
    reference_level_dBm: float = REFERENCE_LEVEL_DBM,
    report: Callable[[Reading], None] | None = None,
) -> list[Reading]:
    """Preset the analyzer and the generator (output off, no modulation),
    zero the meter, set the first sweep, ATTENUATION_DB included, before
    the output is on, then read the meter and the analyzer at each of
    FREQUENCIES_HZ; `report` takes each reading as it is made.  The
    generator's output is off after.  `image` is the analyzer's
    configuration memory, whose DAC words the readings are taken with.
    Raises ImageError as check_image() does and ValueError for what
    `check()` refuses, before anything is sent, CorrectionOn, before the
    analyzer and
    the generator are sent anything, for a meter `uncorrected()`
    refuses, and ValueError for a peak more than PEAK_OFFSET_HZ
    from the generator's frequency, above the reference
    level, not above the bottom of the display or not in dBm."""
    check(
        analyzer,
        generator,
        sensor=sensor,
        splitter=splitter,
        power_dBm=power_dBm,
        reference_level_dBm=reference_level_dBm,
    )
    check_image(image)
    readings = []
    with uncorrected(meter):
        analyzer.preset()
        with _source(generator, meter):
            # The attenuation set before the level, which is the output on on
            # a generator whose level turns it on.
            analyzer.set_sweep(
                sweep(
                    frequency_hz=FREQUENCIES_HZ[0],
                    reference_level_dBm=reference_level_dBm,
                )
            )
            _start(generator, power_dBm=power_dBm)
            for frequency_hz, old_dac in zip(
                FREQUENCIES_HZ, dac_words(image), strict=True
            ):
                _tune(generator, frequency_hz)
                analyzer.set_sweep(
                    sweep(
                        frequency_hz=frequency_hz,
                        reference_level_dBm=reference_level_dBm,
                    )
                )
                analyzer.take_sweep()
                peak = analyzer.find_peak()
                if peak.unit != AmplitudeUnit.DBM:
                    raise ValueError(f"the peak is in {peak.unit}, not dBm")
                if abs(peak.frequency_hz - frequency_hz) > PEAK_OFFSET_HZ:
                    raise ValueError(
                        f"{frequency_hz:g} Hz: the peak is at"
                        f" {peak.frequency_hz:.0f} Hz, more than"
                        f" {PEAK_OFFSET_HZ:g} Hz away: not the generator's"
                    )
                if peak.amplitude > reference_level_dBm:
                    raise ValueError(
                        f"{frequency_hz:g} Hz: the peak, {peak.amplitude:g} dBm, is"
                        f" above the reference level, {reference_level_dBm:g} dBm"
                    )
                floor_dBm = reference_level_dBm - DIVISION_DB * DIVISIONS
                if peak.amplitude <= floor_dBm:
                    raise ValueError(
                        f"{frequency_hz:g} Hz: the peak, {peak.amplitude:g} dBm, is not"
                        f" above the bottom of the display, {floor_dBm:g} dBm"
                    )
                reading = Reading(
                    frequency_hz=frequency_hz,
                    meter_dBm=meter.read_with_settling_dBm(),
                    analyzer_dBm=peak.amplitude,
                    old_dac=old_dac,
                )
                readings.append(reading)
                if report is not None:
                    report(reading)
    return readings


def measure_arm(
    generator: SignalGenerator,
    meter: PowerMeter,
    *,
    sensor: SensorInfo,
    power_dBm: float = POWER_DBM,
    report: Callable[[ArmReading], None] | None = None,
) -> list[ArmReading]:
    """One pass of a sensor on a splitter's arm: preset the generator
    (output off, no modulation), zero the meter, then read it at each of
    FREQUENCIES_HZ, corrected by the sensor's cal factor; `report` takes
    each reading as it is made.  The generator's output is off after.
    Raises ValueError, before anything is sent, for what
    `check_generator()` refuses, and CorrectionOn, before the generator is
    sent anything, for a meter `uncorrected()` refuses."""
    check_generator(generator, sensor=sensor, power_dBm=power_dBm)
    readings = []
    with uncorrected(meter), _source(generator, meter):
        _start(generator, power_dBm=power_dBm)
        for frequency_hz in FREQUENCIES_HZ:
            _tune(generator, frequency_hz)
            meter_dBm = meter.read_with_settling_dBm()
            factor = cal_factor(sensor, frequency_hz)
            reading = ArmReading(
                frequency_hz=frequency_hz,
                meter_dBm=meter_dBm,
                cal_factor=factor,
                level_dBm=corrected_dBm(meter_dBm, factor.percent),
            )
            readings.append(reading)
            if report is not None:
                report(reading)
    return readings


def arm_ratios(
    meter_arm: Sequence[tuple[float, float]],
    analyzer_arm: Sequence[tuple[float, float]],
) -> list[tuple[float, float]]:
    """The splitter's arm ratio at each frequency, the analyzer's arm less
    the meter's, from the (frequency in Hz, level in dBm) of a pass on
    each.  Raises ValueError for passes not at the same frequencies, in
    order."""
    if [hz for hz, _ in meter_arm] != [hz for hz, _ in analyzer_arm]:
        raise ValueError("the two passes are not at the same frequencies, in order")
    return [
        (hz, analyzer_dBm - meter_dBm)
        for (hz, meter_dBm), (_, analyzer_dBm) in zip(
            meter_arm, analyzer_arm, strict=True
        )
    ]


def _row_writer(
    out: TextIO, columns: Sequence[str], *, note: str | None = None
) -> Callable[[Sequence[object]], object]:
    """Write to `out` the revision's comment line, a comment line of `note`
    and the header, and return what writes a row."""
    out.write(csv_comments.revision())
    if note is not None:
        out.write(csv_comments.line(note))
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    return writer.writerow


def _csv(
    columns: Sequence[str], rows: list[Sequence[object]], *, note: str | None = None
) -> str:
    """CSV after the revision's comment line and a comment line of `note`."""
    text = io.StringIO()
    write_row = _row_writer(text, columns, note=note)
    for row in rows:
        write_row(row)
    return text.getvalue()


def readings_writer(out: TextIO, *, serial_number: str) -> Callable[[Reading], None]:
    """Begin a readings file of the analyzer of a serial number, CSV with
    READING_COLUMNS, and return what writes a reading to it, as read."""
    write_row = _row_writer(out, READING_COLUMNS)

    def write(r: Reading) -> None:
        write_row(
            (serial_number, r.frequency_hz, r.meter_dBm, r.analyzer_dBm, r.old_dac)
        )

    return write


def readings_csv(readings: Sequence[Reading], *, serial_number: str) -> str:
    """The text of a readings file (`readings_writer()`)."""
    text = io.StringIO()
    write = readings_writer(text, serial_number=serial_number)
    for reading in readings:
        write(reading)
    return text.getvalue()


def table_csv(points: Sequence[Point], *, serial_number: str) -> str:
    """The table of the analyzer of a serial number as CSV, TABLE_COLUMNS,
    after a comment line of ERROR_SIGN: the readings as read, what is
    computed to 0.001 dB."""
    return _csv(
        TABLE_COLUMNS,
        [
            (
                serial_number,
                p.reading.frequency_hz,
                p.reading.meter_dBm,
                f"{p.cal_factor.percent:.3f}",
                p.cal_factor.source,
                f"{p.splitter_dB:.3f}",
                f"{p.input_dBm:.3f}",
                p.reading.analyzer_dBm,
                f"{p.error_dB:.3f}",
                f"{p.relative_error_dB:.3f}",
                p.reading.old_dac,
                p.new_dac,
            )
            for p in points
        ],
        note=ERROR_SIGN,
    )


def parse_readings(text: str) -> tuple[str, list[Reading]]:
    """The analyzer's serial number and the readings of a table or a
    readings file: READING_COLUMNS of each row.  Raises ValueError for a
    file without them, or with no row, or with more than one serial
    number."""
    serial_number, rows = _serial_rows(text, READING_COLUMNS)
    return serial_number, [_reading(row) for row in rows]


def parse_table(text: str) -> tuple[str, list[Point]]:
    """The analyzer's serial number and the points of a table, as
    table_csv() writes it.  Raises ValueError as parse_readings() does, for
    a file without TABLE_COLUMNS."""
    serial_number, rows = _serial_rows(text, TABLE_COLUMNS)
    return serial_number, [
        Point(
            reading=_reading(row),
            cal_factor=CalFactor(
                percent=float(row["cal_factor_percent"]),
                source=row["cal_factor_source"],
            ),
            splitter_dB=float(row["splitter_dB"]),
            input_dBm=float(row["input_dBm"]),
            error_dB=float(row["error_dB"]),
            relative_error_dB=float(row["relative_error_dB"]),
            new_dac=int(row["new_dac"]),
        )
        for row in rows
    ]


def _serial_rows(text: str, columns: Sequence[str]) -> tuple[str, list[dict[str, str]]]:
    """The one serial number and the rows of a CSV file with `columns`.
    Raises ValueError for a file without them, with no row, or with more
    than one serial number."""
    reader = csv.DictReader(csv_comments.uncommented(io.StringIO(text)))
    if reader.fieldnames is None or not set(columns) <= set(reader.fieldnames):
        raise ValueError(f"not a table with {', '.join(columns)}")
    rows = list(reader)
    serials = sorted({row["serial_number"] for row in rows})
    if len(serials) != 1:
        raise ValueError(f"not one serial number: {serials}")
    return serials[0], rows


def _reading(row: dict[str, str]) -> Reading:
    """A row's READING_COLUMNS."""
    return Reading(
        frequency_hz=float(row["frequency_hz"]),
        meter_dBm=float(row["meter_dBm"]),
        analyzer_dBm=float(row["analyzer_dBm"]),
        old_dac=int(row["old_dac"]),
    )


def arm_csv(readings: Sequence[ArmReading]) -> str:
    """A pass on a splitter's arm as CSV, ARM_COLUMNS: the readings as
    read, what is computed to 0.001 dB."""
    return _csv(
        ARM_COLUMNS,
        [
            (
                r.frequency_hz,
                r.meter_dBm,
                f"{r.cal_factor.percent:.3f}",
                r.cal_factor.source,
                f"{r.level_dBm:.3f}",
            )
            for r in readings
        ],
    )


def parse_arm(text: str) -> list[tuple[float, float]]:
    """The (frequency in Hz, level in dBm) of a pass on a splitter's arm,
    as arm_csv() writes it.  Raises ValueError for a file without
    ARM_COLUMNS, or with no row."""
    reader = csv.DictReader(csv_comments.uncommented(io.StringIO(text)))
    if reader.fieldnames is None or not set(ARM_COLUMNS) <= set(reader.fieldnames):
        raise ValueError(f"not a pass with {', '.join(ARM_COLUMNS)}")
    levels = [(float(row["frequency_hz"]), float(row["level_dBm"])) for row in reader]
    if not levels:
        raise ValueError("no reading")
    return levels


def splitter_csv(ratios: Sequence[tuple[float, float]]) -> str:
    """A splitter ratio table as CSV, SPLITTER_COLUMNS, the ratios to
    0.001 dB: what parse_splitter() reads."""
    return _csv(SPLITTER_COLUMNS, [(hz, f"{ratio_dB:.3f}") for hz, ratio_dB in ratios])


def diff_csv(changes: Sequence[tuple[int, int, int]]) -> str:
    """The diff as CSV, DIFF_COLUMNS, in hexadecimal."""
    return _csv(
        DIFF_COLUMNS,
        [(f"{a:#08x}", f"{old:#04x}", f"{new:#04x}") for a, old, new in changes],
    )
