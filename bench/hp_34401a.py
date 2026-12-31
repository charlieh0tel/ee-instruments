"""HP 34401A (or 34461A): the input terminals, then ten DC volts readings,
auto ranged, at 10 NPLC, taken by one READ?, and their statistics.

uv run python bench/hp_34401a.py [RESOURCE]
"""

import sys

from ee_instruments.config import Config
from ee_instruments.dmm import Function
from ee_instruments.hp_34401a import CONFIG_SECTION, HP34401A

READINGS = 10
NPLC = 10.0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    resource_name = (
        argv[1] if len(argv) >= 2 else Config.load().resource(CONFIG_SECTION)
    )

    with HP34401A.at(resource_name) as meter:
        print(meter.identity())
        print(f"terminals: {meter.terminals()}")
        meter.reset()
        meter.configure(Function.DC_VOLTS, nplc=NPLC)
        meter.configure_trigger(samples=READINGS)
        meter.start_statistics()
        for value in meter.read_values():
            print("overload" if value is None else f"{value:.7g} V")
        print(meter.statistics())

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
