from typing import cast

from pyvisa.resources import MessageBasedResource

from ee_instruments.keysight_mso import CanFdBus, KeysightMSO
from ee_instruments.scpi import ResourceOpener

NO_ERROR = '+0,"No error"'


class FakeScope:
    """A scope that records each write and answers every query: no error from
    the error queue, else 1."""

    def __init__(self) -> None:
        # Every command written, in order.
        self.written: list[str] = []

    def write(self, message: str) -> int:
        self.written.append(message)
        return len(message)

    def query(self, message: str) -> str:
        return NO_ERROR if message == ":SYSTem:ERRor?" else "1"


def opened() -> tuple[KeysightMSO, FakeScope]:
    fake = FakeScope()
    scope = KeysightMSO(cast(ResourceOpener, None), "TCPIP::scope::INSTR")
    scope.inst = cast(MessageBasedResource, fake)
    return scope, fake


def test_canfd_decode_from_the_bus() -> None:
    scope, fake = opened()
    bus = CanFdBus(500e3, 2e6, 80.0, 75.0, -0.7)
    scope.setup_canfd_decode(2, bus, "ALLerrors")
    for command in (
        ":CHANnel2:OFFSet -0.6",
        ":TRIGger:EDGE:LEVel -0.7",
        ":SBUS1:CAN:SOURce CHAN2",
        ":SBUS1:CAN:SIGNal:DEFinition DIFL",
        ":SBUS1:CAN:SIGNal:BAUDrate 500000",
        ":SBUS1:CAN:SIGNal:FDBaudrate 2000000",
        ":SBUS1:CAN:SAMPlepoint 80.0",
        ":SBUS1:CAN:FDSPoint 75.0",
        ":SBUS1:CAN:TRIGger ALLerrors",
    ):
        assert command in fake.written


def test_canfd_decode_dominant_high() -> None:
    scope, fake = opened()
    scope.setup_canfd_decode(1, CanFdBus(1e6, 5e6, 75.0, 70.0, 0.7), "SOF")
    assert ":SBUS1:CAN:SIGNal:DEFinition DIFH" in fake.written
    assert ":CHANnel1:OFFSet 0.6" in fake.written
