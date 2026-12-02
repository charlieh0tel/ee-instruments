"""Keithley 2015 THD multimeter: a SCPI DMM with a distortion analyzer.

  keithley_2015 [RESOURCE]

Measures SINAD continuously, above an 8 kHz high cutoff, printing it and the
fundamental's frequency.  Commands are from the user's manual, 2015-900-01.
"""

import sys
from enum import StrEnum

import pyvisa

from ee_instruments.dmm import REL_TOLERANCE, Dmm
from ee_instruments.scpi import Numeric, Setting, same_boolean, same_keyword

# The resource's timeout covers a distortion reading.
TIMEOUT_S = 10.0
# The SINAD loop's high cutoff.
HIGH_CUTOFF_HZ = 8000.0


class Distortion(StrEnum):
    """A distortion measurement, as SCPI names it."""

    THD = "THD"
    THD_N = "THDN"
    SINAD = "SINAD"


class DistortionUnit(StrEnum):
    DB = "DB"
    PERCENT = "PERCent"


class Fundamental(StrEnum):
    """How the fundamental's frequency is found, when not set."""

    # Acquired once, when configured.
    ACQUIRE = "ACQUIRE"
    # Acquired before every reading: slower, but follows the signal.
    AUTO = "AUTO"


class Keithley2015(Dmm):
    TIMEOUT_S = TIMEOUT_S

    def distortion_settings(
        self,
        kind: Distortion,
        unit: DistortionUnit = DistortionUnit.DB,
        fundamental: float | Fundamental = Fundamental.ACQUIRE,
        shaping: str = "NONE",
        low_cutoff_hz: float | None = None,
        high_cutoff_hz: float | None = None,
    ) -> list[Setting]:
        """Distortion of the given kind and unit, auto ranged, with a shaping
        filter and optional band-pass cutoffs (None turns one off).  The
        fundamental is a frequency in Hz, or how to find it (acquired once
        by configure_distortion(), or before every reading)."""
        rounded = Numeric(rel_tol=REL_TOLERANCE)
        settings = [
            Setting(
                "function",
                ":SENS:FUNC 'DISTortion'",
                ":SENS:FUNC?",
                "DISTortion",
                same_keyword,
            ),
            Setting.scpi("type", ":SENS:DIST:TYPE", kind.value, same_keyword),
            # SINAD forces dB, so the unit follows the type.
            Setting.scpi("unit", ":UNIT:DIST", unit.value, same_keyword),
            Setting.scpi("shaping filter", ":SENS:DIST:SFIL", shaping, same_keyword),
            Setting.scpi("auto range", ":SENS:DIST:RANG:AUTO", "ON", same_boolean),
        ]
        auto = "ON" if fundamental is Fundamental.AUTO else "OFF"
        settings.append(
            Setting.scpi("auto frequency", ":SENS:DIST:FREQ:AUTO", auto, same_boolean)
        )
        if not isinstance(fundamental, Fundamental):
            settings.append(
                Setting.scpi("frequency", ":SENS:DIST:FREQ", fundamental, rounded)
            )
        for name, header, cutoff in (
            ("low cutoff", ":SENS:DIST:LCO", low_cutoff_hz),
            ("high cutoff", ":SENS:DIST:HCO", high_cutoff_hz),
        ):
            if cutoff is not None:
                settings.append(Setting.scpi(name, header, cutoff, rounded))
            state = "OFF" if cutoff is None else "ON"
            settings.append(
                Setting.scpi(f"{name} state", f"{header}:STAT", state, same_boolean)
            )
        return settings

    def configure_distortion(
        self,
        kind: Distortion,
        unit: DistortionUnit = DistortionUnit.DB,
        fundamental: float | Fundamental = Fundamental.ACQUIRE,
        shaping: str = "NONE",
        low_cutoff_hz: float | None = None,
        high_cutoff_hz: float | None = None,
    ) -> None:
        settings = self.distortion_settings(
            kind, unit, fundamental, shaping, low_cutoff_hz, high_cutoff_hz
        )
        self.set_and_verify(settings)
        if fundamental is Fundamental.ACQUIRE:
            self.write(":SENS:DIST:FREQ:ACQ")
            self.wait()

    def fundamental_hz(self) -> float:
        """The fundamental's frequency the distortion is measured against."""
        return float(self.query(":SENS:DIST:FREQ?"))


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    rm = pyvisa.ResourceManager("@py")

    resource_name = argv[1] if len(argv) >= 2 else "TCPIP::e5810a::gpib0,22::INSTR"

    with Keithley2015(rm, resource_name) as meter:
        print(meter.identity())
        meter.reset()
        meter.configure_distortion(Distortion.SINAD, high_cutoff_hz=HIGH_CUTOFF_HZ)
        while True:
            sinad_db = meter.read_value()
            print(f"SINAD={sinad_db:10.3f} dB, f={meter.fundamental_hz():10.3f} Hz")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
