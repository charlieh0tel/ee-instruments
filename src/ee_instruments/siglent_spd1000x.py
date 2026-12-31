"""Siglent SPD1000X programmable linear DC power supplies, one channel, by
SCPI: the SPD1168X, 16 V at 8 A, and the SPD1305X, 30 V at 5 A.

    siglent_spd1000x [--config FILE] [--resource RESOURCE] identify
    siglent_spd1000x ... errors|clear|reset
    siglent_spd1000x ... set --voltage V --current A
    siglent_spd1000x ... output on|off
    siglent_spd1000x ... measure|status
    siglent_spd1000x ... remote-sense on|off
    siglent_spd1000x ... current-protection A
    siglent_spd1000x ... voltage-protection V

Commands are from the user manual, EN_03B, chapter 3; the ranges are the
data sheet's, DS0501X-E02D (`MODELS`).  What the manual does not say is
from an SPD1305X with firmware 2.1.1.9R1 (Testing, below).

A `PowerSupply` (ee_instruments.power_supply) of one channel, so none need
be named.  `set_limits()` sends the current limit, then the voltage.  A
value outside the range the supply ignores with no error, so what is
checked before sending is all that refuses one: opening reads the model
from `*IDN?` and takes its range, and raises ValueError for a model not in
`MODELS`.  The supply rounds to 1 mV and 1 mA.

The supply applies a setting some time after it answers `*OPC?` for it, and
an output turned on before then comes up at the voltage it had before.  So
`set_limits()` returns `APPLY_S` after sending, when the output can be
turned on.  With the output on, the voltage changes up to 0.7 s after.

`measure()` is what the supply last sampled, some 0.2 s apart: the first
reading after a change is of before it, and the first after the output is
turned on is of when it was last on.  Off, it reads 0 V at once, while the
terminals may still hold a voltage.  The driver does not wait for a fresh
one.

`status()` is `SYSTem:STATus?`, decoded: whether the output is on, constant
current or constant voltage, 4-wire or 2-wire, and the timer.  It is the
only query for the output.

`set_remote_sense()` selects the 4-wire connection (`MODE:SET`).  With more
than 1 V between an output terminal and its sense terminal, as with the
sense terminals open, the supply turns its output off (manual, 2.3).

`set_current_protection()` and `set_voltage_protection()` are the current
and the voltage at which the supply turns its output off (`OCP`, `OVP`;
manual, 2.9).  The manual gives them no range.  An SPD1305X takes up to
5.5 A, and ignores more with no error: it is checked for that model.

Firmware (Siglent's revision history): `OCP` is from 2.1.1.9, `OVP` from
2.1.2.12R2 and `*RST` from 2.1.2.12R3; firmware without one queues an
error, which is raised.  A supply with 2.1.1.x cannot be given 2.1.2.x,
which is for another processor.

The resource is VXI-11's, `TCPIP::<host>::INSTR`.  The raw socket, port
5025, is refused: an error's answer ends in two line feeds there, and every
answer after it would be the one before's.  A query the supply does not
know is answered with an empty message.

Opening sends a device clear, reads the error queue and sends `*CLS`: the
output and the settings stay as they are.  Nothing is read to drop stale
output: a read with nothing to say is answered at once, empty, without end.

Not here: the timer's five steps (`TIMEr`), the stored states (`*SAV`,
`*RCL`, `*DEL`), the waveform display, the key lock and the network
settings.

# Testing

.. include:: ../../docs/testing/siglent_spd1000x.md
   :start-line: 2
"""

import argparse
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Self

from ee_instruments import cli, common_cli, power_supply_cli
from ee_instruments.power_supply import Limits, Measurement, PowerSupply, Range
from ee_instruments.power_supply_cli import on_off
from ee_instruments.scpi import FLOAT, Parameter, ScpiInstrument
from ee_instruments.units import SI_EPILOG, arguments, check_range, si_number

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "siglent_spd1000x"
# How long after its settings are sent the output may be turned on.  Turned
# on 10 ms after or less, it came up at the voltage before, at times; 20 ms
# after or more, never (docs/testing/siglent_spd1000x.md).
APPLY_S = 0.2
# The one channel.
CHANNEL = "CH1"


@dataclass(frozen=True, kw_only=True)
class Model:
    """What a model can be set to."""

    range: Range
    # The current protection's (least, most); None where it is not known.
    current_protection_a: tuple[float, float] | None


# By the model `*IDN?` names.
MODELS = {
    "SPD1168X": Model(
        range=Range(voltage_v=(0.0, 16.0), current_a=(0.0, 8.0)),
        current_protection_a=None,
    ),
    "SPD1305X": Model(
        range=Range(voltage_v=(0.0, 30.0), current_a=(0.0, 5.0)),
        current_protection_a=(0.0, 5.5),
    ),
}
# Whose range the class has, before a supply is opened.
DEFAULT_MODEL = "SPD1305X"
# The field of the `*IDN?` answer that is the model.  The answer has five:
# the hardware's version is the last.
MODEL_FIELD = 1

VOLTAGE = Parameter(header=f"{CHANNEL}:VOLT", codec=FLOAT)
CURRENT = Parameter(header=f"{CHANNEL}:CURR", codec=FLOAT)
MEASURED_VOLTAGE = Parameter(header="MEAS:VOLT", codec=FLOAT)
MEASURED_CURRENT = Parameter(header="MEAS:CURR", codec=FLOAT)
CURRENT_PROTECTION = Parameter(header="OCP", codec=FLOAT)
VOLTAGE_PROTECTION = Parameter(header="OVP", codec=FLOAT)

STATUS_QUERY = "SYST:STAT?"
# The bits of its answer, a hexadecimal number (manual, SYSTem:STATus?).
CONSTANT_CURRENT = 1 << 0
OUTPUT_ON = 1 << 4
FOUR_WIRE = 1 << 5
TIMER_ON = 1 << 6


@dataclass(frozen=True, kw_only=True)
class Status:
    """The supply's state."""

    output_on: bool
    # At the current limit; False is constant voltage, or the output off.
    constant_current: bool
    # The 4-wire connection; False is 2-wire.
    remote_sense: bool
    timer_on: bool


def parse_status(answer: str) -> Status:
    """What `SYSTem:STATus?` answers, as `0x0224`.  Raises ValueError for
    what is no hexadecimal number."""
    bits = int(answer, 16)
    return Status(
        output_on=bool(bits & OUTPUT_ON),
        constant_current=bool(bits & CONSTANT_CURRENT),
        remote_sense=bool(bits & FOUR_WIRE),
        timer_on=bool(bits & TIMER_ON),
    )


class SiglentSPD1000X(ScpiInstrument, PowerSupply):
    RANGES: Mapping[str, Range] = {CHANNEL: MODELS[DEFAULT_MODEL].range}
    # The device clear drops stale output (the module's docstring).
    FLUSH_ON_OPEN = False

    _model = MODELS[DEFAULT_MODEL]

    def connect(self) -> Self:
        """Raises ValueError for a raw socket."""
        if self.resource_name.upper().endswith("::SOCKET"):
            raise ValueError(
                f"{self.resource_name}: the raw socket's answers cannot be told"
                " apart after an error; use its VXI-11 (INSTR) resource"
            )
        return super().connect()

    def open(self) -> Self:
        """As ScpiInstrument's, then the model's ranges taken.  Raises
        ValueError for a model not in MODELS."""
        super().open()
        with self._closed_on_failure():
            self._model = self._identified(self.identity())
            self.RANGES = {CHANNEL: self._model.range}
        return self

    def check_identity(self, identity: str) -> None:
        self._identified(identity)

    def _identified(self, identity: str) -> Model:
        """The model an identity names.  Raises ValueError for one not in
        MODELS."""
        name = [*identity.split(","), ""][MODEL_FIELD].strip()
        if name not in MODELS:
            raise ValueError(
                f"{self.resource_name}: {identity!r} is not one of {', '.join(MODELS)}"
            )
        return MODELS[name]

    def reset(self) -> None:
        """*RST; raises ScpiError if the firmware has none (before
        2.1.2.12R3)."""
        super().reset()
        self.check_errors("reset refused")

    def _set_limits(self, limits: Limits, *, channel: str) -> None:
        self.set(CURRENT.command(limits.current_a), VOLTAGE.command(limits.voltage_v))
        time.sleep(APPLY_S)

    def _limits(self, *, channel: str) -> Limits:
        return Limits(voltage_v=self.get(VOLTAGE), current_a=self.get(CURRENT))

    def _measure(self, *, channel: str) -> Measurement:
        return Measurement(
            voltage_v=self.get(MEASURED_VOLTAGE), current_a=self.get(MEASURED_CURRENT)
        )

    def _set_output(self, on: bool, *, channel: str | None) -> None:
        self.set(f"OUTP {CHANNEL},{'ON' if on else 'OFF'}")

    def _output(self, *, channel: str | None) -> bool:
        return self.status().output_on

    def status(self) -> Status:
        answer = self.query(STATUS_QUERY)
        try:
            return parse_status(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {STATUS_QUERY} answered {answer!r}"
            ) from error

    def set_remote_sense(self, on: bool) -> None:
        """The 4-wire connection, or the 2-wire."""
        self.set(f"MODE:SET {'4W' if on else '2W'}")

    def set_current_protection(self, current_a: float) -> None:
        """The current at which the supply turns its output off."""
        if (limits := self._model.current_protection_a) is not None:
            check_range("current protection", current_a, limits, unit="A")
        self.set(CURRENT_PROTECTION.command(current_a))

    def current_protection(self) -> float:
        return self._protection(CURRENT_PROTECTION)

    def set_voltage_protection(self, voltage_v: float) -> None:
        """The voltage at which the supply turns its output off.  Raises
        ScpiError if the firmware has none (before 2.1.2.12R2)."""
        self.set(VOLTAGE_PROTECTION.command(voltage_v))

    def voltage_protection(self) -> float:
        """Raises ScpiError as set_voltage_protection()."""
        return self._protection(VOLTAGE_PROTECTION)

    def _protection(self, parameter: Parameter[float]) -> float:
        """A protection's level; raises ScpiError if the firmware has not
        that protection: its answer is empty and an error is queued."""
        answer = self.query(parameter.query())
        self.check_errors(f"{parameter.query()} refused")
        return parameter.codec.parse(answer)


def _more_status(supply: SiglentSPD1000X, args: argparse.Namespace) -> None:
    status = supply.status()
    mode = "constant current" if status.constant_current else "constant voltage"
    print(f"regulation: {mode if status.output_on else 'none, output off'}")
    print(f"remote sense: {on_off(status.remote_sense)}")
    print(f"timer: {on_off(status.timer_on)}")
    print(f"current protection: {supply.current_protection():g} A")


def _remote_sense(supply: SiglentSPD1000X, args: argparse.Namespace) -> None:
    supply.set_remote_sense(cli.ON_OFF[args.state])


def _current_protection(supply: SiglentSPD1000X, args: argparse.Namespace) -> None:
    supply.set_current_protection(args.current)


def _voltage_protection(supply: SiglentSPD1000X, args: argparse.Namespace) -> None:
    supply.set_voltage_protection(args.voltage)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A Siglent SPD1168X or SPD1305X DC power supply, by SCPI."
        "  Opening it changes neither the output nor a setting.",
        epilog=SI_EPILOG,
    )
    cli.add_config_argument(parser)
    cli.add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    common_cli.add_verbs(
        verbs, reset_help="the default settings (*RST); firmware 2.1.2.12R3 on"
    )
    power_supply_cli.add_verbs(verbs, SiglentSPD1000X, more_status=_more_status)
    verb = verbs.add_parser(
        "remote-sense", help="the 4-wire connection (on) or the 2-wire (off)"
    )
    verb.add_argument("state", choices=cli.ON_OFF)
    verb.set_defaults(act=_remote_sense)
    verb = verbs.add_parser(
        "current-protection", help="the current at which the output is turned off"
    )
    verb.add_argument("current", type=si_number, metavar="A")
    verb.set_defaults(act=_current_protection)
    verb = verbs.add_parser(
        "voltage-protection",
        help="the voltage at which the output is turned off; firmware 2.1.2.12R2 on",
    )
    verb.add_argument("voltage", type=si_number, metavar="V")
    verb.set_defaults(act=_voltage_protection)
    args = parser.parse_args(arguments(argv))
    resource = cli.resource(args.resource, args, section=CONFIG_SECTION)
    with SiglentSPD1000X.at(resource) as supply:
        args.act(supply, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
