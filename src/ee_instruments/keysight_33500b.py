"""Keysight (Agilent) 33500B Series 20 MHz waveform generators, by SCPI.

    keysight_33500b [--config FILE] [--resource RESOURCE] identify
    keysight_33500b ... errors
    keysight_33500b ... set|status|output ... [--channel 1|2]

Commands are from the Trueform Series Operating and Service Guide,
33500-90901 (third_party/agilent/).  The limits are the 20 MHz models'
(33509B to 33512B); the 30 MHz ones (33519B to 33522B) are held to them.

`channel()` gives each output, 1 or 2, as a `FunctionGenerator`, and
`synchronize_phases()` starts the waveforms of both together.
`set_waveform()` checks the waveform against the limits below, then sends
each setting alone: APPLy, which sets them together, also turns the output
on.  Set alone, a value valid only with the others queues -221, "Settings
conflict", and is changed (guide, `FUNCtion`).  So they go in an order in
which each is valid with the settings before, which takes three queries,
the frequency, the offset and the low level:

- the termination and the amplitude's unit first, the unit before a high
  impedance and after 50 ohm, as dBm needs 50 ohm;
- the levels before the function: DC holds neither to the other, and
  leaving DC checks them.  An amplitude in Vpp goes as the low and high
  levels (`VOLT:LOW`, `VOLT:HIGH`), each rounded to `LEVEL_DIGITS`
  decimal places of a volt, the low first when it is below the
  low the generator has, else the high first: neither is then sent
  across the other, and the levels in between are never outside the old
  and the new together.  The other order queues -221 and changes the
  other level (docs/testing/keysight_33500b.md).  An amplitude in Vrms
  or dBm goes as the amplitude and the offset, the smaller of the old
  and new offsets while the amplitude changes;
- toward a higher frequency the duty cycle, the function, then the
  frequency; toward a lower one the frequency, the duty cycle, then the
  function.  A square wave's duty cycle is limited by its frequency, and
  a ramp's or a triangle's frequency by the function;
- DC: the function, then the level.

It raises `ScpiError` if the generator queues an error; nothing is read
back.  A square wave's duty cycle left out is 50%, and a ramp's symmetry is
100%, a rising ramp, as APPLy sets them.  `waveform()` reads what the
generator has.

A square wave's duty cycle is 0.01% to 99.98%, narrowed so neither part
of the period is shorter than 16 ns (guide, `FUNCtion:SQUare:DCYCle`): the
least rounded up to 0.01% and the most down.
The guide gives 99.99%, which the generator sets but queues -222, "Data
out of range" (docs/testing/keysight_33500b.md).

The command takes the generator by `--resource`, by default the site's
settings' (ee_instruments.config, table `keysight_33500b`).  `identify`
prints the `*IDN?` answer and `errors` the error queue; `set`, `status`
and `output` are the function generators' verbs
(ee_instruments.function_generator_cli), of output `--channel`, by
default 1.  Opening sends a device clear.

# Testing

.. include:: ../../docs/testing/keysight_33500b.md
   :start-line: 2
"""

import argparse
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Self

from ee_instruments import (
    cli,
    common_cli,
    function_generator_cli,
    scpi_function_generator,
)
from ee_instruments.function_generator import (
    Function,
    FunctionGenerator,
    Load,
    Unit,
    Waveform,
    WaveformState,
)
from ee_instruments.scpi import BOOL, FLOAT, Parameter, ScpiInstrument
from ee_instruments.units import SI_EPILOG, arguments, check_range

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "keysight_33500b"
CHANNELS = (1, 2)
# A square wave's duty cycle limits, percent, at low frequencies, and the
# digits of percent it is set to.
DUTY_CYCLE_PCT = (0.01, 99.98)
DUTY_CYCLE_DIGITS = 2
# The decimal places of a volt a level is sent to: 0.1 uV, finer than half
# the 4 digits an amplitude is set to (data sheet 5991-0692EN, Amplitude,
# Resolution) at the least amplitude, 1 mVpp.
LEVEL_DIGITS = 7
# The shortest part of a square wave's period, seconds.
MIN_PULSE_S = 16e-9
# Resets every phase generator, whichever output it is sent to.
PHASE_SYNCHRONIZE = "SOUR1:PHAS:SYNC"
# The duty cycle and ramp symmetry APPLy sets, percent.
DEFAULT_DUTY_PCT = 50.0
RAMP_SYMMETRY_PCT = 100.0


def duty_cycle_range_pct(frequency_hz: float) -> tuple[float, float]:
    """A square wave's least and most duty cycle at a frequency, the least
    rounded up and the most down to the digits a duty cycle is set to, so
    neither part of the period is shorter than MIN_PULSE_S."""
    # In decimal: a float's error would round a limit that is exact (0.16%
    # at 100 kHz) to the next digit.
    pulse_pct = 100 * Decimal(str(MIN_PULSE_S)) * Decimal(str(frequency_hz))
    digit = Decimal(1).scaleb(-DUTY_CYCLE_DIGITS)
    least, most = DUTY_CYCLE_PCT
    return (
        max(least, float(pulse_pct.quantize(digit, rounding=ROUND_CEILING))),
        min(most, float((100 - pulse_pct).quantize(digit, rounding=ROUND_FLOOR))),
    )


@dataclass(frozen=True)
class Settings:
    """One channel's settings."""

    function: Parameter[Function]
    frequency_hz: Parameter[float]
    # In `unit`.
    amplitude: Parameter[float]
    unit: Parameter[Unit]
    offset_v: Parameter[float]
    # The waveform's lowest and highest level, volts.
    low_v: Parameter[float]
    high_v: Parameter[float]
    duty_cycle_pct: Parameter[float]
    # A ramp's rising part, percent of the period.
    symmetry_pct: Parameter[float]
    load: Parameter[Load]
    output: Parameter[bool]


def settings(channel: int) -> Settings:
    """Channel `channel`'s settings.  Raises ValueError for one the
    generator lacks."""
    if channel not in CHANNELS:
        raise ValueError(f"channel {channel}: one of {CHANNELS}")
    source, output = f"SOUR{channel}:", f"OUTP{channel}"
    return Settings(
        function=Parameter(
            header=f"{source}FUNC", codec=scpi_function_generator.FUNCTION
        ),
        frequency_hz=Parameter(header=f"{source}FREQ", codec=FLOAT),
        amplitude=Parameter(header=f"{source}VOLT", codec=FLOAT),
        unit=Parameter(header=f"{source}VOLT:UNIT", codec=scpi_function_generator.UNIT),
        offset_v=Parameter(header=f"{source}VOLT:OFFS", codec=FLOAT),
        low_v=Parameter(header=f"{source}VOLT:LOW", codec=FLOAT),
        high_v=Parameter(header=f"{source}VOLT:HIGH", codec=FLOAT),
        duty_cycle_pct=Parameter(header=f"{source}FUNC:SQU:DCYC", codec=FLOAT),
        symmetry_pct=Parameter(header=f"{source}FUNC:RAMP:SYMM", codec=FLOAT),
        load=Parameter(header=f"{output}:LOAD", codec=scpi_function_generator.LOAD),
        output=Parameter(header=output, codec=BOOL),
    )


class Keysight33500B(ScpiInstrument):
    def channel(self, *, channel: int) -> "Channel":
        """Output `channel`.  Raises ValueError for one the generator
        lacks."""
        return Channel(self, channel=channel)

    def synchronize_phases(self) -> None:
        """Start both outputs' waveforms together, each at its own phase."""
        self.set(PHASE_SYNCHRONIZE)


class Channel(FunctionGenerator):
    """One of an open generator's outputs.  Opening and closing it are the
    generator's."""

    MAX_FREQUENCY_HZ = {
        Function.SINE: 20e6,
        Function.SQUARE: 20e6,
        Function.TRIANGLE: 200e3,
        Function.RAMP: 200e3,
    }
    MIN_FREQUENCY_HZ = 1e-6
    AMPLITUDE_RANGE_VPP = (1e-3, 10.0)

    def __init__(self, generator: Keysight33500B, *, channel: int) -> None:
        self.settings = settings(channel)
        self.generator = generator
        self.channel = channel

    def open(self) -> Self:
        return self

    def close(self) -> None:
        pass

    def check_waveform(self, waveform: Waveform) -> None:
        """As FunctionGenerator's, and: a square wave's duty cycle within
        its frequency's limits; no dBm into high impedance."""
        super().check_waveform(waveform)
        if waveform.duty_cycle_pct is not None and waveform.frequency_hz is not None:
            check_range(
                f"at {waveform.frequency_hz} Hz, duty cycle",
                waveform.duty_cycle_pct,
                duty_cycle_range_pct(waveform.frequency_hz),
                unit="%",
            )
        if waveform.unit is Unit.DBM and waveform.load is Load.HIGH_IMPEDANCE:
            raise ValueError("an amplitude in dBm needs a 50 ohm load")

    def _set_waveform(self, waveform: Waveform) -> None:
        unit = self.settings.unit.command(waveform.unit)
        load = self.settings.load.command(waveform.load)
        first = [unit, load] if waveform.load is Load.HIGH_IMPEDANCE else [load, unit]
        self.generator.set(*first)
        self.generator.set(
            *self._commands(
                waveform,
                frequency_before_hz=self.generator.get(self.settings.frequency_hz),
                offset_before_v=self.generator.get(self.settings.offset_v),
                low_before_v=self.generator.get(self.settings.low_v),
            )
        )

    def _commands(
        self,
        waveform: Waveform,
        *,
        frequency_before_hz: float,
        offset_before_v: float,
        low_before_v: float,
    ) -> list[str]:
        """What sets `waveform` after its termination and unit, on a
        channel whose frequency, offset and low level are those given, in
        the order the module's docstring gives."""
        s = self.settings
        function = s.function.command(waveform.function)
        if waveform.amplitude is None:
            return [function, s.offset_v.command(waveform.offset_v)]
        if waveform.unit is Unit.VPP:
            # Rounded: in floats 0.2 + 0.2 / 2 is 0.30000000000000004.
            half_v = waveform.amplitude / 2
            low_v = round(waveform.offset_v - half_v, LEVEL_DIGITS)
            high_v = round(waveform.offset_v + half_v, LEVEL_DIGITS)
            level = scpi_function_generator.level_commands(
                s.low_v,
                s.high_v,
                low_v=low_v,
                high_v=high_v,
                low_before_v=low_before_v,
            )
        else:
            level = [
                s.amplitude.command(waveform.amplitude),
                s.offset_v.command(waveform.offset_v),
            ]
            if abs(waveform.offset_v) <= abs(offset_before_v):
                level.reverse()
        shape = []
        if waveform.function is Function.SQUARE:
            duty = waveform.duty_cycle_pct
            shape = [
                s.duty_cycle_pct.command(DEFAULT_DUTY_PCT if duty is None else duty)
            ]
        elif waveform.function is Function.RAMP:
            shape = [s.symmetry_pct.command(RAMP_SYMMETRY_PCT)]
        if waveform.frequency_hz is None:
            return [*level, *shape, function]
        frequency = s.frequency_hz.command(waveform.frequency_hz)
        if waveform.frequency_hz > frequency_before_hz:
            carrier = [*shape, function, frequency]
        else:
            carrier = [frequency, *shape, function]
        return [*level, *carrier]

    def waveform(self) -> WaveformState:
        s, get = self.settings, self.generator.get
        return WaveformState(
            function=get(s.function),
            load=get(s.load),
            frequency_hz=get(s.frequency_hz),
            amplitude=get(s.amplitude),
            unit=get(s.unit),
            offset_v=get(s.offset_v),
            duty_cycle_pct=get(s.duty_cycle_pct),
        )

    def set_output(self, on: bool) -> None:
        self.generator.set(self.settings.output.command(on))

    def output(self) -> bool:
        return self.generator.get(self.settings.output)


def _generator(args: argparse.Namespace) -> Keysight33500B:
    """The generator the command names, not opened."""
    return Keysight33500B.at(cli.resource(args.resource, args, section=CONFIG_SECTION))


@contextmanager
def _channel(args: argparse.Namespace) -> Iterator[Channel]:
    """The output `--channel` of the generator opened."""
    with _generator(args) as generator:
        yield generator.channel(channel=args.channel)


def _on_generator(args: argparse.Namespace) -> None:
    """Open the generator and do the verb's `act` with it."""
    with _generator(args) as generator:
        args.act(generator, args)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A Keysight 33500B Series waveform generator, by SCPI.",
        epilog=SI_EPILOG,
    )
    cli.add_config_argument(parser)
    cli.add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    common_cli.add_verbs(verbs, run=_on_generator)
    function_generator_cli.add_verbs(verbs, _channel, channels=CHANNELS)
    args = parser.parse_args(arguments(argv))
    args.run(args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
