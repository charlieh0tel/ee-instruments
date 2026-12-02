"""Keysight 53230A universal counter as a time-interval counter.

It has a measurement timeout of its own (SYST:TIM), after which a reading is
9.91e37, no measurement; the resource's timeout is set longer, so that comes
first.
"""

from ee_instruments.scpi import (
    EXACT,
    Numeric,
    Setting,
    same_boolean,
    same_text,
    starts_with,
)
from ee_instruments.tic import MEASUREMENT_TIMEOUT_S, Channel, TimeIntervalCounter

# How much longer the resource waits than the counter's own timeout.
TIMEOUT_MARGIN_S = 2.0
# Allows for the counter rounding a level to a 5 mV step.
LEVEL_TOLERANCE_V = 0.0025
# Input range, volts: the 5 V range, which covers logic-level pulses.
RANGE_V = 5


class Keysight53230A(TimeIntervalCounter):
    MODEL = "53230A"
    TIMEOUT_S = MEASUREMENT_TIMEOUT_S + TIMEOUT_MARGIN_S

    def function_settings(self) -> list[Setting]:
        return [
            Setting("function", "CONF:TINT (@1),(@2)", "CONF?", "TINT", starts_with),
            Setting.scpi("timeout", "SYST:TIM", MEASUREMENT_TIMEOUT_S, EXACT),
        ]

    def channel_settings(self, c: int, channel: Channel) -> list[Setting]:
        name = f"CH{c}"
        return [
            Setting.scpi(
                f"{name} impedance", f"INP{c}:IMP", f"{channel.impedance_ohm:g}", EXACT
            ),
            Setting.scpi(
                f"{name} coupling", f"INP{c}:COUP", channel.coupling, same_text
            ),
            Setting.scpi(f"{name} range", f"INP{c}:RANG", RANGE_V, EXACT),
            Setting.scpi(f"{name} filter", f"INP{c}:FILT", "OFF", same_boolean),
            Setting.scpi(
                f"{name} noise rejection", f"INP{c}:NREJ", "OFF", same_boolean
            ),
            Setting.scpi(f"{name} auto level", f"INP{c}:LEV:AUTO", "OFF", same_boolean),
            Setting.scpi(f"{name} slope", f"INP{c}:SLOP", channel.slope, same_text),
            Setting.scpi(
                f"{name} level",
                f"INP{c}:LEV",
                f"{channel.level_v:.3f}",
                Numeric(abs_tol=LEVEL_TOLERANCE_V),
            ),
        ]

    def trigger_settings(self) -> list[Setting]:
        return [
            Setting.scpi("sample count", "SAMP:COUN", 1, EXACT),
            Setting.scpi("trigger count", "TRIG:COUN", 1, EXACT),
            Setting.scpi("trigger source", "TRIG:SOUR", "IMM", same_text),
        ]
