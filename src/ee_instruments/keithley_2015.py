"""Keithley 2015 THD multimeter: a SCPI DMM with a distortion analyzer.

Commands are from the user's manual, 2015-900-01.

Tried on a 2015 (firmware B15): terminals(), autozero, trigger delays (read
back to 1 ms), several readings by READ? and by INIT and FETCh?, bus and
external trigger sources, and each frequency and period aperture.  A range
of 3 V takes the 10 V range with no error; 2000 V is refused (-222).

configure_distortion() reads every setting back and raises on a mismatch;
the settings inherited from Dmm are not read back.

With a trigger count above 1, FETCh? returned the last trigger's samples
only; the manual calls its answer "the latest reading".  READ? with a sample
count above 1, repeated, worked, though the manual warns of error -225 while
the buffer holds readings.
A *TRG sent while the samples of the one before are still being taken is
ignored (error -211), and the meter goes on waiting for it.
"""

from enum import StrEnum
from typing import ClassVar

from ee_instruments.dmm import (
    ROUNDED,
    Dmm,
    Function,
    Terminals,
    TriggerSource,
    function_setting,
)
from ee_instruments.scpi import BOOL, Parameter, Setting, same_boolean, same_keyword

# The resource's timeout covers a distortion reading.
TIMEOUT_S = 10.0
# Off, as READ? and initiate() need.
INIT_CONTINUOUS = Parameter(header=":INIT:CONT", codec=BOOL)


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
    MAX_TRIGGER_COUNT = 9999
    MAX_SAMPLE_COUNT = 1024
    MAX_TRIGGER_DELAY_S = 999999.999
    AUTOZERO = Parameter(header=":SYST:AZER:STAT", codec=BOOL)
    # The integration times it takes, in power-line cycles: (least, most).
    NPLC_LIMITS: ClassVar[tuple[float, float]] = (0.01, 10.0)
    # The apertures (gate times) it takes, in seconds: (least, most).
    APERTURE_LIMITS_S: ClassVar[tuple[float, float]] = (0.01, 1.0)

    def function_commands(
        self,
        function: Function,
        *,
        range_: float | None = None,
        nplc: float | None = None,
        aperture_s: float | None = None,
    ) -> list[str]:
        """As Dmm's; raises ValueError for an integration time or aperture
        outside its limits."""
        for name, value, (least, most) in (
            ("NPLC", nplc, self.NPLC_LIMITS),
            ("Aperture", aperture_s, self.APERTURE_LIMITS_S),
        ):
            if value is not None and not least <= value <= most:
                raise ValueError(f"{name} {value} not from {least} to {most}.")
        return super().function_commands(
            function, range_=range_, nplc=nplc, aperture_s=aperture_s
        )

    def terminals(self) -> Terminals:
        """As Dmm's, from the INPUTS switch: 1 for the front, 0 the rear."""
        answer = self.query(":SYST:FRSW?")
        if same_boolean("1", answer):
            return Terminals.FRONT
        if same_boolean("0", answer):
            return Terminals.REAR
        raise ValueError(f"{self.resource_name}: INPUTS switch {answer!r}")

    def trigger_commands(
        self,
        *,
        source: TriggerSource = TriggerSource.IMMEDIATE,
        delay_s: float | None = None,
        count: int = 1,
        samples: int = 1,
    ) -> list[str]:
        """As Dmm's, with continuous initiation off first."""
        return [
            INIT_CONTINUOUS.command(False),
            *super().trigger_commands(
                source=source, delay_s=delay_s, count=count, samples=samples
            ),
        ]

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
        settings = [
            function_setting("DISTortion"),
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
                Setting.scpi("frequency", ":SENS:DIST:FREQ", fundamental, ROUNDED)
            )
        for name, header, cutoff in (
            ("low cutoff", ":SENS:DIST:LCO", low_cutoff_hz),
            ("high cutoff", ":SENS:DIST:HCO", high_cutoff_hz),
        ):
            if cutoff is not None:
                settings.append(Setting.scpi(name, header, cutoff, ROUNDED))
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
