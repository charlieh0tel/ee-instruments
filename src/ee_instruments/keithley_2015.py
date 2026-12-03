"""Keithley 2015 THD multimeter: a SCPI DMM with a distortion analyzer.

Commands are from the user's manual, 2015-900-01.

Tried on a 2015 (firmware B15): terminals(), autozero, trigger delays (read
back to 1 ms), several readings by READ? and by INIT and FETCh?, bus and
external trigger sources, and each frequency and period aperture.  A range
of 3 V takes the 10 V range with no error; 2000 V is refused (-222), as is
a fundamental of 1 MHz.  configure_distortion() was tried with a set
fundamental and with one acquired before every reading, and each cutoff.
Not tried: the highest harmonic, a shaping filter other than none, and
what the meter queues when an acquisition finds no signal.

With a trigger count above 1, FETCh? returned the last trigger's samples
only; the manual calls its answer "the latest reading".  READ? with a sample
count above 1, repeated, worked, though the manual warns of error -225 while
the buffer holds readings.
A *TRG sent while the samples of the one before are still being taken is
ignored (error -211), and the meter goes on waiting for it.
"""

from enum import StrEnum
from typing import ClassVar

from ee_instruments.dmm import Dmm, Function, Terminals, TriggerSource
from ee_instruments.scpi import BOOL, FLOAT, INT, Parameter, keyword, same_boolean

# The bench's meter, behind its gateway.
DEFAULT_RESOURCE = "TCPIP::e5810a::gpib0,22::INSTR"
# The resource's timeout covers a distortion reading.
TIMEOUT_S = 10.0
# The limits, from the user's manual, "Measuring distortion": a set
# fundamental's frequency, the band-pass filter's cutoffs, and the highest
# harmonic a THD takes in; each (least, most).
FUNDAMENTAL_LIMITS_HZ = (20.0, 20e3)
CUTOFF_LIMITS_HZ = (20.0, 50e3)
HARMONIC_LIMITS = (2, 64)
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


class Shaping(StrEnum):
    """A shaping filter, as SCPI names it: none, or a weighting."""

    NONE = "NONE"
    C_MESSAGE = "C"
    CCITT = "CCITT"
    CCIR_ARM = "CCIRARM"
    A_WEIGHTING = "A"
    CCIR = "CCIR"


class Fundamental(StrEnum):
    """How the fundamental's frequency is found, when not set."""

    # Acquired once, when configured.
    ACQUIRE = "ACQUIRE"
    # Acquired before every reading: slower, but follows the signal.
    AUTO = "AUTO"


DISTORTION_TYPE = Parameter(header=":SENS:DIST:TYPE", codec=keyword(Distortion))
DISTORTION_UNIT = Parameter(header=":UNIT:DIST", codec=keyword(DistortionUnit))
SHAPING = Parameter(header=":SENS:DIST:SFIL", codec=keyword(Shaping))
# The highest harmonic a THD takes in.
HIGHEST_HARMONIC = Parameter(header=":SENS:DIST:HARM", codec=INT)
DISTORTION_AUTO_RANGE = Parameter(header=":SENS:DIST:RANG:AUTO", codec=BOOL)
# The fundamental's frequency, and whether it is acquired before every
# reading.
FUNDAMENTAL_HZ = Parameter(header=":SENS:DIST:FREQ", codec=FLOAT)
FUNDAMENTAL_AUTO = Parameter(header=":SENS:DIST:FREQ:AUTO", codec=BOOL)
# The band-pass filter's cutoffs, and whether each is in use.
LOW_CUTOFF_HZ = Parameter(header=":SENS:DIST:LCO", codec=FLOAT)
LOW_CUTOFF_ON = Parameter(header=":SENS:DIST:LCO:STAT", codec=BOOL)
HIGH_CUTOFF_HZ = Parameter(header=":SENS:DIST:HCO", codec=FLOAT)
HIGH_CUTOFF_ON = Parameter(header=":SENS:DIST:HCO:STAT", codec=BOOL)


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

    def distortion_commands(
        self,
        kind: Distortion,
        *,
        unit: DistortionUnit = DistortionUnit.DB,
        fundamental: float | Fundamental = Fundamental.ACQUIRE,
        shaping: Shaping = Shaping.NONE,
        low_cutoff_hz: float | None = None,
        high_cutoff_hz: float | None = None,
        highest_harmonic: int | None = None,
    ) -> list[str]:
        """Distortion of the given kind and unit, auto ranged, with a shaping
        filter and optional band-pass cutoffs (None turns one off).  The
        fundamental is a frequency in Hz, or how to find it (acquired once
        by configure_distortion(), or before every reading).
        `highest_harmonic` is the last one a THD takes in; None leaves it as
        the meter has it (2 after a reset), and the other kinds ignore it.

        Raises ValueError, before anything is sent, for a fundamental,
        cutoff or harmonic outside the meter's limits, and for SINAD in
        percent: it is in dB only."""
        if kind is Distortion.SINAD and unit is not DistortionUnit.DB:
            raise ValueError(f"{kind} is in {DistortionUnit.DB} only.")
        for name, value, (least, most) in (
            (
                "Fundamental",
                None if isinstance(fundamental, Fundamental) else fundamental,
                FUNDAMENTAL_LIMITS_HZ,
            ),
            ("Low cutoff", low_cutoff_hz, CUTOFF_LIMITS_HZ),
            ("High cutoff", high_cutoff_hz, CUTOFF_LIMITS_HZ),
            ("Highest harmonic", highest_harmonic, HARMONIC_LIMITS),
        ):
            if value is not None and not least <= value <= most:
                raise ValueError(f"{name} {value} not from {least} to {most}.")
        commands = [
            ":SENS:FUNC 'DISTortion'",
            DISTORTION_TYPE.command(kind),
            DISTORTION_UNIT.command(unit),
            SHAPING.command(shaping),
            DISTORTION_AUTO_RANGE.command(True),
            FUNDAMENTAL_AUTO.command(fundamental is Fundamental.AUTO),
        ]
        if highest_harmonic is not None:
            commands.append(HIGHEST_HARMONIC.command(highest_harmonic))
        if not isinstance(fundamental, Fundamental):
            commands.append(FUNDAMENTAL_HZ.command(fundamental))
        for frequency, state, cutoff in (
            (LOW_CUTOFF_HZ, LOW_CUTOFF_ON, low_cutoff_hz),
            (HIGH_CUTOFF_HZ, HIGH_CUTOFF_ON, high_cutoff_hz),
        ):
            if cutoff is not None:
                commands.append(frequency.command(cutoff))
            commands.append(state.command(cutoff is not None))
        return commands

    def configure_distortion(
        self,
        kind: Distortion,
        *,
        unit: DistortionUnit = DistortionUnit.DB,
        fundamental: float | Fundamental = Fundamental.ACQUIRE,
        shaping: Shaping = Shaping.NONE,
        low_cutoff_hz: float | None = None,
        high_cutoff_hz: float | None = None,
        highest_harmonic: int | None = None,
    ) -> None:
        """Set what distortion_commands() gives, then acquire the
        fundamental if it is to be acquired once.  Raises ScpiError if the
        meter queues an error for a setting or for the acquisition."""
        self.set(
            *self.distortion_commands(
                kind,
                unit=unit,
                fundamental=fundamental,
                shaping=shaping,
                low_cutoff_hz=low_cutoff_hz,
                high_cutoff_hz=high_cutoff_hz,
                highest_harmonic=highest_harmonic,
            )
        )
        if fundamental is Fundamental.ACQUIRE:
            self.set(":SENS:DIST:FREQ:ACQ")

    def fundamental_hz(self) -> float:
        """The fundamental's frequency the distortion is measured against."""
        return self.get(FUNDAMENTAL_HZ)
