"""Keysight MSO: one acquisition, channel 1's measurements, and a screenshot
to scope.png.

  uv run python bench/keysight_mso.py [RESOURCE]
"""

import sys
import time

import pyvisa

from ee_instruments.keysight_mso import KeysightMSO, Measurement


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    rm = pyvisa.ResourceManager("@py")
    # resources = rm.list_resources()
    # print(resources)

    resource_name = argv[1] if len(argv) >= 2 else "TCPIP::a-mx4054a-10545.local::INSTR"

    with KeysightMSO(rm, resource_name) as scope:
        print("stopping")
        scope.stop()
        print("single")
        scope.single()
        time.sleep(0.25)
        print(f"DUTYCYCLE(1) = {scope.measure_channel(1, Measurement.DUTYCYCLE):.3f}")
        print(f"FREQUENCY(1) = {scope.measure_channel(1, Measurement.FREQUENCY):.3f}")
        print(f"VAMPLITUDE(1) = {scope.measure_channel(1, Measurement.VAMPLITUDE):.3f}")
        print(f"VAVERAGE(1) = {scope.measure_channel(1, Measurement.VAVERAGE):.3f}")
        print(f"VBASE(1) = {scope.measure_channel(1, Measurement.VBASE):.3f}")
        print(f"VMAX(1) = {scope.measure_channel(1, Measurement.VMAX):.3f}")
        print(f"VMIN(1) = {scope.measure_channel(1, Measurement.VMIN):.3f}")
        print(f"VPP(1) = {scope.measure_channel(1, Measurement.VPP):.3f}")
        vrms_ac = scope.measure_channel(1, Measurement.VRMS, "CYCLE", "AC")
        print(f"VRMS_AC(1) = {vrms_ac:.3f}")
        vrms_dc = scope.measure_channel(1, Measurement.VRMS, "CYCLE", "DC")
        print(f"VRMS_DC(1) = {vrms_dc:.3f}")
        print(f"VTOP(1) = {scope.measure_channel(1, Measurement.VTOP):.3f}")

        png = scope.get_png()
        path = "scope.png"
        with open(path, "wb") as f:
            f.write(png)
        print(f"wrote {path}")

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
