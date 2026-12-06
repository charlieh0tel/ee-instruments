"""Keysight 53230A universal counter as a time-interval counter.

Commands are from the 53220A/53230A programmer's reference (2014); the
user's guide is 53220-90001 and the service guide 53220-90010.

It has a measurement timeout of its own (SYST:TIM), after which a reading is
9.91e37, no measurement; the resource's timeout is set longer, so that comes
first.

ROSC:EXT:CHEC ONCE queues an error when the external reference is not valid:
+580, "No valid external timebase", on firmware 03.02, though the reference
gives +2009 for a measurement started without one.

Tried on a 53230A (firmware 03.02): configure(), read_ti(), each timebase,
the 50 V range and a level in it, the low-pass filter, noise rejection,
external arming on each slope, the timeouts and every getter.  With no
external reference connected the check queued +580; with a 10 MHz one it
passed and the counter measured.  Setting the timebase it already has
writes nothing.  An impedance of 75 ohm becomes 50 ohm and a level of
0.333 V on the 50 V range becomes 0.325 V, with no error.

Tried too by GPIB (address 3) through an 82357A: every getter, configure(),
read_ti() (a time interval, and None after the timeout with external arming
and no arm signal), set_channel(), external arming, and set_reference() to
internal and, with no reference connected, to external (+580).

Under automatic selection ROSC:SOUR? answers the source the counter chose,
and ROSC:SOUR:AUTO OFF goes back to the source last set: with a reference
connected it answered EXT, went to INT, and the check then queued -221,
"Settings conflict".
"""

from typing import Any

from ee_instruments.scpi import BOOL, FLOAT, INT, Parameter, keyword
from ee_instruments.tic import (
    MEASUREMENT_TIMEOUT_S,
    Arm,
    ArmSource,
    Attenuation,
    Measurement,
    Reference,
    Slope,
    Target,
    TimeIntervalCounter,
    attenuation_codec,
    input_parameter,
)

# The address a counter ships at (programmer's reference,
# SYSTem:COMMunicate:GPIB:ADDRess), behind the bench's gateway.
DEFAULT_RESOURCE = "TCPIP::a-53230a-01726.local::INSTR"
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


class Keysight53230A(TimeIntervalCounter):
    MODEL = "53230A"
    EVENT_HEADER = "INP{c}"
    FUNCTION_QUERY = "CONF?"
    # Arming is the time interval's gate: at once, or on Gate In/Out.
    ARM_SOURCE = Parameter(header="TINT:GATE:SOUR", codec=keyword(ArmSource))
    ARM_SLOPE = Parameter(header="TINT:GATE:POL", codec=keyword(Slope))
    NONVOLATILE_REFERENCE = True
    TIMEOUT_S = MEASUREMENT_TIMEOUT_S + TIMEOUT_MARGIN_S

    def function_commands(self, measurement: Measurement) -> list[str]:
        return ["CONF:TINT (@1),(@2)", COUNTER_TIMEOUT_S.command(measurement.timeout_s)]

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
