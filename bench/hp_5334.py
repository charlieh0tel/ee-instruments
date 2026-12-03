"""HP 5334A or 5334B: what ID answers and the status byte, then, without
initializing, a time interval from input A to input B at 1 V on rising
edges into 50 ohm (1 PPS on each), a few readings, and the trigger levels
the counter then reads.

uv run python bench/hp_5334.py [RESOURCE [MODEL]]
"""

import sys

from ee_instruments.hp_5334 import (
    DEFAULT_RESOURCE,
    HP5334A,
    MODELS,
    Channel,
    Function,
    Inputs,
    Setup,
)
from ee_instruments.scpi import resource_manager

LEVEL_V = 1.0
IMPEDANCE_OHM = 50.0
READINGS = 3
# Longer than a 1 PPS period.
TIMEOUT_S = 5.0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    resource_name = argv[1] if len(argv) >= 2 else DEFAULT_RESOURCE
    model = argv[2] if len(argv) >= 3 else HP5334A.MODEL
    channel = Channel(level_v=LEVEL_V, impedance_ohm=IMPEDANCE_OHM)

    with MODELS[model](resource_manager(resource_name), resource_name) as counter:
        print(counter.identity())
        print(counter.status())
        counter.configure(
            Setup(function=Function.TIME_INTERVAL, inputs=Inputs(a=channel, b=channel))
        )
        for _ in range(READINGS):
            print(counter.read_ti(timeout_s=TIMEOUT_S))
        print(counter.levels())

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
