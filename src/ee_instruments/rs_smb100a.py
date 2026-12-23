"""Rohde & Schwarz SMB100A signal generator, by SCPI.

A setter sends its commands and raises `ScpiError` if the generator queues an
error; nothing is read back.  The getters read what the generator has.
Commands are from the operating manual, 1407.0806.32.

A deviation beyond the carrier's limit is not always refused: `fm()` shows what
the generator has.  The first level below -120 dBm after one at or above it
queues -221, "Settings conflict;Level Underrange", and is taken all the same:
`set_power()` logs that and does not raise.  A level above the one
specified at the frequency (`SPECIFIED_MAX_DBM`) queues -221, "Settings
conflict;Level Overrange", and is taken too, but `set_power()` raises it;
`check_power_at()` refuses such a level before anything is sent.  Over USB
pyvisa-py has no device clear, serial poll or go to local: `open()` and
`settle()` log that there is no clear, and `serial_poll()` and `local()` are
USB488 class requests (usb488_link).

# Testing

.. include:: ../../docs/testing/rs_smb100a.md
   :start-line: 2
"""

import bisect
import logging
from dataclasses import dataclass
from enum import StrEnum

from ee_instruments.scpi import BOOL, FLOAT, Parameter, ScpiInstrument, keyword
from ee_instruments.signal_generator import SignalGenerator

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "rs_smb100a"


logger = logging.getLogger(__name__)

# What the generator queues, with error -221, for a level it took that is
# below the range its level error is specified over: a notice, logged, and
# no refusal.  An SMB100A queued it for the first level below -120 dBm
# after one at or above it, and `:POW?` then answered the level sent.
LEVEL_UNDERRANGE = "Level Underrange"

# The highest level it is specified for, dBm, from each frequency, Hz, to
# the next: the last level, in 0.5 dB steps up, an SMB100A took without
# queuing "Level Overrange", at 100 kHz; 1, 2 and 10 MHz; and 100 MHz, 1,
# 2.89, 6, 12 and 20 GHz.  Between two frequencies probed it is the lower
# of theirs; 10 to 100 MHz was not probed.
SPECIFIED_MAX_DBM: tuple[tuple[float, float], ...] = (
    (100e3, 4.0),
    (1e6, 5.0),
    (100e6, 11.0),
)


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
    # What it accepts (POW? MIN and MAX, at any frequency).
    POWER_RANGE_DBM = (-145.0, 14.0)

    @classmethod
    def max_power_dBm(cls, frequency_hz: float) -> float:
        """SPECIFIED_MAX_DBM's at the frequency."""
        index = bisect.bisect_right([hz for hz, _ in SPECIFIED_MAX_DBM], frequency_hz)
        return SPECIFIED_MAX_DBM[max(index - 1, 0)][1]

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
