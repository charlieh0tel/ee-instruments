"""Keysight 53230A universal counter.

Commands are from the 53220A/53230A programmer's reference (2014); the
user's guide is 53220-90001 and the service guide 53220-90010.

It has a measurement timeout of its own (`SYST:TIM`), after which a reading is
9.91e37, no measurement; the resource's timeout is set longer, so that comes
first.

`ROSC:EXT:CHEC ONCE` queues an error when the external reference is not valid:
+580, "No valid external timebase", on firmware 03.02, though the reference
gives +2009 for a measurement started without one.

Setting the timebase it already has writes nothing.

Under automatic selection `ROSC:SOUR?` answers the source the counter chose,
and `ROSC:SOUR:AUTO OFF` goes back to the source last set: with a reference
connected it answered EXT, went to INT, and the check then queued -221,
"Settings conflict".

`function()` asks `FUNC?`, not `CONF?`, which answers only for the last
`CONF` or `MEAS?` and is an error before the first (programmer's
reference, p. 156).

Its functions are on page 322, the gate times on 326 (frequency, ratio,
period) and 374 (totalize).  `select()` sends `FUNC`, which keeps every other
setting, where `CONF` sets the levels, the gate and the triggering to
defaults (pp. 112-113, 117).  Rise and fall time are not here: they take a
second level on one input, which `FUNC` leaves at the first's 50 % (pp. 214,
215).  A gate time above `SYST:TIM` makes the counter's timeout twice the gate
time (p. 459).

The command, `keysight_53230a`, is `tic.command()`'s; `--help` lists its verbs.

# Testing

.. include:: ../../docs/testing/keysight_53230a.md
   :start-line: 2
"""

import sys
from typing import Any

from ee_instruments import cli
from ee_instruments.scpi import BOOL, FLOAT, INT, Parameter, PresetInstrument, keyword
from ee_instruments.tic import (
    MEASUREMENT_TIMEOUT_S,
    Arm,
    ArmSource,
    Attenuation,
    Function,
    Measurement,
    Reference,
    Slope,
    Target,
    TimeIntervalCounter,
    attenuation_codec,
    command,
    input_parameter,
)

# The GPIB address a counter ships at is in the programmer's reference,
# SYSTem:COMMunicate:GPIB:ADDRess.
# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "keysight_53230a"
# How much longer the resource waits than the counter's own timeout.
TIMEOUT_MARGIN_S = 2.0
# Input range, volts, at x1 attenuation: 5 V, and 50 V at x10.
RANGE_V = 5
# Probe factor: none, so a level is at the input.
PROBE = 1
# The external reference's frequency; it also takes 1 and 5 MHz.
EXTERNAL_REFERENCE_HZ = 10e6

# The counter's own measurement timeout.
COUNTER_TIMEOUT_S = Parameter(header="SYST:TIM", codec=FLOAT)
REFERENCE_FREQUENCY_HZ = Parameter(header="ROSC:EXT:FREQ", codec=FLOAT)
SAMPLE_COUNT = Parameter(header="SAMP:COUN", codec=INT)
TRIGGER_COUNT = Parameter(header="TRIG:COUN", codec=INT)
# INP:RANG is the range in volts.
ATTENUATION = attenuation_codec(RANGE_V)


def _probe(c: int) -> Parameter[int]:
    return input_parameter(c, "PROB", INT)


class Keysight53230A(TimeIntervalCounter, PresetInstrument):
    MODEL = "53230A"
    FUNCTIONS = {
        Function.FREQUENCY: ((1,), (2,), (3,)),
        Function.FREQUENCY_RATIO: ((1, 2), (1, 3), (2, 1), (2, 3), (3, 1), (3, 2)),
        Function.PERIOD: ((1,), (2,), (3,)),
        Function.SINGLE_PERIOD: ((1,), (2,)),
        Function.TIME_INTERVAL: ((1, 2), (2, 1)),
        Function.PHASE: ((1, 2), (2, 1)),
        Function.POSITIVE_WIDTH: ((1,), (2,)),
        Function.NEGATIVE_WIDTH: ((1,), (2,)),
        Function.POSITIVE_DUTY_CYCLE: ((1,), (2,)),
        Function.NEGATIVE_DUTY_CYCLE: ((1,), (2,)),
        Function.TOTALIZE: ((1,), (2,)),
    }
    GATE_BY_TIME = "{node}:GATE:SOUR TIME"
    GATE_TIME = "{node}:GATE:TIME"
    GATE_TIMES_S = (1e-6, 1000.0)
    EVENT_HEADER = "INP{c}"
    # Arming is the time interval's gate: at once, or on Gate In/Out.
    ARM_SOURCE = Parameter(header="TINT:GATE:SOUR", codec=keyword(ArmSource))
    ARM_SLOPE = Parameter(header="TINT:GATE:POL", codec=keyword(Slope))
    NONVOLATILE_REFERENCE = True
    TIMEOUT_S = MEASUREMENT_TIMEOUT_S + TIMEOUT_MARGIN_S

    def function_commands(self, measurement: Measurement) -> list[str]:
        return ["CONF:TINT (@1),(@2)", COUNTER_TIMEOUT_S.command(measurement.timeout_s)]

    def one_reading_commands(self) -> list[str]:
        return ["ABOR", SAMPLE_COUNT.command(1), TRIGGER_COUNT.command(1)]

    def timeout_s(self) -> float:
        """The counter's own measurement timeout."""
        return self.get(COUNTER_TIMEOUT_S)

    def resource_timeout_s(self, timeout_s: float) -> float:
        return timeout_s + TIMEOUT_MARGIN_S

    def reference_targets(self, reference: Reference) -> list[Target[Any]]:
        """As the base class's, and the external reference's frequency."""
        frequency = Target(REFERENCE_FREQUENCY_HZ, EXTERNAL_REFERENCE_HZ)
        external = [frequency] if reference is Reference.EXTERNAL else []
        return [*external, *super().reference_targets(reference)]

    def reference_frequency_hz(self) -> float:
        """The frequency it expects at the external reference input."""
        return self.get(REFERENCE_FREQUENCY_HZ)

    def input_commands(self, c: int) -> list[str]:
        """The probe factor, which sets the ranges there are."""
        return [_probe(c).command(PROBE)]

    def probe(self, c: int) -> int:
        """Input `c`'s probe factor."""
        self._check_channel(c)
        return self.get(_probe(c))

    def attenuation_parameter(self, c: int) -> Parameter[Attenuation]:
        return input_parameter(c, "RANG", ATTENUATION)

    def noise_rejection_parameter(self, c: int) -> Parameter[bool]:
        return input_parameter(c, "NREJ", BOOL)

    def trigger_commands(self, arm: Arm) -> list[str]:
        return [
            SAMPLE_COUNT.command(1),
            TRIGGER_COUNT.command(1),
            "TRIG:SOUR IMM",
            self.ARM_SOURCE.command(arm.source),
            self.ARM_SLOPE.command(arm.slope),
        ]

    def sample_count(self) -> int:
        return self.get(SAMPLE_COUNT)

    def trigger_count(self) -> int:
        return self.get(TRIGGER_COUNT)


def main(argv: list[str] | None = None) -> int:
    return command(Keysight53230A, section=CONFIG_SECTION, argv=argv)


if __name__ == "__main__":
    sys.exit(cli.run(main))
