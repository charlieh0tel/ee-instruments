"""An E4418B's readings uncorrected, and its cal factors put back."""

import pytest
from fake_hp_436a import FakeMeter
from fake_hp_e4418b import FakeE4418B
from fake_scpi import FakeManager

from ee_instruments.hp_e4418b import HPE4418B
from ee_instruments.meter_correction import uncorrected
from ee_instruments.power_meter import CorrectionOn, Corrections
from ee_instruments.scpi import ScpiError

CAL_FACTOR = "SENS1:CORR:CFAC"
TABLE_ON = "SENS1:CORR:CSET1:STAT"


def opened(resource: FakeE4418B, *, table_on: bool = True) -> HPE4418B:
    """With its HP8482A table on, the cal factors are 97.5% and 98%."""
    meter = HPE4418B(FakeManager(resource), "GPIB::1").open()
    if table_on:
        meter.select_sensor_table("HP8482A")
        meter.set_sensor_table_on(True)
    return meter


def state(meter: HPE4418B) -> tuple[Corrections, float]:
    return meter.corrections(), meter.reference_cal_factor()


def commands(resource: FakeE4418B) -> list[str]:
    return [message for message in resource.written if not message.endswith("?")]


def test_a_meter_that_corrects_nothing_is_sent_nothing() -> None:
    resource = FakeE4418B()
    meter = opened(resource, table_on=False)
    resource.written.clear()
    with uncorrected(meter), uncorrected(FakeMeter()):
        pass
    assert commands(resource) == []


def test_the_table_stays_on_and_its_cal_factors_are_taken_again() -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    before = state(meter)
    resource.written.clear()
    with uncorrected(meter):
        assert state(meter) == (
            Corrections(cal_factor_percent=100, sensor_table="HP8482A"),
            98.0,
        )
    assert state(meter) == before
    # No cal factor of the table's is sent: it would take the table's place.
    assert commands(resource) == [
        f"{CAL_FACTOR} 100.0",
        f"{TABLE_ON} OFF",
        f"{TABLE_ON} ON",
    ]


@pytest.mark.parametrize("table_on", [True, False])
def test_cal_factors_sent_by_hand_are_put_back(table_on: bool) -> None:
    meter = opened(FakeE4418B(), table_on=table_on)
    meter.set_cal_factor(90)
    meter.set_reference_cal_factor(95)
    before = state(meter)
    with uncorrected(meter):
        assert (meter.cal_factor(), meter.reference_cal_factor()) == (100, 95)
    assert state(meter) == before
    assert (meter.cal_factor(), meter.reference_cal_factor()) == (90, 95)


def test_a_cal_factor_of_100_percent_sent_by_hand_is_left() -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    meter.set_cal_factor(100)
    resource.written.clear()
    with uncorrected(meter):
        pass
    assert commands(resource) == []


@pytest.mark.parametrize("error", [KeyboardInterrupt, TimeoutError, SystemExit])
def test_what_is_raised_within_goes_on_with_the_meter_put_back(
    error: type[BaseException],
) -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    before = state(meter)

    def cut_short() -> None:
        # A reading cut short: its error is not taken for the restoring's.
        resource.errors.append('-410,"Query INTERRUPTED"')
        raise error

    with pytest.raises(error), uncorrected(meter):
        cut_short()
    assert state(meter) == before


@pytest.mark.parametrize(
    ("query", "said"),
    [
        ("SENS1:CORR:CSET2:STAT?", "the frequency dependent offset table"),
        ("SENS1:CORR:GAIN2:STAT?", "a channel offset"),
        ("SENS1:CORR:DCYC:STAT?", "a duty cycle"),
        ("CALC1:GAIN:STAT?", "a display offset"),
    ],
)
@pytest.mark.parametrize("table_on", [True, False])
def test_any_other_correction_is_refused_and_nothing_changed(
    query: str, said: str, table_on: bool
) -> None:
    resource = FakeE4418B()
    meter = opened(resource, table_on=table_on)
    resource.answers[query] = "1"
    resource.written.clear()
    with (
        pytest.raises(CorrectionOn, match=f"corrects its readings: {said}"),
        uncorrected(meter),
    ):
        pass
    assert commands(resource) == []


def test_a_meter_not_put_back_is_reported_and_raises(
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = FakeE4418B()
    meter = opened(resource)
    with pytest.raises(ScpiError), uncorrected(meter):
        resource.refused.add(TABLE_ON)
    err = capsys.readouterr().err
    assert "not put back as it was, cal factor 97.5%, reference cal factor 98%" in err
    assert "sensor table HP8482A on" in err


def test_a_meter_not_put_back_does_not_hide_what_was_raised_within(
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = FakeE4418B()
    meter = opened(resource)

    def cut_short() -> None:
        resource.refused.add(TABLE_ON)
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt), uncorrected(meter):
        cut_short()
    assert "not put back" in capsys.readouterr().err


def test_a_cal_factor_not_taken_is_put_back() -> None:
    resource = FakeE4418B()
    meter = opened(resource, table_on=False)
    meter.set_reference_cal_factor(98)
    meter.set_cal_factor(98)
    resource.refused.add(CAL_FACTOR)
    with pytest.raises(ScpiError), uncorrected(meter):
        pytest.fail("not reached")
    assert (meter.cal_factor(), meter.reference_cal_factor()) == (98, 98)
