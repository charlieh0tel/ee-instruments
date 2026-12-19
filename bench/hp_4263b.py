"""HP 4263B: reset, Cp-D at 1 kHz and 1 V, auto range, medium time, the
settings as the meter has them, then one triggered reading.

uv run python bench/hp_4263b.py [RESOURCE]
"""

import sys

from ee_instruments.config import Config
from ee_instruments.hp_4263b import CONFIG_SECTION, HP4263B, Mode, Settings


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    resource_name = (
        argv[1] if len(argv) >= 2 else Config.load().resource(CONFIG_SECTION)
    )

    with HP4263B.at(resource_name) as meter:
        print(meter.identity())
        meter.reset()
        meter.set_settings(settings=Settings(mode=Mode.CP_D))
        print(meter.settings())
        print(meter.measure())

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
