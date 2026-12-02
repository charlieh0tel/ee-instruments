"""HP/Agilent 53132A universal counter as a time-interval counter.

It has no measurement timeout of its own: with no pulse, READ? waits until the
resource times out, and recover() then aborts it.
"""

from ee_instruments.scpi import (
    EXACT,
    Numeric,
    Setting,
    same_boolean,
    same_text,
    starts_with,
)
from ee_instruments.tic import Channel, TimeIntervalCounter

# Allows for the counter rounding a level to a 5 mV step.
LEVEL_TOLERANCE_V = 0.0025
# Input attenuation: x1, for logic-level pulses.
ATTENUATION = 1


class HP53132A(TimeIntervalCounter):
    MODEL = "53132A"

    def function_settings(self) -> list[Setting]:
        return [
            # :FUNC? answers "TINT", without the channels.
            Setting("function", ':FUNC "TINT 1,2"', ":FUNC?", "TINT", starts_with),
            Setting.scpi("continuous", "INIT:CONT", "OFF", same_boolean),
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
            Setting.scpi(f"{name} attenuation", f"INP{c}:ATT", ATTENUATION, EXACT),
            Setting.scpi(f"{name} filter", f"INP{c}:FILT", "OFF", same_boolean),
            Setting.scpi(
                f"{name} auto level", f"EVEN{c}:LEV:AUTO", "OFF", same_boolean
            ),
            Setting.scpi(f"{name} slope", f"EVEN{c}:SLOP", channel.slope, same_text),
            Setting.scpi(
                f"{name} level",
                f"EVEN{c}:LEV",
                f"{channel.level_v:.3f}",
                Numeric(abs_tol=LEVEL_TOLERANCE_V),
            ),
        ]

    def trigger_settings(self) -> list[Setting]:
        return [
            Setting.scpi("start arm", "TINT:ARM:STAR:SOUR", "IMM", same_text),
            Setting.scpi("stop arm", "TINT:ARM:STOP:SOUR", "IMM", same_text),
        ]
