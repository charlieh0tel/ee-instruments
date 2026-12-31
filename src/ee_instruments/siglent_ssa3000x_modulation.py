"""Analog modulation analysis by a Siglent SSA3000X Plus, an option
(SSA3000XP-AMA), by SCPI: the settings of its modulation analyzer mode for AM
and FM, one measurement, and the markers.

    siglent_ssa3000x ... mode modulation
    siglent_ssa3000x ... modulation-measure am|fm --center HZ [--attenuation DB]
                                            [--average N] [--timeout S]
    siglent_ssa3000x ... modulation-marker X [--trace N]
    siglent_ssa3000x ... modulation-status

**No command reads the depth, the deviation, the rate, the SINAD or the
distortion**: the programming guide's one query for a result,
`:READ:DDEMod?`, is of digital modulation (p. 143), and it has none for a
trace either.  They are read on the screen.  What can be read is a marker.

The verbs are of the siglent_ssa3000x command, and `SiglentModulation` is the
mode's driver.  It opens only with the option listed, as `AM`, and in the
mode, which only `mode modulation` or the front panel chooses
(ee_instruments.siglent_ssa3000x_base, "Modes"); the analyzer stays in it
until `mode spectrum`.

Commands are from chapter 7 of the programming guide, PG0703P_E02B (pp. 128
to 144).  The user manual is UG0703P_E02E, 5.3.2, and the data sheet
DS0703P_E04H, p. 13.

# Measuring

`set_demodulation()` selects AM or FM (`:ADEMod:STYLe`, p. 139), the carrier's
frequency (`:FREQuency:CENTer`, p. 128), from 2 MHz (data sheet), the
attenuation, coupled or set (p. 129), and the averaging, off unless a count
is given (p. 142); with one it starts the average anew
(`:CALCulate:RESTart`).  The carrier is to be -30 to 20 dBm (data sheet).

`take_measurement()` turns continuous sweep off, starts one
(`:INITiate:IMMediate`, p. 132) and waits for it
(ee_instruments.siglent_ssa3000x_base, "Errors and waiting").
`modulation-measure` takes as many as it averages, and leaves the last on the
screen.

The filters have no command: the intermediate frequency bandwidth (IFBW,
1.2 MHz to 60 kHz) and the low-pass filter after the demodulator (EqLPF) are
set at the front panel, under Meas Setup.  The bandwidth should be over twice
the rate for AM, and over twice the deviation and the rate together for FM
(user manual, 5.3.2.1, p. 92).  The equivalent bandwidth (`:BWIDth?`, p. 131)
and the span (p. 129) are only read.

# Markers

`read_marker()` puts marker 1 of a trace at an X and reads it (pp. 136 and
137).  After a preset trace 1 is against time and trace 2 the spectrum (user
manual, table 8-6, p. 150); the units are the trace's, which the guide does
not say and the screen shows, so the numbers are printed without.

# Left out

Digital modulation; PM, which the user manual has and the guide has no
keyword for; the trigger, left as it is; the traces' data and format.
"""

import argparse
from dataclasses import dataclass
from enum import StrEnum

from ee_instruments.scpi import BOOL, FLOAT, INT, Parameter, keyword, on_off
from ee_instruments.siglent_ssa3000x_base import (
    ATTENUATION_AUTO,
    ATTENUATION_DB,
    CENTER_HZ,
    CONTINUOUS,
    AnalyzerMode,
    SiglentAnalyzer,
    coupled,
    coupling,
    member_name,
    on_or_off,
)
from ee_instruments.units import check_range, si_number


class Modulation(StrEnum):
    """An analog modulation, as SCPI names it (guide, p. 140)."""

    AM = "AM"
    FM = "FM"


# The traces there can be (guide, p. 133).
TRACES = (1, 2, 3, 4)
# Data sheet, p. 13.
MIN_CARRIER_HZ = 2e6
# Guide, p. 142.
AVERAGE_RANGE = (1, 1000)

# 7.7, pp. 139 to 142.
MODULATION = Parameter(header=":ADEMod:STYLe", codec=keyword(Modulation))
AVERAGE_ON = Parameter(header=":AVERage", codec=BOOL)
AVERAGE_COUNT = Parameter(header=":AVERage:COUNt", codec=INT)
RESTART = ":CALCulate:RESTart"
# 7.1 and 7.3, pp. 129 and 131.
SPAN = ":FREQuency:SPAN?"
EQUIVALENT_BANDWIDTH = ":BWIDth?"


@dataclass(frozen=True, kw_only=True)
class Demodulation:
    """What to measure."""

    modulation: Modulation
    # The carrier's.
    center_hz: float
    # None couples it.
    attenuation_dB: int | None = None
    # The measurements to average; None turns averaging off.
    average_count: int | None = None


@dataclass(frozen=True, kw_only=True)
class DemodulationState:
    """The settings as the analyzer has them."""

    modulation: Modulation
    center_hz: float
    span_hz: float
    equivalent_bandwidth_hz: float
    attenuation_dB: float
    attenuation_auto: bool
    averaging: bool
    average_count: int
    continuous: bool


@dataclass(frozen=True, kw_only=True)
class TraceMarker:
    """A marker's place on a trace, in the trace's own units."""

    x: float
    y: float


class SiglentModulation(SiglentAnalyzer):
    """An SSA3000X Plus in its modulation analyzer mode, for AM and FM."""

    MODE = AnalyzerMode.MODULATION

    def check_demodulation(self, wanted: Demodulation) -> None:
        """Raises ValueError for a carrier, an attenuation or a count the
        model has not."""
        carriers = (MIN_CARRIER_HZ, self.FREQUENCY_RANGE_HZ[1])
        check_range("center", wanted.center_hz, carriers, unit="Hz")
        if wanted.attenuation_dB is not None:
            steps = self.ATTENUATIONS_DB
            check_range(
                "attenuation", wanted.attenuation_dB, (steps[0], steps[-1]), unit="dB"
            )
        if wanted.average_count is not None:
            check_range("average count", wanted.average_count, AVERAGE_RANGE)

    def set_demodulation(self, wanted: Demodulation) -> None:
        """Raises ValueError as `check_demodulation()` does, before anything
        is set."""
        self.check_demodulation(wanted)
        self.set(
            MODULATION.command(wanted.modulation),
            CENTER_HZ.command(wanted.center_hz),
            *coupled(ATTENUATION_DB, ATTENUATION_AUTO, wanted.attenuation_dB),
        )
        if wanted.average_count is None:
            self.set(AVERAGE_ON.command(False))
        else:
            self.set(
                AVERAGE_COUNT.command(wanted.average_count),
                AVERAGE_ON.command(True),
                RESTART,
            )

    def take_measurement(self, *, timeout_s: float | None = None) -> None:
        """Take one measurement and wait for it, TIMEOUT_S by default; the
        analyzer is left in single sweep.  After a TimeoutError, as when
        its trigger never comes, the device is cleared.  Raises ScpiError if
        the event status register shows an error."""
        self.write(CONTINUOUS.command(False))
        self._initiate(timeout_s=self.TIMEOUT_S if timeout_s is None else timeout_s)

    def demodulation(self) -> DemodulationState:
        """The settings, read back."""
        return DemodulationState(
            modulation=self.get(MODULATION),
            center_hz=self.get(CENTER_HZ),
            span_hz=self._result(SPAN),
            equivalent_bandwidth_hz=self._result(EQUIVALENT_BANDWIDTH),
            attenuation_dB=self.get(ATTENUATION_DB),
            attenuation_auto=self.get(ATTENUATION_AUTO),
            averaging=self.get(AVERAGE_ON),
            average_count=self.get(AVERAGE_COUNT),
            continuous=self.get(CONTINUOUS),
        )

    def read_marker(self, *, trace: int, x: float) -> TraceMarker:
        """Marker 1 of a trace, as a normal marker, at an X of the trace.
        The X read is the one the analyzer has put it at.  As a marker of
        the spectrum analyzer's is refused the place it has, that is not
        sent.  Raises ValueError for a trace not in TRACES."""
        if trace not in TRACES:
            raise ValueError(f"no trace {trace}: not one of {TRACES}")
        marker = f":TRACe{trace}:MARKer1"
        place = Parameter(header=f"{marker}:X", codec=FLOAT)
        self.set(f"{marker}:ENABle {on_off(True)}", f"{marker}:TYPE POSition")
        if self.get(place) != x:
            self.set(place.command(x))
        return TraceMarker(x=self.get(place), y=self._result(f"{marker}:Y?"))


# modulation-measure's choices.
MODULATIONS = {member_name(modulation): modulation for modulation in Modulation}


def _wanted(args: argparse.Namespace) -> Demodulation:
    return Demodulation(
        modulation=MODULATIONS[args.modulation],
        center_hz=args.center,
        attenuation_dB=args.attenuation,
        average_count=args.average,
    )


def _check_measure(analyzer: SiglentModulation, args: argparse.Namespace) -> None:
    analyzer.check_demodulation(_wanted(args))


def _measure(analyzer: SiglentModulation, args: argparse.Namespace) -> None:
    """Set a measurement and take it, once for each to average."""
    analyzer.set_demodulation(_wanted(args))
    for _ in range(args.average or 1):
        analyzer.take_measurement(timeout_s=args.timeout)
    _status(analyzer, args)


def _marker(analyzer: SiglentModulation, args: argparse.Namespace) -> None:
    found = analyzer.read_marker(trace=args.trace, x=args.x)
    print(f"x {found.x}")
    print(f"y {found.y}")


def _status(analyzer: SiglentModulation, args: argparse.Namespace) -> None:
    state = analyzer.demodulation()
    lines = {
        "modulation": member_name(state.modulation),
        "center": f"{state.center_hz:g} Hz",
        "span": f"{state.span_hz:g} Hz",
        "equivalent bandwidth": f"{state.equivalent_bandwidth_hz:g} Hz",
        "attenuation": coupling(state.attenuation_dB, "dB", state.attenuation_auto),
        "averaging": on_or_off(state.averaging),
        "average count": str(state.average_count),
        "sweep": "continuous" if state.continuous else "single",
    }
    for name, value in lines.items():
        print(f"{name}: {value}")


def add_verbs(verbs: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """The mode's verbs, each with its `act` and its `driver`, and what it
    refuses before the analyzer is opened, `check_analyzer`."""
    verb = verbs.add_parser(
        "modulation-measure",
        help="measure AM or FM and print the settings: the depth or the deviation,"
        " the rate and the rest are on the screen alone, no command reads them",
    )
    verb.add_argument("modulation", choices=MODULATIONS)
    verb.add_argument(
        "--center", type=si_number, required=True, metavar="HZ", help="the carrier's"
    )
    verb.add_argument("--attenuation", type=int, metavar="DB", help="default: auto")
    verb.add_argument(
        "--average",
        type=int,
        metavar="N",
        help="take and average N measurements (default: one, averaging off)",
    )
    verb.add_argument(
        "--timeout",
        type=si_number,
        metavar="S",
        help="for each measurement (default: 10 s)",
    )
    verb.set_defaults(
        act=_measure, check_analyzer=_check_measure, driver=SiglentModulation
    )
    verb = verbs.add_parser(
        "modulation-marker",
        help="print a trace at an X, both in the units the screen shows",
    )
    verb.add_argument("x", type=si_number, metavar="X")
    verb.add_argument("--trace", type=int, choices=TRACES, default=TRACES[0])
    verb.set_defaults(act=_marker, driver=SiglentModulation)
    verb = verbs.add_parser(
        "modulation-status", help="print the modulation analyzer's settings read back"
    )
    verb.set_defaults(act=_status, driver=SiglentModulation)
