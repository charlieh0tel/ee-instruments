"""HP 8753A: preset, a 1 MHz to 3 GHz sweep of S11, then the stimulus as the
analyzer has it, the trace's ends and its minimum by marker.

uv run python bench/hp_8753a.py [RESOURCE]
"""

import sys

import pyvisa

from ee_instruments.hp_8753a import DEFAULT_RESOURCE, HP8753A, Search
from ee_instruments.network_analyzer import Format, Measurement, Stimulus

START_HZ = 1e6
STOP_HZ = 3e9
POINTS = 201
POWER_DBM = 0.0
IF_BANDWIDTH_HZ = 3000
# The longest to wait for the sweep.
SWEEP_WAIT_S = 30.0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    rm = pyvisa.ResourceManager("@py")
    # 16 is the address it ships with.
    resource_name = argv[1] if len(argv) >= 2 else DEFAULT_RESOURCE

    with HP8753A(rm, resource_name) as analyzer:
        print(analyzer.identity())
        analyzer.preset()
        analyzer.set_stimulus(
            Stimulus(
                start_hz=START_HZ,
                stop_hz=STOP_HZ,
                points=POINTS,
                power_dbm=POWER_DBM,
                if_bandwidth_hz=IF_BANDWIDTH_HZ,
            )
        )
        analyzer.set_measurement(Measurement.S11)
        analyzer.set_display_format(Format.LOG_MAGNITUDE)
        analyzer.sweep(wait_s=SWEEP_WAIT_S)
        print(analyzer.stimulus())
        frequencies_hz, trace = analyzer.frequencies_hz(), analyzer.data()
        for index in (0, -1):
            print(frequencies_hz[index], trace[index])
        analyzer.set_marker(1, stimulus=START_HZ)
        analyzer.search(Search.MINIMUM)
        print(analyzer.marker())

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
