"""HP/Agilent 53132A universal counter as a time-interval counter.

Commands are from the 53131A/132A programming guide, 53131-90044; the
operating guide is 53131-90055.

It has no measurement timeout of its own: with no pulse, READ? waits until the
resource times out, after the measurement's timeout, and recover() then
aborts it.

It takes a 10 MHz external reference only.  With ROSC:EXT:CHEC ON (the *RST
state) it checks the external reference at each measurement's end;
ROSC:EXT:CHEC ONCE checks it then, queues +2009 if it is not valid, and
turns the setting OFF, so check_reference() turns it back on.

Noise rejection is EVEN:HYST:REL, a percentage of the hysteresis there is:
100 is the most.  Firmware revisions 3317, 3335 and 3402 invert it, so 0 is
the most there; the revision is the last field of *IDN?.

Tried on a 53132A (firmware 4613) with no external reference connected:
configure(), read_ti(), each timebase, x10 attenuation and a level at it, the
low-pass filter, noise rejection, external arming on each slope and the
timeouts.  It refused ROSC:SOUR EXT itself with +2009 and stayed on external.
Not tried: a valid external reference.
"""

from ee_instruments.scpi import EXACT, Setting, same_boolean, same_text, starts_with
from ee_instruments.tic import Arm, Attenuation, Measurement, TimeIntervalCounter

# The least and the most hysteresis, percent, as current firmware has them.
LEAST_HYSTERESIS_PCT = 0
MOST_HYSTERESIS_PCT = 100
# Firmware revisions on which a hysteresis percentage means the opposite.
INVERTED_HYSTERESIS_FIRMWARE = frozenset({"3317", "3335", "3402"})


class HP53132A(TimeIntervalCounter):
    MODEL = "53132A"
    EVENT_HEADER = "EVEN{c}"
    # Set from *IDN?: this firmware inverts the hysteresis percentage.
    _inverted_hysteresis = False

    def function_settings(self, measurement: Measurement) -> list[Setting]:
        return [
            # :FUNC? answers "TINT", without the channels.
            Setting("function", ':FUNC "TINT 1,2"', ":FUNC?", "TINT", starts_with),
            Setting.scpi("continuous", "INIT:CONT", "OFF", same_boolean),
        ]

    def check_reference(self) -> None:
        super().check_reference()
        self.set_and_verify(
            [Setting.scpi("reference check", "ROSC:EXT:CHEC", "ON", same_boolean)]
        )

    def _identified(self, identity: str) -> None:
        firmware = identity.rsplit(",", 1)[-1].strip()
        self._inverted_hysteresis = firmware in INVERTED_HYSTERESIS_FIRMWARE

    def attenuation_setting(self, c: int, attenuation: Attenuation) -> Setting:
        return Setting.scpi(f"CH{c} attenuation", f"INP{c}:ATT", attenuation, EXACT)

    def noise_rejection_setting(self, c: int, on: bool) -> Setting:
        percent = MOST_HYSTERESIS_PCT if on else LEAST_HYSTERESIS_PCT
        if self._inverted_hysteresis:
            percent = MOST_HYSTERESIS_PCT - percent
        event = self.EVENT_HEADER.format(c=c)
        return Setting.scpi(
            f"CH{c} noise rejection", f"{event}:HYST:REL", percent, EXACT
        )

    def trigger_settings(self, arm: Arm) -> list[Setting]:
        return [
            Setting.scpi("arm", "TINT:ARM:STAR:SOUR", arm.source, same_text),
            Setting.scpi("arm slope", "TINT:ARM:STAR:SLOP", arm.slope, same_text),
            Setting.scpi("stop arm", "TINT:ARM:STOP:SOUR", "IMM", same_text),
        ]
