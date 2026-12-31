"""HP/Agilent 53132A universal counter.

Commands are from the 53131A/132A programming guide, 53131-90044; the
operating guide is 53131-90055.

It has no measurement timeout of its own: with no pulse, READ? waits until the
resource times out, after the measurement's timeout, and `recover()` then
aborts it.

It takes a 10 MHz external reference only.  With `ROSC:EXT:CHEC ON` (the `*RST`
state) it checks the external reference at each measurement's end;
`ROSC:EXT:CHEC ONCE` checks it then, queues +2009 if it is not valid, and
turns the setting OFF, so `check_reference()` turns it back on, whether
the check passed or not.

Noise rejection is `EVEN:HYST:REL`, a percentage of the hysteresis there is:
100 is the most.  Firmware revisions 3317, 3335 and 3402 invert it, so 0 is
the most there; the revision is the last field of `*IDN?`.  It reads back as
on at the most hysteresis and off at the least; the front panel's medium
sensitivity, 50, is neither, and `channel_state()` raises `ValueError` for it.

Its functions, their channels and what selecting one sets are on pages 4-89
to 4-91 of the programming guide, the gate times on 4-87 (frequency, ratio,
period) and 4-106 (totalize).  A width or the duty cycle turns auto level on
at 50 % on both events, a rise or fall time at 10 and 90 %; both events are
then of channel 1's signal (4-80, 4-81), so levels of one's own take
`--level-1` and `--level-2`.  The counter keeps the 10 and 90 % for the
functions after, so `select()` first sets both events back to 50 %.

READ? answers the function selected, but for a frequency and a period: from
either's measurement it answers whichever of the two a query named last
(seen; each derives from the other, table 2-2's note), so `read_query()`
names it.

It powers up measuring continuously, when READ? is an error (4-46, 4-47):
`select()` turns that off.

The command, `hp_53132a`, is `tic.command()`'s; `--help` lists its verbs.

# Testing

.. include:: ../../docs/testing/hp_53132a.md
   :start-line: 2
"""

import sys

from ee_instruments import cli
from ee_instruments.scpi import BOOL, INT, Codec, Parameter, keyword
from ee_instruments.tic import (
    CHANNELS,
    Arm,
    ArmSource,
    Attenuation,
    Function,
    Measurement,
    Slope,
    TimeIntervalCounter,
    attenuation_codec,
    command,
)

# A counter ships at address 3 (third_party/hp/53131-90055.pdf, "To Set the
# HP-IB Mode and Address").
# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_53132a"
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


# Where auto level triggers by default, of the signal's peak to peak.
MIDPOINT_PCT = 50


def _auto_level_pct(c: int) -> Parameter[int]:
    """Where auto level triggers on input `c` (4-83)."""
    return Parameter(header=f"EVEN{c}:LEV:REL", codec=INT)


# The functions derived from one another's measurement.
DERIVED = (Function.FREQUENCY, Function.PERIOD)


class HP53132A(TimeIntervalCounter):
    MODEL = "53132A"
    FUNCTIONS = {
        Function.FREQUENCY: ((1,), (2,), (3,)),
        Function.FREQUENCY_RATIO: ((1, 2), (1, 3), (2, 1), (3, 1)),
        Function.PERIOD: ((1,), (2,), (3,)),
        Function.TIME_INTERVAL: ((1, 2),),
        Function.PHASE: ((1, 2),),
        Function.POSITIVE_WIDTH: ((1,),),
        Function.NEGATIVE_WIDTH: ((1,),),
        Function.POSITIVE_DUTY_CYCLE: ((1,),),
        Function.RISE_TIME: ((1,),),
        Function.FALL_TIME: ((1,),),
        Function.TOTALIZE: ((1,),),
    }
    GATE_BY_TIME = "{node}:ARM:STOP:SOUR TIM"
    GATE_TIME = "{node}:ARM:STOP:TIM"
    GATE_TIMES_S = (1e-3, 1000.0)
    EVENT_HEADER = "EVEN{c}"
    ARM_SOURCE = Parameter(header="TINT:ARM:STAR:SOUR", codec=keyword(ArmSource))
    ARM_SLOPE = Parameter(header="TINT:ARM:STAR:SLOP", codec=keyword(Slope))
    # Set from *IDN?: this firmware inverts the hysteresis percentage.
    _inverted_hysteresis = False

    def function_commands(self, measurement: Measurement) -> list[str]:
        return [
            *self.select_commands(Function.TIME_INTERVAL),
            CONTINUOUS.command(False),
        ]

    def prepare_commands(self) -> list[str]:
        """An abort of continuous measuring starts the next measurement
        (4-4), so another follows once that is off."""
        return [
            "ABOR",
            CONTINUOUS.command(False),
            "ABOR",
            *(_auto_level_pct(c).command(MIDPOINT_PCT) for c in CHANNELS),
        ]

    def read_query(self) -> str:
        function = self.function().split(" ")[0]
        return f"READ:{function}?" if function in DERIVED else "READ?"

    def continuous(self) -> bool:
        return self.get(CONTINUOUS)

    def check_reference(self) -> None:
        """As the counter's, and the check at each measurement's end is
        on after, also after a check that failed: `CHEC ONCE` turned it
        off.  What turning it back on then queues is logged, not raised."""
        try:
            super().check_reference()
        except BaseException:
            self.write(REFERENCE_CHECK.command(True))
            self.wait()
            self.clear_errors()
            raise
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


def main(argv: list[str] | None = None) -> int:
    return command(HP53132A, section=CONFIG_SECTION, argv=argv)


if __name__ == "__main__":
    sys.exit(cli.run(main))
