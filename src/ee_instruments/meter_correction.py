"""A power meter's readings uncorrected, for a caller that corrects them by
the sensor's file.

A meter says what it corrects by (`PowerMeter.corrections()`) and decides
nothing; `uncorrected()` decides, for measure_power, cal_rf_sensor and the
8560E's flatness measurement:

- Its cal factor is set to 100% for the `with`, a sensor calibration table
  that is on left on, and then put back.  With a table on, turning it off
  and on takes both cal factors from it again; one that had been set by hand
  in place of the table's is then set again.
- An offset table, a channel or display offset or a duty cycle that is on is
  refused, and nothing in the meter changed.

A 436A needs none of this: its driver has it read at 100%, whatever its dial
is at, before each reading.

Killed, or with the power or the bus lost, it leaves the meter at 100%.
With a table on, `hp_e4418b table-use off` and then `on` takes the table's
again.
"""

import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import replace

import pyvisa

from ee_instruments.power_meter import (
    CalFactorMeter,
    CorrectionOn,
    Corrections,
    PowerMeter,
)
from ee_instruments.rf_sensor import PERCENT

# What a meter that cannot be put back raises.
RESTORE_ERRORS = (OSError, RuntimeError, ValueError, pyvisa.errors.Error)


@contextmanager
def uncorrected(meter: PowerMeter) -> Iterator[None]:
    """The meter's cal factor at 100% within, and what it was after,
    whatever is raised within.  Raises CorrectionOn, before anything is
    changed, for any correction but a cal factor or a sensor table.  A meter
    not put back is reported on stderr, and raises unless something else is
    already being raised."""
    before = meter.corrections()
    others = replace(before, sensor_table=None, cal_factor_percent=PERCENT)
    if found := others.described():
        raise CorrectionOn(
            f"the meter corrects its readings: {'; '.join(found)}: turn that off"
        )
    if before.cal_factor_percent == PERCENT:
        yield
        return
    if not isinstance(meter, CalFactorMeter):
        raise CorrectionOn(
            f"the meter corrects its readings: {'; '.join(before.described())}"
        )
    reference_percent = meter.reference_cal_factor()
    try:
        meter.set_cal_factor(PERCENT)
        yield
    except BaseException:
        # What was cut short can have left an answer or an error behind.
        # One that is raised here is reported, and what was raised within
        # goes on.
        with suppress(*RESTORE_ERRORS):
            _restoring(meter, before, reference_percent, interrupted=True)
        raise
    _restoring(meter, before, reference_percent, interrupted=False)


def _restoring(
    meter: CalFactorMeter,
    before: Corrections,
    reference_percent: float,
    *,
    interrupted: bool,
) -> None:
    """Put the meter's cal factors back; if that fails, or is interrupted,
    say on stderr what they were."""
    try:
        if interrupted:
            meter.clear()
            meter.clear_errors()
        _restore(meter, before, reference_percent)
    except (KeyboardInterrupt, *RESTORE_ERRORS) as error:
        table = (
            ""
            if before.sensor_table is None
            else f", sensor table {before.sensor_table} on"
        )
        print(
            "error: the meter is not put back as it was, cal factor"
            f" {before.cal_factor_percent:g}%, reference cal factor"
            f" {reference_percent:g}%{table}: {error or type(error).__name__}",
            file=sys.stderr,
        )
        raise


def _restore(
    meter: CalFactorMeter, before: Corrections, reference_percent: float
) -> None:
    if before.sensor_table is not None:
        meter.set_sensor_table_on(False)
        meter.set_sensor_table_on(True)
    # Not sent if they are the table's: one sent takes the table's place.
    if meter.cal_factor() != before.cal_factor_percent:
        meter.set_cal_factor(before.cal_factor_percent)
    if meter.reference_cal_factor() != reference_percent:
        meter.set_reference_cal_factor(reference_percent)
