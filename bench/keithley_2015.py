"""Keithley 2015: SINAD above an 8 kHz high cutoff, and the fundamental's
frequency, until interrupted.

  uv run python bench/keithley_2015.py [RESOURCE]
"""

import sys

import pyvisa

from ee_instruments.keithley_2015 import Distortion, Keithley2015

# The SINAD loop's high cutoff.
HIGH_CUTOFF_HZ = 8000.0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    rm = pyvisa.ResourceManager("@py")

    resource_name = argv[1] if len(argv) >= 2 else "TCPIP::e5810a::gpib0,22::INSTR"

    with Keithley2015(rm, resource_name) as meter:
        print(meter.identity())
        meter.reset()
        meter.configure_distortion(Distortion.SINAD, high_cutoff_hz=HIGH_CUTOFF_HZ)
        while True:
            sinad_db = meter.read_value()
            print(f"SINAD={sinad_db:10.3f} dB, f={meter.fundamental_hz():10.3f} Hz")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
