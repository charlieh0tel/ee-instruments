"""Who corrects a power meter's readings for its sensor.

A meter says what it corrects by (`PowerMeter.corrections()`) and decides
nothing; what reads one decides here.  `check_uncorrected()` is for a caller
that corrects by the sensor's file itself, and would correct twice.
"""

from ee_instruments.power_meter import CorrectionOn, PowerMeter


def check_uncorrected(meter: PowerMeter) -> None:
    """Raises CorrectionOn if the meter corrects its readings by anything.
    Changes nothing in it."""
    if found := meter.corrections().described():
        raise CorrectionOn(f"the meter corrects its readings: {'; '.join(found)}")
