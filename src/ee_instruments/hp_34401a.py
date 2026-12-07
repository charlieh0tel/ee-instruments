"""HP 34401A digital multimeter, and the Keysight 34461A, which answers the
34401A's SCPI commands the same way.

Commands are from the 34401A user's guide, 34401-90004; the 34461A's are in
the Truevolt operating and service guide, 34460-90901, and its differences
from the 34401A in application note 5991-2367EN.

A range the meter has not takes the next one up (3 V the 10 V range) with no
error; one beyond the highest is refused (-222).  SYST:ERR? sent after INIT,
the trigger source immediate, is answered only when the readings are done, so
initiate() checks the counts before sending and asks for no error after.

A 34401A stores up to 512 readings after INITiate; with more configured (the
trigger count times the sample count) INITiate is a memory error (user's
guide, "Triggering Commands").  READ? has no such limit.

A 34461A's reading memory is 10,000 readings; with more configured it queues
no error and drops the oldest, so initiate() refuses them too.

Testing: docs/testing/hp_34401a.md.
"""

from dataclasses import dataclass
from typing import ClassVar

from ee_instruments.dmm import SAMPLE_COUNT, TRIGGER_COUNT, Dmm, Function
from ee_instruments.scpi import BOOL, Parameter

DEFAULT_RESOURCE = "TCPIP::a-34461a-09553.local::INSTR"

# DC volts' input resistance: >10 Gohm on the 100 mV, 1 V and 10 V ranges
# when on, 10 Mohm on every range when off.
HIGH_IMPEDANCE = Parameter(header=":INP:IMP:AUTO", codec=BOOL)
# The readings each model stores after INITiate, by the model in its
# identity.
STORED_READINGS = {"34401A": 512, "34461A": 10000}
# The math function, on or off.
MATH = Parameter(header=":CALC:STAT", codec=BOOL)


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

    def function_commands(
        self,
        function: Function,
        *,
        range_: float | None = None,
        nplc: float | None = None,
        aperture_s: float | None = None,
    ) -> list[str]:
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
        return super().function_commands(
            function, range_=range_, nplc=nplc, aperture_s=aperture_s
        )

    def initiate(self) -> None:
        """As Dmm's.  Reads the model and the trigger and sample counts
        first, and raises ValueError, with INITiate not sent, for more
        readings than the model stores: a 34401A would queue +531,
        "Insufficient memory", take none, and answer FETCh? with nothing; a
        34461A would drop the oldest with no error."""
        model = self.identity().split(",")[1].strip()
        if (stored := STORED_READINGS.get(model)) is not None:
            configured = self.get(TRIGGER_COUNT) * self.get(SAMPLE_COUNT)
            if configured > stored:
                raise ValueError(
                    f"{configured} readings configured: a {model} stores {stored}"
                    " after INITiate; use read_values()"
                )
        super().initiate()

    def set_high_impedance(self, on: bool) -> None:
        self.set(HIGH_IMPEDANCE.command(on))

    def high_impedance(self) -> bool:
        return self.get(HIGH_IMPEDANCE)

    def start_statistics(self) -> None:
        """The min-max math function, on; turning it on clears it.  It is the
        one math function, and a change of function turns it off."""
        self.set(":CALC:FUNC AVERage", MATH.command(True))

    def statistics(self) -> Statistics:
        return Statistics(
            minimum=float(self.query(":CALC:AVER:MIN?")),
            maximum=float(self.query(":CALC:AVER:MAX?")),
            mean=float(self.query(":CALC:AVER:AVER?")),
            # In scientific form on a 34461A: +1.09846000E+05.
            count=int(float(self.query(":CALC:AVER:COUN?"))),
        )
