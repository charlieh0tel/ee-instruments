"""Keysight 53230A universal counter as a time-interval counter.

Commands are from the 53220A/53230A programmer's reference (2014); the
user's guide is 53220-90001 and the service guide 53220-90010.

It has a measurement timeout of its own (SYST:TIM), after which a reading is
9.91e37, no measurement; the resource's timeout is set longer, so that comes
first.

ROSC:EXT:CHEC ONCE queues an error when the external reference is not valid:
+580, "No valid external timebase", on firmware 03.02, though the reference
gives +2009 for a measurement started without one.

Tried on a 53230A (firmware 03.02) with no external reference connected:
configure(), read_ti(), each timebase, the 50 V range and a level in it, the
low-pass filter, noise rejection, external arming on each slope and the
timeouts.  Not tried: a valid external reference.
"""

from ee_instruments.scpi import (
    EXACT,
    Setting,
    on_off,
    same_boolean,
    same_text,
    starts_with,
)
from ee_instruments.tic import (
    MEASUREMENT_TIMEOUT_S,
    Arm,
    Attenuation,
    Measurement,
    Reference,
    TimeIntervalCounter,
)

# How much longer the resource waits than the counter's own timeout.
TIMEOUT_MARGIN_S = 2.0
# Input range, volts, at x1 attenuation: 5 V, and 50 V at x10.
RANGE_V = 5
# Probe factor: none, so a level is at the input.
PROBE = 1
# The external reference's frequency; it also takes 1 and 5 MHz.
EXTERNAL_REFERENCE_HZ = 10e6


class Keysight53230A(TimeIntervalCounter):
    MODEL = "53230A"
    EVENT_HEADER = "INP{c}"
    NONVOLATILE_REFERENCE = True
    TIMEOUT_S = MEASUREMENT_TIMEOUT_S + TIMEOUT_MARGIN_S

    def function_settings(self, measurement: Measurement) -> list[Setting]:
        return [
            Setting("function", "CONF:TINT (@1),(@2)", "CONF?", "TINT", starts_with),
            Setting.scpi("timeout", "SYST:TIM", measurement.timeout_s, EXACT),
        ]

    def resource_timeout_s(self, timeout_s: float) -> float:
        return timeout_s + TIMEOUT_MARGIN_S

    def reference_settings(self, reference: Reference) -> list[Setting]:
        """As the base class's, and the external reference's frequency."""
        frequency = Setting.scpi(
            "reference frequency", "ROSC:EXT:FREQ", EXTERNAL_REFERENCE_HZ, EXACT
        )
        external = [frequency] if reference is Reference.EXTERNAL else []
        return [*external, *super().reference_settings(reference)]

    def input_settings(self, c: int) -> list[Setting]:
        """The probe factor, which sets the ranges there are."""
        return [Setting.scpi(f"CH{c} probe", f"INP{c}:PROB", PROBE, EXACT)]

    def attenuation_setting(self, c: int, attenuation: Attenuation) -> Setting:
        return Setting.scpi(
            f"CH{c} range", f"INP{c}:RANG", RANGE_V * attenuation, EXACT
        )

    def noise_rejection_setting(self, c: int, on: bool) -> Setting:
        return Setting.scpi(
            f"CH{c} noise rejection", f"INP{c}:NREJ", on_off(on), same_boolean
        )

    def trigger_settings(self, arm: Arm) -> list[Setting]:
        """Arming is the time interval's gate: at once, or on Gate In/Out."""
        return [
            Setting.scpi("sample count", "SAMP:COUN", 1, EXACT),
            Setting.scpi("trigger count", "TRIG:COUN", 1, EXACT),
            Setting.scpi("trigger source", "TRIG:SOUR", "IMM", same_text),
            Setting.scpi("arm", "TINT:GATE:SOUR", arm.source, same_text),
            Setting.scpi("arm slope", "TINT:GATE:POL", arm.slope, same_text),
        ]
