"""Rohde & Schwarz SMB100A signal generator, by SCPI.

A setter sends its commands and raises ScpiError if the generator queues an
error; nothing is read back.  The getters read what the generator has.
Commands are from the operating manual, 1407.0806.32.

Tried on an SMB100A (option SMB-B120, firmware 4.20.028.58) over the LAN
(VXI-11, the default resource) and at GPIB address 28 on an 82357B
adapter, the same on each: identity, the getters, frequency, level, output
on and off, set_fm() and fm(), the range refusals, a serial poll and local().
A setter takes about 50 ms and a getter 8 ms.  At a 100 MHz carrier an LF
rate of 5 MHz was refused (-222, "Data out of range") and a deviation of
1 MHz was refused (-221, "Settings conflict"), each raised as ScpiError;
a deviation of 50 MHz sent next was taken without an error and read back
as 50 MHz, so a deviation beyond the carrier's limit is not always
refused: fm() shows what the generator has.  The first level below
-120 dBm after one at or above it queued -221, "Settings conflict;Level
Underrange", and was taken all the same (`:POW?` answered it; the lowest
is -145 dBm): set_power() logs that and does not raise.  A read with
nothing to say is a TimeoutError after the timeout, and settle() then has
the generator answering.  Over USB (`USB0::0x0AAD::0x0054::<serial>::0::INSTR`,
pyvisa-py) the same was tried and the same seen, but for the device clear,
the serial poll and local(), which pyvisa-py's USB instrument has not:
open() and settle() log that there is no clear, and the generator stayed
in remote until LOCAL was pressed.  Over USB serial_poll() and local() are
USB488 class requests (usb488_link), which the generator answered when
sent by hand: not yet tried on the generator through the driver.  Not
tried: system_preset() and reset().
"""

import logging
from dataclasses import dataclass
from enum import StrEnum

from ee_instruments.scpi import BOOL, FLOAT, Parameter, ScpiInstrument, keyword
from ee_instruments.signal_generator import SignalGenerator

# The bench's generator.
DEFAULT_RESOURCE = "TCPIP::rssmb100a180609.local::INSTR"


logger = logging.getLogger(__name__)

# What the generator queues, with error -221, for a level it took that is
# below the range its level error is specified over: a notice, logged, and
# no refusal.  An SMB100A queued it for the first level below -120 dBm
# after one at or above it, and `:POW?` then answered the level sent.
LEVEL_UNDERRANGE = "Level Underrange"


class FmSource(StrEnum):
    """What modulates the carrier's frequency, as SCPI names it."""

    INTERNAL = "INTernal"
    EXTERNAL = "EXTernal"


OUTPUT = Parameter(header=":OUTP", codec=BOOL)
FREQUENCY_HZ = Parameter(header=":FREQ", codec=FLOAT)
POWER_DBM = Parameter(header=":POW", codec=FLOAT)
FM_ON = Parameter(header=":FM:STAT", codec=BOOL)
FM_SOURCE = Parameter(header=":FM:SOUR", codec=keyword(FmSource))
FM_DEVIATION_HZ = Parameter(header=":FM:DEV", codec=FLOAT)
# The internal LF generator's frequency.
LF_FREQUENCY_HZ = Parameter(header=":LFO:FREQ", codec=FLOAT)


@dataclass(frozen=True, kw_only=True)
class FmState:
    """Frequency modulation as the generator has it."""

    on: bool
    source: FmSource
    rate_hz: float
    deviation_hz: float


class RhodeSchwarzSMB100A(ScpiInstrument, SignalGenerator):
    # With the 20 GHz option, SMB-B120 (data sheet 3609.4761.22).
    FREQUENCY_RANGE_HZ = (100e3, 20e9)
    POWER_RANGE_DBM = (-145.0, 14.0)

    def errors(self) -> list[str]:
        """The error queue's entries, but for a level underrange notice,
        which is logged."""
        found = []
        for error in super().errors():
            if LEVEL_UNDERRANGE in error:
                logger.warning("%s: %s", self.resource_name, error)
            else:
                found.append(error)
        return found

    def system_preset(self) -> None:
        self.write(":SYST:PRES")
        self.wait()

    def set_output(self, on: bool) -> None:
        self.set(OUTPUT.command(on))

    def output(self) -> bool:
        return self.get(OUTPUT)

    def _set_frequency(self, frequency_hz: float) -> None:
        self.set(FREQUENCY_HZ.command(frequency_hz))

    def frequency_hz(self) -> float:
        return self.get(FREQUENCY_HZ)

    def _set_power(self, power_dBm: float) -> None:
        self.set(POWER_DBM.command(power_dBm))

    def power_dBm(self) -> float:
        return self.get(POWER_DBM)

    def set_fm(self, *, rate_hz: float, deviation_hz: float) -> None:
        """Frequency modulates from the internal LF generator.  FM is an
        option, and the deviation limit depends on the carrier.  No rate is
        refused here: the operating manual gives the LF generator's range
        as "full frequency range" (LFOutput:FREQuency), so a rate it cannot
        make is the generator's to refuse, as ScpiError."""
        self.set(
            FM_SOURCE.command(FmSource.INTERNAL),
            LF_FREQUENCY_HZ.command(rate_hz),
            FM_DEVIATION_HZ.command(deviation_hz),
            FM_ON.command(True),
        )

    def fm(self) -> FmState:
        """The rate is the internal LF generator's, whatever the source."""
        return FmState(
            on=self.get(FM_ON),
            source=self.get(FM_SOURCE),
            rate_hz=self.get(LF_FREQUENCY_HZ),
            deviation_hz=self.get(FM_DEVIATION_HZ),
        )
