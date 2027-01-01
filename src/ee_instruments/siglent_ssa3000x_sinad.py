"""The SINAD of an AM or FM carrier's modulation, computed from the waveform a
Siglent SSA3000X Plus demodulates.

    siglent_ssa3000x ... modulation-sinad am|fm --center HZ [--attenuation DB]
                                          [--ifbw HZ] [--low-pass off|HZ]
                                          [--high-pass off|HZ]
                                          [--tone HZ] [--captures N]

What the analyzer itself calls SINAD is the tone over its harmonics, twice, in
dB, and not SINAD (ee_instruments.siglent_ssa3000x_modulation).

# Definition

SINAD here is the radio one, (S+N+D)/(N+D) in power, as in the 12 dB SINAD
sensitivity test: S the tone, N+D all else but the mean.  The converters' one,
S/(N+D), is 10 log(10^(SINAD/10) - 1): 12.04 dB for 12.30, 6.02 for 6.99.

# Method

Everything below the high-pass, 300 Hz by default, is fitted to each capture
with a sine and a cosine at the tone's frequency by least squares; the sine and
cosine are S, what is below 300 Hz is dropped, and the rest, up to the low-pass,
is N+D.  A filter's transient would take most of so short a capture.  A CTCSS
(PL) or DCS signal and hum so do not count; with `--high-pass off` they do.  The
frequency is the one that leaves the least, within one over the capture's
length of the rate the analyzer measured, or of a tone given.  Over several
captures the powers are averaged, not the dB.

The waveform the analyzer gives falls off with frequency, by 16 % at a low-pass,
where its own deviation does not; the fits are corrected for it
(`WAVEFORM_DROOP`).  Above the low-pass it has images of the tone, 41 dB
down at 3 kHz, which are not the signal's.

Only what the filters pass is counted: a low-pass under about three times the
rate takes the harmonics away.  A capture of under `MIN_CYCLES` of the tone is
refused; it lengthens as the low-pass narrows, 19.58 ms at 3 kHz.

# CTCSS

With the high-pass on, FM's CTCSS tone is measured by one more capture, at the
narrowest low-pass not under 300 Hz, 156 ms long at an IFBW of 60 kHz: the
strongest tone from 65 to 256 Hz, if it is over half of what is below the
low-pass.
"""

import argparse
import math
import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

import numpy as np
import numpy.typing as npt

from ee_instruments.siglent_ssa3000x_modulation import (
    AMOUNTS,
    LOW_PASS_DIVIDERS,
    OFF,
    Demodulation,
    Modulation,
    SiglentModulation,
    WaveformSample,
    add_demodulation,
    low_pass_hz,
    wanted,
)
from ee_instruments.units import si_number

# The fewest of the tone's cycles in a waveform: with fewer the fit takes in
# some of the noise and of the other tones.  1 kHz at a low-pass of 10 kHz, for
# its harmonics, has 4.9.
MIN_CYCLES = 4.0
DEFAULT_CAPTURES = 5
# The least of the residual's power a tone can have: a fit beside a tone finds
# its first sidelobe, 0.05 of its power, and in noise alone some 0.02.
MIN_TONE_TO_RESIDUAL = 0.1
# The search of the frequency: steps to each side of the best so far, each
# round's a tenth of the last one's.  The last step is 1e-5 over the
# waveform's length, which leaves under -90 dB of the tone in the residual.
SEARCH_STEPS = 10
SEARCH_ROUNDS = 5
# The bottom of the speech band, above CTCSS and DCS; and no high-pass.
DEFAULT_HIGH_PASS_HZ = 300.0
HIGH_PASS_OFF_HZ = 0.0
# How far above the high-pass the tone is to be, over the capture's length:
# nearer, the fit cannot tell it from what is below.
TONE_CLEARANCE = 2.0
# How far past the low-pass the residual is counted, over it: its edge is soft.
LOW_PASS_MARGIN = 1.1
# The sines a band is fitted with are this over the waveform's length apart.
BAND_STEP = 0.5
# The combinations of them under this of the strongest are dropped: few of what
# is taken out below the high-pass, so that none is left, and more of the band
# whose power is counted, so that noise from outside it is not.
BELOW_RANK_LIMIT = 1e-4
BAND_RANK_LIMIT = 0.03
# Where a CTCSS tone is looked for: they go from 67.0 to 254.1 Hz.
CTCSS_RANGE_HZ = (65.0, 256.0)
# The coarse search's steps, over the waveform's length.
CTCSS_STEP = 0.1
# The low-pass for it is the narrowest not under this.
CTCSS_LOW_PASS_HZ = 300.0
# The fewest of the lowest one's cycles in a waveform: of the narrowest low-pass
# not under that, 800 Hz at an IFBW of 480 kHz, a capture is some 39 ms.
MIN_CTCSS_CYCLES = 2.0
# The least deviation taken for one.
MIN_CTCSS_DEVIATION_HZ = 50.0
# The waveform read is less than the analyzer's own deviation as a tone has more
# cycles in it: by this x cycles^2, within 0.01 to 59 of them, as an SSA3021X
# Plus had it at low-passes from 300 Hz to 10 kHz.
WAVEFORM_DROOP = 4.75e-5

Floats = npt.NDArray[np.float64]


class ToneNotFound(ValueError):
    """No tone near the frequency it was looked for at."""


@dataclass(frozen=True, kw_only=True)
class ToneFit:
    """A tone fitted to a waveform; the powers are in its unit squared."""

    frequency_hz: float
    tone_power: float
    # Of all else in the band: the noise and the distortion.
    residual_power: float


@dataclass(frozen=True, kw_only=True)
class CtcssTone:
    frequency_hz: float
    deviation_hz: float


@dataclass(frozen=True, kw_only=True)
class SinadResult:
    """What several captures gave."""

    modulation: Modulation
    # The tone's, as fitted.
    rate_hz: float
    # The FM deviation, Hz, or the AM depth, percent, as the analyzer gives it.
    amount: float
    # (S+N+D)/(N+D).
    sinad_dB: float
    # None for AM, with the high-pass off, or if none is found.
    ctcss: CtcssTone | None = None


def _tone_columns(times: Floats, frequency_hz: float) -> Floats:
    phase = 2 * np.pi * frequency_hz * times
    return np.column_stack((np.sin(phase), np.cos(phase)))


def _gain(frequency_hz: float, times: Floats) -> float:
    """The waveform's, at a frequency."""
    return 1 - WAVEFORM_DROOP * (frequency_hz * float(np.ptp(times))) ** 2


def _frequencies(times: Floats, *, low_hz: float, high_hz: float) -> list[float]:
    """What a band is fitted with, 0 left out."""
    step_hz = BAND_STEP / float(np.ptp(times))
    return [float(hz) for hz in np.arange(low_hz, high_hz, step_hz) if hz > 0]


def _below(times: Floats, high_hz: float) -> Floats:
    """Orthonormal columns that span the mean and all a waveform can have below
    a frequency."""
    columns = np.column_stack(
        [
            np.ones_like(times),
            *(
                _tone_columns(times, frequency_hz)
                for frequency_hz in _frequencies(times, low_hz=0.0, high_hz=high_hz)
            ),
        ]
    )
    left, strengths, _ = np.linalg.svd(columns, full_matrices=False)
    spanning: Floats = left[:, strengths > BELOW_RANK_LIMIT * strengths[0]]
    return spanning


def _without(band: Floats, columns: Floats) -> Floats:
    """Columns, less what a band's span of them."""
    left: Floats = columns - band @ (band.T @ columns)
    return left


def _fit_beside(
    band: Floats, times: Floats, values: Floats, frequency_hz: float
) -> tuple[ToneFit, Floats]:
    """A tone fitted together with a band, which the values are already
    without; and the residual."""
    columns = _without(
        band, _gain(frequency_hz, times) * _tone_columns(times, frequency_hz)
    )
    solution, *_ = np.linalg.lstsq(columns, values)
    sine, cosine = solution
    residual = values - columns @ solution
    return ToneFit(
        frequency_hz=frequency_hz,
        tone_power=float(sine**2 + cosine**2) / 2,
        residual_power=float(np.mean(residual**2)),
    ), residual


def _power_in_band(
    times: Floats, values: Floats, *, low_hz: float, high_hz: float
) -> float:
    """The power from one frequency to another, before the waveform's droop."""
    frequencies = _frequencies(times, low_hz=low_hz, high_hz=high_hz)
    columns = np.hstack([_tone_columns(times, hz) for hz in frequencies])
    solution, *_ = np.linalg.lstsq(columns, values, rcond=BAND_RANK_LIMIT)
    # A sine and a cosine at each.
    gains = np.repeat([_gain(hz, times) for hz in frequencies], 2)
    return float(np.mean((columns @ (solution / gains)) ** 2))


def _refined(
    fitted: Callable[[float], ToneFit], *, near_hz: float, within_hz: float
) -> ToneFit:
    """The fit that leaves the least, within so much of a frequency.  Raises
    ToneNotFound if it is at an end of the frequencies searched."""
    step_hz = within_hz / SEARCH_STEPS
    best = fitted(near_hz)
    for search in range(SEARCH_ROUNDS):
        fits = [
            fitted(best.frequency_hz + step * step_hz)
            for step in range(-SEARCH_STEPS, SEARCH_STEPS + 1)
        ]
        best = min(fits, key=lambda fit: fit.residual_power)
        if search == 0 and best in (fits[0], fits[-1]):
            raise ToneNotFound(
                f"no tone found within {within_hz:g} Hz of {near_hz:g} Hz"
            )
        step_hz /= SEARCH_STEPS
    return best


def _arrays(samples: Sequence[WaveformSample]) -> tuple[Floats, Floats]:
    return (
        np.array([sample.time_s for sample in samples], dtype=np.float64),
        np.array([sample.value for sample in samples], dtype=np.float64),
    )


def fit_tone(
    samples: Sequence[WaveformSample],
    *,
    near_hz: float,
    high_pass_hz: float = HIGH_PASS_OFF_HZ,
    low_pass_hz: float = math.inf,
) -> ToneFit:
    """Fit a tone, and an offset and all below `high_pass_hz` with it, by least
    squares, at the frequency within one over the waveform's length of
    `near_hz` that leaves the least.  The residual is counted to a little over
    `low_pass_hz`, corrected for the waveform's droop; with the low-pass off
    all of it is, as it is.  Raises ValueError for under MIN_CYCLES of the tone, under
    two samples a cycle, or a tone too near the high-pass, and ToneNotFound if
    the least is at an end of the frequencies searched, or the tone is under
    MIN_TONE_TO_RESIDUAL."""
    times, values = _arrays(samples)
    length_s = float(np.ptp(times)) if len(samples) else 0.0
    cycles = near_hz * length_s
    if not cycles >= MIN_CYCLES:
        raise ValueError(
            f"{cycles:.3g} cycles of {near_hz:g} Hz in a waveform of {length_s:g} s,"
            f" of {MIN_CYCLES:g} needed: a narrower low-pass captures longer"
        )
    if len(samples) <= 2 * cycles:
        raise ValueError(
            f"{len(samples)} samples in {length_s:g} s are too few for {near_hz:g} Hz"
        )
    if high_pass_hz > 0 and near_hz < high_pass_hz + TONE_CLEARANCE / length_s:
        raise ValueError(
            f"a tone of {near_hz:g} Hz is too near the high-pass, {high_pass_hz:g} Hz,"
            f" in a waveform of {length_s:g} s: lower it or turn it off"
        )
    below = _below(times, high_pass_hz)
    above = _without(below, values)
    best = _refined(
        lambda frequency_hz: _fit_beside(below, times, above, frequency_hz)[0],
        near_hz=near_hz,
        within_hz=1 / length_s,
    )
    top_hz = low_pass_hz * LOW_PASS_MARGIN
    if top_hz < len(samples) / (2 * length_s):
        _, residual = _fit_beside(below, times, above, best.frequency_hz)
        best = replace(
            best,
            residual_power=_power_in_band(
                times, residual, low_hz=high_pass_hz, high_hz=top_hz
            ),
        )
    if best.tone_power < MIN_TONE_TO_RESIDUAL * best.residual_power:
        raise ToneNotFound(f"no tone found near {near_hz:g} Hz, only other signals")
    return best


def find_ctcss(
    samples: Sequence[WaveformSample], *, rate_hz: float
) -> CtcssTone | None:
    """The CTCSS tone in an FM waveform that went through a low-pass, with what
    it left of a tone of `rate_hz`; None if there is none.  Raises ValueError
    for under MIN_CTCSS_CYCLES of the lowest."""
    times, values = _arrays(samples)
    length_s = float(np.ptp(times)) if len(samples) else 0.0
    lowest_hz, highest_hz = CTCSS_RANGE_HZ
    if not lowest_hz * length_s >= MIN_CTCSS_CYCLES:
        raise ValueError(f"a waveform of {length_s:g} s is too short for CTCSS")
    others, _ = np.linalg.qr(
        np.column_stack((np.ones_like(times), _tone_columns(times, rate_hz)))
    )
    rest = _without(others, values)

    def fitted(frequency_hz: float) -> ToneFit:
        return _fit_beside(others, times, rest, frequency_hz)[0]

    step_hz = CTCSS_STEP / length_s
    coarse = min(
        (fitted(float(hz)) for hz in np.arange(lowest_hz, highest_hz, step_hz)),
        key=lambda fit: fit.residual_power,
    )
    try:
        best = _refined(fitted, near_hz=coarse.frequency_hz, within_hz=step_hz)
    except ToneNotFound:
        return None
    deviation_hz = math.sqrt(2 * best.tone_power)
    if (
        best.tone_power < best.residual_power
        or deviation_hz < MIN_CTCSS_DEVIATION_HZ
        or not lowest_hz <= best.frequency_hz <= highest_hz
    ):
        return None
    return CtcssTone(frequency_hz=best.frequency_hz, deviation_hz=deviation_hz)


def sinad_dB(fits: Sequence[ToneFit]) -> float:
    """(S+N+D)/(N+D), the powers averaged over the waveforms; infinite with no
    residual.  Raises ValueError for no power at all."""
    tone = statistics.fmean(fit.tone_power for fit in fits)
    residual = statistics.fmean(fit.residual_power for fit in fits)
    if tone + residual == 0:
        raise ValueError("no modulation: the waveform is flat")
    return math.inf if residual == 0 else 10 * math.log10((tone + residual) / residual)


def check_sinad(
    *,
    tone_hz: float | None,
    captures: int,
    high_pass_hz: float = DEFAULT_HIGH_PASS_HZ,
) -> None:
    """Raises ValueError for a tone not above 0 Hz, or not above the high-pass,
    a high-pass under 0, or no capture."""
    if tone_hz is not None and not tone_hz > 0:
        raise ValueError(f"tone {tone_hz:g} Hz: not above 0")
    if not 0 <= high_pass_hz < math.inf:
        raise ValueError(f"high-pass {high_pass_hz:g} Hz: not 0 or above")
    if tone_hz is not None and tone_hz <= high_pass_hz:
        raise ValueError(
            f"tone {tone_hz:g} Hz: not above the high-pass, {high_pass_hz:g} Hz"
        )
    if captures < 1:
        raise ValueError(f"captures {captures}: under 1")


def measure_ctcss(
    analyzer: SiglentModulation, demodulation: Demodulation, *, rate_hz: float
) -> CtcssTone | None:
    """The CTCSS tone under a tone of `rate_hz`, by a capture of its own at a
    narrower low-pass; the analyzer is then set as `demodulation` has it, and a
    low-pass it leaves open as it was."""
    before = analyzer.demodulation()
    narrowest_hz = min(
        bandwidth_hz
        for divider in LOW_PASS_DIVIDERS
        if (
            bandwidth_hz := low_pass_hz(
                if_bandwidth_hz=before.if_bandwidth_hz, divider=divider
            )
        )
        >= CTCSS_LOW_PASS_HZ
    )
    analyzer.set_demodulation(replace(demodulation, low_pass_hz=narrowest_hz))
    try:
        analyzer.take_measurement()
        samples = analyzer.read_waveform()
    finally:
        analyzer.set_demodulation(replace(demodulation, low_pass_hz=before.low_pass_hz))
    return find_ctcss(samples, rate_hz=rate_hz)


def measure_sinad(
    analyzer: SiglentModulation,
    demodulation: Demodulation,
    *,
    tone_hz: float | None = None,
    captures: int = DEFAULT_CAPTURES,
    high_pass_hz: float = DEFAULT_HIGH_PASS_HZ,
) -> SinadResult:
    """Set a measurement and take the SINAD, (S+N+D)/(N+D) in power, of its
    tone over several captures.  The tone is looked for near `tone_hz`, or
    near the rate the analyzer measures.  What is below the high-pass does
    not count; of FM its CTCSS tone is measured, unless the high-pass is
    HIGH_PASS_OFF_HZ.  Raises as check_sinad(), fit_tone() and the driver's
    calls do."""
    check_sinad(tone_hz=tone_hz, captures=captures, high_pass_hz=high_pass_hz)
    analyzer.set_demodulation(demodulation)
    low_pass = analyzer.demodulation().low_pass_hz
    fits = []
    amounts = []
    for _ in range(captures):
        # New results, so that no capture is of before.
        result = analyzer.take_measurement()
        near_hz = result.rate_hz if tone_hz is None else tone_hz
        fits.append(
            fit_tone(
                analyzer.read_waveform(),
                near_hz=near_hz,
                high_pass_hz=high_pass_hz,
                low_pass_hz=low_pass,
            )
        )
        amounts.append(result.amount)
    rate_hz = statistics.fmean(fit.frequency_hz for fit in fits)
    ctcss = None
    if demodulation.modulation is Modulation.FM and high_pass_hz != HIGH_PASS_OFF_HZ:
        ctcss = measure_ctcss(analyzer, demodulation, rate_hz=rate_hz)
    return SinadResult(
        modulation=demodulation.modulation,
        rate_hz=rate_hz,
        amount=statistics.fmean(amounts),
        sinad_dB=sinad_dB(fits),
        ctcss=ctcss,
    )


def _high_pass(text: str) -> float:
    return HIGH_PASS_OFF_HZ if text == OFF else si_number(text)


def _check(analyzer: SiglentModulation, args: argparse.Namespace) -> None:
    check_sinad(tone_hz=args.tone, captures=args.captures, high_pass_hz=args.high_pass)
    analyzer.check_demodulation(wanted(args))


def _sinad(analyzer: SiglentModulation, args: argparse.Namespace) -> None:
    result = measure_sinad(
        analyzer,
        wanted(args),
        tone_hz=args.tone,
        captures=args.captures,
        high_pass_hz=args.high_pass,
    )
    amount, unit = AMOUNTS[result.modulation]
    print(f"rate: {result.rate_hz:.2f} Hz")
    print(f"{amount}: {result.amount:g} {unit}")
    print(f"SINAD: {result.sinad_dB:.2f} dB")
    if result.modulation is Modulation.FM and args.high_pass != HIGH_PASS_OFF_HZ:
        found = result.ctcss
        print(
            "CTCSS: none found"
            if found is None
            else f"CTCSS: {found.frequency_hz:.1f} Hz, deviation"
            f" {found.deviation_hz:.0f} Hz"
        )


def add_verbs(verbs: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """The verb `modulation-sinad`, as
    ee_instruments.siglent_ssa3000x_modulation.add_verbs() does its own."""
    verb = verbs.add_parser(
        "modulation-sinad",
        help="measure the SINAD of AM or FM, (S+N+D)/(N+D), from the demodulated"
        " waveform",
        description="Measure the SINAD of AM or FM from the demodulated waveform and"
        " print the rate, the depth or the deviation, and the SINAD.  It is the"
        " radio one, (S+N+D)/(N+D) in power, as in the 12 dB SINAD sensitivity test,"
        " of what the filters pass; of FM, the CTCSS tone too.  The analyzer's own"
        " number is the tone over its harmonics, not SINAD.  For a rate of 1 kHz:"
        " --ifbw 60k --low-pass 3k.  Each capture is held by the trigger, which is"
        " left in free run.",
    )
    add_demodulation(verb)
    verb.add_argument(
        "--tone",
        type=si_number,
        metavar="HZ",
        help="look for the tone near this (default: near the rate the analyzer"
        " measures, which noise or a strong second tone can upset)",
    )
    verb.add_argument(
        "--high-pass",
        type=_high_pass,
        default=DEFAULT_HIGH_PASS_HZ,
        metavar="off|HZ",
        help="leave out of the SINAD what is below this, as CTCSS and hum; off"
        " counts it, and skips FM's CTCSS measurement (default: %(default)g)",
    )
    verb.add_argument(
        "--captures",
        type=int,
        default=DEFAULT_CAPTURES,
        metavar="N",
        help="average the powers of N captures (default: %(default)s)",
    )
    verb.set_defaults(act=_sinad, check_analyzer=_check, driver=SiglentModulation)
