"""HP 34401A digital multimeter, and the Keysight 34461A, which answers the
34401A's SCPI commands the same way.

Commands are from the 34401A user's guide, 34401-90004; the 34461A's are in
the Truevolt operating and service guide, 34460-90901, and its differences
from the 34401A in application note 5991-2367EN.

Tried on a 34461A (firmware A.03.03): every Function at auto and fixed range,
each aperture, triggering (immediate, bus and external sources, delays,
several readings by READ? and by INIT, *TRG and FETCh?), autozero, input
impedance, terminals() and statistics.

A 34401A stores up to 512 readings after INITiate; with more configured (the
trigger count times the sample count) INITiate is a memory error (user's
guide, "Triggering Commands").  READ? has no such limit, and a 34461A stores
10,000.
"""

from dataclasses import dataclass
from typing import ClassVar

from ee_instruments.dmm import Dmm, Function
from ee_instruments.scpi import Setting, same_boolean, same_keyword

DEFAULT_RESOURCE = "TCPIP::a-34461a-09553.local::INSTR"


@dataclass(frozen=True)
class Statistics:
    """The readings since start_statistics(), in the function's units."""

    minimum: float
    maximum: float
    mean: float
    count: int


class HP34401A(Dmm):
    MAX_TRIGGER_COUNT = 50000
    MAX_SAMPLE_COUNT = 50000
    MAX_TRIGGER_DELAY_S = 3600.0
    # As a 34461A rounds it: 0.0123456 s read back as 0.012346 s.
    TRIGGER_DELAY_RESOLUTION_S = 1e-6
    # The integration times it takes, in power-line cycles.
    NPLC_CHOICES: ClassVar[tuple[float, ...]] = (0.02, 0.2, 1.0, 10.0, 100.0)
    # The apertures (gate times) it takes, in seconds.
    APERTURE_CHOICES_S: ClassVar[tuple[float, ...]] = (0.01, 0.1, 1.0)
    # The functions that take an integration time.
    NPLC_FUNCTIONS: ClassVar[frozenset[Function]] = frozenset(
        {
            Function.DC_VOLTS,
            Function.DC_CURRENT,
            Function.RESISTANCE,
            Function.FOUR_WIRE_RESISTANCE,
        }
    )

    def function_settings(
        self,
        function: Function,
        range_: float | None = None,
        nplc: float | None = None,
        aperture_s: float | None = None,
    ) -> list[Setting]:
        """As Dmm's; raises ValueError for an integration time or aperture it
        lacks, or an integration time for a function without one."""
        if nplc is not None:
            if function not in self.NPLC_FUNCTIONS:
                raise ValueError(f"{function}: no NPLC.")
            if nplc not in self.NPLC_CHOICES:
                raise ValueError(f"NPLC {nplc} not one of {self.NPLC_CHOICES}.")
        if aperture_s is not None and aperture_s not in self.APERTURE_CHOICES_S:
            raise ValueError(
                f"Aperture {aperture_s} s not one of {self.APERTURE_CHOICES_S}."
            )
        return super().function_settings(function, range_, nplc, aperture_s)

    def high_impedance_settings(self, on: bool) -> list[Setting]:
        """DC volts' input resistance: >10 Gohm on the 100 mV, 1 V and 10 V
        ranges, or 10 Mohm on every range."""
        state = "ON" if on else "OFF"
        return [Setting.scpi("high impedance", ":INP:IMP:AUTO", state, same_boolean)]

    def set_high_impedance(self, on: bool) -> None:
        self.set_and_verify(self.high_impedance_settings(on))

    def statistics_settings(self) -> list[Setting]:
        """The min-max math function, on; turning it on clears it.  It is the
        one math function, and a change of function turns it off."""
        return [
            Setting.scpi("math function", ":CALC:FUNC", "AVERage", same_keyword),
            Setting.scpi("math", ":CALC:STAT", "ON", same_boolean),
        ]

    def start_statistics(self) -> None:
        self.set_and_verify(self.statistics_settings())

    def statistics(self) -> Statistics:
        return Statistics(
            minimum=float(self.query(":CALC:AVER:MIN?")),
            maximum=float(self.query(":CALC:AVER:MAX?")),
            mean=float(self.query(":CALC:AVER:AVER?")),
            # In scientific form on a 34461A: +1.09846000E+05.
            count=int(float(self.query(":CALC:AVER:COUN?"))),
        )
