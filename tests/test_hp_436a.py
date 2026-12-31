import time

import pytest
import pyvisa
from fake_scpi import FakeManager, FakeResource
from fake_vxi11 import (
    CREATE_LINK,
    DESTROY_LINK,
    DEVICE_CLEAR,
    DEVICE_LOCAL,
    DEVICE_WRITE,
    FakeGateway,
)

from ee_instruments.hp_436a import (
    HP436A,
    BadMessage,
    CalFactor,
    InvalidReading,
    Mode,
    ModeOutput,
    Range,
    RangeOutput,
    Rate,
    Reading,
    Status,
    parse_message,
)
from ee_instruments.power_meter import NoReading

RESOURCE = "TCPIP::gateway::gpib0,13::INSTR"
# Output messages: status, range, mode, a five-character mantissa, the
# exponent, CR LF.
VALID_RANGE_3_DBM = b"PKD-1234E-02\r\n"
VALID_RANGE_1_DBM = b"PID-1235E-02\r\n"
ZEROING = b"UKA 0050E-06\r\n"
ZEROED = b"UKA 0002E-06\r\n"
VALID_WATT = b"PKA 0001E-06\r\n"
UNDER_RANGE_DBM = b"SID-3500E-02\r\n"
OVER_RANGE_DBM = b"RMD 2100E-02\r\n"


class Meter(FakeResource):
    """A FakeResource that goes to local and keeps what happened in order."""

    def __init__(self, *messages: bytes) -> None:
        super().__init__()
        self.raw += b"".join(messages)
        # "clear", "local" and "close", as they came.
        self.events: list[str] = []

    def clear(self) -> None:
        # The meter's readings are not output a device clear drops.
        self.events.append("clear")

    def local(self) -> None:
        self.events.append("local")

    def close(self) -> None:
        self.events.append("close")


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Each time.sleep() asked for, none of them taken."""
    slept: list[float] = []
    monkeypatch.setattr(time, "sleep", slept.append)
    return slept


def test_open_clears_and_close_goes_to_local_first() -> None:
    meter = Meter()
    with HP436A(FakeManager(meter), RESOURCE):
        assert meter.events == ["clear"]
        assert meter.timeout == HP436A.TIMEOUT_S * 1000
    assert meter.events == ["clear", "local", "close"]
    assert meter.written_raw == [] and meter.written == []


def test_close_closes_when_local_fails() -> None:
    class Remote(Meter):
        def local(self) -> None:
            raise pyvisa.errors.VisaIOError(pyvisa.constants.StatusCode.error_io)

    meter = Remote()
    instrument = HP436A(FakeManager(meter), RESOURCE).open()
    with pytest.raises(pyvisa.errors.VisaIOError):
        instrument.close()
    assert meter.events == ["clear", "close"]
    assert instrument.inst is None


def test_close_before_open_does_nothing() -> None:
    meter = Meter()
    HP436A(FakeManager(meter), RESOURCE).close()
    assert meter.events == []


def test_each_setting_is_one_byte_with_no_terminator() -> None:
    meter = Meter()
    with HP436A(FakeManager(meter), RESOURCE) as pm:
        pm.set_range(Range.AUTO)
        pm.set_mode(Mode.DBM)
        pm.set_cal_factor(CalFactor.DISABLED)
        pm.set_rate(Rate.HOLD)
    assert meter.written_raw == [b"9", b"D", b"+", b"H"]


def test_set_dBm_is_auto_range_dBm_and_the_cal_factor_at_100_percent() -> None:
    meter = FakeResource()
    with HP436A(FakeManager(meter), RESOURCE) as pm:
        assert pm.corrections().described() == []
        assert meter.written_raw == []
        pm.set_dBm()
    assert meter.written_raw == [b"9", b"D", b"+"]


def test_reading_is_fourteen_bytes_parsed() -> None:
    meter = Meter(VALID_RANGE_3_DBM, VALID_WATT)
    with HP436A(FakeManager(meter), RESOURCE) as pm:
        reading = pm.reading()
        assert reading.value == pytest.approx(-12.34)
        assert reading == Reading(
            value=reading.value,
            status=Status.VALID,
            range=RangeOutput.RANGE_3,
            mode=ModeOutput.DBM,
            mantissa=-1234.0,
            exponent=-2.0,
        )
        assert meter.raw == VALID_WATT
        assert pm.reading().value == pytest.approx(1e-6)


@pytest.mark.parametrize(
    "message",
    [
        b"PKD-1234X-02\r\n",
        b"PKD-1234E+02\r\n",
        b"PKD-1234E-02\n\r",
        b"PKD-12x4E-02\r\n",
        b"PKD1_234E-02\r\n",
        b"PKD nan E-02\r\n",
        b"PKD  infE-02\r\n",
        b"PKD1e+02E-02\r\n",
        b"PKD-12.4E-02\r\n",
        b"PKD 123 E-02\r\n",
        b"PKD01234E-02\r\n",
        b"PKD-1234E-_2\r\n",
        b"PKD-1234E- 2\r\n",
        b"PKD-1234E-0x\r\n",
        b"XKD-1234E-02\r\n",
        b"PXD-1234E-02\r\n",
        b"PKX-1234E-02\r\n",
    ],
)
def test_a_message_that_does_not_parse_raises_with_its_bytes(message: bytes) -> None:
    meter = Meter(message)
    with HP436A(FakeManager(meter), RESOURCE) as pm:
        with pytest.raises(BadMessage, match="not a 436A output message") as raised:
            pm.reading()
        assert raised.value.message == message


def test_a_message_of_another_length_is_not_one() -> None:
    with pytest.raises(BadMessage):
        parse_message(VALID_WATT[:-1])


def test_no_output_message_is_no_reading_not_a_timeout() -> None:
    meter = Meter(VALID_RANGE_3_DBM[:5])
    with HP436A(FakeManager(meter), RESOURCE) as pm:
        with pytest.raises(NoReading, match="gpib0,13") as raised:
            pm.reading()
        assert not isinstance(raised.value, TimeoutError)
        assert meter.events == ["clear"]


def test_settled_reading_is_the_second_within_one_count(sleeps: list[float]) -> None:
    meter = Meter(b"PKD-1230E-02\r\n", VALID_RANGE_3_DBM, b"PKD-1235E-02\r\n")
    with HP436A(FakeManager(meter), RESOURCE) as pm:
        assert pm.read_with_settling_dBm() == pytest.approx(-12.35)
    assert meter.written_raw == [b"9D+V"] * 3
    assert sleeps == []


@pytest.mark.parametrize(
    ("message", "status"),
    [
        (UNDER_RANGE_DBM, Status.DB_UNDER_RANGE),
        (OVER_RANGE_DBM, Status.OVER_RANGE),
        (ZEROING, Status.ZEROING_OTHER_RANGES),
    ],
)
def test_a_reading_that_is_not_valid_raises_with_its_status(
    message: bytes, status: Status
) -> None:
    meter = Meter(message)
    with HP436A(FakeManager(meter), RESOURCE) as pm:
        with pytest.raises(InvalidReading, match=status.name) as raised:
            pm.reading()
        assert raised.value.status is status
        assert not isinstance(raised.value, (NoReading, TimeoutError))


def test_a_reading_in_another_mode_than_asked_raises() -> None:
    meter = Meter(VALID_WATT, VALID_WATT)
    with HP436A(FakeManager(meter), RESOURCE) as pm:
        assert pm.reading(mode=ModeOutput.WATT).value == pytest.approx(1e-6)
        with pytest.raises(InvalidReading, match="DBM asked") as raised:
            pm.reading(mode=ModeOutput.DBM)
        assert raised.value.mode is ModeOutput.WATT


@pytest.mark.parametrize("message", [UNDER_RANGE_DBM, OVER_RANGE_DBM, VALID_WATT])
def test_a_settled_reading_that_is_not_valid_dbm_raises(
    message: bytes, sleeps: list[float]
) -> None:
    meter = Meter(message, message)
    with (
        HP436A(FakeManager(meter), RESOURCE) as pm,
        pytest.raises(InvalidReading),
    ):
        pm.read_with_settling_dBm()


@pytest.mark.parametrize(
    "first",
    [
        # The same digits in watts, and in dBm at another power of ten.
        b"PKA-1235E-02\r\n",
        b"PKD-1235E-03\r\n",
    ],
)
def test_two_readings_of_other_modes_or_exponents_are_not_settled(
    first: bytes, sleeps: list[float]
) -> None:
    settled = b"PKD-1235E-02\r\n"
    meter = Meter(first, settled, settled)
    with HP436A(FakeManager(meter), RESOURCE) as pm:
        assert pm.read_with_settling_dBm() == pytest.approx(-12.35)
    assert meter.written_raw == [b"9D+V"] * 3


@pytest.mark.parametrize("sign", [b" ", b"+", b"-"])
def test_a_mantissa_has_a_sign_or_a_space(sign: bytes) -> None:
    reading = parse_message(b"PKD" + sign + b"1234E-02\r\n")
    assert reading.mantissa == (-1234.0 if sign == b"-" else 1234.0)
    assert reading.exponent == -2.0


def test_a_reading_not_valid_on_the_way_to_settling_is_passed_over(
    sleeps: list[float],
) -> None:
    meter = Meter(OVER_RANGE_DBM, VALID_RANGE_3_DBM, b"PKD-1235E-02\r\n")
    with HP436A(FakeManager(meter), RESOURCE) as pm:
        assert pm.read_with_settling_dBm() == pytest.approx(-12.35)


def test_range_1_waits_four_seconds_before_each_further_reading(
    sleeps: list[float],
) -> None:
    meter = Meter(VALID_RANGE_1_DBM, VALID_RANGE_1_DBM)
    with HP436A(FakeManager(meter), RESOURCE) as pm:
        assert pm.read_with_settling_dBm() == pytest.approx(-12.35)
    assert meter.written_raw == [b"9D+V"] * 2
    assert sleeps == [4.0]


def test_a_reading_that_never_settles_times_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The time at each call; the last repeats.
    clock = [0.0, 0.0, 200.0]
    monkeypatch.setattr(
        time, "monotonic", lambda: clock.pop(0) if len(clock) > 1 else clock[0]
    )
    meter = Meter(b"PKD-1230E-02\r\n", VALID_RANGE_3_DBM)
    with HP436A(FakeManager(meter), RESOURCE) as pm, pytest.raises(TimeoutError):
        pm.read_with_settling_dBm()
    assert meter.written_raw == [b"9D+V"] * 2


def test_zero_meter_follows_the_manual_s_flowchart() -> None:
    meter = Meter(ZEROING, ZEROED, ZEROED, VALID_WATT)
    with HP436A(FakeManager(meter), RESOURCE) as pm:
        pm.zero_meter()
    # Zero until the display is within 2 counts, then auto range in watts
    # until the meter no longer reports that it is zeroing.
    assert meter.written_raw == [b"Z1T", b"Z1T", b"9+AI", b"9+AI"]
    assert meter.raw == b""


@pytest.mark.parametrize("status", [b"P", b"Q", b"R", b"S", b"V", b"W"])
def test_zero_meter_takes_a_display_near_0_only_of_a_meter_zeroing(
    status: bytes,
) -> None:
    meter = Meter(status + ZEROED[1:], b"TIA-0002E-08\r\n", VALID_WATT)
    with HP436A(FakeManager(meter), RESOURCE) as pm:
        pm.zero_meter()
    assert meter.written_raw == [b"Z1T", b"Z1T", b"9+AI"]


def test_zero_meter_out_of_time_sends_nothing() -> None:
    meter = Meter()
    with HP436A(FakeManager(meter), RESOURCE) as pm, pytest.raises(TimeoutError):
        pm.zero_meter(timeout_s=0.0)
    assert meter.written_raw == []


def test_through_vxi11_it_is_one_link_cleared_written_and_sent_to_local() -> None:
    manager = pyvisa.ResourceManager("@py")
    with (
        FakeGateway() as gateway,
        HP436A(manager, gateway.resource_name("gpib0,13")) as pm,
    ):
        pm.set_mode(Mode.DBM)
    manager.close()
    assert gateway.procedures() == [
        CREATE_LINK,
        DEVICE_CLEAR,
        DEVICE_WRITE,
        DEVICE_LOCAL,
        DESTROY_LINK,
    ]
