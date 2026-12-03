"""HP 8560E: preset, then one sweep 20 MHz wide about the 300 MHz
calibrator signal (CAL OUTPUT to INPUT 50 ohm), the sweep as the analyzer
has it, the peak, and the trace's highest and lowest points.

uv run python bench/hp_8560e.py [RESOURCE]
"""

import sys

from ee_instruments.hp_8560e import DEFAULT_RESOURCE, HP8560E
from ee_instruments.scpi import resource_manager
from ee_instruments.spectrum_analyzer import CenterSpan, Detector, Sweep

CENTER_HZ = 300e6
SPAN_HZ = 20e6
REFERENCE_LEVEL_DBM = 0.0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    resource_name = argv[1] if len(argv) >= 2 else DEFAULT_RESOURCE

    with HP8560E(resource_manager(resource_name), resource_name) as analyzer:
        print(analyzer.identity())
        print(f"serial number: {analyzer.serial_number()}")
        print(f"firmware: {analyzer.firmware_revision()}")
        analyzer.preset()
        analyzer.set_sweep(
            Sweep(
                frequency=CenterSpan(center_hz=CENTER_HZ, span_hz=SPAN_HZ),
                reference_level_dBm=REFERENCE_LEVEL_DBM,
                detector=Detector.NORMAL,
            )
        )
        print(analyzer.sweep())
        analyzer.take_sweep()
        print(analyzer.find_peak())
        trace = analyzer.trace()
        points = sorted(zip(trace.amplitudes, trace.frequencies_hz, strict=True))
        for name, (amplitude, frequency_hz) in (
            ("highest", points[-1]),
            ("lowest", points[0]),
        ):
            print(f"{name}: {amplitude:.2f} {trace.unit} at {frequency_hz:.0f} Hz")

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
