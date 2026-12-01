import math

import pytest

from ee_instruments.cal_rf_sensor import corrected_dBm


def test_a_100_percent_cal_factor_changes_nothing():
    assert corrected_dBm(-5.0, 100.0) == -5.0


@pytest.mark.parametrize("measured_dBm", [-30.0, -5.0, 0.0, 15.0, 30.0])
def test_the_correction_is_the_same_offset_at_every_level(measured_dBm):
    offset = corrected_dBm(measured_dBm, 97.3) - measured_dBm
    assert offset == pytest.approx(-10 * math.log10(0.973))


def test_a_low_cal_factor_reads_higher():
    # 2 GHz, 8481H 2703A13236: the meter read 14.99 dBm at +15 dBm set.
    assert corrected_dBm(14.99, 97.3) == pytest.approx(15.109, abs=0.001)
