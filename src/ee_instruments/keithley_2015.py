"""Keithley 2015 THD multimeter: a SCPI DMM with a distortion analyzer.

Commands are from the user's manual, 2015-900-01.

With a trigger count above 1, FETCh? returned the last trigger's samples
only; the manual calls its answer "the latest reading".  READ? with a sample
count above 1, repeated, worked, though the manual warns of error -225 while
the buffer holds readings.
A `*TRG` sent while the samples of the one before are still being taken is
ignored (error -211), and the meter goes on waiting for it.

The command has the multimeters' verbs (multimeter_cli) and its own:

    keithley_2015 ... distortion KIND [--unit db|percent]
        [--fundamental HZ|acquire|auto] [--shaping FILTER]
        [--low-cutoff HZ] [--high-cutoff HZ] [--highest-harmonic N]
    keithley_2015 ... fundamental [HZ|acquire|auto]

`distortion` selects the distortion function, auto ranged, of KIND (`thd`,
`thd_n` or `sinad`) in `--unit` (by default dB), through the `--shaping`
filter (by default none) and the band-pass cutoffs given; a cutoff left
out is turned off.  `--fundamental` is the fundamental's frequency, or how
the meter finds it: `acquire`, measured once now (the default; the signal
must be there, and it takes a reading first, to range the meter), or
`auto`, before every reading.  `--highest-harmonic` is
the last one a THD takes in; left out, it stays as the meter has it.
Every setting is checked before the meter is opened.  `read` then takes
the readings.

`fundamental` sets the fundamental alone, as `--fundamental` does, a
frequency checked before the meter is opened.  With nothing, it prints
the frequency in use, in Hz: the one set, or the last acquired.

`status`, in the distortion function, prints its settings as the meter
has them: the kind, the unit, the range and whether it is auto ranged,
the fundamental's frequency and whether it is acquired before every
reading, the highest harmonic, the shaping filter and each cutoff, or
off; then autozero, the input terminals and the triggering, as in any
function.

# Testing

.. include:: ../../docs/testing/keithley_2015.md
   :start-line: 2
"""

import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar

from ee_instruments import cli, common_cli, multimeter_cli
from ee_instruments.dmm import FUNCTION, Dmm, Function, Terminals, TriggerSource
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INT,
    Parameter,
    PresetInstrument,
    keyword,
    same_boolean,
    same_keyword,
)
from ee_instruments.units import SI_EPILOG, arguments, check_range, si_number

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "keithley_2015"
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


# Each by its name on the command line.
KINDS = cli.choices(Distortion)
UNITS = cli.choices(DistortionUnit)
SHAPINGS = cli.choices(Shaping)
FUNDAMENTALS = cli.choices(Fundamental)

# The distortion function, as FUNCTION's header takes and answers it; it
# is not a Function.
DISTORTION_FUNCTION = "DISTortion"
DISTORTION_TYPE = Parameter(header=":SENS:DIST:TYPE", codec=keyword(Distortion))
DISTORTION_UNIT = Parameter(header=":UNIT:DIST", codec=keyword(DistortionUnit))
SHAPING = Parameter(header=":SENS:DIST:SFIL", codec=keyword(Shaping))
# The highest harmonic a THD takes in.
HIGHEST_HARMONIC = Parameter(header=":SENS:DIST:HARM", codec=INT)
DISTORTION_RANGE_V = Parameter(header=":SENS:DIST:RANG", codec=FLOAT)
DISTORTION_AUTO_RANGE = Parameter(header=":SENS:DIST:RANG:AUTO", codec=BOOL)
# The fundamental's frequency, and whether it is acquired before every
# reading.
FUNDAMENTAL_HZ = Parameter(header=":SENS:DIST:FREQ", codec=FLOAT)
FUNDAMENTAL_AUTO = Parameter(header=":SENS:DIST:FREQ:AUTO", codec=BOOL)
# Measures the fundamental's frequency once, for the readings after.
ACQUIRE_FUNDAMENTAL = ":SENS:DIST:FREQ:ACQ"
# Set before an acquisition, which leaves the frequency as it was, and queues
# no error, if it finds no signal: a frequency no signal is likely to have.
NOT_ACQUIRED_HZ = 12345.0
# The band-pass filter's cutoffs, and whether each is in use.
LOW_CUTOFF_HZ = Parameter(header=":SENS:DIST:LCO", codec=FLOAT)
LOW_CUTOFF_ON = Parameter(header=":SENS:DIST:LCO:STAT", codec=BOOL)
HIGH_CUTOFF_HZ = Parameter(header=":SENS:DIST:HCO", codec=FLOAT)
HIGH_CUTOFF_ON = Parameter(header=":SENS:DIST:HCO:STAT", codec=BOOL)


@dataclass(frozen=True, kw_only=True)
class DistortionState:
    """The distortion function's settings as the meter has them.  The
    fundamental is the one in use, the last acquired unless set; a cutoff
    is None when it is off."""

    kind: Distortion
    unit: DistortionUnit
    range_v: float
    auto_range: bool
    fundamental_hz: float
    fundamental_auto: bool
    highest_harmonic: int
    shaping: Shaping
    low_cutoff_hz: float | None
    high_cutoff_hz: float | None


class NoFundamental(RuntimeError):
    """An acquisition found no fundamental."""


class Keithley2015(Dmm, PresetInstrument):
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
        for name, value, limits in (
            ("NPLC", nplc, self.NPLC_LIMITS),
            ("aperture", aperture_s, self.APERTURE_LIMITS_S),
        ):
            if value is not None:
                check_range(name, value, limits)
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

    def fundamental_commands(self, fundamental: float | Fundamental) -> list[str]:
        """The fundamental at a frequency in Hz, or found as given: before
        every reading, or once, which is here left to set_fundamental().
        Raises ValueError for a frequency outside FUNDAMENTAL_LIMITS_HZ."""
        if isinstance(fundamental, Fundamental):
            return [FUNDAMENTAL_AUTO.command(fundamental is Fundamental.AUTO)]
        check_range("fundamental", fundamental, FUNDAMENTAL_LIMITS_HZ)
        return [
            FUNDAMENTAL_AUTO.command(False),
            FUNDAMENTAL_HZ.command(fundamental),
        ]

    def _acquire(self, fundamental: float | Fundamental) -> None:
        """Acquire the fundamental if it is to be acquired once, after a
        reading: the acquisition is on the range the meter has, and only a
        reading auto ranges it."""
        if fundamental is not Fundamental.ACQUIRE:
            return
        self.configure_trigger()
        self.read_value()
        self.set(FUNDAMENTAL_HZ.command(NOT_ACQUIRED_HZ))
        self.set(ACQUIRE_FUNDAMENTAL)
        # A signal too small for the range gives the least frequency.
        if self.fundamental_hz() in (NOT_ACQUIRED_HZ, FUNDAMENTAL_LIMITS_HZ[0]):
            raise NoFundamental(
                f"{self.resource_name}: no fundamental found; if there is a"
                " signal, set its frequency"
            )

    def set_fundamental(self, fundamental: float | Fundamental) -> None:
        """Set what fundamental_commands() gives, then acquire the
        fundamental if it is to be acquired once, which takes a reading and
        leaves the triggering at configure_trigger()'s defaults.  Raises
        ScpiError if the meter queues an error, NoFundamental if it finds
        none, and ValueError for an acquisition in another function."""
        if fundamental is Fundamental.ACQUIRE and not self.distortion_selected():
            raise ValueError(
                f"{self.resource_name}: the fundamental is acquired in the"
                " distortion function only"
            )
        self.set(*self.fundamental_commands(fundamental))
        self._acquire(fundamental)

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
        the meter has it (2 after a reset).

        Raises ValueError, before anything is sent, for a fundamental,
        cutoff or harmonic outside the meter's limits; for SINAD in
        percent: it is in dB only; for a highest harmonic with a kind other
        than THD, and for a low cutoff not below the high one: the meter
        answers each with -221, "Settings conflict"."""
        if kind is Distortion.SINAD and unit is not DistortionUnit.DB:
            raise ValueError(f"{kind} is in {DistortionUnit.DB} only.")
        if highest_harmonic is not None and kind is not Distortion.THD:
            raise ValueError(f"{kind} has no highest harmonic: {Distortion.THD} only.")
        if (
            low_cutoff_hz is not None
            and high_cutoff_hz is not None
            and not low_cutoff_hz < high_cutoff_hz
        ):
            raise ValueError(
                f"low cutoff {low_cutoff_hz} Hz not below the high cutoff,"
                f" {high_cutoff_hz} Hz"
            )
        for name, value, limits in (
            ("low cutoff", low_cutoff_hz, CUTOFF_LIMITS_HZ),
            ("high cutoff", high_cutoff_hz, CUTOFF_LIMITS_HZ),
            ("highest harmonic", highest_harmonic, HARMONIC_LIMITS),
        ):
            if value is not None:
                check_range(name, value, limits)
        fundamental_commands = self.fundamental_commands(fundamental)
        commands = [
            f"{FUNCTION.header} '{DISTORTION_FUNCTION}'",
            DISTORTION_TYPE.command(kind),
            DISTORTION_UNIT.command(unit),
            SHAPING.command(shaping),
            DISTORTION_AUTO_RANGE.command(True),
            *fundamental_commands,
        ]
        if highest_harmonic is not None:
            commands.append(HIGHEST_HARMONIC.command(highest_harmonic))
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
        fundamental if it is to be acquired once, as set_fundamental()
        does.  Raises ScpiError if the meter queues an error, and
        NoFundamental if it finds none."""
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
        self._acquire(fundamental)

    def fundamental_hz(self) -> float:
        """The fundamental's frequency the distortion is measured against."""
        return self.get(FUNDAMENTAL_HZ)

    def distortion_selected(self) -> bool:
        """Whether the function is distortion, which function() raises
        for."""
        return same_keyword(DISTORTION_FUNCTION, self.query(FUNCTION.query()))

    def distortion_state(self) -> DistortionState:
        return DistortionState(
            kind=self.get(DISTORTION_TYPE),
            unit=self.get(DISTORTION_UNIT),
            range_v=self.get(DISTORTION_RANGE_V),
            auto_range=self.get(DISTORTION_AUTO_RANGE),
            fundamental_hz=self.fundamental_hz(),
            fundamental_auto=self.get(FUNDAMENTAL_AUTO),
            highest_harmonic=self.get(HIGHEST_HARMONIC),
            shaping=self.get(SHAPING),
            low_cutoff_hz=(
                self.get(LOW_CUTOFF_HZ) if self.get(LOW_CUTOFF_ON) else None
            ),
            high_cutoff_hz=(
                self.get(HIGH_CUTOFF_HZ) if self.get(HIGH_CUTOFF_ON) else None
            ),
        )


def _meter(args: argparse.Namespace) -> Keithley2015:
    """The meter the command names, not opened."""
    return Keithley2015.at(cli.resource(args.resource, args, section=CONFIG_SECTION))


def _on_meter(args: argparse.Namespace) -> None:
    """Open the meter and do the verb's `act` with it."""
    with _meter(args) as meter:
        args.act(meter, args)


def fundamental_argument(text: str) -> float | Fundamental:
    """A fundamental as the command line gives it: one of FUNDAMENTALS, or
    a frequency in Hz."""
    if text in FUNDAMENTALS:
        return FUNDAMENTALS[text]
    return si_number(text)


def _distortion(args: argparse.Namespace) -> None:
    """Check the settings, then open the meter and set them."""
    meter = _meter(args)

    def with_settings(method: Callable[..., object]) -> None:
        method(
            KINDS[args.kind],
            unit=UNITS[args.unit],
            fundamental=args.fundamental,
            shaping=SHAPINGS[args.shaping],
            low_cutoff_hz=args.low_cutoff,
            high_cutoff_hz=args.high_cutoff,
            highest_harmonic=args.highest_harmonic,
        )

    with_settings(meter.distortion_commands)
    with meter:
        with_settings(meter.configure_distortion)


def _fundamental(args: argparse.Namespace) -> None:
    """Print the fundamental's frequency; or check the one given, then
    open the meter and set it."""
    meter = _meter(args)
    if args.fundamental is not None:
        meter.fundamental_commands(args.fundamental)
    with meter:
        if args.fundamental is None:
            print(repr(meter.fundamental_hz()))
        else:
            meter.set_fundamental(args.fundamental)


def _cutoff(cutoff_hz: float | None) -> str:
    return "off" if cutoff_hz is None else f"{cutoff_hz:g} Hz"


def _status(meter: Keithley2015, args: argparse.Namespace) -> None:
    """The multimeters' status; in the distortion function, its settings
    in place of a Function's."""
    if not meter.distortion_selected():
        multimeter_cli.print_status(meter, args)
        return
    state = meter.distortion_state()
    print("function: distortion")
    print(f"kind: {state.kind.name.lower()}")
    print(f"unit: {state.unit.name.lower()}")
    print(f"range: {state.range_v:g} V")
    print(f"auto range: {'on' if state.auto_range else 'off'}")
    print(f"fundamental: {state.fundamental_hz!r} Hz")
    print(f"fundamental auto: {'on' if state.fundamental_auto else 'off'}")
    print(f"highest harmonic: {state.highest_harmonic}")
    print(f"shaping: {state.shaping.name.lower()}")
    print(f"low cutoff: {_cutoff(state.low_cutoff_hz)}")
    print(f"high cutoff: {_cutoff(state.high_cutoff_hz)}")
    multimeter_cli.print_common(meter)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A Keithley 2015 THD multimeter, by SCPI.", epilog=SI_EPILOG
    )
    cli.add_config_argument(parser)
    cli.add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    common_cli.add_verbs(verbs, run=_on_meter, preset_help=common_cli.PRESET_HELP)
    multimeter_cli.add_verbs(verbs, _meter, status=_status)
    verb = verbs.add_parser(
        "distortion",
        help="select the distortion function, auto ranged, and set it up",
        epilog=SI_EPILOG,
    )
    verb.add_argument("kind", choices=KINDS)
    verb.add_argument("--unit", choices=UNITS, default="db")
    verb.add_argument(
        "--fundamental",
        type=fundamental_argument,
        default="acquire",
        metavar="HZ|acquire|auto",
        help="its frequency, or how it is found: measured once now, or before"
        " every reading (default: acquire)",
    )
    verb.add_argument(
        "--shaping", choices=SHAPINGS, default="none", help="filter (default: none)"
    )
    verb.add_argument("--low-cutoff", type=si_number, metavar="HZ", help="default: off")
    verb.add_argument(
        "--high-cutoff", type=si_number, metavar="HZ", help="default: off"
    )
    verb.add_argument(
        "--highest-harmonic",
        type=int,
        metavar="N",
        help="the last a THD takes in (default: as the meter has it)",
    )
    verb.set_defaults(run=_distortion)
    verb = verbs.add_parser(
        "fundamental",
        help="set distortion's fundamental, or print its frequency, in Hz",
        epilog=SI_EPILOG,
    )
    verb.add_argument(
        "fundamental",
        nargs="?",
        type=fundamental_argument,
        metavar="HZ|acquire|auto",
        help="its frequency, or how it is found: measured once now, or before"
        " every reading (default: print the frequency in use)",
    )
    verb.set_defaults(run=_fundamental)
    args = parser.parse_args(arguments(argv))
    args.run(args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
