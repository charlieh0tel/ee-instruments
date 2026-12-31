"""Keithley 2015: SINAD above an 8 kHz high cutoff, and the fundamental's
frequency, until interrupted.

  uv run python bench/keithley_2015.py [RESOURCE]
"""

import sys

from ee_instruments.config import Config
from ee_instruments.keithley_2015 import CONFIG_SECTION, Distortion, Keithley2015

# The SINAD loop's high cutoff.
HIGH_CUTOFF_HZ = 8000.0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv

    resource_name = (
        argv[1] if len(argv) >= 2 else Config.load().resource(CONFIG_SECTION)
    )

    with Keithley2015.at(resource_name) as meter:
        print(meter.identity())
        meter.reset()
        meter.configure_distortion(Distortion.SINAD, high_cutoff_hz=HIGH_CUTOFF_HZ)
        while True:
            sinad_db = meter.read_value()
            shown = "overload" if sinad_db is None else f"{sinad_db:10.3f} dB"
            print(f"SINAD={shown}, f={meter.fundamental_hz():10.3f} Hz")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
