"""HP/Agilent 53132A universal counter as a time-interval counter.

Commands are from the 53131A/132A programming guide, 53131-90044; the
operating guide is 53131-90055.

It has no measurement timeout of its own: with no pulse, READ? waits until the
resource times out, and recover() then aborts it.
"""

from ee_instruments.scpi import EXACT, Setting, same_boolean, same_text, starts_with
from ee_instruments.tic import TimeIntervalCounter

# Input attenuation: x1, for logic-level pulses.
ATTENUATION = 1


class HP53132A(TimeIntervalCounter):
    MODEL = "53132A"
    EVENT_HEADER = "EVEN{c}"

    def function_settings(self) -> list[Setting]:
        return [
            # :FUNC? answers "TINT", without the channels.
            Setting("function", ':FUNC "TINT 1,2"', ":FUNC?", "TINT", starts_with),
            Setting.scpi("continuous", "INIT:CONT", "OFF", same_boolean),
        ]

    def input_settings(self, c: int) -> list[Setting]:
        return [
            Setting.scpi(f"CH{c} attenuation", f"INP{c}:ATT", ATTENUATION, EXACT),
        ]

    def trigger_settings(self) -> list[Setting]:
        return [
            Setting.scpi("start arm", "TINT:ARM:STAR:SOUR", "IMM", same_text),
            Setting.scpi("stop arm", "TINT:ARM:STOP:SOUR", "IMM", same_text),
        ]
