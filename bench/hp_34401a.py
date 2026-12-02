"""HP 34401A (or 34461A): ten DC volts readings, auto ranged, at 10 NPLC.

uv run python bench/hp_34401a.py [RESOURCE]
"""

import sys

import pyvisa

from ee_instruments.dmm import Function
from ee_instruments.hp_34401a import DEFAULT_RESOURCE, HP34401A

READINGS = 10
NPLC = 10.0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    rm = pyvisa.ResourceManager("@py")
    resource_name = argv[1] if len(argv) >= 2 else DEFAULT_RESOURCE

    with HP34401A(rm, resource_name) as meter:
        print(meter.identity())
        meter.reset()
        meter.configure(Function.DC_VOLTS, nplc=NPLC)
        for _ in range(READINGS):
            print(f"{meter.read_value():.7g} V")

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
