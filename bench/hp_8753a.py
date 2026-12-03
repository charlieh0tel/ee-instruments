"""HP 8753A: the settings as the analyzer has them, one sweep of what is
set, the trace's ends and its minimum by marker.

Nothing is preset and no stimulus, measurement or correction is changed: a
preset loses the calibration (08753-99001, p. 11-17), and a change of
frequency range, points or sweep type turns it off (p. 5-9).  Marker 1 is
turned on and moved, and the analyzer is left sweeping or holding as it
was found.

uv run python bench/hp_8753a.py [RESOURCE]
"""

import sys

from ee_instruments.hp_8753a import DEFAULT_RESOURCE, HP8753A, Search
from ee_instruments.scpi import resource_manager

# The longest to wait for the sweep.
SWEEP_TIMEOUT_S = 30.0
# The marker moved.
MARKER = 1


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    # 16 is the address it ships with.
    resource_name = argv[1] if len(argv) >= 2 else DEFAULT_RESOURCE

    with HP8753A(resource_manager(resource_name), resource_name) as analyzer:
        print(analyzer.identity())
        state = analyzer.stimulus()
        print(state)
        print(analyzer.measurement(), analyzer.display_format())
        print(f"correction {'on' if analyzer.correction() else 'off'}")
        sweeping = analyzer.continuous()
        try:
            analyzer.take_sweep(timeout_s=SWEEP_TIMEOUT_S)
            values, trace = analyzer.stimulus_values(), analyzer.data()
            for index in (0, -1):
                print(values[index], trace[index])
            analyzer.set_marker(MARKER, stimulus=state.start)
            analyzer.search(Search.MINIMUM)
            print(analyzer.marker())
        finally:
            analyzer.set_continuous(sweeping)

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
