"""HP 436A: zero, then ten settled readings in dBm.

uv run python bench/hp_436a.py [RESOURCE]
"""

import sys

from ee_instruments.config import Config
from ee_instruments.hp_436a import (
    CONFIG_SECTION,
    HP436A,
    Mode,
    Range,
)


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    resource_name = (
        argv[1] if len(argv) >= 2 else Config.load().resource(CONFIG_SECTION)
    )

    with HP436A.at(resource_name) as pm:
        input("turn off power and hit return -> ")
        pm.zero_meter()
        input("turn on power and hit return -> ")
        pm.set_range(Range.AUTO)
        pm.set_mode(Mode.DBM)
        for _ in range(10):
            dBm = pm.read_with_settling_dBm()
            print(dBm)

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
