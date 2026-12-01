"""Rohde & Schwarz SMB100A signal generator, by SCPI.

Every setting is read back after it is sent; one that reads back otherwise
raises ScpiError.  Commands are from the operating manual, 1407.0806.32.
"""

import sys
import time

import pyvisa

from ee_instruments.scpi import (
    Numeric,
    ScpiError,
    ScpiInstrument,
    Setting,
    same_boolean,
    same_text,
)
from ee_instruments.signal_generator import SignalGenerator

# Half the settable resolution: 0.001 Hz and 0.01 dB.
FREQUENCY_TOLERANCE_HZ = 0.0005
POWER_TOLERANCE_DB = 0.005
# The LF generator's frequency and the FM deviation read back rounded.
FM_REL_TOLERANCE = 1e-6


class RhodeSchwarzSMB100A(ScpiInstrument, SignalGenerator):
    # With the 20 GHz option, SMB-B120 (data sheet 3609.4761.22).
    FREQUENCY_RANGE_HZ = (100e3, 20e9)
    POWER_RANGE_DBM = (-145.0, 14.0)

    def set_and_verify(self, settings: list[Setting]) -> None:
        """Send the settings; raises ScpiError if any is refused or reads
        back otherwise."""
        self.apply(settings)
        if mismatches := self.verify(settings):
            raise ScpiError(self.resource_name, [str(m) for m in mismatches])

    def reset(self) -> None:
        self.write("*RST")
        self.wait()

    def system_preset(self) -> None:
        self.write(":SYST:PRES")
        self.wait()

    def set_output(self, on: bool) -> None:
        self.set_and_verify([Setting.scpi("output", ":OUTP", int(on), same_boolean)])

    def _set_frequency(self, frequency_hz: float) -> None:
        tolerance = Numeric(abs_tol=FREQUENCY_TOLERANCE_HZ)
        self.set_and_verify(
            [Setting.scpi("frequency", ":FREQ", frequency_hz, tolerance)]
        )

    def _set_power(self, power_dBm: float) -> None:
        tolerance = Numeric(abs_tol=POWER_TOLERANCE_DB)
        self.set_and_verify([Setting.scpi("power", ":POW", power_dBm, tolerance)])

    def set_fm(self, rate_hz: float, deviation_hz: float) -> None:
        """Frequency modulates from the internal LF generator.  FM is an
        option, and the deviation limit depends on the carrier, so a refused
        or clipped setting raises."""
        rounded = Numeric(rel_tol=FM_REL_TOLERANCE)
        self.set_and_verify(
            [
                Setting.scpi("FM source", ":FM:SOUR", "INT", same_text),
                Setting.scpi("LF frequency", ":LFO:FREQ", rate_hz, rounded),
                Setting.scpi("FM deviation", ":FM:DEV", deviation_hz, rounded),
                Setting.scpi("FM", ":FM:STAT", "ON", same_boolean),
            ]
        )


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    rm = pyvisa.ResourceManager("@py")
    # resources = rm.list_resources()
    # print(resources)

    resource_name = argv[1] if len(argv) >= 2 else "TCPIP::rssmb100a180609.local::INSTR"

    with RhodeSchwarzSMB100A(rm, resource_name) as siggen:
        siggen.reset()
        siggen.system_preset()
        freq_hz = 15e6
        power_dbm = -40.0
        print(f"setting siggen for {freq_hz} Hz @ {power_dbm} dBm")
        siggen.set_frequency(freq_hz)
        try:
            siggen.set_power(power_dbm)
            print("power on")
            siggen.set_output(True)
            print("...")
            time.sleep(5)
        finally:
            print("power off")
            siggen.set_output(False)

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
