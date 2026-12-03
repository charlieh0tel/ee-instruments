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
the most there; the revision is the last field of *IDN?.  It reads back as
on at the most hysteresis and off at the least; the front panel's medium
sensitivity, 50, is neither, and channel_state() raises ValueError for it.

Tried on a 53132A (firmware 4613): configure(), read_ti(), each timebase,
x10 attenuation and a level at it, the low-pass filter, noise rejection,
external arming on each slope, the timeouts and every getter.  With no
external reference connected it refused ROSC:SOUR EXT itself with +2009 and
stayed on external; with a 10 MHz one it took it, the check passed and it
measured.  An impedance of 75 ohm becomes 50 ohm and a level of 0.333 V at
x10 becomes 0.35 V, with no error.
"""

from ee_instruments.scpi import BOOL, Codec, Parameter, keyword
from ee_instruments.tic import (
    Arm,
    ArmSource,
    Attenuation,
    Measurement,
    Slope,
    TimeIntervalCounter,
    attenuation_codec,
)

# The address a counter ships at (third_party/hp/53131-90055.pdf, "To Set
# the HP-IB Mode and Address"), behind the bench's gateway.
DEFAULT_RESOURCE = "TCPIP::e5810a::gpib0,3::INSTR"
# The least and the most hysteresis, percent, as current firmware has them.
LEAST_HYSTERESIS_PCT = 0
MOST_HYSTERESIS_PCT = 100
# Firmware revisions on which a hysteresis percentage means the opposite.
INVERTED_HYSTERESIS_FIRMWARE = frozenset({"3317", "3335", "3402"})
# INP:ATT is the attenuation factor itself.
ATTENUATION = attenuation_codec(1)

# One measurement after another, without INIT or READ?.
CONTINUOUS = Parameter(header="INIT:CONT", codec=BOOL)
# The external reference checked at each measurement's end.
REFERENCE_CHECK = Parameter(header="ROSC:EXT:CHEC", codec=BOOL)


def _noise_rejection_codec(inverted: bool) -> Codec[bool]:
    """Noise rejection as a hysteresis percentage: on is the most, which
    firmware with it `inverted` has at the least percentage, and off the
    least.  Parsing any other percentage raises ValueError."""
    most = LEAST_HYSTERESIS_PCT if inverted else MOST_HYSTERESIS_PCT
    least = MOST_HYSTERESIS_PCT + LEAST_HYSTERESIS_PCT - most

    def format_(on: bool) -> str:
        return str(most if on else least)

    def parse(answer: str) -> bool:
        percent = float(answer)
        if percent not in (least, most):
            raise ValueError(f"hysteresis {answer!r}: neither least nor most")
        return percent == most

    return Codec(format_, parse)


class HP53132A(TimeIntervalCounter):
    MODEL = "53132A"
    EVENT_HEADER = "EVEN{c}"
    # It answers "TINT", without the channels.
    FUNCTION_QUERY = ":FUNC?"
    ARM_SOURCE = Parameter(header="TINT:ARM:STAR:SOUR", codec=keyword(ArmSource))
    ARM_SLOPE = Parameter(header="TINT:ARM:STAR:SLOP", codec=keyword(Slope))
    # Set from *IDN?: this firmware inverts the hysteresis percentage.
    _inverted_hysteresis = False

    def function_commands(self, measurement: Measurement) -> list[str]:
        return [':FUNC "TINT 1,2"', CONTINUOUS.command(False)]

    def continuous(self) -> bool:
        return self.get(CONTINUOUS)

    def check_reference(self) -> None:
        super().check_reference()
        self.set(REFERENCE_CHECK.command(True))

    def reference_check(self) -> bool:
        """Whether it checks the external reference at each measurement's
        end."""
        return self.get(REFERENCE_CHECK)

    def _identified(self, identity: str) -> None:
        firmware = identity.rsplit(",", 1)[-1].strip()
        self._inverted_hysteresis = firmware in INVERTED_HYSTERESIS_FIRMWARE

    def attenuation_parameter(self, c: int) -> Parameter[Attenuation]:
        return Parameter(header=f"INP{c}:ATT", codec=ATTENUATION)

    def noise_rejection_parameter(self, c: int) -> Parameter[bool]:
        return self._event(
            c, "HYST:REL", _noise_rejection_codec(self._inverted_hysteresis)
        )

    def trigger_commands(self, arm: Arm) -> list[str]:
        return [
            self.ARM_SOURCE.command(arm.source),
            self.ARM_SLOPE.command(arm.slope),
            "TINT:ARM:STOP:SOUR IMM",
        ]
