"""HP 34401A digital multimeter, and the Keysight 34461A, which answers the
34401A's SCPI commands the same way.

Commands are from the 34401A user's guide, 34401-90004; the 34461A's are in
the Truevolt operating and service guide, 34460-90901, and its differences
from the 34401A in application note 5991-2367EN.

`SYST:ERR?` sent after `INIT`, the trigger source immediate, is answered
only when the readings are done, so `initiate()` checks the counts before
sending and asks for no error after.

A 34401A stores up to 512 readings after INITiate; with more configured (the
trigger count times the sample count) INITiate is a memory error (user's
guide, "Triggering Commands").  READ? has no such limit.

A 34461A's reading memory is 10,000 readings; with more configured it queues
no error and drops the oldest, so `initiate()` refuses them too.

The command has the multimeters' verbs (multimeter_cli) and its own:

    hp_34401a ... statistics [on|off]
    hp_34401a ... high-impedance on|off

`statistics on` turns the min-max math function on, which clears it, and
`off` turns the math off.  With neither, it prints the minimum, maximum,
mean and count of the readings since it was turned on, and refuses if it
is off.  With an overload among them the maximum (or minimum) and the mean
are `none`.  The meter turns it off at a change of function.  `status` also
prints whether it is on.

`high-impedance on` makes DC volts' input resistance above 10 Gohm on the
100 mV, 1 V and 10 V ranges; `off`, 10 Mohm on every range, as after a
reset.  `on` reads DC volts' range first and is refused, nothing sent, at
a fixed range above 10 V, where the input is 10 Mohm either way.  `status`
prints the setting.

# Testing

.. include:: ../../docs/testing/hp_34401a.md
   :start-line: 2
"""

import argparse
import sys
from dataclasses import dataclass
from typing import ClassVar

from ee_instruments import cli, common_cli, multimeter_cli
from ee_instruments.dmm import SAMPLE_COUNT, TRIGGER_COUNT, Dmm, Function
from ee_instruments.idn import parse_idn
from ee_instruments.scpi import BOOL, Parameter, PresetInstrument, reading, same_keyword
from ee_instruments.units import SI_EPILOG, arguments

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_34401a"

# DC volts' input resistance: >10 Gohm on the 100 mV, 1 V and 10 V ranges
# when on, 10 Mohm on every range when off.
HIGH_IMPEDANCE = Parameter(header=":INP:IMP:AUTO", codec=BOOL)
# The highest DC volts range with the >10 Gohm input.
HIGH_IMPEDANCE_MAX_RANGE_V = 10.0
# The readings each model stores after INITiate, by the model in its
# identity.
STORED_READINGS = {"34401A": 512, "34461A": 10000}
# The model that lacks SYSTem:PRESet, as its identity gives it.
NO_PRESET = "34401A"
# The math function, on or off.
MATH = Parameter(header=":CALC:STAT", codec=BOOL)
# Which math function, and the min-max one, as it is sent and answered.
MATH_FUNCTION = ":CALC:FUNC"
MIN_MAX = "AVERage"


@dataclass(frozen=True)
class Statistics:
    """The readings since start_statistics(), in the function's units.  An
    overload among them is None as the minimum or maximum, and then so is
    the mean."""

    minimum: float | None
    maximum: float | None
    mean: float | None
    count: int


class HP34401A(Dmm, PresetInstrument):
    MAX_TRIGGER_COUNT = 50000
    MAX_SAMPLE_COUNT = 50000
    MAX_TRIGGER_DELAY_S = 3600.0
    # The integration times it takes, in power-line cycles.
    NPLC_CHOICES: ClassVar[tuple[float, ...]] = (0.02, 0.2, 1.0, 10.0, 100.0)
    # The apertures (gate times) it takes, in seconds.
    APERTURE_CHOICES_S: ClassVar[tuple[float, ...]] = (0.01, 0.1, 1.0)
    NPLC_FUNCTIONS = frozenset(
        {
            Function.DC_VOLTS,
            Function.DC_CURRENT,
            Function.RESISTANCE,
            Function.FOUR_WIRE_RESISTANCE,
        }
    )

    def function_commands(
        self,
        function: Function,
        *,
        range_: float | None = None,
        nplc: float | None = None,
        aperture_s: float | None = None,
    ) -> list[str]:
        """As Dmm's; raises ValueError for an integration time or aperture it
        lacks."""
        if nplc is not None and nplc not in self.NPLC_CHOICES:
            raise ValueError(f"NPLC {nplc} not one of {self.NPLC_CHOICES}.")
        if aperture_s is not None and aperture_s not in self.APERTURE_CHOICES_S:
            raise ValueError(
                f"Aperture {aperture_s} s not one of {self.APERTURE_CHOICES_S}."
            )
        return super().function_commands(
            function, range_=range_, nplc=nplc, aperture_s=aperture_s
        )

    def initiate(self) -> None:
        """As Dmm's.  Reads the model and the trigger and sample counts
        first, and raises ValueError, with INITiate not sent, for more
        readings than the model stores: a 34401A would queue +531,
        "Insufficient memory", take none, and answer FETCh? with nothing; a
        34461A would drop the oldest with no error."""
        model = parse_idn(self.identity()).model
        if (stored := STORED_READINGS.get(model)) is not None:
            configured = self.get(TRIGGER_COUNT) * self.get(SAMPLE_COUNT)
            if configured > stored:
                raise ValueError(
                    f"{configured} readings configured: a {model} stores {stored}"
                    " after INITiate; use read_values()"
                )
        super().initiate()

    def preset(self) -> None:
        """As PresetInstrument's: *RST's settings, but the histogram and
        statistics on (34460-90901).  Raises ValueError, nothing sent, for a
        34401A, which has none."""
        if parse_idn(self.identity()).model == NO_PRESET:
            raise ValueError(f"a {NO_PRESET} has no SYSTem:PRESet; use reset()")
        super().preset()

    def set_high_impedance(self, on: bool) -> None:
        """DC volts' input resistance: above 10 Gohm on the ranges up to
        HIGH_IMPEDANCE_MAX_RANGE_V when on, 10 Mohm on every range when
        off.  Turning it on reads DC volts' range first, and raises
        ValueError, nothing sent, at a fixed range above that: the input
        is 10 Mohm there either way."""
        if on and not self.auto_range(Function.DC_VOLTS):
            range_v = self.range_(Function.DC_VOLTS)
            if range_v > HIGH_IMPEDANCE_MAX_RANGE_V:
                raise ValueError(
                    f"DC volts is on its {range_v:g} V range, 10 Mohm either"
                    f" way: high impedance is for auto range and the ranges"
                    f" up to {HIGH_IMPEDANCE_MAX_RANGE_V:g} V"
                )
        self.set(HIGH_IMPEDANCE.command(on))

    def high_impedance(self) -> bool:
        return self.get(HIGH_IMPEDANCE)

    def start_statistics(self) -> None:
        """The min-max math function, on; turning it on clears it.  It is the
        one math function, and a change of function turns it off."""
        self.set(f"{MATH_FUNCTION} {MIN_MAX}", MATH.command(True))

    def stop_statistics(self) -> None:
        """The math function, off."""
        self.set(MATH.command(False))

    def statistics_on(self) -> bool:
        """Whether the math function is on and is min-max."""
        return self.get(MATH) and same_keyword(MIN_MAX, self.query(f"{MATH_FUNCTION}?"))

    def statistics(self) -> Statistics:
        minimum, maximum, mean = (
            reading(float(self.query(f":CALC:AVER:{node}?")))
            for node in ("MIN", "MAX", "AVER")
        )
        return Statistics(
            minimum=minimum,
            maximum=maximum,
            mean=None if minimum is None or maximum is None else mean,
            # In scientific form on a 34461A: +1.09846000E+05.
            count=int(float(self.query(":CALC:AVER:COUN?"))),
        )


def _meter(args: argparse.Namespace) -> HP34401A:
    """The meter the command names, not opened."""
    return HP34401A.at(cli.resource(args.resource, args, section=CONFIG_SECTION))


def _on_meter(args: argparse.Namespace) -> None:
    """Open the meter and do the verb's `act` with it."""
    with _meter(args) as meter:
        args.act(meter, args)


def _statistics(meter: HP34401A, args: argparse.Namespace) -> None:
    if args.state is not None:
        if cli.ON_OFF[args.state]:
            meter.start_statistics()
        else:
            meter.stop_statistics()
        return
    if not meter.statistics_on():
        raise ValueError("statistics are off: `statistics on` starts them")
    statistics = meter.statistics()
    print(f"minimum: {multimeter_cli.shown(statistics.minimum)}")
    print(f"maximum: {multimeter_cli.shown(statistics.maximum)}")
    print(f"mean: {multimeter_cli.shown(statistics.mean)}")
    print(f"count: {statistics.count}")


def _high_impedance(meter: HP34401A, args: argparse.Namespace) -> None:
    meter.set_high_impedance(cli.ON_OFF[args.state])


def _status(meter: HP34401A, args: argparse.Namespace) -> None:
    """The multimeters' status, then the model's own settings."""
    multimeter_cli.print_status(meter, args)
    print(f"high impedance: {'on' if meter.high_impedance() else 'off'}")
    print(f"statistics: {'on' if meter.statistics_on() else 'off'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An HP 34401A or Keysight 34461A multimeter, by SCPI.",
        epilog=SI_EPILOG,
    )
    cli.add_config_argument(parser)
    cli.add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    common_cli.add_verbs(
        verbs,
        run=_on_meter,
        preset_help=f"{common_cli.PRESET_HELP}; a 34461A alone",
    )
    multimeter_cli.add_verbs(verbs, _meter, status=_status)
    verb = verbs.add_parser(
        "statistics",
        help="start (on) or stop (off) the minimum, maximum, mean and count of"
        " the readings, or print them",
    )
    verb.add_argument("state", nargs="?", choices=cli.ON_OFF)
    verb.set_defaults(run=_on_meter, act=_statistics)
    verb = verbs.add_parser(
        "high-impedance",
        help="DC volts' input resistance: above 10 Gohm up to the 10 V range"
        " (on), or 10 Mohm on every range (off)",
    )
    verb.add_argument("state", choices=cli.ON_OFF)
    verb.set_defaults(run=_on_meter, act=_high_impedance)
    args = parser.parse_args(arguments(argv))
    args.run(args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
