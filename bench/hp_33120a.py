"""HP 33120A: a 1 kHz, 1 Vpp sine into 50 ohm, then what the generator has.

uv run python bench/hp_33120a.py [RESOURCE]
"""

import sys

import pyvisa

from ee_instruments.hp_33120a import HP33120A, Function, Load, Output

FREQUENCY_HZ = 1e3
AMPLITUDE_VPP = 1.0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    rm = pyvisa.ResourceManager("@py")
    # 10 is the address it ships with.
    resource_name = argv[1] if len(argv) >= 2 else "TCPIP::e5810a::gpib0,10::INSTR"

    with HP33120A(rm, resource_name) as generator:
        print(generator.identity())
        generator.reset()
        generator.set_output(
            Output(
                function=Function.SINE,
                load=Load.FIFTY,
                frequency_hz=FREQUENCY_HZ,
                amplitude=AMPLITUDE_VPP,
            )
        )
        print(generator.output())

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
