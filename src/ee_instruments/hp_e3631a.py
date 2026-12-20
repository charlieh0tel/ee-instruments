"""HP/Agilent/Keysight E3631A triple output DC power supply, by SCPI.

Commands are from the user's guide, E3631-90002, chapter 4
(third_party/hp/); the ranges are its Table 4-1.

The supply has three outputs: +6 V at 5 A, and +25 V and -25 V at 1 A,
the two sharing a common.  `set_limits()` checks a voltage and a current
against the output's range, then sends one APPLy command, which sets both;
it raises `ScpiError` if the supply queues an error, and nothing is read
back.  The -25 V output's voltage is given negative.  `limits()` reads what
the supply has, `measure()` the voltage and current at the terminals.

APPLy also selects its output, as INSTrument does: the front panel then
shows that output.  The queries here name their output and select nothing.

One switch turns all three outputs on or off: `set_outputs_on()`.  Off, an
output is at less than 0.6 V of the opposite polarity (user's guide,
OUTPut).  With `set_tracking(True)` the -25 V output follows the +25 V
output's voltage and each change of one is made to the other.

Opening sends a device clear and no reset: the outputs and their limits
stay as they are.

The command, `hp_e3631a`, does each of these from the shell; `--help`
lists its verbs.

Not here: the triggered levels (`VOLTage:TRIGgered`, INITiate), the stored
states (`*SAV`, `*RCL`), the display's text and calibration.

# Testing

.. include:: ../../docs/testing/hp_e3631a.md
   :start-line: 2
"""

import argparse
import sys
from dataclasses import dataclass
from enum import StrEnum

from ee_instruments import cli
from ee_instruments.cli import ON_OFF, add_resource_argument
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    Parameter,
    ScpiInstrument,
)
from ee_instruments.units import SI_EPILOG, arguments, check_range, si_number

# A supply ships at address 5 (user's guide, "Power-on checkout").
# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_e3631a"


class Output(StrEnum):
    """One of the three outputs, as SCPI names it."""

    P6V = "P6V"
    P25V = "P25V"
    N25V = "N25V"


@dataclass(frozen=True, kw_only=True)
class Range:
    """What an output can be programmed to: (least, most)."""

    voltage_v: tuple[float, float]
    current_a: tuple[float, float]


# Each output's programming range (Table 4-1).
RANGES = {
    Output.P6V: Range(voltage_v=(0.0, 6.18), current_a=(0.0, 5.15)),
    Output.P25V: Range(voltage_v=(0.0, 25.75), current_a=(0.0, 1.03)),
    Output.N25V: Range(voltage_v=(-25.75, 0.0), current_a=(0.0, 1.03)),
}


@dataclass(frozen=True, kw_only=True)
class Limits:
    """An output's programmed voltage and its current limit."""

    voltage_v: float
    current_a: float


@dataclass(frozen=True, kw_only=True)
class Measurement:
    """The voltage and current measured at an output's terminals."""

    voltage_v: float
    current_a: float


# All three outputs, on or off.
OUTPUTS_ON = Parameter(header="OUTP", codec=BOOL)
# The -25 V output following the +25 V output.
TRACKING = Parameter(header="OUTP:TRAC", codec=BOOL)


def _check(
    name: str, value: float, limits: tuple[float, float], output: Output
) -> None:
    check_range(f"{output}: {name}", value, limits)


def apply_command(output: Output, limits: Limits) -> str:
    """The APPLy command that sets an output's voltage and current limit.
    Raises ValueError for a value outside the output's range."""
    valid = RANGES[output]
    _check("voltage", limits.voltage_v, valid.voltage_v, output)
    _check("current", limits.current_a, valid.current_a, output)
    voltage, current = FLOAT.format(limits.voltage_v), FLOAT.format(limits.current_a)
    return f"APPL {output},{voltage},{current}"


def parse_limits(answer: str) -> Limits:
    """What APPLy? answers: the voltage and the current in one quoted
    string, `"5.000000,1.000000"`.  Raises ValueError for anything else."""
    try:
        voltage, current = answer.strip().strip('"').split(",")
        return Limits(voltage_v=float(voltage), current_a=float(current))
    except ValueError as error:
        raise ValueError(f"not a voltage and a current: {answer!r}") from error


class HPE3631A(ScpiInstrument):
    def set_limits(self, output: Output, limits: Limits) -> None:
        """Program an output's voltage and current limit, and select it.
        Raises ValueError, before anything is sent, for a value outside
        the output's range, and ScpiError if the supply queues an error."""
        self.set(apply_command(output, limits))

    def limits(self, output: Output) -> Limits:
        """An output's programmed voltage and current limit."""
        query = f"APPL? {output}"
        answer = self.query(query)
        try:
            return parse_limits(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error

    def measure(self, output: Output) -> Measurement:
        """The voltage and current at an output's terminals."""
        return Measurement(
            voltage_v=self._number(f"MEAS:VOLT? {output}"),
            current_a=self._number(f"MEAS:CURR? {output}"),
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

    def set_outputs_on(self, on: bool) -> None:
        """Turn all three outputs on or off."""
        self.set(OUTPUTS_ON.command(on))

    def outputs_on(self) -> bool:
        return self.get(OUTPUTS_ON)

    def set_tracking(self, on: bool) -> None:
        """Have the -25 V output follow the +25 V output's voltage, or
        not.  Turning it on sets the -25 V output to the +25 V output's
        voltage."""
        self.set(TRACKING.command(on))

    def tracking(self) -> bool:
        return self.get(TRACKING)


# An output by its name on the command line.
OUTPUT_CHOICES = {output.lower(): output for output in Output}


def _status(supply: HPE3631A, args: argparse.Namespace) -> None:
    print(f"outputs: {'on' if supply.outputs_on() else 'off'}")
    print(f"tracking: {'on' if supply.tracking() else 'off'}")
    for name, output in OUTPUT_CHOICES.items():
        limits, measured = supply.limits(output), supply.measure(output)
        print(
            f"{name}: set {limits.voltage_v:g} V, {limits.current_a:g} A;"
            f" measured {measured.voltage_v:g} V, {measured.current_a:g} A"
        )


def _set(supply: HPE3631A, args: argparse.Namespace) -> None:
    supply.set_limits(
        OUTPUT_CHOICES[args.output],
        Limits(voltage_v=args.voltage, current_a=args.current),
    )


def _measure(supply: HPE3631A, args: argparse.Namespace) -> None:
    measured = supply.measure(OUTPUT_CHOICES[args.output])
    print(f"{measured.voltage_v:g} {measured.current_a:g}")


def _outputs(supply: HPE3631A, args: argparse.Namespace) -> None:
    supply.set_outputs_on(ON_OFF[args.state])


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
    verb = verbs.add_parser("identify", help="print the supply's *IDN? answer")
    verb.set_defaults(act=cli.print_identity)
    verb = verbs.add_parser("errors", help="print and empty the error queue")
    verb.set_defaults(act=cli.print_errors)
    verb = verbs.add_parser(
        "status",
        help="print whether the outputs are on, and each output's limits and"
        " measured voltage and current",
    )
    verb.set_defaults(act=_status)
    verb = verbs.add_parser(
        "set", help="program an output's voltage and current limit; selects it"
    )
    verb.add_argument("output", choices=sorted(OUTPUT_CHOICES))
    verb.add_argument(
        "--voltage",
        type=si_number,
        required=True,
        metavar="V",
        help="negative for n25v",
    )
    verb.add_argument("--current", type=si_number, required=True, metavar="A")
    verb.set_defaults(act=_set)
    verb = verbs.add_parser(
        "measure", help="print an output's measured voltage, V, and current, A"
    )
    verb.add_argument("output", choices=sorted(OUTPUT_CHOICES))
    verb.set_defaults(act=_measure)
    verb = verbs.add_parser("outputs", help="turn all three outputs on or off")
    verb.add_argument("state", choices=ON_OFF)
    verb.set_defaults(act=_outputs)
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
