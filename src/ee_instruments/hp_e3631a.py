"""HP/Agilent/Keysight E3631A triple output DC power supply, by SCPI.

Commands are from the user's guide, E3631-90002, chapter 4
(third_party/hp/); the ranges are its Table 4-1.

A `PowerSupply` (ee_instruments.power_supply) of three outputs, its
channels: +6 V at 5 A, and +25 V and -25 V at 1 A, the two sharing a
common.  `set_limits()` sends one APPLy command, which sets the voltage and
the current; it raises `ScpiError` if the supply queues an error, and
nothing is read back.  The -25 V output's voltage is given negative.

APPLy also selects its output, as INSTrument does: the front panel then
shows that output.  The queries here name their output and select nothing.

One switch turns all three outputs on or off, so `set_output()` and
`output()` take no channel.  Off, an output is at less than 0.6 V of the
opposite polarity (user's guide, OUTPut).  With `set_tracking(True)` the
-25 V output follows the +25 V output's voltage and each change of one is
made to the other.

Opening sends a device clear and no reset: the outputs and their limits
stay as they are.

The command, `hp_e3631a`, has the power supplies' verbs
(ee_instruments.power_supply_cli), `--channel p6v|p25v|n25v`, and `track
on|off`.

Not here: the triggered levels (`VOLTage:TRIGgered`, INITiate), the stored
states (`*SAV`, `*RCL`), the display's text and calibration.

# Testing

.. include:: ../../docs/testing/hp_e3631a.md
   :start-line: 2
"""

import argparse
import sys
from collections.abc import Mapping
from enum import StrEnum

from ee_instruments import cli, common_cli, power_supply_cli
from ee_instruments.cli import ON_OFF, add_resource_argument
from ee_instruments.power_supply import Limits, Measurement, PowerSupply, Range
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    Parameter,
    ScpiInstrument,
)
from ee_instruments.units import SI_EPILOG, arguments

# A supply ships at address 5 (user's guide, "Power-on checkout").
# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_e3631a"


class Channel(StrEnum):
    """One of the three outputs, as SCPI names it."""

    P6V = "P6V"
    P25V = "P25V"
    N25V = "N25V"


# Each output's programming range (Table 4-1).
RANGES: Mapping[str, Range] = {
    Channel.P6V: Range(voltage_v=(0.0, 6.18), current_a=(0.0, 5.15)),
    Channel.P25V: Range(voltage_v=(0.0, 25.75), current_a=(0.0, 1.03)),
    Channel.N25V: Range(voltage_v=(-25.75, 0.0), current_a=(0.0, 1.03)),
}


# All three outputs, on or off.
OUTPUT = Parameter(header="OUTP", codec=BOOL)
# The -25 V output following the +25 V output.
TRACKING = Parameter(header="OUTP:TRAC", codec=BOOL)


def parse_limits(answer: str) -> Limits:
    """What APPLy? answers: the voltage and the current in one quoted
    string, `"5.000000,1.000000"`.  Raises ValueError for anything else."""
    try:
        voltage, current = answer.strip().strip('"').split(",")
        return Limits(voltage_v=float(voltage), current_a=float(current))
    except ValueError as error:
        raise ValueError(f"not a voltage and a current: {answer!r}") from error


class HPE3631A(ScpiInstrument, PowerSupply):
    RANGES = RANGES
    SWITCHED_TOGETHER = True

    def _set_limits(self, limits: Limits, *, channel: str) -> None:
        voltage = FLOAT.format(limits.voltage_v)
        current = FLOAT.format(limits.current_a)
        self.set(f"APPL {channel},{voltage},{current}")

    def _limits(self, *, channel: str) -> Limits:
        query = f"APPL? {channel}"
        answer = self.query(query)
        try:
            return parse_limits(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error

    def _measure(self, *, channel: str) -> Measurement:
        return Measurement(
            voltage_v=self._number(f"MEAS:VOLT? {channel}"),
            current_a=self._number(f"MEAS:CURR? {channel}"),
        )

    def _number(self, query: str) -> float:
        """A query's answer as a number; raises ValueError if it is none."""
        answer = self.query(query)
        try:
            return float(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error

    def _set_output(self, on: bool, *, channel: str | None) -> None:
        self.set(OUTPUT.command(on))

    def _output(self, *, channel: str | None) -> bool:
        return self.get(OUTPUT)

    def set_tracking(self, on: bool) -> None:
        """Have the -25 V output follow the +25 V output's voltage, or
        not.  Turning it on sets the -25 V output to the +25 V output's
        voltage."""
        self.set(TRACKING.command(on))

    def tracking(self) -> bool:
        return self.get(TRACKING)


def _tracking(supply: HPE3631A, args: argparse.Namespace) -> None:
    print(f"tracking: {power_supply_cli.on_off(supply.tracking())}")


def _track(supply: HPE3631A, args: argparse.Namespace) -> None:
    supply.set_tracking(ON_OFF[args.state])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An HP E3631A triple output DC power supply, by SCPI.  Opening"
        " it changes no output and no limit.",
        epilog=SI_EPILOG,
    )
    cli.add_config_argument(parser)
    add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    common_cli.add_verbs(
        verbs, reset_help="the default settings, the outputs off at 0 V (*RST)"
    )
    power_supply_cli.add_verbs(verbs, HPE3631A, more_status=_tracking)
    verb = verbs.add_parser(
        "track", help="have the -25 V output follow the +25 V output, or not"
    )
    verb.add_argument("state", choices=ON_OFF)
    verb.set_defaults(act=_track)
    args = parser.parse_args(arguments(argv))
    resource = cli.resource(args.resource, args, section=CONFIG_SECTION)
    with HPE3631A.at(resource) as supply:
        args.act(supply, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
