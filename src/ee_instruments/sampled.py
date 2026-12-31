"""What the instruments that sample a voltage share: an array of samples,
and a channel's record of them (`Waveform`).
"""

from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt

# Sample times or voltages.
FloatArray = npt.NDArray[np.floating[Any]]


@dataclass(frozen=True, eq=False)
class Waveform:
    """An analog channel's record: each sample's time, s, and voltage.  Where
    the instrument marks them, a sample not acquired is nan, and one clipped
    is -inf or inf, the side it was clipped on."""

    times: FloatArray
    volts: FloatArray
