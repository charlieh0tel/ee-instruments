import dataclasses
import html
import logging
import math
import random
import re
import statistics
import sys
import xml.etree.ElementTree
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import matplotlib.axes
import pytest
import pyvisa
from fake_hp_8560e import RESOURCE, Fake8560E
from fake_scpi import FakeManager
from test_hp_8560e import CHECKED

from ee_instruments import csv_comments, hp_8560e, phase_noise, phase_noise_file
from ee_instruments.hp_8560e import HP8560E, TERMINATOR, TRACE_POINTS, own_noise
from ee_instruments.phase_noise import (
    CSV_HEADER,
    Carrier,
    CarrierLostError,
    CrossCheck,
    Decade,
    Flag,
    PhaseNoise,
    Point,
    Run,
    Settings,
    Spur,
)
from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    Detector,
    MarkerState,
    Trace,
)

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

# The bench's analyzer: its sidebands are the improved ones, its displayed
# noise the early one.
SERIAL = "3517A01898"
NOISE = own_noise(SERIAL)
CARRIER_HZ = 300e6
CARRIER = Carrier(frequency_hz=CARRIER_HZ, level_dBm=-10.0)
# What is added to a reading in each resolution bandwidth: 2.5 dB less ten
# times the log of 1.055 or 1.128 times the bandwidth.
# What the noise's power in each resolution bandwidth is over its density:
# ten times the log of 1.055 or 1.128 times the bandwidth.
NOISE_BANDWIDTHS_DB = {
    10.0: 10.2325,
    100.0: 20.2325,
    300.0: 25.2943,
    1e3: 30.5231,
    3e3: 35.2943,
    30e3: 45.2943,
}
# What noise on the log display reads low, smoothed or its mean in dB
# taken.
LOG_LOW_DB = 2.5
# How many sweeps a decade's trace is the mean of, by its resolution
# bandwidth: 8 through the digital filters.
SWEEPS = {10.0: 8, 100.0: 8, 300.0: 1, 1e3: 1, 3e3: 1, 30e3: 1}
# What is added to a reading in each resolution bandwidth.
CORRECTIONS_DB = {
    bandwidth: LOG_LOW_DB - over for bandwidth, over in NOISE_BANDWIDTHS_DB.items()
}
# The resolution bandwidth each decade is swept with, by its first offset:
# a tenth of it through the digital filters, a thirtieth through the
# analog ones.
BANDWIDTHS_HZ = {100.0: 10.0, 1e3: 100.0, 10e3: 300.0, 100e3: 3e3, 1e6: 30e3}
# The units a command's value ends with, the longest first.
UNITS = ("DBM", "DB", "HZ", "S")


def vco(offset_hz: float) -> float:
    """A noisy source: -60 dBc/Hz at 1 kHz, falling 20 dB a decade."""
    return -60.0 - 20.0 * math.log10(offset_hz / 1e3)


# How many samples of the noise a trace point of a single sweep of the fake
# is the mean of, in dB, by its resolution bandwidth, when the fake's noise
# is random.  As the bench's traces: the digital bandwidths' points single
# samples, the four-pole ones' 1.9 dB rms.
NOISE_LOOKS = {10.0: 1, 100.0: 1, 300.0: 8, 1e3: 8, 3e3: 8, 30e3: 8}
# How far, in trace points, the fake's random noise through a digital
# filter is alike: the standard deviation of the Gaussian weights that
# make each sample of those around it.  It gives the dB of neighboring
# points about the correlation a 10 Hz trace of the bench's had less its
# slope's, 0.90, 0.69, 0.41 and 0.18 at 1 to 4 points: 0.88, 0.68, 0.48
# and 0.32.
NOISE_ALIKE_POINTS = 3.2
NOISE_KERNEL_REACH = 12


def tone_amplitude(
    *, offset_hz: float, bandwidth_hz: float, tones: list[tuple[float, float]]
) -> float:
    """What each tone, an offset and a level in dBc, adds at an offset as
    the resolution bandwidth's filter passes it, as an amplitude against
    the carrier's."""
    return math.fsum(
        10 ** ((tone_dBc + NOISE.skirt_dB(bandwidth_hz, abs(offset_hz - tone_hz))) / 20)
        for tone_hz, tone_dBc in tones
    )


def with_tones(
    reading_dBc: float,
    *,
    offset_hz: float,
    bandwidth_hz: float,
    tones: list[tuple[float, float]],
) -> float:
    """A reading against the carrier with the power of each tone."""
    amplitude = tone_amplitude(
        offset_hz=offset_hz, bandwidth_hz=bandwidth_hz, tones=tones
    )
    return 10 * math.log10(10 ** (reading_dBc / 10) + amplitude**2)


def noise_samples(
    chance: random.Random, bandwidth_hz: float, points: int = TRACE_POINTS
) -> list[list[complex]]:
    """Random noise of unit mean power for a sweep's trace points: for each
    of the `NOISE_LOOKS` a point is the mean of, a sample a point, those of
    a digital bandwidth alike over `NOISE_ALIKE_POINTS`."""

    def white(count: int) -> list[complex]:
        deviation = math.sqrt(0.5)
        return [
            complex(chance.gauss(0.0, deviation), chance.gauss(0.0, deviation))
            for _ in range(count)
        ]

    looks = NOISE_LOOKS[bandwidth_hz]
    if SWEEPS[bandwidth_hz] == 1:
        return [white(points) for _ in range(looks)]
    reach = NOISE_KERNEL_REACH
    weights = [
        math.exp(-(lag**2) / (2 * NOISE_ALIKE_POINTS**2))
        for lag in range(-reach, reach + 1)
    ]
    scale = math.sqrt(math.fsum(weight**2 for weight in weights))
    sampled = []
    for _ in range(looks):
        raw = white(points + 2 * reach)
        sampled.append(
            [
                sum(
                    w * z
                    for w, z in zip(weights, raw[at : at + 2 * reach + 1], strict=True)
                )
                / scale
                for at in range(points)
            ]
        )
    return sampled


def sampled_dBc(power_dBc: float, amplitude: float, samples: list[complex]) -> float:
    """The mean, in dB, of readings of a tone's amplitude on noise of a mean
    power, one for each of the noise's samples."""
    deviation = 10 ** (power_dBc / 20)
    return math.fsum(
        20 * math.log10(abs(amplitude + deviation * sample)) for sample in samples
    ) / len(samples)


class FakeSource(Fake8560E):
    """An 8560E with a carrier at its input: a peak search finds the next
    of `carriers`, the last one from then on, and a sweep with the sample
    detector leaves the trace `model` gives, in dBc/Hz against offset,
    read as the analyzer would read it in the resolution bandwidth set.
    Without `chance` every sweep reads the same, `LOG_LOW_DB` low; with it
    the noise is random, `noise_samples()`.
    The noise marker reads `model` at its frequency, `marker_error_dB`
    high.  A trace point below the display's bottom edge, the reference
    level less 100 dB, is held at the edge, as the analyzer holds it, or
    read as `below_screen_dBm` where that is set."""

    def __init__(
        self, model: Callable[[float], float] = vco, level_dBm: float = -10.0
    ) -> None:
        super().__init__()
        self.model = model
        # Where each peak search finds the carrier, and at what level.
        self.carriers = [CARRIER_HZ]
        self.levels = [level_dBm]
        # Where the last peak search found it.
        self.found = (CARRIER_HZ, level_dBm)
        # What ST? answers after each sweep with the sample detector, the
        # last from then on.
        self.sweep_times = ["1"]
        self.marker_error_dB = 0.0
        # What a trace point below the screen reads, dBm, if not the edge.
        self.below_screen_dBm: float | None = None
        # Steady signals beside the carrier: each one's offset, Hz, and
        # level, dBc.
        self.tones: list[tuple[float, float]] = []
        # What makes the noise random, if anything does.
        self.chance: random.Random | None = None
        # How many sweeps of the decade set have been taken.
        self.swept = 0
        # What a peak-detected sweep from 0 Hz reads, dBm: the LO's
        # feedthrough as the bench's 8560E reads it at 10 dB, then noise.
        self.band = [-22.7] + [-90.0] * (TRACE_POINTS - 1)
        self.answers.update({"AUNITS?": "DBM", "ST?": "1", "SER?": SERIAL})
        self.answers["REV?"] = "971024"

    def _write(self, message: str) -> None:
        super()._write(message)
        command = message.removesuffix(TERMINATOR)
        header, _, value = command.partition(" ")
        for unit in UNITS:
            if value.endswith(unit) and value != unit:
                self.answers[f"{header}?"] = value.removesuffix(unit)
                break
        if header in ("CF", "SP") and {"CF?", "SP?"} <= self.answers.keys():
            center, span = float(self.answers["CF?"]), float(self.answers["SP?"])
            self.answers["FA?"] = str(center - span / 2)
            self.answers["FB?"] = str(center + span / 2)
        # Coupled, the sweep time is still a number.
        if value == "AUTO":
            self.answers["ST?"] = self.sweep_times[0]
        if header == "FA":
            self.swept = 0
        if header == "MKN":
            self.answers["MKF?"] = self.answers["MKN?"]
        if command == "MKNOISE ON":
            carrier, level = self.found
            offset = float(self.answers["MKF?"]) - carrier
            self.answers["MKA?"] = str(
                level + self.model(offset) + self.marker_error_dB
            )
        if command == "MKPK HI":
            self.found = (self.carriers[0], self.levels[0])
            self.answers["MKF?"] = str(self.carriers[0])
            self.answers["MKA?"] = str(self.levels[0])
            if len(self.carriers) > 1:
                self.carriers.pop(0)
            if len(self.levels) > 1:
                self.levels.pop(0)
        # Only the band sweep starts at 0 Hz.
        if command == "TS" and float(self.answers["FA?"]) == 0.0:
            self.answers["TRA?"] = ",".join(f"{p:.2f}" for p in self.band)
        if command == "TS" and self.answers.get("DET?") == "SMP":
            self.answers["ST?"] = self.sweep_times[0]
            if len(self.sweep_times) > 1:
                self.sweep_times.pop(0)
            self.answers["TRA?"] = ",".join(f"{p:.2f}" for p in self._screened())

    def _screened(self) -> list[float]:
        """`_trace()` as the display holds it."""
        edge = float(self.answers["RL?"]) - hp_8560e.DISPLAY_RANGE_DB
        below = edge if self.below_screen_dBm is None else self.below_screen_dBm
        return [below if level < edge else level for level in self._trace()]

    def _trace(self) -> list[float]:
        start, stop = float(self.answers["FA?"]), float(self.answers["FB?"])
        carrier, level = self.found
        bandwidth = float(self.answers["RB?"])
        step = (stop - start) / (TRACE_POINTS - 1)
        offsets = [start + at * step - carrier for at in range(TRACE_POINTS)]
        self.swept += 1
        if self.chance is None:
            return [
                level
                + with_tones(
                    self.model(offset) - CORRECTIONS_DB[bandwidth],
                    offset_hz=offset,
                    bandwidth_hz=bandwidth,
                    tones=self.tones,
                )
                for offset in offsets
            ]
        samples = noise_samples(self.chance, bandwidth)
        return [
            level
            + sampled_dBc(
                self.model(offset) + NOISE_BANDWIDTHS_DB[bandwidth],
                tone_amplitude(
                    offset_hz=offset, bandwidth_hz=bandwidth, tones=self.tones
                ),
                [look[at] for look in samples],
            )
            for at, offset in enumerate(offsets)
        ]


def source(resource: FakeSource | None = None) -> tuple[HP8560E, FakeSource]:
    resource = resource or FakeSource()
    return HP8560E(FakeManager(resource), RESOURCE).open(), resource


def decade_trace(
    decade_hz: float,
    model: Callable[[float], float],
    carrier: Carrier = CARRIER,
    bandwidth_hz: float | None = None,
) -> Trace:
    """The trace of a decade of `model`, as read in its bandwidth or the
    one given."""
    start, stop = (
        carrier.frequency_hz + decade_hz,
        carrier.frequency_hz + 10 * decade_hz,
    )
    step = (stop - start) / (TRACE_POINTS - 1)
    correction = CORRECTIONS_DB[bandwidth_hz or BANDWIDTHS_HZ[decade_hz]]
    return Trace(
        start_hz=start,
        stop_hz=stop,
        amplitudes=tuple(
            carrier.level_dBm + model(decade_hz + at * step) - correction
            for at in range(TRACE_POINTS)
        ),
        unit=AmplitudeUnit.DBM,
    )


def reduced(trace: Trace, decade_hz: float = 1e3, **changes: object) -> list[Point]:
    arguments: dict[str, object] = {
        "carrier": CARRIER,
        "decade_hz": decade_hz,
        "bandwidth_hz": BANDWIDTHS_HZ[decade_hz],
        "attenuation_dB": 10,
        "reference_level_dBm": -20.0,
        "noise": NOISE,
        **changes,
    }
    return phase_noise.reduce(trace, **arguments)  # type: ignore[arg-type]


def point(offset_hz: float, noise_dBc_Hz: float, *flags: Flag) -> Point:
    return Point(
        offset_hz=offset_hz,
        noise_dBc_Hz=noise_dBc_Hz,
        resolution_bandwidth_hz=BANDWIDTHS_HZ[
            10.0 ** math.floor(math.log10(offset_hz))
        ],
        trace_points=30,
        analyzer_dBc_Hz=-110.0,
        flags=frozenset(flags),
    )


def test_decades_are_each_decades_first_offset() -> None:
    assert phase_noise.decades(min_offset_hz=100.0, max_offset_hz=1e6) == (
        100.0,
        1e3,
        10e3,
        100e3,
    )
    assert phase_noise.decades(min_offset_hz=1e6, max_offset_hz=10e6) == (1e6,)


@pytest.mark.parametrize(
    ("low", "high", "why"),
    [
        (10.0, 1e6, "not rising within"),
        (100.0, 100e6, "not rising within"),
        (1e3, 1e3, "not rising within"),
        (1e4, 1e3, "not rising within"),
        (300.0, 1e6, "not a power of ten"),
        (100.0, 5e5, "not a power of ten"),
        (0.0, 1e6, "not a power of ten"),
        (-100.0, 1e6, "not a power of ten"),
    ],
)
def test_offsets_that_are_no_decades_are_refused(
    low: float, high: float, why: str
) -> None:
    with pytest.raises(ValueError, match=why):
        phase_noise.decades(min_offset_hz=low, max_offset_hz=high)


@pytest.mark.parametrize(("bandwidth_hz", "correction"), CORRECTIONS_DB.items())
def test_the_correction_is_the_log_displays_less_the_noise_bandwidths(
    bandwidth_hz: float, correction: float
) -> None:
    assert NOISE.correction_dB(bandwidth_hz) == pytest.approx(correction, abs=1e-4)


def test_a_decade_is_8_sweeps_where_the_video_bandwidth_does_not_smooth() -> None:
    assert phase_noise.AVERAGED_SWEEPS == 8
    assert [NOISE.sweeps(bandwidth) for bandwidth in (1.0, 10.0, 100.0)] == [8, 8, 8]
    assert [NOISE.sweeps(bandwidth) for bandwidth in (300.0, 3e3, 2e6)] == [1, 1, 1]
    assert [SWEEPS[bandwidth] for bandwidth in BANDWIDTHS_HZ.values()] == [
        NOISE.sweeps(bandwidth) for bandwidth in BANDWIDTHS_HZ.values()
    ]


def test_traces_are_averaged_in_power_point_by_point() -> None:
    def trace(*amplitudes: float, start_hz: float = 1e6) -> Trace:
        return Trace(
            start_hz=start_hz,
            stop_hz=2e6,
            amplitudes=amplitudes,
            unit=AmplitudeUnit.DBM,
        )

    # 0 dBm and -10 dBm are 0.55 mW: -2.596 dBm, not the -5 dBm of their dB.
    mean = phase_noise.average([trace(0.0, -30.0, -50.0), trace(-10.0, -30.0, -60.0)])
    assert mean.amplitudes == pytest.approx((-2.5964, -30.0, -52.5964), abs=1e-4)
    assert (mean.start_hz, mean.stop_hz, mean.unit) == (1e6, 2e6, AmplitudeUnit.DBM)
    # One is itself, to the bit.
    one = trace(-95.17, -101.33)
    assert phase_noise.average([one]) is one
    with pytest.raises(ValueError, match="no trace"):
        phase_noise.average([])
    with pytest.raises(ValueError, match="not of the same sweep"):
        phase_noise.average([trace(0.0, 0.0), trace(0.0, 0.0, 0.0)])
    with pytest.raises(ValueError, match="not of the same sweep"):
        phase_noise.average([trace(0.0, 0.0), trace(0.0, 0.0, start_hz=1.5e6)])
    volts = dataclasses.replace(one, unit=AmplitudeUnit.VOLT)
    with pytest.raises(ValueError, match="not dBm"):
        phase_noise.average([one, volts])


def test_the_noise_bandwidth_is_wider_for_the_analog_filters() -> None:
    assert NOISE.noise_bandwidth_hz(100.0) == pytest.approx(105.5)
    assert NOISE.noise_bandwidth_hz(300.0) == pytest.approx(338.4)


@pytest.mark.parametrize(
    ("level", "attenuation"),
    [(-30.0, 10), (-10.0, 10), (0.0, 10), (0.1, 20), (10.0, 20), (20.0, 30)],
)
def test_the_attenuation_keeps_the_mixer_at_minus_10_dbm_or_less(
    level: float, attenuation: int
) -> None:
    assert phase_noise.attenuation_for(level, HP8560E.ATTENUATIONS_DB) == attenuation


class Lower(HP8560E):
    """An analyzer whose highest reference level is 20 dB under its
    attenuation, as an SSA3000X Plus's."""

    MAX_REFERENCE_OVER_ATTENUATION_DB = -20.0


def test_the_most_at_the_mixer_is_what_the_attenuation_leaves_on_the_display() -> None:
    assert phase_noise.max_mixer_dBm(HP8560E) == -10.0
    assert phase_noise.max_mixer_dBm(Lower) == -20.0


def test_a_carrier_is_found_below_the_highest_reference_level() -> None:
    resource = FakeSource(level_dBm=-5.0)
    analyzer = Lower(FakeManager(resource), RESOURCE).open()
    carrier, attenuation = phase_noise.find_carrier(
        analyzer, near_hz=CARRIER_HZ, attenuation_dB=None
    )
    assert (carrier.level_dBm, attenuation) == (-5.0, 20)
    with pytest.raises(ValueError, match="-15 dBm at the mixer, above -20"):
        phase_noise.find_carrier(analyzer, near_hz=CARRIER_HZ, attenuation_dB=10)


def test_a_signal_in_the_band_is_against_the_analyzers_own_limit() -> None:
    resource = FakeSource()
    resource.band = [-15.0] + [-90.0] * (TRACE_POINTS - 1)
    phase_noise.check_band(source(resource)[0], 0)
    with pytest.raises(ValueError, match="above -20"):
        phase_noise.check_band(Lower(FakeManager(resource), RESOURCE).open(), 0)


def test_the_cross_check_of_a_marker_that_sweeps_is_of_its_own_sweep() -> None:
    class Sweeping(HP8560E):
        NOISE_MARKER_SWEEPS = True

        def read_noise_marker(self, *, frequency_hz: float) -> MarkerState:
            resource.model = lambda offset_hz: -80.0
            self.take_sweep()
            return super().read_noise_marker(frequency_hz=frequency_hz)

    resource = FakeSource()
    analyzer = Sweeping(FakeManager(resource), RESOURCE).open()
    measured = phase_noise.measure(
        analyzer,
        NOISE,
        carrier_hz=CARRIER_HZ,
        min_offset_hz=1e3,
        max_offset_hz=10e3,
        cross_check_marker=True,
    )
    assert measured.cross_checks[0].noise_dBc_Hz == pytest.approx(-80.0, abs=0.01)


def test_a_carrier_no_attenuation_suits_is_refused() -> None:
    with pytest.raises(ValueError, match="no attenuation"):
        phase_noise.attenuation_for(61.0, HP8560E.ATTENUATIONS_DB)


def test_the_sidebands_are_as_specified_and_straight_between() -> None:
    assert NOISE.sideband_dBc_Hz(100.0, 1e9) == -88.0
    assert NOISE.sideband_dBc_Hz(1e3, 300e6) == -97.0
    assert NOISE.sideband_dBc_Hz(100e3, 300e6) == -117.0
    # Half way, in the log of the offset, from -88 to -97 and from -97 to
    # -113.
    assert NOISE.sideband_dBc_Hz(10**2.5, 300e6) == pytest.approx(-92.5)
    assert NOISE.sideband_dBc_Hz(10**3.5, 300e6) == pytest.approx(-105.0)
    assert NOISE.sideband_dBc_Hz(99.0, 300e6) is None
    assert NOISE.sideband_dBc_Hz(100.1e3, 300e6) is None


def test_the_sidebands_have_their_allowances_above_1_ghz() -> None:
    # 5.2, 2.5 and 3.0 dB for each GHz above 1 GHz, and 2 dB whatever.
    assert NOISE.sideband_dBc_Hz(100.0, 2e9) == pytest.approx(-82.8)
    assert NOISE.sideband_dBc_Hz(10e3, 2.9e9) == pytest.approx(-113.0 + 2.5 * 1.9)
    assert NOISE.sideband_dBc_Hz(30e3, 2e9) == pytest.approx(-110.0)
    assert NOISE.sideband_dBc_Hz(100e3, 1.5e9) == pytest.approx(-115.0)


def test_the_displayed_noise_is_read_as_the_measurement_reads() -> None:
    # -145 dBm in 1 Hz, 10 dB of attenuation, a carrier of -10 dBm, and the
    # correction of a 1 Hz bandwidth: 2.5 dB less 0.23.
    broadband = NOISE.broadband_dBc_Hz(
        tuned_hz=300e6, carrier_dBm=-10.0, attenuation_dB=10
    )
    assert broadband == pytest.approx(-145.0 + 10 + 10 + 2.2675, abs=1e-4)
    assert NOISE.broadband_dBc_Hz(
        tuned_hz=5e6, carrier_dBm=0.0, attenuation_dB=10
    ) == pytest.approx(-140.0 + 10 + 2.2675, abs=1e-4)
    assert NOISE.displayed_dBm_Hz(5e6) == pytest.approx(-140.0 + 2.2675, abs=1e-4)
    # 100 dB of display at 10 dB a division.
    assert NOISE.bottom_dBm(-60.0) == -150.0
    # Held to 1 dB above the edge.
    assert NOISE.held(-159.0, -60.0)
    assert not NOISE.held(-158.9, -60.0)
    with pytest.raises(ValueError, match="no displayed noise for -1.0 Hz"):
        NOISE.displayed_dBm_Hz(-1.0)


def test_the_displayed_noise_at_an_offset_is_where_the_analyzer_is_tuned() -> None:
    """A 6 MHz carrier's offset of 5 MHz is read at 11 MHz, in the step
    from 10 MHz, not in the carrier's."""
    assert NOISE.own_dBc_Hz(
        5e6, carrier_hz=6e6, carrier_dBm=0.0, attenuation_dB=10
    ) == pytest.approx(-145.0 + 10 + 2.2675, abs=1e-4)
    assert NOISE.own_dBc_Hz(
        3e6, carrier_hz=6e6, carrier_dBm=0.0, attenuation_dB=10
    ) == pytest.approx(-140.0 + 10 + 2.2675, abs=1e-4)


def test_the_analyzers_own_noise_is_the_greater_of_the_two() -> None:
    own = {
        offset: NOISE.own_dBc_Hz(
            offset, carrier_hz=300e6, carrier_dBm=-10.0, attenuation_dB=10
        )
        for offset in (1e3, 500e3)
    }
    assert own[1e3] == -97.0
    assert own[500e3] == pytest.approx(-122.7325, abs=1e-4)
    # A weak carrier under much attenuation: the displayed noise is the
    # greater even where a sideband is specified.
    assert NOISE.own_dBc_Hz(
        100e3, carrier_hz=300e6, carrier_dBm=-40.0, attenuation_dB=30
    ) == pytest.approx(-72.7325, abs=1e-4)


def test_an_earlier_analyzer_has_higher_sidebands_and_a_later_one_less_noise() -> None:
    early, late = own_noise("3310A00123"), own_noise("3632A00001")
    assert early.sideband_dBc_Hz(100.0, 1e9) == -80.0
    assert early.sideband_dBc_Hz(100e3, 1e9) == -113.0
    assert early.sideband_dBc_Hz(100e3, 2e9) == pytest.approx(-110.5)
    assert early.sideband_dBc_Hz(1e3, 1e9) == -97.0
    assert late.sideband_dBc_Hz(100.0, 1e9) == -88.0
    assert early.displayed_noise_dBm[0] == (10e6, -145.0)
    assert late.displayed_noise_dBm[0] == (10e6, -151.0)
    assert NOISE.displayed_noise_dBm[0] == (10e6, -145.0)


def test_a_serial_number_without_a_prefix_is_logged_and_taken_for_early(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        assert own_noise("answer to SER?") == own_noise("0000A00000")
    assert "has no prefix" in caplog.text


def test_a_spur_stands_above_the_median_around_it() -> None:
    amplitudes = [-80.0] * 100
    amplitudes[40:43] = [-71.0, -60.0, -70.0]
    assert phase_noise.spurs(amplitudes, window=30) == {41, 42}
    assert phase_noise.spurs(amplitudes, window=30, criterion_dB=9.0) == {40, 41, 42}
    # A slope is no spur, nor is the trace's end.
    assert not phase_noise.spurs([-60.0 - 0.1 * at for at in range(100)], window=30)


def test_a_decade_is_reduced_to_its_bins_on_the_power_law() -> None:
    points = reduced(decade_trace(1e3, vco))
    assert len(points) == phase_noise.POINTS_PER_DECADE
    assert sum(p.trace_points for p in points) == TRACE_POINTS
    assert [p.offset_hz for p in points] == sorted(p.offset_hz for p in points)
    assert 1e3 < points[0].offset_hz < points[-1].offset_hz < 10e3
    for found in points:
        assert found.noise_dBc_Hz == pytest.approx(vco(found.offset_hz), abs=1e-4)
        assert found.resolution_bandwidth_hz == 100.0
        assert not found.flags
    assert points[0].analyzer_dBc_Hz == pytest.approx(
        NOISE.sideband_dBc_Hz(points[0].offset_hz, CARRIER_HZ)
    )


def test_fewer_bins_than_trace_points_and_bins_left_empty() -> None:
    assert len(reduced(decade_trace(1e3, vco), points_per_decade=1)) == 1
    # 2000 bins, narrower than the trace's step: each trace point has a bin
    # to itself, the first at the decade's start, and the rest are empty.
    fine = reduced(decade_trace(1e3, vco), points_per_decade=2000)
    assert len(fine) == TRACE_POINTS
    assert {p.trace_points for p in fine} == {1}
    assert fine[0].offset_hz == pytest.approx(1e3)
    assert fine[-1].offset_hz == pytest.approx(10e3)


def test_a_point_near_the_analyzers_noise_is_flagged() -> None:
    def quiet(offset_hz: float) -> float:
        """9 dB above the specified sideband below 3 kHz, 11 dB above it
        from there."""
        sideband = NOISE.sideband_dBc_Hz(offset_hz, CARRIER_HZ)
        assert sideband is not None
        return sideband + (9.0 if offset_hz < 3e3 else 11.0)

    points = reduced(decade_trace(1e3, quiet))
    flagged = [p for p in points if Flag.ANALYZER_NOISE in p.flags]
    assert flagged
    assert all(p.offset_hz < 3e3 for p in flagged)
    assert all(p.flags for p in points if p.offset_hz < 2.5e3)
    assert not any(p.flags for p in points if p.offset_hz > 3.5e3)


def test_a_bin_with_a_discrete_signal_is_flagged_a_spur() -> None:
    def peaked(offset_hz: float) -> float:
        """20 dB up over 6 trace points."""
        return vco(offset_hz) + (20.0 if abs(offset_hz - 5.3e3) < 50 else 0.0)

    points = reduced(decade_trace(1e3, peaked))
    flagged = [p for p in points if Flag.SPUR in p.flags]
    assert len(flagged) == 1
    assert flagged[0].offset_hz == pytest.approx(5.3e3, rel=0.1)
    # The bin's mean is of the rest of it: the source's noise.
    assert flagged[0].noise_dBc_Hz == pytest.approx(vco(flagged[0].offset_hz), abs=1e-4)


def test_a_spurs_trace_points_are_those_it_is_a_tenth_or_more_of() -> None:
    # -60 dBc on a point of a trace that reads -92.3 dBc: through the
    # 100 Hz Gaussian filter it is 42.3 dB down, a tenth of that reading,
    # 187 Hz out, and the 15 Hz trace points to 12 either side are its own.
    trace = toned(1e3, (3010.0, -60.0))
    found = phase_noise.find_spurs(trace, carrier=CARRIER, bandwidth_hz=100.0)
    theirs = phase_noise.spur_points(
        trace, found, carrier=CARRIER, bandwidth_hz=100.0, noise=NOISE
    )
    peak = round((3010.0 - 1e3) / 15.0)
    assert sorted(theirs) == list(range(peak - 12, peak + 13))
    # More than the points over the criterion, 10 dB above the median.
    assert phase_noise.spurs(trace.amplitudes, window=34) < theirs
    # A stronger one has more, and plain noise none.
    stronger = toned(1e3, (3010.0, -40.0))
    assert len(
        phase_noise.spur_points(
            stronger,
            phase_noise.find_spurs(stronger, carrier=CARRIER, bandwidth_hz=100.0),
            carrier=CARRIER,
            bandwidth_hz=100.0,
            noise=NOISE,
        )
    ) > len(theirs)
    plain = decade_trace(1e3, quiet)
    assert not phase_noise.spur_points(
        plain, [], carrier=CARRIER, bandwidth_hz=100.0, noise=NOISE
    )


def test_a_bins_mean_is_of_the_noise_beside_a_tone() -> None:
    plain = reduced(decade_trace(1e3, quiet))
    points = reduced(toned(1e3, (5305.0, -60.0)))
    assert [p.offset_hz for p in points] != [p.offset_hz for p in plain]
    flagged = [p for p in points if Flag.SPUR in p.flags]
    assert len(flagged) == 1
    (beside,) = [p for p in plain if abs(p.offset_hz / flagged[0].offset_hz - 1) < 0.05]
    # 25 of the bin's 41 trace points left out; what the tone is of the
    # rest, each under a tenth, raises the mean a tenth of a dB.
    assert (beside.trace_points, flagged[0].trace_points) == (41, 16)
    assert flagged[0].noise_dBc_Hz == pytest.approx(-110.0, abs=0.1)
    for reduced_point, without in zip(points, plain, strict=True):
        if reduced_point is not flagged[0]:
            assert reduced_point.noise_dBc_Hz == pytest.approx(-110.0, abs=0.02)
            assert reduced_point.trace_points == without.trace_points


def test_a_bin_that_is_all_a_spurs_has_no_noise_value() -> None:
    # A strong tone where the decade starts: the first bin's 9 trace points
    # and all but one of the second's are its own.
    points = reduced(toned(1e3, (1010.0, -40.0)))
    assert len(points) == phase_noise.POINTS_PER_DECADE
    first, second, third = points[:3]
    assert (first.noise_dBc_Hz, first.trace_points) == (None, 0)
    assert first.flags == {Flag.SPUR}
    # Where the bin is: the geometric mean of all its trace points.
    assert first.offset_hz == pytest.approx(1059.29, abs=0.01)
    assert second.trace_points == 1
    assert second.noise_dBc_Hz == pytest.approx(-110.0, abs=0.05)
    assert Flag.SPUR in second.flags
    assert Flag.SPUR not in third.flags
    assert third.trace_points == 10


def test_points_at_the_top_and_in_the_bottom_division_are_flagged() -> None:
    trace = decade_trace(1e3, vco)
    highest, lowest = max(trace.amplitudes), min(trace.amplitudes)
    top = reduced(trace, reference_level_dBm=highest)
    assert [Flag.TOP in p.flags for p in top] == [True] + [False] * (len(top) - 1)
    # The bottom division is from 90 to 100 dB below the reference level.
    bottom = reduced(trace, reference_level_dBm=lowest + 90.0)
    assert [Flag.BOTTOM in p.flags for p in bottom] == [False] * (len(bottom) - 1) + [
        True
    ]
    assert not any(p.flags for p in reduced(trace, reference_level_dBm=lowest + 89.9))


def test_a_filters_skirt_is_its_shapes() -> None:
    poles, gaussian = (
        phase_noise.Filter(poles=4, smoothed=True),
        phase_noise.Filter(poles=None, smoothed=False),
    )
    for shape in (poles, gaussian):
        assert shape.response_dB(0.0) == 0.0
        assert shape.response_dB(0.5) == pytest.approx(-3.0103, abs=1e-4)
    # Four synchronously tuned poles are 60 dB down 6.36 bandwidths out, a
    # 60 to 3 dB ratio of 12.7; a Gaussian filter 2.23 out, a ratio of 4.5.
    assert poles.response_dB(6.36) == pytest.approx(-60.0, abs=0.1)
    assert gaussian.response_dB(2.232) == pytest.approx(-60.0, abs=0.1)
    # As the 8560E's 1 kHz filter read its calibrator's carrier.
    assert NOISE.skirt_dB(1e3, 10592.92) == pytest.approx(-77.4, abs=0.05)
    assert NOISE.skirt_dB(1e3, 13368.06) == pytest.approx(-85.4, abs=0.05)
    assert NOISE.skirt_dB(100.0, 1e3) < -1000


@pytest.mark.parametrize(("decade_hz", "bandwidth_hz"), BANDWIDTHS_HZ.items())
def test_a_decades_bandwidth_keeps_the_carriers_skirt_off_the_display(
    decade_hz: float, bandwidth_hz: float
) -> None:
    assert (
        phase_noise.resolution_bandwidth_hz(
            decade_hz, bandwidths_hz=HP8560E.RESOLUTION_BANDWIDTHS_HZ, noise=NOISE
        )
        == bandwidth_hz
    )
    assert NOISE.skirt_dB(bandwidth_hz, decade_hz) <= -100.0


def test_a_decade_no_bandwidth_suits_is_refused() -> None:
    # A tenth of the first offset is all there is: its skirt is 75 dB down.
    assert NOISE.skirt_dB(1e3, 10e3) == pytest.approx(-75.4, abs=0.05)
    with pytest.raises(ValueError, match="no resolution bandwidth"):
        phase_noise.resolution_bandwidth_hz(10e3, bandwidths_hz=[1e3], noise=NOISE)
    with pytest.raises(ValueError, match="no resolution bandwidth"):
        phase_noise.resolution_bandwidth_hz(100.0, bandwidths_hz=[30.0], noise=NOISE)


def test_a_point_near_the_carrier_in_the_filters_skirt_is_flagged() -> None:
    # Swept with a tenth of the first offset, as the calibrator was: the
    # carrier through the skirt reads as -103.4 dBc/Hz at 10 kHz and as
    # -120, 10 dB below the source, 15.9 kHz out.
    def quiet(offset_hz: float) -> float:
        return -110.0

    trace = decade_trace(10e3, quiet, bandwidth_hz=1e3)
    points = reduced(trace, 10e3, bandwidth_hz=1e3)
    flagged = [p for p in points if Flag.CARRIER_SKIRT in p.flags]
    assert flagged == points[: len(flagged)]
    # The bins that start at 10, 11.2, 12.6, 14.1 and 15.8 kHz.
    assert len(flagged) == 5
    assert flagged[-1].offset_hz < 17.8e3
    # With a thirtieth, none.
    points = reduced(decade_trace(10e3, quiet), 10e3)
    assert not any(Flag.CARRIER_SKIRT in p.flags for p in points)


def quiet(offset_hz: float) -> float:
    """-110 dBc/Hz at every offset: -92 dBc in a 100 Hz bandwidth."""
    return -110.0


def toned(decade_hz: float, *tones: tuple[float, float]) -> Trace:
    """The trace of a decade of `quiet` with tones."""
    trace, bandwidth = decade_trace(decade_hz, quiet), BANDWIDTHS_HZ[decade_hz]
    offsets = [f - CARRIER_HZ for f in trace.frequencies_hz]
    return Trace(
        start_hz=trace.start_hz,
        stop_hz=trace.stop_hz,
        amplitudes=tuple(
            CARRIER.level_dBm
            + with_tones(
                amplitude - CARRIER.level_dBm,
                offset_hz=offset,
                bandwidth_hz=bandwidth,
                tones=list(tones),
            )
            for amplitude, offset in zip(trace.amplitudes, offsets, strict=True)
        ),
        unit=AmplitudeUnit.DBM,
    )


def found_in(decade_hz: float, *tones: tuple[float, float]) -> list[Spur]:
    return phase_noise.find_spurs(
        toned(decade_hz, *tones), carrier=CARRIER, bandwidth_hz=BANDWIDTHS_HZ[decade_hz]
    )


@pytest.mark.parametrize(
    ("decade_hz", "tone_hz", "tone_dBc"),
    [
        (1e3, 3010.0, -60.0),
        (1e3, 5.5e3, -55.0),
        (10e3, 31.6e3, -60.0),
        (100.0, 400.0, -45.5),
    ],
)
def test_a_tone_on_a_trace_point_is_a_spur_of_its_offset_and_level(
    decade_hz: float, tone_hz: float, tone_dBc: float
) -> None:
    """Its level against the carrier, with none of the noise's corrections:
    the noise under it, 30 dB down or more, adds a hundredth of a dB."""
    (found,) = found_in(decade_hz, (tone_hz, tone_dBc))
    assert found.offset_hz == pytest.approx(tone_hz)
    assert found.level_dBc == pytest.approx(tone_dBc, abs=0.01)
    assert found.resolution_bandwidth_hz == BANDWIDTHS_HZ[decade_hz]


def test_a_tone_near_the_noise_reads_high_by_the_noise() -> None:
    # 12 dB above the -92 dBc the noise reads in the bandwidth: their sum.
    (found,) = found_in(1e3, (5.5e3, -80.0))
    assert found.level_dBc == pytest.approx(-79.75, abs=0.01)


def test_a_tone_between_trace_points_reads_a_little_low_at_the_nearer() -> None:
    # The 1 kHz decade's trace points are 15 Hz apart, the 10 kHz decade's
    # 150 Hz, half the 300 Hz bandwidth: a quarter of a bandwidth from the
    # center its four poles pass 0.8 dB less.
    (spur,) = found_in(1e3, (3017.5, -60.0))
    assert spur.offset_hz in (pytest.approx(3010.0), pytest.approx(3025.0))
    assert spur.level_dBc == pytest.approx(-60.07, abs=0.01)
    (spur,) = found_in(10e3, (31.675e3, -60.0))
    assert abs(spur.offset_hz - 31.675e3) == pytest.approx(75.0)
    assert spur.level_dBc == pytest.approx(-60.79, abs=0.02)


def test_each_tone_is_one_spur_and_noise_alone_has_none() -> None:
    assert found_in(1e3) == []
    assert (
        phase_noise.find_spurs(
            decade_trace(1e3, vco), carrier=CARRIER, bandwidth_hz=100.0
        )
        == []
    )
    # Tones 3 bandwidths apart are two; the points of each over the
    # criterion, a dozen and more, are one.
    spurs = found_in(1e3, (2005.0, -50.0), (2305.0, -65.0), (8005.0, -70.0))
    assert [round(s.offset_hz) for s in spurs] == [2005, 2305, 8005]
    assert [round(s.level_dBc, 1) for s in spurs] == [-50.0, -65.0, -70.0]
    trace = toned(1e3, (2005.0, -50.0))
    assert len(phase_noise.spurs(trace.amplitudes, window=34)) > 12


def test_a_tone_at_a_traces_end_is_a_spur() -> None:
    (first,) = found_in(10e3, (10e3, -60.0))
    (last,) = found_in(1e3, (10e3, -60.0))
    assert first.offset_hz == pytest.approx(10e3)
    assert last.offset_hz == pytest.approx(10e3)
    # Beyond the end it is cut short: 20 Hz past the last point of a
    # 100 Hz bandwidth's trace it reads half a dB low.
    (cut,) = found_in(1e3, (10020.0, -60.0))
    assert cut.offset_hz == pytest.approx(10e3)
    assert cut.level_dBc == pytest.approx(-60.48, abs=0.02)


def noisy_sweeps(
    decade_hz: float,
    seed: int,
    *tones: tuple[float, float],
    power_dBc: float = -91.5,
    sweeps: int | None = None,
) -> list[Trace]:
    """Sweeps of a decade of random noise of a mean power in its bandwidth,
    with tones: as many as the decade has, or `sweeps`."""
    chance, bandwidth = random.Random(seed), BANDWIDTHS_HZ[decade_hz]
    start, stop = CARRIER_HZ + decade_hz, CARRIER_HZ + 10 * decade_hz
    step = (stop - start) / (TRACE_POINTS - 1)
    amplitudes = [
        tone_amplitude(
            offset_hz=decade_hz + at * step, bandwidth_hz=bandwidth, tones=list(tones)
        )
        for at in range(TRACE_POINTS)
    ]
    traces = []
    for _ in range(sweeps or SWEEPS[bandwidth]):
        samples = noise_samples(chance, bandwidth)
        traces.append(
            Trace(
                start_hz=start,
                stop_hz=stop,
                amplitudes=tuple(
                    CARRIER.level_dBm
                    + sampled_dBc(power_dBc, amplitude, [look[at] for look in samples])
                    for at, amplitude in enumerate(amplitudes)
                ),
                unit=AmplitudeUnit.DBM,
            )
        )
    return traces


def noisy(
    decade_hz: float,
    seed: int,
    *tones: tuple[float, float],
    power_dBc: float = -91.5,
    sweeps: int | None = None,
) -> Trace:
    """A decade's trace of such sweeps: their mean."""
    return phase_noise.average(
        noisy_sweeps(decade_hz, seed, *tones, power_dBc=power_dBc, sweeps=sweeps)
    )


def spurs_of(trace: Trace, decade_hz: float) -> list[Spur]:
    return phase_noise.find_spurs(
        trace, carrier=CARRIER, bandwidth_hz=BANDWIDTHS_HZ[decade_hz]
    )


def correlation(amplitudes: tuple[float, ...], lag: int) -> float:
    """Of a trace's points with those `lag` on."""
    mean = math.fsum(amplitudes) / len(amplitudes)
    pairs = zip(amplitudes, amplitudes[lag:], strict=False)
    return math.fsum((a - mean) * (b - mean) for a, b in pairs) / math.fsum(
        (a - mean) ** 2 for a in amplitudes
    )


def scatter(amplitudes: tuple[float, ...]) -> float:
    mean = math.fsum(amplitudes) / len(amplitudes)
    return math.sqrt(math.fsum((a - mean) ** 2 for a in amplitudes) / len(amplitudes))


def test_the_fakes_noise_through_a_digital_filter_is_as_the_benchs() -> None:
    """Single samples, 5 dB rms and more, alike from a point to the next
    few; through a four-pole filter 1.9 dB rms and each point its own."""
    digital = [noisy(100.0, seed, sweeps=1).amplitudes for seed in range(20)]
    assert math.fsum(map(scatter, digital)) / 20 == pytest.approx(5.3, abs=0.3)
    for lag, alike in ((1, 0.88), (2, 0.68), (4, 0.32), (8, 0.03)):
        assert math.fsum(correlation(a, lag) for a in digital) / 20 == pytest.approx(
            alike, abs=0.05
        )
    poles = [noisy(10e3, seed).amplitudes for seed in range(20)]
    assert math.fsum(map(scatter, poles)) / 20 == pytest.approx(1.9, abs=0.2)
    assert abs(math.fsum(correlation(a, 1) for a in poles) / 20) < 0.05


# How many traces of noise alone are tried for a decade.
NOISE_TRIALS = 100


@pytest.mark.parametrize("decade_hz", [100.0, 1e3])
def test_one_sweep_of_noise_has_spurs_and_the_mean_of_8_has_none(
    decade_hz: float,
) -> None:
    """Through a digital filter, of noise alike over a few points as the
    bench's is: a third of single sweeps have a point 10 dB over the median
    of those around it, a spur where there is no signal.  The mean of 8 is
    1.6 dB rms and its highest point about 5 dB over."""
    with_one = 0
    for seed in range(NOISE_TRIALS):
        with_one += bool(spurs_of(noisy(decade_hz, seed, sweeps=1), decade_hz))
    assert 0.2 * NOISE_TRIALS < with_one < 0.5 * NOISE_TRIALS
    highest, scatters = 0.0, []
    for seed in range(NOISE_TRIALS):
        trace = noisy(decade_hz, seed)
        assert spurs_of(trace, decade_hz) == []
        scatters.append(scatter(trace.amplitudes))
        highest = max(
            highest, max(trace.amplitudes) - statistics.median(trace.amplitudes)
        )
    assert math.fsum(scatters) / NOISE_TRIALS == pytest.approx(1.6, abs=0.1)
    assert 4.0 < highest < 7.0


@pytest.mark.parametrize("decade_hz", [10e3, 100e3, 1e6])
def test_a_smoothed_sweep_of_noise_has_no_spur(decade_hz: float) -> None:
    for seed in range(NOISE_TRIALS):
        assert spurs_of(noisy(decade_hz, seed), decade_hz) == []


@pytest.mark.parametrize("decade_hz", BANDWIDTHS_HZ)
def test_a_tone_on_random_noise_is_a_spur_of_its_level(decade_hz: float) -> None:
    """-60 dBc, 34 dB over the noise, and -80 dBc, 14 dB over it, each
    found in every trial and nothing else."""
    bandwidth = BANDWIDTHS_HZ[decade_hz]
    step = 9 * decade_hz / (TRACE_POINTS - 1)
    tone_hz = decade_hz + 140 * step
    for tone_dBc, within_dB in ((-60.0, 0.3), (-80.0, 1.5)):
        for seed in range(20):
            trace = noisy(decade_hz, seed, (tone_hz, tone_dBc), power_dBc=-94.0)
            (found,) = spurs_of(trace, decade_hz)
            assert abs(found.offset_hz - tone_hz) <= bandwidth
            assert found.level_dBc == pytest.approx(tone_dBc, abs=within_dB)


def mean_noise(points: list[Point]) -> float:
    return math.fsum(p.noise_dBc_Hz or 0.0 for p in points) / len(points)


def test_a_decades_noise_is_the_mean_in_db_of_its_sweeps() -> None:
    """Noise of -110 dBc/Hz, as 8 sweeps of single samples through the
    100 Hz filter and as one smoothed sweep through the 300 Hz one: each
    decade's points are that within the scatter of their mean."""
    for decade_hz in (1e3, 10e3):
        bandwidth = BANDWIDTHS_HZ[decade_hz]
        power = -110.0 + NOISE_BANDWIDTHS_DB[bandwidth]
        means = []
        for seed in range(10):
            traces = noisy_sweeps(decade_hz, seed, power_dBc=power)
            points = reduced(phase_noise.average(traces), decade_hz, sweeps=traces)
            means.append(mean_noise(points))
            assert not [p for p in points if Flag.SPUR in p.flags]
        assert math.fsum(means) / len(means) == pytest.approx(-110.0, abs=0.15)
    # Taken from the mean in power of 8 sweeps of single samples it would
    # read 2.2 dB high: that is 0.28 dB low, not 2.5 dB.
    high = mean_noise(reduced(noisy(1e3, 0, power_dBc=-110.0 + 20.2325), 1e3))
    assert high == pytest.approx(-110.0 + 2.22, abs=0.3)


def test_a_decades_noise_is_right_however_each_sweep_is_smoothed() -> None:
    """Sweeps of single samples over the first half of the trace and of
    readings smoothed to 1.9 dB rms over the second, of the same noise: the
    points of both halves read it, where the mean in power reads the first
    half 1.8 dB over the second."""
    power = -110.0 + NOISE_BANDWIDTHS_DB[100.0]
    half = TRACE_POINTS // 2
    rough = noisy_sweeps(1e3, 5, power_dBc=power)
    # The 10 kHz decade's are smoothed; of its 8, each as a sweep of this.
    smooth = noisy_sweeps(10e3, 5, power_dBc=power, sweeps=8)
    traces = [
        dataclasses.replace(
            first, amplitudes=first.amplitudes[:half] + second.amplitudes[half:]
        )
        for first, second in zip(rough, smooth, strict=True)
    ]
    mean = phase_noise.average(traces)
    points = reduced(mean, 1e3, sweeps=traces)
    # The trace's halves meet at 5.5 kHz.
    low = [p for p in points if p.offset_hz < 5e3]
    high = [p for p in points if p.offset_hz > 6e3]
    assert mean_noise(low) == pytest.approx(-110.0, abs=0.3)
    assert mean_noise(high) == pytest.approx(-110.0, abs=0.3)
    of_the_mean = reduced(mean, 1e3)
    assert mean_noise([p for p in of_the_mean if p.offset_hz < 5e3]) - mean_noise(
        [p for p in of_the_mean if p.offset_hz > 6e3]
    ) == pytest.approx(1.8, abs=0.4)


def test_one_sweeps_points_are_the_same_with_the_sweep_given() -> None:
    trace = decade_trace(10e3, vco)
    assert reduced(trace, 10e3, sweeps=[trace]) == reduced(trace, 10e3)


def test_a_spur_is_of_the_mean_of_the_sweeps_and_out_of_each_sweeps_noise() -> None:
    power = -110.0 + NOISE_BANDWIDTHS_DB[100.0]
    traces = noisy_sweeps(1e3, 2, (5305.0, -60.0), power_dBc=power)
    mean = phase_noise.average(traces)
    (found,) = spurs_of(mean, 1e3)
    assert found.level_dBc == pytest.approx(-60.0, abs=0.1)
    points = reduced(mean, 1e3, sweeps=traces)
    (flagged,) = [p for p in points if Flag.SPUR in p.flags]
    assert 0 < flagged.trace_points < 41
    assert flagged.noise_dBc_Hz == pytest.approx(-110.0, abs=1.5)


def test_measure_on_random_noise_finds_the_tones_and_no_other_spur() -> None:
    def floor(offset_hz: float) -> float:
        return max(vco(offset_hz) - 55.0, -120.0)

    tones = [(3e3, -60.0), (10e3, -60.0), (30e3, -80.0), (300e3, -60.0)]
    for seed in range(5):
        resource = FakeSource(model=floor)
        resource.tones = tones
        resource.chance = random.Random(seed)
        spectrum, resource = source(resource)
        measured = phase_noise.measure(
            spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=1e6
        )
        # Each tone once, the one where two decades join too.
        assert len(measured.spurs) == len(tones)
        for found, (tone_hz, tone_dBc) in zip(measured.spurs, tones, strict=True):
            assert found.offset_hz == pytest.approx(tone_hz, abs=tone_hz / 60)
            assert found.level_dBc == pytest.approx(tone_dBc, abs=1.5)
        # The noise, within the scatter of a bin's mean.
        for averaged in measured.points:
            if averaged.noise_dBc_Hz is not None and Flag.SPUR not in averaged.flags:
                assert averaged.noise_dBc_Hz == pytest.approx(
                    floor(averaged.offset_hz), abs=3.5
                )
        resource = FakeSource(model=floor)
        resource.chance = random.Random(seed)
        spectrum, resource = source(resource)
        plain = phase_noise.measure(
            spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=1e6
        )
        assert plain.spurs == ()
        assert not [p for p in plain.points if Flag.SPUR in p.flags]
        mean = math.fsum(
            (p.noise_dBc_Hz or 0.0) - floor(p.offset_hz) for p in plain.points
        ) / len(plain.points)
        assert mean == pytest.approx(0.0, abs=0.25)


def test_spurs_of_a_trace_not_in_dbm_are_refused() -> None:
    trace = decade_trace(1e3, vco)
    volts = Trace(
        start_hz=trace.start_hz,
        stop_hz=trace.stop_hz,
        amplitudes=trace.amplitudes,
        unit=AmplitudeUnit.VOLT,
    )
    with pytest.raises(ValueError, match="not dBm"):
        phase_noise.find_spurs(volts, carrier=CARRIER, bandwidth_hz=100.0)


def spur(offset_hz: float, level_dBc: float, bandwidth_hz: float) -> Spur:
    return Spur(
        offset_hz=offset_hz, level_dBc=level_dBc, resolution_bandwidth_hz=bandwidth_hz
    )


def test_a_signal_read_in_two_decades_is_one_spur_the_higher_reading() -> None:
    low, high = spur(9985.0, -60.6, 100.0), spur(10000.0, -60.0, 300.0)
    other = spur(31.6e3, -70.0, 300.0)
    assert phase_noise.merge_spurs([other, high, low]) == (high, other)
    cut, whole = spur(10150.0, -63.0, 300.0), spur(10000.0, -60.1, 100.0)
    assert phase_noise.merge_spurs([cut, whole]) == (whole,)
    # 300 Hz apart, the wider bandwidth, is one signal; further is two.
    assert len(phase_noise.merge_spurs([low, spur(10285.0, -60.0, 300.0)])) == 1
    assert len(phase_noise.merge_spurs([low, spur(10300.0, -60.0, 300.0)])) == 2
    # Two in one decade are two signals, however near.
    near = [spur(5000.0, -60.0, 100.0), spur(5050.0, -61.0, 100.0)]
    assert phase_noise.merge_spurs(near) == tuple(near)
    assert phase_noise.merge_spurs([]) == ()


def test_a_decade_has_the_settings_the_analyzer_had() -> None:
    """Not what was asked, should the analyzer lower or round one."""

    class Rounding(FakeSource):
        def _write(self, message: str) -> None:
            super()._write(message)
            if message.startswith("RL "):
                self.answers["RL?"] = str(float(self.answers["RL?"]) - 0.05)

    spectrum, resource = source(Rounding())
    measured = phase_noise.measure(
        spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=10e3
    )
    asked = round(-10.0 - phase_noise.CARRIER_OFFSCREEN_DB, 1)
    assert [d.reference_level_dBm for d in measured.decades] == pytest.approx(
        [asked - 0.05] * 2
    )
    assert [d.video_bandwidth_hz for d in measured.decades] == [1.0, 10.0]


def test_measure_gives_each_tones_offset_and_level() -> None:
    def floor(offset_hz: float) -> float:
        return max(vco(offset_hz) - 40.0, -135.0)

    resource = FakeSource(model=floor)
    resource.tones = [(3e3, -60.0), (10e3, -70.0), (30e3, -80.0), (300e3, -60.0)]
    spectrum, resource = source(resource)
    measured = phase_noise.measure(
        spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=1e6
    )
    # Each within a trace point's spacing and the 0.8 dB of a tone between
    # two; the one where the decades join once, in the bandwidth that read
    # it higher.
    assert [s.resolution_bandwidth_hz for s in measured.spurs] == [
        100.0,
        300.0,
        300.0,
        3e3,
    ]
    for found, (tone_hz, tone_dBc) in zip(measured.spurs, resource.tones, strict=True):
        assert found.offset_hz == pytest.approx(tone_hz, abs=tone_hz / 60)
        assert found.level_dBc == pytest.approx(tone_dBc, abs=0.8)
    # The points keep their flags, the bins either side of 10 kHz both, and
    # are the source's noise but for what little of a tone is left in.
    flagged = [p for p in measured.points if Flag.SPUR in p.flags]
    assert [round(p.offset_hz, -2) for p in flagged] == [
        2700,
        3000,
        3400,
        9400,
        11100,
        29900,
        299100,
    ]
    # -60 dBc is all of the bin at 3 kHz.
    assert [p.noise_dBc_Hz for p in flagged].count(None) == 1
    assert flagged[1].noise_dBc_Hz is None
    for averaged in measured.points:
        if averaged.noise_dBc_Hz is not None:
            assert averaged.noise_dBc_Hz == pytest.approx(
                floor(averaged.offset_hz), abs=0.35
            )
    # Without tones, none.
    spectrum, _ = source(FakeSource(model=floor))
    plain = phase_noise.measure(
        spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=1e6
    )
    assert plain.spurs == ()
    assert not [p for p in plain.points if Flag.SPUR in p.flags]


def test_a_decades_flag_is_on_each_of_its_points() -> None:
    points = reduced(decade_trace(1e3, vco), flags=frozenset({Flag.CARRIER_MOVED}))
    assert all(p.flags == {Flag.CARRIER_MOVED} for p in points)


def test_a_trace_not_in_dbm_is_refused() -> None:
    trace = decade_trace(1e3, vco)
    volts = Trace(
        start_hz=trace.start_hz,
        stop_hz=trace.stop_hz,
        amplitudes=trace.amplitudes,
        unit=AmplitudeUnit.VOLT,
    )
    with pytest.raises(ValueError, match="not dBm"):
        reduced(volts)


def test_the_integrals_of_a_power_law_are_its_closed_form() -> None:
    # L = k / f^2: the integral of L from a to b is k (1/a - 1/b), and of
    # L f^2 is k (b - a).
    k = 10.0 ** (-60.0 / 10) * 1e6
    points = [point(offset, vco(offset)) for offset in (1e3, 3e3, 2e4, 1e5)]
    found = phase_noise.integrals(points, low_hz=1e3, high_hz=1e5)
    noise = k * (1 / 1e3 - 1 / 1e5)
    assert (found.low_hz, found.high_hz) == (1e3, 1e5)
    assert found.noise_to_carrier_dB == pytest.approx(10 * math.log10(noise))
    assert found.phase_jitter_rad == pytest.approx(math.sqrt(2 * noise))
    assert found.residual_fm_hz == pytest.approx(math.sqrt(2 * k * (1e5 - 1e3)))


def test_the_integrals_of_flat_noise_and_of_a_slope_of_one_over_f() -> None:
    flat = [point(offset, -100.0) for offset in (1e3, 1e4, 1e6)]
    found = phase_noise.integrals(flat, low_hz=1e3, high_hz=1e6)
    assert found.phase_jitter_rad == pytest.approx(math.sqrt(2 * 1e-10 * 999e3))
    assert found.residual_fm_hz == pytest.approx(
        math.sqrt(2 * 1e-10 * (1e18 - 1e9) / 3)
    )
    # L = k / f, whose integral is k log(b / a).
    slope = [point(offset, -50.0 - 10 * math.log10(offset)) for offset in (1e3, 1e5)]
    found = phase_noise.integrals(slope, low_hz=1e3, high_hz=1e5)
    assert found.phase_jitter_rad == pytest.approx(
        math.sqrt(2 * 1e-5 * math.log(100.0))
    )


def test_the_time_jitter_is_the_phase_jitter_over_the_carriers_rate() -> None:
    flat = [point(offset, -100.0) for offset in (1e3, 1e6)]
    found = phase_noise.integrals(flat, low_hz=1e3, high_hz=1e6)
    # 0.014135 rad of a 300 MHz carrier, whose radian is 530.5 ps.
    assert found.time_jitter_s(300e6) == pytest.approx(7.4989e-12, rel=1e-4)
    assert found.time_jitter_s(3e9) == pytest.approx(7.4989e-13, rel=1e-4)


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (7.4989e-12, "7.5 ps"),
        (3.6e-13, "360 fs"),
        (1.234e-9, "1.23 ns"),
        (0.999e-12, "999 fs"),
        (2.5e-17, "0.025 fs"),
        (0.0, "0 s"),
        (1.5, "1.5 s"),
    ],
)
def test_a_value_is_written_with_an_si_prefix(value: float, text: str) -> None:
    assert phase_noise.si_text(value, "s") == text


@pytest.mark.parametrize(
    ("frequency_hz", "text"),
    [
        (299999998.0, "299.999998 MHz"),
        (2.9e9, "2.900000000 GHz"),
        (455e3, "455.000 kHz"),
        (999.0, "999 Hz"),
        (1e6, "1.000000 MHz"),
    ],
)
def test_a_frequency_is_written_to_the_hertz(frequency_hz: float, text: str) -> None:
    assert phase_noise.frequency_text(frequency_hz) == text


def test_integration_limits_within_a_segment_and_beyond_the_points() -> None:
    k = 10.0 ** (-60.0 / 10) * 1e6
    points = [point(offset, vco(offset)) for offset in (1e3, 1e4, 1e5)]
    inside = phase_noise.integrals(points, low_hz=2e3, high_hz=5e3)
    assert inside.phase_jitter_rad == pytest.approx(
        math.sqrt(2 * k * (1 / 2e3 - 1 / 5e3))
    )
    beyond = phase_noise.integrals(points, low_hz=100.0, high_hz=1e6)
    assert (beyond.low_hz, beyond.high_hz) == (1e3, 1e5)
    assert beyond == phase_noise.integrals(points, low_hz=1e3, high_hz=1e5)


@pytest.mark.parametrize(
    ("low", "high", "why"),
    [(1e4, 1e3, "does not rise"), (1e3, 1e3, "does not rise"), (1e6, 1e7, "span none")],
)
def test_integration_limits_that_are_none_are_refused(
    low: float, high: float, why: str
) -> None:
    points = [point(offset, vco(offset)) for offset in (1e3, 1e4, 1e5)]
    with pytest.raises(ValueError, match=why):
        phase_noise.integrals(points, low_hz=low, high_hz=high)
    with pytest.raises(ValueError, match="span none"):
        phase_noise.integrals([], low_hz=1e3, high_hz=1e4)


def search(center: str, span: str, level: str, attenuation: str) -> list[str]:
    """What a search sweep and its peak send."""
    return [
        f"CF {center}HZ;",
        f"SP {span}HZ;",
        f"AT {attenuation};",
        f"RL {level}DBM;",
        "RB AUTO;",
        "VB AUTO;",
        "ST AUTO;",
        "DET POS;",
        *CHECKED,
        "ST?;",
        "SNGLS;",
        "TS;",
        *CHECKED,
        "MKPK HI;",
        *CHECKED,
        "MKF?;",
        "MKA?;",
        "AUNITS?;",
        "NORMLIZE?;",
    ]


def noise_sweep(start: str, stop: str, bandwidth: str, video: str) -> list[str]:
    """What a decade's sweep and its trace send, the carrier at -10 dBm."""
    return [
        f"FA {start}HZ;",
        f"FB {stop}HZ;",
        "AT 10DB;",
        "RL -30.0DBM;",
        f"RB {bandwidth}HZ;",
        f"VB {video}HZ;",
        "ST AUTO;",
        "DET SMP;",
        *CHECKED,
        "ST?;",
        "SNGLS;",
        "TS;",
        *CHECKED,
        # The sweep as the analyzer has it, for its sweep time.
        "FA?;",
        "FB?;",
        "RL?;",
        "AUNITS?;",
        "DET?;",
        "AT?;",
        "RB?;",
        "VB?;",
        "ST?;",
        "TDF P;",
        *CHECKED,
        "FA?;",
        "FB?;",
        "TRA?;",
        "AUNITS?;",
        "NORMLIZE?;",
    ]


def test_measure_presets_finds_the_carrier_and_sweeps_each_decade() -> None:
    spectrum, resource = source()
    sent = len(resource.written)
    phase_noise.measure(spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=10e3)
    # Each sweep after a decade's first, of the 8 through a digital filter:
    # taken and read with nothing set anew.
    again = [
        "ST?;",
        "SNGLS;",
        "TS;",
        *CHECKED,
        "TDF P;",
        *CHECKED,
        "FA?;",
        "FB?;",
        "TRA?;",
        "AUNITS?;",
        "NORMLIZE?;",
    ]
    # Whether Option 002 is listed, asked once, for the first trace's unit.
    written = resource.written[sent:]
    written.remove("ID?;")
    assert written == [
        "IP;",
        "DONE?;",
        *search("300000000.0", "1000000.0", "30.0", "AUTO"),
        *search("300000000.0", "100000.0", "0.0", "10DB"),
        *search("300000000.0", "10000.0", "0.0", "10DB"),
        *search("300000000.0", "1000.0", "0.0", "10DB"),
        *search("300000000.0", "1000.0", "0.0", "10DB"),
        *noise_sweep("300000100.0", "300001000.0", "10", "1"),
        *again * 7,
        *search("300000000.0", "1000.0", "0.0", "10DB"),
        *noise_sweep("300001000.0", "300010000.0", "100", "10"),
        *again * 7,
    ]


def test_measure_sweeps_the_decades_from_10_khz_with_a_thirtieth() -> None:
    spectrum, resource = source()
    phase_noise.measure(spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=10e6)
    sent = [
        message
        for message in resource.written
        if message.startswith(("FA ", "RB ", "VB ")) and "AUTO" not in message
    ]
    assert sent[-9:] == [
        "FA 300010000.0HZ;",
        "RB 300HZ;",
        "VB 30HZ;",
        "FA 300100000.0HZ;",
        "RB 3000HZ;",
        "VB 300HZ;",
        "FA 301000000.0HZ;",
        "RB 30000HZ;",
        "VB 3000HZ;",
    ]


def test_measure_recovers_the_sources_noise() -> None:
    spectrum, resource = source()
    measured = phase_noise.measure(
        spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=10e6
    )
    assert measured.carrier == CARRIER
    assert measured.attenuation_dB == 10
    assert len(measured.points) == 5 * phase_noise.POINTS_PER_DECADE
    offsets = [p.offset_hz for p in measured.points]
    assert offsets == sorted(offsets)
    assert 100.0 < offsets[0] < offsets[-1] < 10e6
    # The trace is read to a hundredth of a dB.
    for found in measured.points:
        assert found.noise_dBc_Hz == pytest.approx(vco(found.offset_hz), abs=0.006)
    assert {p.resolution_bandwidth_hz for p in measured.points} == set(
        BANDWIDTHS_HZ.values()
    )
    # From 430 kHz the source is within 10 dB of the displayed noise, which
    # reads -122.7 dBc/Hz.
    flagged = [p for p in measured.points if p.flags]
    assert flagged
    assert all(p.flags == {Flag.ANALYZER_NOISE} for p in flagged)
    assert all(p.offset_hz > 430e3 for p in flagged)
    assert all(p.flags for p in measured.points if p.offset_hz > 500e3)


def test_measure_tunes_each_decade_from_where_the_carrier_is_and_flags_a_move() -> None:
    resource = FakeSource()
    # Found four times in the search, then before each of three decades: it
    # has moved 5 Hz, a twentieth of 100 Hz, then 150 Hz more, over a tenth
    # of 1 kHz, then 900 Hz, under a tenth of 10 kHz.
    resource.carriers = [300e6] * 4 + [300e6 + 5, 300e6 + 155, 300e6 + 1055]
    spectrum, resource = source(resource)
    measured = phase_noise.measure(
        spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=100e3
    )
    assert "FA 300000105.0HZ;" in resource.written
    assert "FA 300001155.0HZ;" in resource.written
    assert "FA 300011055.0HZ;" in resource.written
    assert "CF 300000155.0HZ;" in resource.written
    moved = {
        p.resolution_bandwidth_hz: Flag.CARRIER_MOVED in p.flags
        for p in measured.points
    }
    assert moved == {10.0: False, 100.0: True, 300.0: False}
    assert measured.carrier.frequency_hz == 300e6
    for found in measured.points:
        assert found.noise_dBc_Hz == pytest.approx(vco(found.offset_hz), abs=0.006)


def test_measure_normalizes_each_decade_to_the_carriers_level_then() -> None:
    resource = FakeSource()
    resource.levels = [-10.0] * 4 + [-10.5, -12.0]
    spectrum, resource = source(resource)
    measured = phase_noise.measure(
        spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=10e3
    )
    assert "RL -30.5DBM;" in resource.written
    assert "RL -32.0DBM;" in resource.written
    # Searched for 10 dB above where it was last found.
    assert "RL -0.5DBM;" in resource.written
    for found in measured.points:
        assert found.noise_dBc_Hz == pytest.approx(vco(found.offset_hz), abs=0.006)


def test_a_carrier_found_much_lower_is_lost() -> None:
    resource = FakeSource()
    resource.levels = [-10.0] * 5 + [-16.1]
    spectrum, resource = source(resource)
    with pytest.raises(CarrierLostError, match="-16.1 dBm before the decade from 1000"):
        phase_noise.measure(spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=1e6)
    assert "FA 300010000.0HZ;" not in resource.written


def test_a_strong_carrier_gets_more_attenuation_and_one_given_is_used() -> None:
    spectrum, resource = source(FakeSource(level_dBm=5.0))
    measured = phase_noise.measure(
        spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=1e3
    )
    assert measured.attenuation_dB == 20
    assert resource.written.count("AT AUTO;") == 1
    assert resource.written.count("AT 20DB;") == 5
    # 10 dB above the carrier, at most what puts -10 dBm at the mixer.
    assert "RL 10.0DBM;" in resource.written
    assert "RL -15.0DBM;" in resource.written

    spectrum, resource = source()
    measured = phase_noise.measure(
        spectrum,
        NOISE,
        carrier_hz=CARRIER_HZ,
        max_offset_hz=1e3,
        attenuation_dB=30,
        carrier_offscreen_dB=0.0,
    )
    assert measured.attenuation_dB == 30
    # The search is at the attenuation chosen, the given one from the
    # first decade.
    assert resource.written.count("AT AUTO;") == 1
    assert resource.written.count("AT 10DB;") == 3
    assert resource.written.count("AT 30DB;") == 2
    assert "RL -10.0DBM;" in resource.written


def test_a_carrier_found_stronger_in_a_narrower_span_gets_more_attenuation() -> None:
    resource = FakeSource()
    resource.levels = [-1.0, 3.0]
    spectrum, resource = source(resource)
    measured = phase_noise.measure(
        spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=1e3
    )
    assert measured.attenuation_dB == 20
    # The second search sweep at 10 dB, for -1 dBm; the third at 20, for +3.
    searched = [m for m in resource.written if m.startswith("AT ")][:4]
    assert searched == ["AT AUTO;", "AT 10DB;", "AT 20DB;", "AT 20DB;"]


def test_0_db_given_is_used_for_a_carrier_the_mixer_takes() -> None:
    spectrum, resource = source()
    measured = phase_noise.measure(
        spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=1e3, attenuation_dB=0
    )
    assert measured.attenuation_dB == 0
    first = resource.written.index("AT 0DB;")
    assert "AT AUTO;" in resource.written[:first]
    # Three search sweeps, then the band's.
    assert resource.written[:first].count("AT 10DB;") == 4
    assert "FA 0.0HZ;" in resource.written[:first]


def test_0_db_is_refused_for_a_strong_signal_anywhere_in_the_band() -> None:
    resource = FakeSource()
    resource.band[300] = -9.5
    spectrum, resource = source(resource)
    with pytest.raises(ValueError, match="-9.5 dBm at 1450000000 Hz at -9.5 dBm"):
        phase_noise.measure(
            spectrum,
            NOISE,
            carrier_hz=CARRIER_HZ,
            max_offset_hz=1e3,
            attenuation_dB=0,
        )
    assert "AT 0DB;" not in resource.written
    # The band was swept whole, peak detected, at 10 dB.
    band = resource.written.index("FA 0.0HZ;")
    assert {"FB 2900000000.0HZ;", "DET POS;", "AT 10DB;"} <= set(
        resource.written[band:]
    )


@pytest.mark.parametrize("level", [math.nan, math.inf])
def test_0_db_is_refused_for_a_band_trace_not_finite(level: float) -> None:
    """A NaN first, as max() keeps it, before a signal above the limit."""
    resource = FakeSource()
    resource.band[0] = level
    resource.band[300] = -9.5
    spectrum, resource = source(resource)
    with pytest.raises(ValueError, match="not a number"):
        phase_noise.measure(
            spectrum,
            NOISE,
            carrier_hz=CARRIER_HZ,
            max_offset_hz=1e3,
            attenuation_dB=0,
        )
    assert "AT 0DB;" not in resource.written


def sweep_verb(
    monkeypatch: pytest.MonkeyPatch, resource: FakeSource, attenuation: str
) -> None:
    """hp_8560e's sweep verb about the carrier at an attenuation."""
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    hp_8560e.main(
        ["sweep", "--center", "300M", "--span", "1M", "--attenuation", attenuation]
        + ["--reference-level", "-20"]
    )


def test_the_sweep_verb_below_10_db_checks_the_band_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeSource()
    sweep_verb(monkeypatch, resource, "0")
    assert resource.written.index("FA 0.0HZ;") < resource.written.index("AT 0DB;")
    resource = FakeSource()
    sweep_verb(monkeypatch, resource, "10")
    assert "FA 0.0HZ;" not in resource.written


def test_the_sweep_verb_refuses_0_db_for_a_strong_signal_in_the_band(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeSource()
    resource.band[300] = -9.5
    with pytest.raises(ValueError, match="at -9.5 dBm at the mixer"):
        sweep_verb(monkeypatch, resource, "0")
    assert "AT 0DB;" not in resource.written


def test_the_band_is_not_swept_for_10_db_or_more() -> None:
    spectrum, resource = source()
    phase_noise.measure(
        spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=1e3, attenuation_dB=10
    )
    assert "FA 0.0HZ;" not in resource.written


def test_an_attenuation_given_too_little_for_the_carrier_is_refused() -> None:
    spectrum, resource = source(FakeSource(level_dBm=-9.0))
    with pytest.raises(ValueError, match="at -9 dBm at the mixer, above -10"):
        phase_noise.measure(
            spectrum,
            NOISE,
            carrier_hz=CARRIER_HZ,
            max_offset_hz=1e3,
            attenuation_dB=0,
        )
    assert "AT 0DB;" not in resource.written
    assert "FA 300000100.0HZ;" not in resource.written


def test_an_analyzer_not_reading_dbm_is_refused() -> None:
    spectrum, resource = source()
    resource.answers["AUNITS?"] = "DBMV"
    with pytest.raises(ValueError, match="reads in dBmV, not dBm"):
        phase_noise.measure(spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=1e3)


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"carrier_hz": 400e3}, "sweep from -100000.0"),
        ({"carrier_hz": 2.8999e9}, "not within"),
        ({"carrier_hz": 2.895e9, "max_offset_hz": 10e6}, "not within"),
        ({"min_offset_hz": 10.0}, "not rising within"),
        ({"max_offset_hz": 2e6}, "not a power of ten"),
        ({"points_per_decade": 0}, "points per decade"),
        ({"carrier_offscreen_dB": -1.0}, "is negative"),
        ({"attenuation_dB": 15}, "attenuation 15"),
    ],
)
def test_measure_refuses_before_anything_is_sent(
    changes: dict[str, object], why: str
) -> None:
    spectrum, resource = source()
    sent = len(resource.written)
    arguments: dict[str, object] = {
        "carrier_hz": CARRIER_HZ,
        "max_offset_hz": 1e6,
        **changes,
    }
    with pytest.raises(ValueError, match=why):
        phase_noise.measure(spectrum, NOISE, **arguments)  # type: ignore[arg-type]
    assert len(resource.written) == sent


def marker_at(offset_hz: float, noise_dBc_Hz: float, **changes: object) -> MarkerState:
    """A noise marker's reading of the carrier's noise at an offset."""
    arguments: dict[str, object] = {
        "frequency_hz": CARRIER_HZ + offset_hz,
        "amplitude": CARRIER.level_dBm + noise_dBc_Hz,
        "unit": AmplitudeUnit.DBM,
        **changes,
    }
    return MarkerState(**arguments)  # type: ignore[arg-type]


def test_a_cross_check_is_of_the_trace_points_the_marker_averages() -> None:
    trace = decade_trace(10e3, vco)
    # 15 Hz off a trace point, which are 150 Hz apart, and reading 0.4 dB
    # under this module.
    found = phase_noise.cross_check(
        trace,
        marker_at(31615.0, vco(31600.0) - 0.4),
        carrier=CARRIER,
        bandwidth_hz=300.0,
        noise=NOISE,
    )
    assert found.offset_hz == pytest.approx(31600.0)
    assert found.resolution_bandwidth_hz == 300.0
    # The mean over 33 points of a slope is its middle's, but for its
    # curve.
    assert found.noise_dBc_Hz == pytest.approx(vco(31600.0), abs=0.02)
    assert found.marker_dBc_Hz == pytest.approx(vco(31600.0) - 0.4)
    assert found.difference_dB == pytest.approx(0.4, abs=0.02)
    # Exactly the 33 points' mean: a trace with one point 33 dB up reads
    # 1 dB higher where the marker's points take it in, and only there.
    amplitudes = [-90.0] * TRACE_POINTS
    amplitudes[160] = -57.0
    spiked = Trace(
        start_hz=trace.start_hz,
        stop_hz=trace.stop_hz,
        amplitudes=tuple(amplitudes),
        unit=AmplitudeUnit.DBM,
    )
    levels = {
        at: phase_noise.cross_check(
            spiked,
            marker_at(10e3 + 150.0 * at, -100.0),
            carrier=CARRIER,
            bandwidth_hz=300.0,
            noise=NOISE,
        ).noise_dBc_Hz
        for at in (143, 144, 176, 177)
    }
    assert levels[144] == pytest.approx(levels[143] + 1.0)
    assert levels[176] == pytest.approx(levels[177] + 1.0)
    assert levels[143] == pytest.approx(-90.0 + CORRECTIONS_DB[300.0] + 10.0, abs=1e-4)


def test_a_cross_check_at_the_traces_end_is_of_the_points_there_are() -> None:
    trace = decade_trace(1e3, lambda offset_hz: -80.0)
    for offset_hz in (500.0, 1e3, 10e3, 20e3):
        found = phase_noise.cross_check(
            trace,
            marker_at(offset_hz, -80.0),
            carrier=CARRIER,
            bandwidth_hz=100.0,
            noise=NOISE,
        )
        assert found.offset_hz == pytest.approx(min(max(offset_hz, 1e3), 10e3))
        assert found.noise_dBc_Hz == pytest.approx(-80.0, abs=1e-4)
        assert found.difference_dB == pytest.approx(0.0, abs=1e-4)


def test_a_cross_check_not_in_dbm_is_refused() -> None:
    with pytest.raises(ValueError, match="reads in V, not dBm"):
        phase_noise.cross_check(
            decade_trace(1e3, vco),
            marker_at(3e3, -70.0, unit=AmplitudeUnit.VOLT),
            carrier=CARRIER,
            bandwidth_hz=100.0,
            noise=NOISE,
        )


def test_measure_reads_the_noise_marker_in_each_decade_if_asked() -> None:
    spectrum, resource = source()
    plain = phase_noise.measure(
        spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=10e6
    )
    assert plain.cross_checks == ()
    assert "MKNOISE ON;" not in resource.written
    resource = FakeSource()
    resource.marker_error_dB = -0.3
    spectrum, resource = source(resource)
    checked = phase_noise.measure(
        spectrum,
        NOISE,
        carrier_hz=CARRIER_HZ,
        max_offset_hz=10e6,
        cross_check_marker=True,
    )
    # The result is the same.
    assert checked.points == plain.points
    assert checked.carrier == plain.carrier
    assert [c.resolution_bandwidth_hz for c in checked.cross_checks] == list(
        BANDWIDTHS_HZ.values()
    )
    for check, decade_hz in zip(checked.cross_checks, BANDWIDTHS_HZ, strict=True):
        # Half way up the decade in the log of the offset, to a trace point.
        assert check.offset_hz == pytest.approx(decade_hz * 10**0.5, rel=0.005)
        assert check.noise_dBc_Hz == pytest.approx(vco(check.offset_hz), abs=0.03)
        assert check.difference_dB == pytest.approx(0.3, abs=0.03)
    # Each marker is read after its decade's trace and turned off before
    # the next sweep is set.
    written = resource.written
    assert written.count("MKNOISE ON;") == written.count("MKNOISE OFF;") == 5
    first = written.index("MKNOISE ON;")
    assert written[first - 1] == "MKN 300000316.22776604HZ;"
    assert written[first - 4 : first - 1] == ["TRA?;", "AUNITS?;", "NORMLIZE?;"]
    off = written.index("MKNOISE OFF;")
    assert written[off + 1 : off + 4] == [*CHECKED, "CF 300000000.0HZ;"]


class OneBandwidth(FakeSource):
    """An 8560E that has a 100 Hz resolution bandwidth whatever is set."""

    def _write(self, message: str) -> None:
        super()._write(message)
        if message.startswith("RB "):
            self.answers["RB?"] = "100"


def test_a_decade_is_swept_and_cross_checked_by_the_bandwidth_the_analyzer_has() -> (
    None
):
    spectrum, resource = source(OneBandwidth())
    measured = phase_noise.measure(
        spectrum,
        NOISE,
        carrier_hz=CARRIER_HZ,
        max_offset_hz=1e6,
        cross_check_marker=True,
    )
    asked = [BANDWIDTHS_HZ[decade.offset_hz] for decade in measured.decades]
    assert NOISE.sweeps(asked[-1]) == 1
    # Each decade's sweeps are the 100 Hz filter's, as its points are.
    assert {d.resolution_bandwidth_hz for d in measured.decades} == {100.0}
    assert [len(d.traces) for d in measured.decades] == [NOISE.sweeps(100.0)] * len(
        asked
    )
    assert {p.resolution_bandwidth_hz for p in measured.points} == {100.0}
    assert [c.resolution_bandwidth_hz for c in measured.cross_checks] == [100.0] * len(
        asked
    )
    for check in measured.cross_checks:
        assert check.noise_dBc_Hz == pytest.approx(vco(check.offset_hz), abs=0.03)
    # Each cross-check is on a line of the CSV, by its points' bandwidth.
    rows = phase_noise.as_csv(measured).splitlines()[2:]
    assert sum(not row.endswith(",,,,") for row in rows) == len(asked)


def measurement(*flags: Flag) -> PhaseNoise:
    """Two decades of the fake source, the second's first point flagged."""
    points = [point(offset, vco(offset)) for offset in (1.2e3, 3e3, 8e3)]
    points += [point(12e3, vco(12e3), *flags), point(80e3, vco(80e3))]
    return PhaseNoise(carrier=CARRIER, attenuation_dB=10, points=tuple(points))


def test_measure_records_how_each_decade_was_swept() -> None:
    resource = FakeSource()
    resource.carriers = [300e6] * 5 + [300e6 + 150]
    resource.levels = [-10.0] * 5 + [-10.5]
    resource.sweep_times = ["3.3", "0.25"]
    spectrum, resource = source(resource)
    measured = phase_noise.measure(
        spectrum, NOISE, carrier_hz=CARRIER_HZ, max_offset_hz=10e3
    )
    first, second = measured.decades
    assert dataclasses.replace(first, traces=()) == Decade(
        offset_hz=100.0,
        carrier=CARRIER,
        resolution_bandwidth_hz=10.0,
        video_bandwidth_hz=1.0,
        reference_level_dBm=-30.0,
        detector=Detector.SAMPLE,
        sweep_time_s=3.3,
        flags=frozenset(),
        traces=(),
    )
    assert dataclasses.replace(second, traces=()) == Decade(
        offset_hz=1e3,
        carrier=Carrier(frequency_hz=300e6 + 150, level_dBm=-10.5),
        resolution_bandwidth_hz=100.0,
        video_bandwidth_hz=10.0,
        reference_level_dBm=-30.5,
        detector=Detector.SAMPLE,
        sweep_time_s=0.25,
        flags=frozenset({Flag.CARRIER_MOVED}),
        traces=(),
    )
    # Each with every sweep's trace as the analyzer gave it, from the
    # carrier found before it.
    for decade in measured.decades:
        assert len(decade.traces) == phase_noise.AVERAGED_SWEEPS
        for trace in decade.traces:
            assert trace.unit is AmplitudeUnit.DBM
            assert len(trace.amplitudes) == TRACE_POINTS
            assert trace.stop_hz - trace.start_hz == 9 * decade.offset_hz
    assert first.traces[0].start_hz == 300e6 + 100
    assert second.traces[-1].start_hz == 300e6 + 150 + 1e3
    # To a hundredth of a dB, as the analyzer answers: the source's noise at
    # the decade's start, as read in 10 Hz.  The decade's trace is the
    # sweeps' mean in power: here they are alike.
    reading = round(-10.0 + vco(100.0) - CORRECTIONS_DB[10.0], 2)
    assert {trace.amplitudes[0] for trace in first.traces} == {reading}
    assert first.trace.amplitudes[0] == pytest.approx(reading, abs=1e-9)
    assert first.trace == phase_noise.average(first.traces)


def test_a_runs_points_and_spurs_are_worked_out_again_from_its_file() -> None:
    def floor(offset_hz: float) -> float:
        return max(vco(offset_hz) - 55.0, -120.0)

    resource = FakeSource(model=floor)
    resource.tones = [(3e3, -60.0), (10e3, -60.0), (30e3, -80.0), (300e3, -60.0)]
    resource.chance = random.Random(3)
    resource.carriers = [300e6] * 5 + [300e6 + 150]
    spectrum, resource = source(resource)
    measured = phase_noise.measure(
        spectrum,
        NOISE,
        carrier_hz=CARRIER_HZ,
        max_offset_hz=1e6,
        points_per_decade=15,
        cross_check_marker=True,
    )
    assert len(measured.spurs) == 4
    assert [len(d.traces) for d in measured.decades] == [8, 8, 1, 1]
    integrated = phase_noise.integrals(
        measured.points, low_hz=1e3, high_hz=100e3, spurs=measured.spurs
    )
    settings = dataclasses.replace(
        saved().settings, points_per_decade=15, cross_check=True
    )
    run = saved(measurement=measured, integrals=integrated, settings=settings)
    read = phase_noise_file.parse(phase_noise_file.as_json(run))
    # With the points, spurs and integrals taken out of what was read, they
    # are worked out the same from its traces.
    bare = dataclasses.replace(
        read,
        measurement=dataclasses.replace(read.measurement, points=(), spurs=()),
        integrals=dataclasses.replace(integrated, spurs=0, phase_jitter_rad=0.0),
    )
    again = phase_noise.reduce_run(bare, NOISE)
    assert again.measurement.points == measured.points
    assert again.measurement.spurs == measured.spurs
    assert again.integrals == integrated
    assert again == run
    # Without integrals, none; and with another setting, other points.
    assert phase_noise.reduce_run(saved(measurement=measured), NOISE).integrals is None
    coarse = dataclasses.replace(run, settings=saved().settings)
    assert len(phase_noise.reduce_run(coarse, NOISE).measurement.points) == 4 * 3


def measured_noise(
    per_bandwidth_dB: float, lowest_dBm_Hz: float = -170.0
) -> phase_noise.AnalyzerNoise:
    """NOISE with a displayed noise measured about the carrier:
    `lowest_dBm_Hz` through 10 Hz, `per_bandwidth_dB` more through each
    wider bandwidth of the decades', the same at each level."""
    bandwidths = tuple(sorted(BANDWIDTHS_HZ.values()))
    levels = (-60.0, -40.0, -20.0)
    table = tuple(
        tuple(
            (lowest_dBm_Hz + per_bandwidth_dB * at,) * len(levels)
            for at in range(len(bandwidths))
        )
        for _ in range(2)
    )
    return dataclasses.replace(
        NOISE,
        measured=phase_noise.MeasuredDisplayedNoise(
            frequencies_hz=(290e6, 320e6),
            resolution_bandwidths_hz=bandwidths,
            mixer_levels_dBm=levels,
            noise_dBm_Hz=table,
            bounded=tuple(
                tuple((False,) * len(levels) for _ in bandwidths) for _ in range(2)
            ),
        ),
    )


def flagged_run(
    noise: phase_noise.AnalyzerNoise, points_per_decade: int, below_dB: float = 55.0
) -> Run:
    """The fake's source with spurs, `below_dB` under `vco()` down to -120
    dBc/Hz, measured to 1 MHz with `noise`."""
    resource = FakeSource(
        model=lambda offset_hz: max(vco(offset_hz) - below_dB, -120.0)
    )
    resource.tones = [(3e3, -60.0), (300e3, -60.0)]
    spectrum, resource = source(resource)
    measured = phase_noise.measure(
        spectrum,
        noise,
        carrier_hz=CARRIER_HZ,
        max_offset_hz=1e6,
        points_per_decade=points_per_decade,
    )
    return saved(measurement=measured)


@pytest.mark.parametrize("points_per_decade", [15, 2000])
def test_reflag_gives_each_point_its_own_decades_analyzer_noise(
    points_per_decade: int,
) -> None:
    """With the noise it was measured with, the run as it was, also with a
    grid dense enough that a decade's last point is at the next's first
    offset, where the next's bandwidth would give it another noise."""
    noise = measured_noise(10.0)
    run = flagged_run(noise, points_per_decade)
    offsets = [p.offset_hz for p in run.measurement.points]
    if points_per_decade == 2000:
        assert len(set(offsets)) < len(offsets)
    assert phase_noise.reflag(run, noise) == run


def test_reflag_changes_the_analyzer_noise_and_its_flags_and_nothing_else() -> None:
    # Loud: points not within 10 dB of the specified noise.
    run = flagged_run(NOISE, 15, below_dB=0.0)
    assert not all(Flag.ANALYZER_NOISE in p.flags for p in run.measurement.points)
    # Levels as another criterion might have made them, kept.
    moved = tuple(
        dataclasses.replace(
            p, noise_dBc_Hz=None if p.noise_dBc_Hz is None else p.noise_dBc_Hz + 0.5
        )
        for p in run.measurement.points
    )
    run = dataclasses.replace(
        run, measurement=dataclasses.replace(run.measurement, points=moved)
    )
    # -100 dBm/Hz through 10 dB, -90 dBc/Hz: above every level.
    again = phase_noise.reflag(run, measured_noise(0.0, -100.0))
    analyzer = {Flag.ANALYZER_NOISE, Flag.ANALYZER_BOUND}
    for before, after in zip(
        run.measurement.points, again.measurement.points, strict=True
    ):
        assert dataclasses.replace(
            after, analyzer_dBc_Hz=before.analyzer_dBc_Hz, flags=before.flags - analyzer
        ) == dataclasses.replace(before, flags=before.flags - analyzer)
    assert again.measurement.spurs == run.measurement.spurs
    assert any(Flag.SPUR in p.flags for p in again.measurement.points)
    changed = [
        (b, a)
        for b, a in zip(run.measurement.points, again.measurement.points, strict=True)
        if a.analyzer_dBc_Hz != b.analyzer_dBc_Hz
    ]
    assert changed
    # Flagged against the new noise, some newly.
    assert all(
        (Flag.ANALYZER_NOISE in p.flags)
        is (p.noise_dBc_Hz - p.analyzer_dBc_Hz < phase_noise.ANALYZER_MARGIN_DB)
        for p in again.measurement.points
        if p.noise_dBc_Hz is not None
    )
    assert any(
        Flag.ANALYZER_NOISE in a.flags and Flag.ANALYZER_NOISE not in b.flags
        for b, a in changed
    )


def test_the_plots_displayed_noise_is_against_each_decades_carrier(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The carrier 3 dB down and 1 kHz up before the last decade: the
    dotted line there is 3 dB up, as its points' flags are."""
    run = flagged_run(NOISE, 15)
    *before, last = run.measurement.decades
    moved = Carrier(frequency_hz=CARRIER_HZ + 1e3, level_dBm=-13.0)
    run = dataclasses.replace(
        run,
        measurement=dataclasses.replace(
            run.measurement,
            decades=(*before, dataclasses.replace(last, carrier=moved)),
        ),
    )
    lines: list[tuple[list[float], list[float]]] = []
    drawn = matplotlib.axes.Axes.plot

    def plot(self: matplotlib.axes.Axes, *args: Any, **kwargs: Any) -> Any:
        if kwargs.get("linestyle") == ":":
            lines.append((list(args[0]), list(args[1])))
        return drawn(self, *args, **kwargs)

    monkeypatch.setattr(matplotlib.axes.Axes, "plot", plot)
    phase_noise.plot([run], tmp_path / "plot.svg", noise=NOISE)
    [(offsets, levels)] = lines
    for offset_hz, level in zip(offsets, levels, strict=True):
        decade = phase_noise.decade_of(run.measurement, offset_hz)
        assert decade is not None
        against = decade.carrier
        assert level == pytest.approx(
            NOISE.broadband_dBc_Hz(
                tuned_hz=against.frequency_hz + offset_hz,
                carrier_dBm=against.level_dBm,
                attenuation_dB=run.measurement.attenuation_dB,
            )
        )
    assert any(o >= last.offset_hz for o in offsets[:-1])


def test_reflag_refuses_a_run_without_decades() -> None:
    run = saved()
    assert not run.measurement.decades
    with pytest.raises(ValueError, match="no decades"):
        phase_noise.reflag(run, NOISE)


def test_the_csv_of_a_measurement_with_cross_checks_has_them_beside() -> None:
    plain = measurement()
    checks = (
        # Nearest 3 kHz of the 100 Hz bandwidth's 1.2, 3 and 8 kHz.
        CrossCheck(
            offset_hz=3160.0,
            resolution_bandwidth_hz=100.0,
            noise_dBc_Hz=-70.1,
            marker_dBc_Hz=-69.85,
        ),
        # Nearest 12 kHz of the 300 Hz bandwidth's 12 and 80 kHz, in the log
        # of the offset: 31 kHz is 2.6 times the one and under the other by
        # as much, less a hair.
        CrossCheck(
            offset_hz=30.9e3,
            resolution_bandwidth_hz=300.0,
            noise_dBc_Hz=-90.0,
            marker_dBc_Hz=-90.5,
        ),
    )
    checked = PhaseNoise(
        carrier=plain.carrier,
        attenuation_dB=plain.attenuation_dB,
        points=plain.points,
        cross_checks=checks,
    )
    lines = list(csv_comments.uncommented(phase_noise.as_csv(checked).splitlines()))
    assert lines[0] == (
        f"{CSV_HEADER},cross_check_offset_hz,cross_check_noise_dBc_Hz,"
        "marker_dBc_Hz,difference_dB"
    )
    # One table: every line has the header's columns, and each point's own
    # are as they are without cross-checks.
    assert {line.count(",") for line in lines} == {9}
    assert [line.rsplit(",", 4)[0] for line in lines[1:]] == phase_noise.as_csv(
        plain
    ).splitlines()[2:]
    assert [line.split(",", 6)[6] for line in lines[1:]] == [
        ",,,",
        "3160.00,-70.10,-69.85,-0.25",
        ",,,",
        "30900.00,-90.00,-90.50,0.50",
        ",,,",
    ]


def test_a_cross_check_in_a_bandwidth_with_no_point_is_on_no_line() -> None:
    plain = measurement()
    checked = PhaseNoise(
        carrier=plain.carrier,
        attenuation_dB=plain.attenuation_dB,
        points=plain.points,
        cross_checks=(
            CrossCheck(
                offset_hz=316.0,
                resolution_bandwidth_hz=10.0,
                noise_dBc_Hz=-50.0,
                marker_dBc_Hz=-50.0,
            ),
        ),
    )
    lines = list(csv_comments.uncommented(phase_noise.as_csv(checked).splitlines()))
    assert all(line.endswith(",,,,") for line in lines[1:])


def test_the_csv_has_a_line_for_each_point() -> None:
    lines = phase_noise.as_csv(measurement(Flag.SPUR, Flag.BOTTOM)).splitlines()
    assert lines.pop(0) == csv_comments.revision().rstrip()
    assert lines[0] == CSV_HEADER
    assert lines[1] == "1200.00,-61.58,100,30,-110.00,"
    assert lines[4] == "12000.00,-81.58,300,30,-110.00,bottom spur"
    assert len(lines) == 6


def saved(*flags: Flag, integrate: bool = False, **changes: object) -> Run:
    """A run of `measurement()`, as the bench's analyzer would have it."""
    measured = measurement(*flags)
    arguments: dict[str, object] = {
        "when": datetime(2026, 12, 7, 12, 0, tzinfo=UTC),
        "identity": "HP8560E,002,007",
        "serial_number": SERIAL,
        "firmware": "971024",
        "settings": Settings(
            carrier_hz=CARRIER_HZ,
            min_offset_hz=1e3,
            max_offset_hz=100e3,
            points_per_decade=3,
            carrier_offscreen_dB=20.0,
            attenuation_dB=None,
            cross_check=False,
        ),
        "measurement": measured,
        "integrals": (
            phase_noise.integrals(measured.points, low_hz=2e3, high_hz=50e3)
            if integrate
            else None
        ),
        **changes,
    }
    return Run(**arguments)  # type: ignore[arg-type]


def quieter() -> Run:
    """Another run: a carrier 1 kHz higher, a day later, 20 dB quieter."""
    points = tuple(
        point(offset, vco(offset) - 20.0) for offset in (1.2e3, 8e3, 12e3, 80e3)
    )
    return saved(
        when=datetime(2026, 12, 8, 9, 30, tzinfo=UTC),
        measurement=PhaseNoise(
            carrier=Carrier(frequency_hz=CARRIER_HZ + 1e3, level_dBm=3.0),
            attenuation_dB=20,
            points=points,
        ),
    )


@pytest.mark.parametrize("suffix", phase_noise.PLOT_SUFFIXES)
def test_plot_writes_a_picture(tmp_path: Path, suffix: str) -> None:
    plain, flagged = tmp_path / f"plain{suffix}", tmp_path / f"flagged{suffix}"
    several = tmp_path / f"several{suffix}"
    phase_noise.plot([saved()], plain, noise=NOISE)
    phase_noise.plot([saved(*Flag, integrate=True)], flagged, noise=NOISE)
    phase_noise.plot([saved(), quieter()], several, noise=NOISE)
    assert plain.stat().st_size > 1000
    assert flagged.stat().st_size > plain.stat().st_size
    assert several.stat().st_size > plain.stat().st_size


def test_the_svg_plot_says_what_was_measured_and_what_each_mark_is(
    tmp_path: Path,
) -> None:
    phase_noise.plot([saved(*Flag, integrate=True)], tmp_path / "plot.svg", noise=NOISE)
    picture = (tmp_path / "plot.svg").read_text(encoding="utf-8")
    assert picture.isascii()
    for said in (
        phase_noise.PLOT_KIND,
        "carrier 300.000000 MHz, -10.0 dBm; HP8560E, firmware 971024;",
        "2026-12-07 12:00:00+00:00",
        "Offset from carrier (Hz)",
        "Noise (dBc/Hz)",
        "<!-- measured -->",
        "<!-- the analyzer's specified noise sidebands -->",
        "<!-- the analyzer's specified displayed noise, at 10 dB of attenuation -->",
        "2000 to 50000 Hz:",
        "phase jitter",
        "time jitter 16.4 ps rms",
        "residual FM",
        *phase_noise.FLAG_LEGENDS.values(),
    ):
        assert said in picture


def test_a_plot_of_several_runs_tells_them_apart_by_carrier_and_date(
    tmp_path: Path,
) -> None:
    runs = [saved(Flag.SPUR, integrate=True), quieter(), saved(Flag.SPUR)]
    phase_noise.plot(runs, tmp_path / "plot.svg", noise=NOISE)
    picture = (tmp_path / "plot.svg").read_text(encoding="utf-8")
    assert picture.isascii()
    for said in (
        f"<!-- {phase_noise.PLOT_KIND} -->",
        "<!-- HP8560E, firmware 971024 -->",
        "<!-- 300.000000 MHz, -10.0 dBm, 2026-12-07 12:00+00:00 -->",
        "<!-- 300.001000 MHz, 3.0 dBm, 2026-12-08 09:30+00:00 -->",
        "<!-- the analyzer's specified noise sidebands, for the first -->",
        (
            "<!-- the analyzer's specified displayed noise, at 10 dB of"
            " attenuation, for the first -->"
        ),
    ):
        assert said in picture
    # The limit and each mark's meaning once, and no run's integrals.
    assert picture.count("the analyzer's specified") == 2
    assert picture.count(phase_noise.FLAG_LEGENDS[Flag.SPUR]) == 1
    for unsaid in ("measured", "phase jitter", "carrier 300"):
        assert unsaid not in picture
    # Runs of two analyzers: neither is named.
    other = saved(firmware="960830")
    phase_noise.plot([saved(), other], tmp_path / "two.svg", noise=NOISE)
    assert "firmware" not in (tmp_path / "two.svg").read_text(encoding="utf-8")


def texts(picture: Path) -> list[str]:
    """What an SVG plot says, which must be XML: the text matplotlib notes
    beside each piece of text's shapes."""
    text = picture.read_text(encoding="utf-8")
    xml.etree.ElementTree.fromstring(text)
    return re.findall(r"<!-- (.*?) -->", text)


def joined(picture: Path) -> str:
    """What an SVG plot says, its pieces of text joined by spaces, so that
    a legend entry wrapped onto several lines reads whole."""
    return " ".join(texts(picture))


@pytest.mark.parametrize(
    "label",
    [
        "VCO board 3",
        "a - b <c> & 'd' \\ 100%",
        "$5 and $6, x_1^2 {y}",
        "Z\u00e4hler 3, 10 \u00b5F",
    ],
)
def test_a_runs_label_is_in_its_plots_title_and_names_it_in_a_legend(
    tmp_path: Path, label: str
) -> None:
    alone, several = tmp_path / "alone.svg", tmp_path / "several.svg"
    phase_noise.plot([saved(label=label)], alone, noise=NOISE)
    said = texts(alone)
    assert html.unescape(said[said.index(phase_noise.PLOT_KIND) + 1]) == label
    assert (
        "carrier 300.000000 MHz, -10.0 dBm; HP8560E, firmware 971024;"
        " 2026-12-07 12:00:00+00:00"
    ) in said
    phase_noise.plot([saved(label=label), quieter()], several, noise=NOISE)
    said = [html.unescape(text) for text in texts(several)]
    # The label and the date; the one without a label by its carrier.
    assert f"{label}, 2026-12-07 12:00+00:00" in said
    assert "300.001000 MHz, 3.0 dBm, 2026-12-08 09:30+00:00" in said
    assert not [text for text in said if text.startswith("300.000000 MHz")]
    for picture in (tmp_path / "alone.png", tmp_path / "several.png"):
        phase_noise.plot([saved(label=label), quieter()], picture, noise=NOISE)
        assert picture.stat().st_size > 1000


def test_a_long_legend_entry_is_wrapped_to_fit_its_column(tmp_path: Path) -> None:
    label = " ".join(f"word{n}" for n in range(40))
    picture = tmp_path / "several.svg"
    phase_noise.plot([saved(label=label), quieter()], picture, noise=NOISE)
    lines = [text for text in texts(picture) if text.startswith("word")]
    assert len(lines) > 1
    assert all(len(line) <= phase_noise.PLOT_LEGEND_LINE_CHARACTERS for line in lines)
    assert " ".join(lines).startswith(label)


def spurious(*found: Spur, label: str | None = None) -> Run:
    """A run of `measurement()`, its 12 kHz point flagged, with spurs."""
    measured = measurement(Flag.SPUR, Flag.ANALYZER_NOISE)
    return saved(measurement=dataclasses.replace(measured, spurs=found), label=label)


def levels(picture: Path) -> list[str]:
    """The spurs' levels a plot writes."""
    return [text for text in texts(picture) if re.fullmatch(r"-[\d.]+ dBc", text)]


def test_a_plot_writes_each_spurs_level_by_its_flagged_point(tmp_path: Path) -> None:
    alone, several = tmp_path / "alone.svg", tmp_path / "several.svg"
    phase_noise.plot([spurious(spur(12.4e3, -60.31, 300.0))], alone, noise=NOISE)
    said = texts(alone)
    assert "-60.3 dBc" in said
    assert "spur in the bin, with its level in dBc" in said
    # Each run's own, and none for a run without.
    runs = [
        spurious(spur(12.4e3, -60.31, 300.0), label="first"),
        quieter(),
        spurious(spur(11.9e3, -72.0, 300.0), spur(80e3, -85.52, 300.0), label="third"),
    ]
    phase_noise.plot(runs, several, noise=NOISE)
    said = texts(several)
    assert levels(several) == ["-60.3 dBc", "-72.0 dBc", "-85.5 dBc"]
    phase_noise.plot([saved()], alone, noise=NOISE)
    assert not levels(alone)


def test_a_spurs_level_is_by_the_point_of_the_decade_it_was_read_in(
    tmp_path: Path,
) -> None:
    """Where two decades join and both have a flagged point."""
    points = (
        point(9.45e3, -100.0, Flag.SPUR),
        point(10.6e3, -90.0, Flag.SPUR),
        point(80e3, -120.0),
    )
    measured = PhaseNoise(
        carrier=CARRIER,
        attenuation_dB=10,
        points=points,
        spurs=(spur(10e3, -70.0, 300.0),),
    )
    phase_noise.plot([saved(measurement=measured)], tmp_path / "plot.svg", noise=NOISE)
    text = (tmp_path / "plot.svg").read_text(encoding="utf-8")
    # The text is drawn at the 300 Hz bandwidth's point, 10.6 kHz, which is
    # right of the middle of 9.45 kHz and 80 kHz on the log axis.
    at = text.index("<!-- -70.0 dBc -->")
    across = float(re.search(r"translate\(([\d.]+) ", text[at:]).group(1))  # type: ignore[union-attr]
    other = dataclasses.replace(measured, spurs=(spur(10e3, -70.0, 100.0),))
    phase_noise.plot([saved(measurement=other)], tmp_path / "other.svg", noise=NOISE)
    text = (tmp_path / "other.svg").read_text(encoding="utf-8")
    at = text.index("<!-- -70.0 dBc -->")
    left = float(re.search(r"translate\(([\d.]+) ", text[at:]).group(1))  # type: ignore[union-attr]
    assert left < across


def test_a_plot_has_the_analyzers_sidebands_where_specified_and_its_noise(
    tmp_path: Path,
) -> None:
    """Two lines: the sidebands from the first offset they are specified at
    to the last, 100 Hz to 100 kHz, and the displayed noise across the
    plot, to 1 MHz here."""
    points = tuple(point(offset, vco(offset)) for offset in (1.2e3, 12e3, 120e3, 800e3))
    measured = PhaseNoise(carrier=CARRIER, attenuation_dB=20, points=points)
    phase_noise.plot([saved(measurement=measured)], tmp_path / "plot.svg", noise=NOISE)
    said = texts(tmp_path / "plot.svg")
    assert "the analyzer's specified noise sidebands" in said
    assert "the analyzer's specified displayed noise, at 20 dB of attenuation" in said
    text = (tmp_path / "plot.svg").read_text(encoding="utf-8")
    # A dashed line of the five offsets specified, and a dotted one of one
    # level: each line's points are an "M" and its "L"s.
    dashed = re.findall(r'<path d="([^"]*)"[^>]*stroke-dasharray: 4\.44', text)
    # (The legend has a short piece of each too.)
    assert max(path.count("L") for path in dashed) == 4
    assert dotted_levels(text) == 1


def dotted_levels(svg: str) -> int:
    """How many levels the plot's dotted line, the displayed noise, has:
    the first dotted path, before the legend's piece of it."""
    path = re.findall(r'<path d="([^"]*)"[^>]*stroke-dasharray: 1\.2', svg)[0]
    return len({vertex.split()[-1] for vertex in path.splitlines() if vertex.strip()})


def test_a_plots_displayed_noise_steps_where_the_analyzer_is_tuned_across_one(
    tmp_path: Path,
) -> None:
    """A 6 MHz carrier, offsets to 8 MHz: the displayed noise steps down
    6 dB at the offset of 4 MHz, tuned to 10 MHz."""
    carrier = Carrier(frequency_hz=6e6, level_dBm=-10.0)
    points = tuple(point(offset, -130.0) for offset in (1e3, 1e6, 8e6))
    measured = PhaseNoise(carrier=carrier, attenuation_dB=10, points=points)
    phase_noise.plot([saved(measurement=measured)], tmp_path / "plot.svg", noise=NOISE)
    text = (tmp_path / "plot.svg").read_text(encoding="utf-8")
    assert dotted_levels(text) == 2


def test_each_flag_has_a_mark_of_its_own_shape_and_size() -> None:
    """So that the marks of a point with several flags lie one within
    another."""
    assert set(phase_noise.FLAG_MARKERS) == set(Flag)
    shapes, sizes = zip(*phase_noise.FLAG_MARKERS.values(), strict=True)
    assert len(set(shapes)) == len(set(sizes)) == len(Flag)


def test_a_plots_line_breaks_at_a_point_without_a_noise_value(tmp_path: Path) -> None:
    whole = measurement()
    points = list(whole.points)
    points[1] = dataclasses.replace(
        points[1], noise_dBc_Hz=None, flags=frozenset({Flag.SPUR})
    )
    gapped = dataclasses.replace(
        whole, points=tuple(points), spurs=(spur(3e3, -45.0, 100.0),)
    )
    for suffix in phase_noise.PLOT_SUFFIXES:
        phase_noise.plot(
            [saved(measurement=gapped)], tmp_path / f"gap{suffix}", noise=NOISE
        )
        assert (tmp_path / f"gap{suffix}").stat().st_size > 1000
    # The spur's level is still written, by the nearest point there is.
    assert levels(tmp_path / "gap.svg") == ["-45.0 dBc"]
    # A run of nothing but gaps is no plot.
    empty = dataclasses.replace(whole, points=(points[1],))
    with pytest.raises(ValueError, match="needs a run, and points in each"):
        phase_noise.plot([saved(measurement=empty)], tmp_path / "none.png", noise=NOISE)


def test_the_integrals_add_each_spur_between_the_limits_once() -> None:
    # Flat noise of -100 dBc/Hz from 1 kHz to 1 MHz: 9.99e-5 of the carrier,
    # and 1e-10 (1e18 - 1e9) / 3 Hz^2 of FM.
    flat = [point(offset, -100.0) for offset in (1e3, 1e4, 1e6)]
    noise, fm = 1e-10 * 999e3, 1e-10 * (1e18 - 1e9) / 3
    plain = phase_noise.integrals(flat, low_hz=1e3, high_hz=1e6)
    assert plain.spurs == 0
    assert plain.phase_jitter_without_spurs_rad == plain.phase_jitter_rad
    assert plain.noise_to_carrier_without_spurs_dB == plain.noise_to_carrier_dB
    assert plain.residual_fm_without_spurs_hz == plain.residual_fm_hz
    # A pair of -60 dBc sidebands is sqrt(2) mrad rms, and at 30 kHz
    # 30 kHz times that of FM; one below the limits and one above are not
    # in it, and one at a limit is.
    spurs = [
        spur(999.0, -20.0, 10.0),
        spur(1e3, -80.0, 100.0),
        spur(30e3, -60.0, 300.0),
        spur(1.5e6, -20.0, 30e3),
    ]
    found = phase_noise.integrals(flat, low_hz=1e3, high_hz=1e6, spurs=spurs)
    assert found.spurs == 2
    total = noise + 1e-6 + 1e-8
    assert found.noise_to_carrier_dB == pytest.approx(10 * math.log10(total))
    assert found.phase_jitter_rad == pytest.approx(math.sqrt(2 * total))
    assert found.residual_fm_hz == pytest.approx(
        math.sqrt(2 * (fm + 1e-6 * 30e3**2 + 1e-8 * 1e3**2))
    )
    assert found.phase_jitter_without_spurs_rad == pytest.approx(math.sqrt(2 * noise))
    assert found.noise_to_carrier_without_spurs_dB == plain.noise_to_carrier_dB
    assert found.residual_fm_without_spurs_hz == plain.residual_fm_hz
    assert found.time_jitter_without_spurs_s(300e6) == plain.time_jitter_s(300e6)
    assert found.time_jitter_s(300e6) > plain.time_jitter_s(300e6)
    # The spur alone, the noise far below it.
    quiet_points = [point(offset, -200.0) for offset in (1e3, 1e6)]
    alone = phase_noise.integrals(
        quiet_points, low_hz=1e3, high_hz=1e6, spurs=[spur(30e3, -60.0, 300.0)]
    )
    assert alone.phase_jitter_rad == pytest.approx(math.sqrt(2) * 1e-3, rel=1e-6)
    assert alone.residual_fm_hz == pytest.approx(30e3 * math.sqrt(2) * 1e-3, rel=1e-5)


def test_the_integrals_in_a_line_have_the_figures_without_the_spurs() -> None:
    flat = [point(offset, -100.0) for offset in (1e3, 1e4, 1e6)]
    plain = phase_noise.integrals(flat, low_hz=1e3, high_hz=1e6)
    assert phase_noise.integrals_text(plain, carrier_hz=300e6) == (
        "1000.0 to 1000000.0 Hz: noise/carrier -40.00 dB,"
        " phase jitter 0.01414 rad rms, time jitter 7.5 ps rms,"
        " residual FM 8165 Hz rms"
    )
    one = phase_noise.integrals(
        flat, low_hz=1e3, high_hz=1e6, spurs=[spur(30e3, -40.0, 300.0)]
    )
    assert phase_noise.integrals_text(one, carrier_hz=300e6) == (
        "1000.0 to 1000000.0 Hz: noise/carrier -36.99 dB,"
        " phase jitter 0.01999 rad rms, time jitter 10.6 ps rms,"
        " residual FM 8176 Hz rms;"
        " without 1 spur: -40.00 dB, 0.01414 rad, 7.5 ps, 8165 Hz"
    )
    two = phase_noise.integrals(
        flat,
        low_hz=1e3,
        high_hz=1e6,
        spurs=[spur(30e3, -40.0, 300.0), spur(50e3, -40.0, 300.0)],
    )
    assert phase_noise.integrals_text(two, carrier_hz=300e6).endswith(
        "; without 2 spurs: -40.00 dB, 0.01414 rad, 7.5 ps, 8165 Hz"
    )


def test_a_plot_has_the_integrals_without_the_spurs_too(tmp_path: Path) -> None:
    measured = dataclasses.replace(
        measurement(Flag.SPUR), spurs=(spur(12.4e3, -40.0, 300.0),)
    )
    integrated = phase_noise.integrals(
        measured.points, low_hz=2e3, high_hz=50e3, spurs=measured.spurs
    )
    assert integrated.spurs == 1
    run = saved(measurement=measured, integrals=integrated, label="spurious")
    phase_noise.plot([run], tmp_path / "alone.svg", noise=NOISE)
    said = texts(tmp_path / "alone.svg")
    at = said.index("without 1 spur:")
    # The totals above it, the noise alone below: 16.4 ps as without a spur.
    assert said[at - 2] == "time jitter 18.1 ps rms"
    assert said[at + 1 : at + 3] == ["-33.2 dB, 0.031 rad,", "16.4 ps, 310 Hz"]
    phase_noise.plot([run, quieter()], tmp_path / "several.svg", noise=NOISE)
    said = texts(tmp_path / "several.svg")
    at = said.index("spurious, 2026-12-07 12:00+00:00")
    assert said[at + 1] == (
        "2000 to 50000 Hz: 18.1 ps rms, 0.0341 rad, FM 356 Hz; 16.4 ps without 1 spur"
    )


def test_cli_integrals_are_with_the_spurs_and_without(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = FakeSource()
    resource.tones = [(30.1e3, -40.0), (300.5e3, -30.0)]
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    file = tmp_path / "noise.json"
    argv = ["measure-phase-noise", str(file), "--carrier", "300M"]
    assert hp_8560e.main([*argv, "--integrate", "1k", "100k"]) == 0
    printed = capsys.readouterr().out.splitlines()
    # L = k / f^2 from 1 kHz to 100 kHz is 0.0445 rad, 23.6 ps; the spur at
    # 30.1 kHz, -40 dBc, adds 2e-4 rad^2.  The one at 300 kHz is outside.
    k = 10.0 ** (-60.0 / 10) * 1e6
    noise = k * (1 / 1e3 - 1 / 1e5)
    total = math.sqrt(2 * (noise + 1e-4))
    assert printed[-1].startswith("1000.0 to 100000.0 Hz: noise/carrier ")
    assert " rad rms, time jitter 24.8 ps rms," in printed[-1]
    assert (
        f"; without 1 spur: {10 * math.log10(noise):.2f} dB,"
        f" {math.sqrt(2 * noise):.4g} rad, 23.6 ps, 445"
    ) in printed[-1]
    saved_integrals = phase_noise_file.parse(file.read_text()).integrals
    assert saved_integrals is not None
    assert saved_integrals.spurs == 1
    assert saved_integrals.phase_jitter_rad == pytest.approx(total, rel=1e-3)
    # Drawn again and integrated over both spurs.
    unopened(monkeypatch)
    picture = tmp_path / "plot.svg"
    plot = ["plot-phase-noise", str(file), str(picture), "--integrate", "1k", "1M"]
    assert hp_8560e.main(plot) == 0
    assert "; without 2 spurs: " in capsys.readouterr().out
    assert "without 2 spurs:" in texts(picture)


def test_the_integrals_pass_over_a_point_without_a_noise_value() -> None:
    """The noise is a power law between the points either side of it."""
    points = [point(offset, vco(offset)) for offset in (1e3, 3e3, 2e4, 1e5)]
    whole = phase_noise.integrals(points, low_hz=1e3, high_hz=1e5)
    points[1] = dataclasses.replace(points[1], noise_dBc_Hz=None)
    assert phase_noise.integrals(points, low_hz=1e3, high_hz=1e5) == pytest.approx(
        whole
    )
    # At the end, the points with a value are what there is to span.
    points[0] = dataclasses.replace(points[0], noise_dBc_Hz=None)
    assert phase_noise.integrals(points, low_hz=1e3, high_hz=1e5).low_hz == 2e4


def test_a_plot_of_another_suffix_or_of_nothing_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="one of .png .svg"):
        phase_noise.check_plot(tmp_path / "plot.pdf")
    with pytest.raises(ValueError, match="one of .png .svg"):
        phase_noise.plot([saved()], tmp_path / "plot", noise=NOISE)
    empty = saved(measurement=PhaseNoise(carrier=CARRIER, attenuation_dB=10, points=()))
    for runs in ([], [saved(), empty]):
        with pytest.raises(ValueError, match="needs a run, and points in each"):
            phase_noise.plot(runs, tmp_path / "plot.png", noise=NOISE)
    assert not list(tmp_path.iterdir())


def test_without_matplotlib_a_plot_names_the_extra(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setitem(sys.modules, "matplotlib.figure", None)
    with pytest.raises(RuntimeError, match="uv sync --extra plot"):
        phase_noise.check_plot(tmp_path / "plot.png")


def cli(
    monkeypatch: pytest.MonkeyPatch, *argv: str, resource: FakeSource | None = None
) -> FakeSource:
    """Run the verb against the fake source, or the one given."""
    resource = resource or FakeSource()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert hp_8560e.main(["measure-phase-noise", *argv]) == 0
    return resource


def test_cli_measures_writes_the_run_and_prints_the_carrier_and_flags(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    file, table = tmp_path / "noise.json", tmp_path / "noise.csv"
    resource = cli(
        monkeypatch,
        str(file),
        "--carrier",
        "300M",
        "--max-offset",
        "10M",
        "--csv",
        str(table),
    )
    assert resource.written.index("SER?;") < resource.written.index("IP;")
    run = phase_noise_file.parse(file.read_text(encoding="ascii"))
    assert (run.identity, run.serial_number, run.firmware) == (
        "HP8560E,002,H03",
        SERIAL,
        "971024",
    )
    assert run.when.tzinfo is not None
    assert run.when.microsecond == 0
    assert run.settings == Settings(
        carrier_hz=300e6,
        min_offset_hz=100.0,
        max_offset_hz=10e6,
        points_per_decade=phase_noise.POINTS_PER_DECADE,
        carrier_offscreen_dB=phase_noise.CARRIER_OFFSCREEN_DB,
        attenuation_dB=None,
        cross_check=False,
    )
    assert run.integrals is None
    assert run.measurement.carrier == CARRIER
    assert len(run.measurement.points) == 5 * phase_noise.POINTS_PER_DECADE
    assert len(run.measurement.decades) == 5
    # The CSV is the run's points.
    assert table.read_text(encoding="ascii") == phase_noise.as_csv(run.measurement)
    lines = list(
        csv_comments.uncommented(table.read_text(encoding="ascii").splitlines())
    )
    assert lines[0] == CSV_HEADER
    assert len(lines) == 1 + 5 * phase_noise.POINTS_PER_DECADE
    offset, noise, bandwidth, count, own, flags = lines[1].split(",")
    assert float(noise) == pytest.approx(vco(float(offset)), abs=0.02)
    assert (bandwidth, flags) == ("10", "")
    assert int(count) > 1
    assert float(own) == pytest.approx(-88.0, abs=1.0)
    assert lines[-1].endswith(",analyzer-noise")
    printed = capsys.readouterr().out.splitlines()
    assert printed[0] == "carrier 300000000.0 Hz -10.0 dBm, attenuation 10 dB"
    assert len(printed) == 2
    assert printed[1].startswith("analyzer-noise: ")
    assert printed[1].endswith(" of 100 points")


@pytest.mark.parametrize(
    ("level_dBm", "attenuation", "warning"),
    [
        (
            -10.0,
            None,
            (
                "warning: 10 dB of attenuation, not 0: the analyzer's own noise is"
                " 10 dB higher against the carrier; --attenuation 0 puts it at"
                " -10.0 dBm at the mixer\n"
            ),
        ),
        (
            5.0,
            None,
            (
                "warning: 20 dB of attenuation, not 0: the analyzer's own noise is"
                " 20 dB higher against the carrier; the carrier is too strong for"
                " 0 dB\n"
            ),
        ),
        (-10.0, "0", ""),
    ],
)
def test_cli_warns_of_an_attenuation_not_0_db(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    level_dBm: float,
    attenuation: str | None,
    warning: str,
) -> None:
    given = () if attenuation is None else ("--attenuation", attenuation)
    cli(
        monkeypatch,
        str(tmp_path / "noise.json"),
        "--carrier",
        "300M",
        "--max-offset",
        "1k",
        *given,
        resource=FakeSource(level_dBm=level_dBm),
    )
    assert capsys.readouterr().err == warning


def test_cli_writes_no_csv_unless_asked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cli(monkeypatch, str(tmp_path / "noise.json"), "--carrier", "300M")
    assert [path.name for path in tmp_path.iterdir()] == ["noise.json"]


def test_cli_does_not_write_over_a_run_and_opens_no_analyzer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "noise.json"
    file.write_text("before")
    resource = FakeSource()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    argv = ["measure-phase-noise", str(file), "--carrier", "300M"]
    with pytest.raises(FileExistsError, match="noise.json: there already"):
        hp_8560e.main(argv)
    assert not resource.written
    assert file.read_text() == "before"


def test_cli_keeps_a_run_whose_integrals_cannot_be_made(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file, table = tmp_path / "noise.json", tmp_path / "noise.csv"

    def none(*args: object, **keywords: object) -> phase_noise.Integrals:
        raise ValueError("the points span none of the integration limits")

    monkeypatch.setattr(phase_noise, "integrals", none)
    resource = FakeSource()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    argv = ["measure-phase-noise", str(file), "--carrier", "300M", "--csv", str(table)]
    with pytest.raises(
        ValueError,
        match="not integrated: the points span none .*noise.json, without integrals",
    ):
        hp_8560e.main([*argv, "--integrate", "1k", "100k"])
    run = phase_noise_file.parse(file.read_text(encoding="ascii"))
    assert run.integrals is None
    assert run.measurement.points
    assert table.read_text(encoding="ascii") == phase_noise.as_csv(run.measurement)
    assert " to 100000.0 Hz: noise/carrier" not in capsys.readouterr().out


def test_cli_takes_si_prefixes_and_its_options(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    file = tmp_path / "noise.json"
    prefixed, plain = (
        cli(monkeypatch, str(tmp_path / name), *arguments).written
        for name, arguments in (
            (
                "m.json",
                ("--carrier", "300M", "--min-offset", "1k", "--max-offset", "100k"),
            ),
            (
                "e.json",
                ("--carrier", "300e6", "--min-offset", "1e3", "--max-offset", "1e5"),
            ),
        )
    )
    assert prefixed == plain
    assert "FA 300001000.0HZ;" in prefixed
    assert "FB 300100000.0HZ;" in prefixed
    assert "FA 300000100.0HZ;" not in prefixed
    assert "FA 300100000.0HZ;" not in prefixed
    written = cli(
        monkeypatch,
        str(file),
        "--carrier",
        "300M",
        "--max-offset",
        "1k",
        "--points-per-decade",
        "5",
        "--carrier-offscreen",
        "10",
        "--attenuation",
        "20",
    ).written
    assert "RL -20.0DBM;" in written
    assert "AT 20DB;" in written
    run = phase_noise_file.parse(file.read_text(encoding="ascii"))
    assert len(run.measurement.points) == 5
    assert run.measurement.attenuation_dB == 20
    assert run.settings == Settings(
        carrier_hz=300e6,
        min_offset_hz=100.0,
        max_offset_hz=1e3,
        points_per_decade=5,
        carrier_offscreen_dB=10.0,
        attenuation_dB=20,
        cross_check=False,
    )


def test_cli_prints_the_cross_checks_and_saves_them(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    file, checked = tmp_path / "noise.json", tmp_path / "checked.json"
    table = tmp_path / "checked.csv"
    arguments = ["--carrier", "300M", "--max-offset", "10k"]
    cli(monkeypatch, str(file), *arguments)
    assert "cross-check" not in capsys.readouterr().out
    resource = cli(
        monkeypatch, str(checked), *arguments, "--cross-check", "--csv", str(table)
    )
    assert resource.written.count("MKNOISE ON;") == 2
    plain = phase_noise_file.parse(file.read_text(encoding="ascii"))
    run = phase_noise_file.parse(checked.read_text(encoding="ascii"))
    assert run.measurement.points == plain.measurement.points
    assert plain.measurement.cross_checks == ()
    assert [c.resolution_bandwidth_hz for c in run.measurement.cross_checks] == [
        10.0,
        100.0,
    ]
    assert run.settings.cross_check
    lines = list(
        csv_comments.uncommented(table.read_text(encoding="ascii").splitlines())
    )
    assert lines[0] == f"{CSV_HEADER},{phase_noise.CROSS_CHECK_CSV_HEADER}"
    assert {line.count(",") for line in lines} == {9}
    assert [at for at, line in enumerate(lines) if not line.endswith(",,,,")] == [
        0,
        10,
        30,
    ]
    assert lines[10].endswith(",316.00,-49.98,-50.00,0.02")
    printed = capsys.readouterr().out.splitlines()
    # Each at a trace point, where the source is 0.02 dB above what it is
    # at the frequency asked of the marker, 316.2 Hz and 3162 Hz.
    assert printed[1:] == [
        (
            "cross-check at 316.0 Hz, 10 Hz bandwidth: -49.98 dBc/Hz,"
            " noise marker -50.00, difference +0.02 dB"
        ),
        (
            "cross-check at 3160.0 Hz, 100 Hz bandwidth: -69.98 dBc/Hz,"
            " noise marker -70.00, difference +0.02 dB"
        ),
    ]


def test_cli_prints_each_spur_and_saves_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = FakeSource(model=lambda offset_hz: -130.0)
    resource.tones = [(3010.0, -60.0), (30.1e3, -80.0)]
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    file, table = tmp_path / "noise.json", tmp_path / "noise.csv"
    picture = tmp_path / "noise.svg"
    argv = ["measure-phase-noise", str(file), "--carrier", "300M", "--csv", str(table)]
    assert hp_8560e.main([*argv, "--plot", str(picture)]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert [line for line in printed if line.startswith("spur at")] == [
        "spur at 3010.0 Hz: -60.0 dBc, in a 100 Hz bandwidth",
        "spur at 30100.0 Hz: -80.0 dBc, in a 300 Hz bandwidth",
    ]
    # A tone astride two bins flags both.
    assert "spur: 4 of 80 points" in printed
    run = phase_noise_file.parse(file.read_text(encoding="ascii"))
    assert [round(s.offset_hz) for s in run.measurement.spurs] == [3010, 30100]
    assert [round(s.level_dBc, 1) for s in run.measurement.spurs] == [-60.0, -80.0]
    said = texts(picture)
    assert "-60.0 dBc" in said
    assert "-80.0 dBc" in said
    # The CSV is the points, as without spurs.
    lines = list(
        csv_comments.uncommented(table.read_text(encoding="ascii").splitlines())
    )
    assert lines[0] == CSV_HEADER
    assert len([line for line in lines if line.endswith("spur")]) == 4
    # The bin that is all the -60 dBc tone's has no noise.
    (gap,) = [line for line in lines if ",," in line]
    assert gap.startswith("2993.35,,100,0,")
    (saved_gap,) = [p for p in run.measurement.points if p.noise_dBc_Hz is None]
    assert saved_gap.flags == {Flag.SPUR}


def test_cli_prints_the_integrals_and_a_weak_carrier(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = FakeSource(level_dBm=-30.0)
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    argv = ["measure-phase-noise", str(tmp_path / "noise.json"), "--carrier", "300M"]
    assert hp_8560e.main([*argv, "--integrate", "1k", "100k"]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[0] == "carrier 300000000.0 Hz -30.0 dBm, attenuation 10 dB"
    assert printed[1] == "carrier not from -10 to 20 dBm, the optimum"
    # L = k / f^2 from 1 kHz to 100 kHz, as the closed form has it.
    k = 10.0 ** (-60.0 / 10) * 1e6
    noise = k * (1 / 1e3 - 1 / 1e5)
    assert printed[-1] == (
        "1000.0 to 100000.0 Hz:"
        f" noise/carrier {10 * math.log10(noise):.2f} dB,"
        f" phase jitter {math.sqrt(2 * noise):.4g} rad rms,"
        " time jitter 23.6 ps rms,"
        f" residual FM {math.sqrt(2 * k * 99e3):.4g} Hz rms"
    )


@pytest.mark.parametrize("suffix", phase_noise.PLOT_SUFFIXES)
def test_cli_draws_the_plot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, suffix: str
) -> None:
    picture = tmp_path / f"noise{suffix}"
    cli(
        monkeypatch,
        str(tmp_path / "noise.json"),
        "--carrier",
        "300M",
        "--integrate",
        "1k",
        "100k",
        "--plot",
        str(picture),
    )
    assert picture.stat().st_size > 1000
    if suffix == ".svg":
        assert "HP8560E, firmware 971024" in picture.read_text(encoding="utf-8")


def test_cli_saves_a_label_and_refuses_one_that_is_no_line(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file, picture = tmp_path / "noise.json", tmp_path / "noise.svg"
    arguments = [str(file), "--carrier", "300M", "--max-offset", "10k"]
    cli(monkeypatch, *arguments)
    assert phase_noise_file.parse(file.read_text(encoding="ascii")).label is None
    file.unlink()
    label = "VCO board 3, 5 V \u00b1 1%"
    cli(monkeypatch, *arguments, "--label", label, "--plot", str(picture))
    assert phase_noise_file.parse(file.read_text(encoding="ascii")).label == label
    assert label in map(html.unescape, texts(picture))
    file.unlink()
    for refused in ("", "   ", "two\nlines"):
        resource = FakeSource()
        monkeypatch.setattr(
            pyvisa, "ResourceManager", lambda backend, r=resource: FakeManager(r)
        )
        with pytest.raises(ValueError, match="a label"):
            hp_8560e.main(["measure-phase-noise", *arguments, "--label", refused])
        assert not resource.written
    assert not file.exists()


def test_a_plot_of_several_runs_has_each_ones_integrals_in_the_legend(
    tmp_path: Path,
) -> None:
    second = quieter()
    integrated = dataclasses.replace(
        second,
        label="quiet",
        integrals=phase_noise.integrals(
            second.measurement.points, low_hz=1e3, high_hz=100e3
        ),
    )
    runs = [saved(label="noisy", integrate=True), integrated, saved(label="bare")]
    phase_noise.plot(runs, tmp_path / "plot.svg", noise=NOISE)
    said = texts(tmp_path / "plot.svg")
    # Each under its own name: the time jitter, the radians and the
    # residual FM over the offsets it was integrated between.
    at = said.index("noisy, 2026-12-07 12:00+00:00")
    assert said[at + 1] == "2000 to 50000 Hz: 16.4 ps rms, 0.031 rad, FM 310 Hz"
    at = said.index("quiet, 2026-12-08 09:30+00:00")
    assert said[at + 1] == "1200 to 80000 Hz: 2.15 ps rms, 0.00405 rad, FM 39.7 Hz"
    at = said.index("bare, 2026-12-07 12:00+00:00")
    assert " rad, FM " not in said[at + 1]
    # No box: that is one run's.
    assert not [text for text in said if text.startswith("noise/carrier")]
    plain = tmp_path / "plain.svg"
    phase_noise.plot(
        [saved(label="noisy"), second, saved(label="bare")], plain, noise=NOISE
    )
    assert not [text for text in texts(plain) if " rad, FM " in text]


def test_cli_plot_integrates_each_saved_run_and_prints_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    unopened(monkeypatch)
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    first.write_text(phase_noise_file.as_json(saved(integrate=True)))
    second.write_text(phase_noise_file.as_json(quieter()))
    picture = tmp_path / "plot.svg"
    # Without it one run has the integrals its file has, and nothing is
    # printed.
    assert hp_8560e.main(["plot-phase-noise", str(first), str(picture)]) == 0
    assert "2000 to 50000 Hz:" in texts(picture)
    assert not capsys.readouterr().out
    # L = k / f^2 from 3 kHz to 12 kHz, as the closed form has it; the
    # file's own integrals give way, and the file keeps them.
    k = 10.0 ** (-60.0 / 10) * 1e6
    noise = k * (1 / 3e3 - 1 / 12e3)
    line = (
        "3000.0 to 12000.0 Hz:"
        f" noise/carrier {10 * math.log10(noise):.2f} dB,"
        f" phase jitter {math.sqrt(2 * noise):.4g} rad rms,"
        " time jitter 11.9 ps rms,"
        f" residual FM {math.sqrt(2 * k * 9e3):.4g} Hz rms"
    )
    plot = ["plot-phase-noise", str(first), str(picture), "--integrate", "3k", "12k"]
    assert hp_8560e.main(plot) == 0
    assert capsys.readouterr().out.splitlines() == [f"{first}: {line}"]
    said = texts(picture)
    assert "3000 to 12000 Hz:" in said
    assert "time jitter 11.9 ps rms" in said
    assert "2000 to 50000 Hz:" not in said
    saved_integrals = phase_noise_file.parse(first.read_text()).integrals
    assert saved_integrals is not None
    assert saved_integrals.low_hz == 2e3
    # Several: a line each, and limits beyond a run's points are its
    # points' ends.  From 1.2 kHz to 80 kHz the closed form is 0.0405 rad,
    # 21.5 ps of 300 MHz, and 397 Hz; the second run is 20 dB quieter.
    both = [str(first), str(second), str(picture), "--integrate", "100", "1M"]
    assert hp_8560e.main(["plot-phase-noise", *both]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert len(printed) == 2
    assert printed[0].startswith(f"{first}: 1200.0 to 80000.0 Hz: noise/carrier ")
    assert printed[1].startswith(f"{second}: 1200.0 to 80000.0 Hz: noise/carrier ")
    assert printed[0].endswith(" time jitter 21.5 ps rms, residual FM 397 Hz rms")
    assert printed[1].endswith(" time jitter 2.15 ps rms, residual FM 39.7 Hz rms")
    said = texts(picture)
    assert said.count("1200 to 80000 Hz: 21.5 ps rms, 0.0405 rad, FM 397 Hz") == 1
    assert said.count("1200 to 80000 Hz: 2.15 ps rms, 0.00405 rad, FM 39.7 Hz") == 1


@pytest.mark.parametrize(
    ("limits", "why"),
    [
        (["10k", "1k"], "first.json: integration from 10000.0 to 1000.0 Hz does not"),
        (["1M", "10M"], "first.json: the points span none"),
        (["10", "100"], "first.json: the points span none"),
    ],
)
def test_cli_plot_refuses_limits_a_run_has_nothing_between(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    limits: list[str],
    why: str,
) -> None:
    unopened(monkeypatch)
    first, picture = tmp_path / "first.json", tmp_path / "plot.png"
    first.write_text(phase_noise_file.as_json(saved()))
    with pytest.raises(ValueError, match=why):
        hp_8560e.main(
            ["plot-phase-noise", str(first), str(picture), "--integrate", *limits]
        )
    assert not picture.exists()
    assert not capsys.readouterr().out


def test_cli_plot_labels_saved_runs_in_their_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unopened(monkeypatch)
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    first.write_text(phase_noise_file.as_json(saved(label="as saved")))
    second.write_text(phase_noise_file.as_json(quieter()))
    picture = tmp_path / "plot.svg"
    plot = ["plot-phase-noise", str(first), str(second), str(picture)]
    assert hp_8560e.main(plot) == 0
    said = texts(picture)
    assert "as saved, 2026-12-07 12:00+00:00" in said
    assert "300.001000 MHz, 3.0 dBm, 2026-12-08 09:30+00:00" in said
    assert hp_8560e.main([*plot, "--label", "baseline", "--label", "VCO"]) == 0
    said = texts(picture)
    assert "baseline, 2026-12-07 12:00+00:00" in said
    assert "VCO, 2026-12-08 09:30+00:00" in said
    assert not [text for text in said if "as saved" in text or "MHz" in text]
    # The files keep the labels they had.
    assert phase_noise_file.parse(first.read_text()).label == "as saved"
    assert phase_noise_file.parse(second.read_text()).label is None
    picture.unlink()
    with pytest.raises(ValueError, match="1 labels for 2 runs"):
        hp_8560e.main([*plot, "--label", "baseline"])
    with pytest.raises(ValueError, match="a label has no"):
        hp_8560e.main([*plot, "--label", "baseline", "--label", "a\tb"])
    assert not picture.exists()


def unopened(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any analyzer opened from here on fails the test."""

    def opened(backend: str) -> FakeManager:
        raise AssertionError("an analyzer was opened")

    monkeypatch.setattr(pyvisa, "ResourceManager", opened)


def test_cli_plots_saved_runs_without_opening_an_analyzer(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    measured = tmp_path / "measured.svg"
    arguments = ["--carrier", "300M", "--integrate", "1k", "100k"]
    cli(monkeypatch, str(first), *arguments, "--plot", str(measured))
    cli(monkeypatch, str(second), "--carrier", "300M", "--max-offset", "10k")
    capsys.readouterr()
    unopened(monkeypatch)
    again, both = tmp_path / "again.svg", tmp_path / "both.png"
    assert hp_8560e.main(["plot-phase-noise", str(first), str(again)]) == 0
    assert hp_8560e.main(["plot-phase-noise", str(first), str(second), str(both)]) == 0
    assert not capsys.readouterr().out

    def drawn(picture: Path) -> list[str]:
        """What a plot says: the text matplotlib notes beside its shapes."""
        text = picture.read_text(encoding="utf-8")
        return [line for line in text.splitlines() if line.lstrip().startswith("<!--")]

    # The saved run draws as the measurement did.
    assert drawn(again) == drawn(measured)
    assert "time jitter 23.6 ps rms" in again.read_text(encoding="utf-8")
    assert both.stat().st_size > 1000


@pytest.mark.parametrize(
    ("files", "why"),
    [
        (["plot.png"], "give a run's file"),
        (["run.json", "plot.pdf"], "one of .png .svg"),
        (["other.json", "plot.png"], "other.json: not a file of the format"),
        (["broken.json", "plot.png"], "broken.json: not JSON"),
    ],
)
def test_cli_plot_refuses_what_it_cannot_draw(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, files: list[str], why: str
) -> None:
    unopened(monkeypatch)
    (tmp_path / "run.json").write_text(phase_noise_file.as_json(saved()))
    (tmp_path / "other.json").write_text('{"format": "another"}')
    (tmp_path / "broken.json").write_text("{")
    with pytest.raises(ValueError, match=why):
        hp_8560e.main(["plot-phase-noise", *(str(tmp_path / file) for file in files)])
    assert not (tmp_path / "plot.png").exists()


def test_cli_plot_without_matplotlib_names_the_extra(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unopened(monkeypatch)
    monkeypatch.setitem(sys.modules, "matplotlib.figure", None)
    (tmp_path / "run.json").write_text(phase_noise_file.as_json(saved()))
    with pytest.raises(RuntimeError, match="uv sync --extra plot"):
        hp_8560e.main(
            ["plot-phase-noise", str(tmp_path / "run.json"), str(tmp_path / "p.png")]
        )


def test_cli_without_matplotlib_ends_before_the_analyzer_is_opened(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setitem(sys.modules, "matplotlib.figure", None)
    resource = FakeSource()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    file, picture = tmp_path / "noise.json", tmp_path / "noise.png"
    with pytest.raises(RuntimeError, match="uv sync --extra plot"):
        hp_8560e.main(
            [
                "measure-phase-noise",
                str(file),
                "--carrier",
                "300M",
                "--plot",
                str(picture),
            ]
        )
    assert not resource.written
    assert not file.exists()
    assert not picture.exists()
    assert not capsys.readouterr().out


@pytest.mark.parametrize(
    ("arguments", "why"),
    [
        (["--min-offset", "10"], "not rising within"),
        (["--max-offset", "300k"], "not a power of ten"),
        (["--integrate", "10", "1k"], "not rising within the offsets"),
        (["--integrate", "1k", "10M"], "not rising within the offsets"),
        (["--integrate", "10k", "1k"], "not rising within the offsets"),
        (["--plot", "noise.pdf"], "one of .png .svg"),
    ],
)
def test_cli_refuses_before_the_analyzer_is_opened(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, arguments: list[str], why: str
) -> None:
    resource = FakeSource()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    argv = ["measure-phase-noise", str(tmp_path / "noise.json"), "--carrier", "300M"]
    with pytest.raises(ValueError, match=why):
        hp_8560e.main([*argv, *arguments])
    assert not resource.written


def test_cli_needs_a_carrier_and_refuses_a_unit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    file = str(tmp_path / "noise.json")
    with pytest.raises(SystemExit):
        cli(monkeypatch, file)
    assert "--carrier" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli(monkeypatch, file, "--carrier", "300MHz")
    assert "argument --carrier: invalid" in capsys.readouterr().err
