"""Keysight B2901A: after a reset, 1 V limited to 1 mA, read back and
measured with the output on, then a 0 V to 1 V sweep in 5 points at the
same limit.  The output is turned off at the end.

uv run python bench/keysight_b2901a.py [RESOURCE]
"""

import sys

from ee_instruments.config import Config
from ee_instruments.keysight_b2901a import (
    CONFIG_SECTION,
    Function,
    KeysightB2901A,
    Source,
    Sweep,
)

LEVEL_V = 1.0
LIMIT_A = 1e-3
SWEEP_POINTS = 5


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    resource_name = (
        argv[1] if len(argv) >= 2 else Config.load().resource(CONFIG_SECTION)
    )

    with KeysightB2901A.at(resource_name) as smu:
        print(smu.identity())
        smu.reset()
        try:
            smu.set_source(
                source=Source(function=Function.VOLTAGE, level=LEVEL_V, limit=LIMIT_A)
            )
            print(smu.source())
            smu.set_output(on=True)
            print(smu.measure())
            sweep = Sweep(
                function=Function.VOLTAGE,
                start=0.0,
                stop=LEVEL_V,
                points=SWEEP_POINTS,
                limit=LIMIT_A,
            )
            for point in smu.sweep(sweep=sweep):
                print(point)
        finally:
            smu.set_output(on=False)

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
