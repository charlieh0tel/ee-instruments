"""HP 8662A: 150 MHz at -22 dBm, output on, off and on again, 5 s each.

uv run python bench/hp_8662a.py [RESOURCE]
"""

import sys
import time

from ee_instruments.hp_8662a import DEFAULT_RESOURCE, HP8662A
from ee_instruments.scpi import resource_manager


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    resource_name = argv[1] if len(argv) >= 2 else DEFAULT_RESOURCE

    with HP8662A(resource_manager(resource_name), resource_name) as siggen:
        siggen.reset()
        siggen.system_preset()
        freq_hz = 150e6
        power_dBm = -22.0
        print(f"setting siggen for {freq_hz} Hz @ {power_dBm} dBm")
        siggen.set_frequency(freq_hz)
        try:
            print("power on")
            siggen.set_power(power_dBm)
            siggen.set_output(True)
            print("...")
            time.sleep(5)
            print("power off")
            siggen.set_output(False)
            time.sleep(5)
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
