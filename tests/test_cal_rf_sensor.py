import math

import pytest

from ee_instruments.cal_rf_sensor import (
    PAD_TOLERANCE_DB,
    REFERENCE_TOLERANCE_DB,
    SensorInfo,
    corrected_dBm,
    expected_reference_dBm,
    reference_tolerance_dB,
    reference_warning,
)


def test_a_100_percent_cal_factor_changes_nothing():
    assert corrected_dBm(-5.0, 100.0) == -5.0


@pytest.mark.parametrize("measured_dBm", [-30.0, -5.0, 0.0, 15.0, 30.0])
def test_the_correction_is_the_same_offset_at_every_level(measured_dBm):
    offset = corrected_dBm(measured_dBm, 97.3) - measured_dBm
    assert offset == pytest.approx(-10 * math.log10(0.973))


def test_a_low_cal_factor_reads_higher():
    # 2 GHz, 8481H 2703A13236: the meter read 14.99 dBm at +15 dBm set.
    assert corrected_dBm(14.99, 97.3) == pytest.approx(15.109, abs=0.001)


def sensor(ref_cf_percent=None, reference_pad_dB=0.0):
    return SensorInfo("8481H", "0", -10.0, 35.0, [], ref_cf_percent, reference_pad_dB)


def test_a_100_percent_ref_cf_reads_0_dbm():
    assert expected_reference_dBm(sensor(100.0)) == 0.0


def test_a_99_percent_ref_cf_reads_low():
    assert expected_reference_dBm(sensor(99.0)) == pytest.approx(-0.0436, abs=1e-4)


def test_a_pad_lowers_the_reading():
    assert expected_reference_dBm(sensor(100.0, 30.0)) == -30.0


def test_an_unknown_ref_cf_has_no_expected_reading():
    assert expected_reference_dBm(sensor()) is None
    assert "not known" in reference_warning(-0.04, None, REFERENCE_TOLERANCE_DB)


def test_a_reading_within_tolerance_passes():
    tolerance = REFERENCE_TOLERANCE_DB
    assert reference_warning(-0.04 + tolerance / 2, -0.04, tolerance) is None


def test_a_reading_outside_tolerance_warns():
    assert "CAL ADJ" in reference_warning(0.10, -0.04, REFERENCE_TOLERANCE_DB)


def test_a_pad_widens_the_tolerance_by_its_own():
    assert reference_tolerance_dB(sensor(100.0)) == REFERENCE_TOLERANCE_DB
    assert reference_tolerance_dB(sensor(97.0, 30.0)) == pytest.approx(
        REFERENCE_TOLERANCE_DB + PAD_TOLERANCE_DB
    )
