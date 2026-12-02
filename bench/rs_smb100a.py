"""R&S SMB100A: 15 MHz at -40 dBm, output on for 5 s.

uv run python bench/rs_smb100a.py [RESOURCE]
"""

import sys
import time

import pyvisa

from ee_instruments.rs_smb100a import RhodeSchwarzSMB100A


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    rm = pyvisa.ResourceManager("@py")
    # resources = rm.list_resources()
    # print(resources)

    resource_name = argv[1] if len(argv) >= 2 else "TCPIP::rssmb100a180609.local::INSTR"

    with RhodeSchwarzSMB100A(rm, resource_name) as siggen:
        siggen.reset()
        siggen.system_preset()
        freq_hz = 15e6
        power_dbm = -40.0
        print(f"setting siggen for {freq_hz} Hz @ {power_dbm} dBm")
        siggen.set_frequency(freq_hz)
        try:
            siggen.set_power(power_dbm)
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
