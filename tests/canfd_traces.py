"""Synthetic captures of canfd_frame_gen's frames, for tests: the voltage a
differential probe would show, sampled as a scope would."""

import numpy as np
import numpy.typing as npt

from ee_instruments.canfd_frame_gen import _durations_ps, _frame_bits
from ee_instruments.units import PS_PER_S

# Idle before the start of frame and after the end of frame, nominal bits.
IDLE_BITS = 13
DOMINANT_V = 2.0


def trace(
    can_id: int,
    payload: bytes,
    *,
    nominal: float,
    data: float,
    sp: float,
    dsp: float,
    trigger: str,
    sign: int = -1,
    esi: int = 0,
    sample_ps: int = 1_000,
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """(times, s, and volts) of one frame with idle around it, t = 0 at its
    start of frame (trigger "sof") or at the end of its BRS bit ("glitch").
    sign is the dominant level's; the sample points are fractions."""
    levels, tags = _frame_bits(can_id, payload, esi)
    durations = _durations_ps(nominal, data, sp, dsp)
    idle = [1] * (IDLE_BITS * (durations["n"] // sample_ps))
    samples = list(idle)
    zero = len(samples)
    for level, tag in zip(levels, tags, strict=True):
        samples += [level] * (durations[tag] // sample_ps)
        if tag == "brs" and trigger == "glitch":
            zero = len(samples)
    samples += idle
    times = (np.arange(len(samples)) - zero) * sample_ps / PS_PER_S
    volts = sign * DOMINANT_V * (1 - np.array(samples, dtype=np.float64))
    return times, volts
