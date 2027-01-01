"""The SINAD of an AM or FM carrier's modulation, computed from the waveform a
Siglent SSA3000X Plus demodulates.

    siglent_ssa3000x ... modulation-sinad am|fm --center HZ [--attenuation DB]
                                          [--ifbw HZ] [--low-pass off|HZ]
                                          [--tone HZ] [--captures N]

What the analyzer itself calls SINAD is the tone over its harmonics, twice, in
dB, and not SINAD (ee_instruments.siglent_ssa3000x_modulation).

# Definition

SINAD here is the radio one, (S+N+D)/(N+D) in power, as in the 12 dB SINAD
sensitivity test: S the tone, N+D all else but the mean.  The converters' one,
S/(N+D), is 10 log(10^(SINAD/10) - 1): 12.04 dB for 12.30, 6.02 for 6.99.

# Method

An offset, a sine and a cosine at the tone's frequency are fitted to each
capture by least squares; the fit is S, and what it leaves is N+D.  The
frequency is the one that leaves the least, within one over the capture's
length of the rate the analyzer measured, or of a tone given.  Over several
captures the powers are averaged, not the dB.

Only what the filters pass is counted: a low-pass under about three times the
rate takes the harmonics away.  A capture of under `MIN_CYCLES` of the tone is
refused; it lengthens as the low-pass narrows, 19.58 ms at 3 kHz.
"""

import argparse
import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ee_instruments.siglent_ssa3000x_modulation import (
    AMOUNTS,
    Demodulation,
    Modulation,
    SiglentModulation,
    WaveformSample,
    add_demodulation,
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


class ToneNotFound(ValueError):
    """No tone near the frequency it was looked for at."""


@dataclass(frozen=True, kw_only=True)
class ToneFit:
    """A tone fitted to a waveform; the powers are in its unit squared."""

    frequency_hz: float
    tone_power: float
    # Of all else but the mean: the noise and the distortion.
    residual_power: float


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


def fit_tone(samples: Sequence[WaveformSample], *, near_hz: float) -> ToneFit:
    """Fit an offset and a tone by least squares, at the frequency within one
    over the waveform's length of `near_hz` that leaves the least.  Raises
    ValueError for under MIN_CYCLES of the tone, or under two samples a cycle,
    and ToneNotFound if the least is at an end of the frequencies searched, or
    the tone is under MIN_TONE_TO_RESIDUAL."""
    times = np.array([sample.time_s for sample in samples])
    values = np.array([sample.value for sample in samples])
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

    def fitted(frequency_hz: float) -> ToneFit:
        phase = 2 * np.pi * frequency_hz * times
        basis = np.column_stack((np.ones_like(times), np.sin(phase), np.cos(phase)))
        solution, *_ = np.linalg.lstsq(basis, values)
        _, sine, cosine = solution
        return ToneFit(
            frequency_hz=frequency_hz,
            tone_power=float(sine**2 + cosine**2) / 2,
            residual_power=float(np.mean((values - basis @ solution) ** 2)),
        )

    step_hz = 1 / (length_s * SEARCH_STEPS)
    best = fitted(near_hz)
    for search in range(SEARCH_ROUNDS):
        fits = [
            fitted(best.frequency_hz + step * step_hz)
            for step in range(-SEARCH_STEPS, SEARCH_STEPS + 1)
        ]
        best = min(fits, key=lambda fit: fit.residual_power)
        if search == 0 and best in (fits[0], fits[-1]):
            raise ToneNotFound(
                f"no tone found within {1 / length_s:g} Hz of {near_hz:g} Hz"
            )
        step_hz /= SEARCH_STEPS
    if best.tone_power < MIN_TONE_TO_RESIDUAL * best.residual_power:
        raise ToneNotFound(f"no tone found near {near_hz:g} Hz, only other signals")
    return best


def sinad_dB(fits: Sequence[ToneFit]) -> float:
    """(S+N+D)/(N+D), the powers averaged over the waveforms; infinite with no
    residual.  Raises ValueError for no power at all."""
    tone = statistics.fmean(fit.tone_power for fit in fits)
    residual = statistics.fmean(fit.residual_power for fit in fits)
    if tone + residual == 0:
        raise ValueError("no modulation: the waveform is flat")
    return math.inf if residual == 0 else 10 * math.log10((tone + residual) / residual)


def check_sinad(*, tone_hz: float | None, captures: int) -> None:
    """Raises ValueError for a tone not above 0 Hz or no capture."""
    if tone_hz is not None and not tone_hz > 0:
        raise ValueError(f"tone {tone_hz:g} Hz: not above 0")
    if captures < 1:
        raise ValueError(f"captures {captures}: under 1")


def measure_sinad(
    analyzer: SiglentModulation,
    demodulation: Demodulation,
    *,
    tone_hz: float | None = None,
    captures: int = DEFAULT_CAPTURES,
) -> SinadResult:
    """Set a measurement and take the SINAD, (S+N+D)/(N+D) in power, of its
    tone over several captures.  The tone is looked for near `tone_hz`, or
    near the rate the analyzer measures.  Raises as check_sinad(),
    fit_tone() and the driver's calls do."""
    check_sinad(tone_hz=tone_hz, captures=captures)
    analyzer.set_demodulation(demodulation)
    fits = []
    amounts = []
    for _ in range(captures):
        # New results, so that no capture is of before.
        result = analyzer.take_measurement()
        near_hz = result.rate_hz if tone_hz is None else tone_hz
        fits.append(fit_tone(analyzer.read_waveform(), near_hz=near_hz))
        amounts.append(result.amount)
    return SinadResult(
        modulation=demodulation.modulation,
        rate_hz=statistics.fmean(fit.frequency_hz for fit in fits),
        amount=statistics.fmean(amounts),
        sinad_dB=sinad_dB(fits),
    )


def _check(analyzer: SiglentModulation, args: argparse.Namespace) -> None:
    check_sinad(tone_hz=args.tone, captures=args.captures)
    analyzer.check_demodulation(wanted(args))


def _sinad(analyzer: SiglentModulation, args: argparse.Namespace) -> None:
    result = measure_sinad(
        analyzer, wanted(args), tone_hz=args.tone, captures=args.captures
    )
    amount, unit = AMOUNTS[result.modulation]
    print(f"rate: {result.rate_hz:.2f} Hz")
    print(f"{amount}: {result.amount:g} {unit}")
    print(f"SINAD: {result.sinad_dB:.2f} dB")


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
        " of what the filters pass.  The analyzer's own number is the tone over its"
        " harmonics, not SINAD.  For a rate of 1 kHz: --ifbw 60k --low-pass 3k.  Each"
        " capture is held by the trigger, which is left in free run.",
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
        "--captures",
        type=int,
        default=DEFAULT_CAPTURES,
        metavar="N",
        help="average the powers of N captures (default: %(default)s)",
    )
    verb.set_defaults(act=_sinad, check_analyzer=_check, driver=SiglentModulation)
