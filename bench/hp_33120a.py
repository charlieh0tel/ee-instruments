"""HP 33120A: a 1 kHz, 1 Vpp sine into 50 ohm, then the waveform as the
generator has it.

uv run python bench/hp_33120a.py [RESOURCE]
"""

import sys

from ee_instruments.function_generator import Function, Load, Waveform
from ee_instruments.hp_33120a import DEFAULT_RESOURCE, HP33120A
from ee_instruments.scpi import resource_manager

FREQUENCY_HZ = 1e3
AMPLITUDE_VPP = 1.0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    # 10 is the address it ships with.
    resource_name = argv[1] if len(argv) >= 2 else DEFAULT_RESOURCE

    with HP33120A(resource_manager(resource_name), resource_name) as generator:
        print(generator.identity())
        generator.reset()
        generator.set_waveform(
            Waveform(
                function=Function.SINE,
                load=Load.FIFTY,
                frequency_hz=FREQUENCY_HZ,
                amplitude=AMPLITUDE_VPP,
            )
        )
        print(generator.waveform())

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
