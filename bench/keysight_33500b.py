"""Keysight 33500B: a 1 kHz, 1 Vpp sine into 50 ohm on a channel, then the
waveform as the generator has it.  The output is left off.

uv run python bench/keysight_33500b.py [RESOURCE] [CHANNEL]
"""

import sys

from ee_instruments.config import Config
from ee_instruments.function_generator import Function, Load, Waveform
from ee_instruments.keysight_33500b import CONFIG_SECTION, Keysight33500B

FREQUENCY_HZ = 1e3
AMPLITUDE_VPP = 1.0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    resource_name = (
        argv[1] if len(argv) >= 2 else Config.load().resource(CONFIG_SECTION)
    )
    number = int(argv[2]) if len(argv) >= 3 else 1

    with Keysight33500B.at(resource_name) as generator:
        print(generator.identity())
        generator.reset()
        channel = generator.channel(channel=number)
        channel.set_waveform(
            Waveform(
                function=Function.SINE,
                load=Load.FIFTY,
                frequency_hz=FREQUENCY_HZ,
                amplitude=AMPLITUDE_VPP,
            )
        )
        print(channel.waveform())

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
