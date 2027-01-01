"""HP 8662A and 8663A synthesized signal generators, by HP-IB program codes.

    hp_8662a [--config FILE] [--resource RESOURCE] [--model MODEL] status
    hp_8662a ... set|output|fm|preset ...

The command's generator is `--resource`, by default the settings'
(ee_instruments.config, table `hp_8662a`), and `--model` (`MODELS`, by
default `DEFAULT_MODEL`, 8663A) says which it is.  `status` prints the
STATUS key message (`status()`), which reading clears of an entry error;
the rest are the signal generators' core verbs (signal_generator_cli).
`set --level` turns the output on, as the level's code does;
`set --frequency` alone retunes and leaves the level and the output as
they are; `output on` sends nothing and warns: a command opens the
generator anew, with no level set to send again.  It has no identify or
errors: neither model answers an identity query or keeps an error queue.
Opening sends nothing, so every verb but `set --level`, `output off` and
`preset` leaves the output as it is.  `fm --off` is all modulation off on the
8662A (M0) and FM alone off on the 8663A (FMFO).

Neither reads its settings back, so nothing set here is verified.

A `Connection`: there is no error report to read and nothing to wait for.
Program codes are sent as bytes, each message ended by a line feed and
nothing more.  Opening sends nothing, and the output's state cannot be
read, so none is assumed.  The level's code (AP) is the only one that
turns the output on: `set_power()` sends it at once, output on with it,
so a caller that wants the output off after a level turns it off
(`set_output(False)`, AO: the 8662A at -139.9 dBm, the 8663A below
-150 dBm; each manual's "Amplitude").  `set_output(True)` sends the last
level set since opening again; with none it logs a warning and sends
nothing, since no code for on alone is documented and the level from before
is not known: the output stays as it is.  `reset()` is a device
clear; closing returns the generator to its front panel (`local()`).

The level limits are the data sheet's (8662A +13 to -139.9 dBm, 8663A +16 to
-129.9 dBm).  AP carries the level to 0.1 dB, the generators' resolution:
`set_power()` raises `ValueError` for a level between steps, which would be
sent as another level than the one asked for.

# Testing

.. include:: ../../docs/testing/hp_8662a.md
   :start-line: 2
"""

import argparse
import logging
import sys
import time
from typing import ClassVar, Self

from ee_instruments import cli, signal_generator_cli
from ee_instruments.scpi import Connection, ResourceOpener
from ee_instruments.signal_generator import Coupling, SignalGenerator
from ee_instruments.units import SI_EPILOG, arguments, check_range

logger = logging.getLogger(__name__)

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_8662a"
# The decimals of a level in AP: tenths of a dB, POWER_STEP_DB.
POWER_DECIMALS = 1


class HP8662A(Connection, SignalGenerator):
    MODEL: ClassVar[str] = "8662A"
    FREQUENCY_RANGE_HZ = (10e3, 1280e6)
    # Data sheet (third_party/hp/8662a-8663a-data-sheet.pdf), 8662A "Level
    # Range": +13 to -139.9 dBm.
    POWER_RANGE_DBM = (-139.9, 13.0)
    # Data sheet, output level, "Resolution: 0.1 dB": the tenth AP carries.
    POWER_STEP_DB = 0.1
    # Internal FM rate, Hz -> its program code: the only two the 8662A has
    # (quick reference guide, "HP-IB Program Codes").
    INTERNAL_FM_RATES_HZ: ClassVar[dict[float, str]] = {400.0: "M1", 1000.0: "M2"}
    # External FM's coupling -> its program code (08662-90069, "Modulation,
    # External Source"; 08663-90069, "Modulation, External FM").
    EXTERNAL_FM_COUPLINGS: ClassVar[dict[Coupling, str]] = {
        Coupling.AC: "M3",
        Coupling.DC: "M4",
    }
    # The output after AO (manual 08662-90069, "Amplitude").
    LEVEL_WHEN_OFF: ClassVar[str] = "-139.9 dBm"

    def __init__(self, resource_manager: ResourceOpener, resource_name: str) -> None:
        super().__init__(resource_manager, resource_name)
        # The last level set since opening, which set_output(True) sends
        # again: None until there is one.
        self._power_dBm: float | None = None
        self._first_ap_quirk = True

    def open(self) -> Self:
        """Nothing is sent: the output and the level stay as they are, and
        neither is known."""
        super().open()
        self._power_dBm = None
        return self

    def close(self) -> None:
        try:
            if self.inst:
                self.local()
        finally:
            super().close()

    def _write_string(self, s: str) -> None:
        self.write_bytes(s.encode("ascii"))

    def reset(self) -> None:
        self.clear()

    def preset(self) -> None:
        self._write_string("SP00\n")
        time.sleep(0.1)
        self.set_output(False)

    def _set_frequency(self, frequency_hz: float) -> None:
        self._write_string(f"FR{frequency_hz}HZ\n")

    def set_output(self, on: bool) -> None:
        """On sends the last level set since opening again (AP), which
        turns the output on; off is AO.  On with no level set sends nothing
        and logs a warning: the output stays as the generator has it."""
        if not on:
            self._write_string("AO\n")
        elif self._power_dBm is None:
            logger.warning(
                "%s: output on: the level from before is not known, so nothing is"
                " sent and the output stays at the level the generator has (after"
                " output off: %s); set --level turns it up",
                self.resource_name,
                self.LEVEL_WHEN_OFF,
            )
        else:
            self._set_power(self._power_dBm)

    def _set_power(self, power_dBm: float) -> None:
        """Sent at once (AP), which turns the output on as well."""
        self._power_dBm = power_dBm
        ap = f"AP{power_dBm:.{POWER_DECIMALS}f}DM\n"
        self._write_string(ap)
        if self._first_ap_quirk:
            # First one doesn't take for some reason.
            self._write_string(ap)
            self._first_ap_quirk = False

    def status(self) -> str:
        """Returns the STATUS key message (program code MS).  The 8662A's
        is thirteen two-digit codes, comma separated: the entry error, the
        hardware error, eleven special function codes and the external
        modulation level, 10 low and 20 high (manual 08662-90069, "Sending
        Data Messages"; the codes, "Status").  The 8663A's is "SS,HHH,M",
        eight characters: the status code, the lowest of those active, the
        hardware error and the external modulation level, 0 within
        limits, 1 high and 2 low (manual 08663-90069, "HP-IB STATUS Key
        Message").  Reading it clears an entry error; a code whose
        condition lasts stays."""
        self._write_string("MS\n")
        return self.read()

    def set_fm(self, *, rate_hz: float, deviation_hz: float) -> None:
        """
        Frequency modulates from the internal 400 Hz or 1 kHz source.

        Written from the quick reference guide; not yet tried on an
        instrument.  Nothing is read back: a deviation too large for the
        carrier shows only as a status code on the front panel.
        """
        if (source := self.INTERNAL_FM_RATES_HZ.get(rate_hz)) is None:
            raise ValueError(
                f"FM rate {rate_hz} Hz: internal is only "
                f"{sorted(self.INTERNAL_FM_RATES_HZ)} Hz."
            )
        self._send_fm(deviation_hz=deviation_hz, source=source)

    def set_external_fm(
        self, *, deviation_hz: float, coupling: Coupling = Coupling.AC
    ) -> None:
        """
        From the 8662A's front panel MODULATION INPUT, about 1000 ohms, or the
        8663A's FM IN, 600 ohms.  The output is not phase locked with DC
        coupling.

        Written from the manuals (08662-90069, "Modulation, External Source";
        08663-90069, "Modulation, External FM"); not yet tried on an
        instrument.  status() tells an input level 2 % or more off 1 V peak.
        """
        self._send_fm(
            deviation_hz=deviation_hz, source=self.EXTERNAL_FM_COUPLINGS[coupling]
        )

    def _send_fm(self, *, deviation_hz: float, source: str) -> None:
        """FM on, from the source with the program code given.  Deviation can
        only be entered in kHz."""
        self._write_string(f"FM{deviation_hz / 1e3:g}KZ{source}\n")

    def set_fm_off(self) -> None:
        """
        Turns the modulation off (MOD OFF, M0): AM as well as FM.

        Written from the manual (08662-90069, "Modulation, FM" and table
        3-8, "HP-IB Program Codes"); not yet tried on an instrument.  The
        quick reference guide's "MO" is the same code: the number 0 and the
        letter O are interchangeable (08662-90069, p. 3-33; 08663-90069,
        p. 3-12).
        """
        self._write_string("M0\n")


class HP8663A(HP8662A):
    MODEL = "8663A"
    # Status byte bit set when a program code is rejected (manual 08663-90069,
    # "HP-IB Status Byte").
    STB_ENTRY_ERROR = 0x02

    FREQUENCY_RANGE_HZ = (100e3, 2560e6)
    # Data sheet, 8663A "Level Range": +16 to -129.9 dBm.
    POWER_RANGE_DBM = (-129.9, 16.0)
    # Below -150 dBm (manual 08663-90069, "Amplitude").
    LEVEL_WHEN_OFF = "off"
    # The internal modulation oscillator's rates, Hz (data sheet).
    INTERNAL_FM_RATE_RANGE_HZ = (10.0, 99.9e3)

    def set_fm(self, *, rate_hz: float, deviation_hz: float) -> None:
        """
        Frequency modulates from the internal modulation oscillator.

        Written from the manual (08663-90069, "Modulation, Internal FM" and
        "Modulation, External FM"); not yet tried on an instrument.
        """
        check_range("FM rate", rate_hz, self.INTERNAL_FM_RATE_RANGE_HZ, unit="Hz")
        # MOD FREQ after FM selects the internal oscillator even if FM was last
        # external.
        self._send_fm(deviation_hz=deviation_hz, source=f"MF{rate_hz:g}HZ")

    def _send_fm(self, *, deviation_hz: float, source: str) -> None:
        """Raises ValueError if the generator rejects it."""
        # An entry error latches until both the status message and the status
        # byte have been read, so clear any left from before.
        self.status()
        self.serial_poll()
        super()._send_fm(deviation_hz=deviation_hz, source=source)
        # MS is answered only once the codes before it are processed, so the
        # status byte is current after it.
        status = self.status()
        if self.serial_poll() & self.STB_ENTRY_ERROR:
            raise ValueError(
                f"FM of {deviation_hz} Hz, {source}, rejected; status {status}."
            )

    def set_fm_off(self) -> None:
        """
        Turns FM off (FM, then FCTN OFF, FO); other modulation stays.

        Written from the manual (08663-90069, "Modulation, Internal FM");
        not yet tried on an instrument.
        """
        self._write_string("FMFO\n")


# The drivers by model, for --model.
MODELS: dict[str, type[HP8662A]] = {cls.MODEL: cls for cls in (HP8662A, HP8663A)}
# The model the command takes its generator for, left unsaid.
DEFAULT_MODEL = HP8663A.MODEL


def _generator(args: argparse.Namespace) -> HP8662A:
    """The generator the command names, not opened."""
    return MODELS[args.model].at(
        cli.resource(args.resource, args, section=CONFIG_SECTION)
    )


def _status(args: argparse.Namespace) -> None:
    with _generator(args) as generator:
        print(f"status message: {generator.status()}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An HP 8662A or 8663A signal generator, by HP-IB program codes.",
        epilog=SI_EPILOG,
    )
    cli.add_config_argument(parser)
    cli.add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    parser.add_argument("--model", choices=sorted(MODELS), default=DEFAULT_MODEL)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("status", help="print the STATUS key message")
    verb.set_defaults(run=_status)
    signal_generator_cli.add_verbs(verbs, _generator)
    args = parser.parse_args(arguments(argv))
    args.run(args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
