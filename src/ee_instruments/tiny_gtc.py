"""tinyGTC GPS-disciplined time and frequency counter (Erik Kaashoek's), by
SCPI on its command port; command `tiny_gtc`.

The unit is to be in SCPI SERIAL mode (CONFIG/->MORE/->MORE/SCPI, or
`scpi on` then CONFIG/SAVE CONFIG): the command port is a serial port, with
no echo or prompt, each reply one line ending in a line feed, and errors in
the queue `SYST:ERR?` reads.  Commands are from the tinydevices wiki's
TinyGTC.SCPI page, for firmware V1.0315 and later.

Counter 1 measures input A and counter 2 input B, unless routed elsewhere
(`inp:sour`).  `conf` stops the counter (HOLD); `read?` restarts it and
waits for `samp:coun` readings.  A reading is 9.91e37, no reading, when none
came, after about 13 s at a 1 s gate; a read's timeout covers that.

A setter sends its commands and raises `ScpiError` if the unit queues an
error; nothing is read back.  `*OPC?` answers at once, so `wait()` does not
wait for a measurement.  Settings sent are not saved: CONFIG/SAVE CONFIG on
the unit saves them.

Which input leads in a phase reading (`phas`, `tpha`) is not documented.

`configure` selects a counter's function (`conf`, so the counter stops and
its sample count is 1) and sets its gate time if given; `read` sets the
sample count, restarts the counter and prints its readings, by what is set.

The serial port has no device clear: open() logs that.  The unit sends
`tinyGTC` once when its USB is set up, which open() drops as stale output.

# Testing

.. include:: ../../docs/testing/tiny_gtc.md
   :start-line: 2
"""

import argparse
import dataclasses
import logging
import sys
import time
from dataclasses import dataclass
from enum import StrEnum

from ee_instruments import cli, common_cli, counter_cli
from ee_instruments.cli import add_resource_argument
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INT,
    Parameter,
    ScpiInstrument,
    keyword,
    reading,
    readings,
)
from ee_instruments.tic import IMPEDANCES_OHM
from ee_instruments.units import SI_EPILOG, arguments, si_number

logger = logging.getLogger(__name__)

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "tiny_gtc"
# Counter 1 (input A) and counter 2 (input B).
COUNTERS = (1, 2)
# How long a read waits beyond its gates: the unit gives up on a missing
# reading after about 13 s at a 1 s gate.
READ_MARGIN_S = 15.0


class Function(StrEnum):
    """A counter's measurement, as `conf` and `meas` name it."""

    FREQUENCY = "freq"
    FREQUENCY_RATIO = "freq:rat"
    FREQUENCY_DIFFERENCE = "freq:diff"
    FREQUENCY_DEVIATION = "freq:dev"
    MODULATION_RATE = "freq:mod"
    COUNT = "coun"
    TOTAL_COUNT = "tcou"
    PERIOD = "per"
    TIME = "time"
    TIME_INTERVAL = "tint"
    TIME_DIFFERENCE = "tdif"
    PHASE = "phas"
    PHASE_NULLED = "phas:null"
    PHASE_UNWRAPPED = "phas:unwr"
    TIME_PHASE = "tpha"
    TIME_PHASE_NULLED = "tpha:null"
    TIME_PHASE_UNWRAPPED = "tpha:unwr"
    POSITIVE_WIDTH = "pwid"
    NEGATIVE_WIDTH = "nwid"


# The functions that take a frequency: the expected input frequency, which
# for freq and freq:rat below 50 MHz selects the direct input, and for the
# phases an NCO to measure against instead of the other input.
TAKES_FREQUENCY = frozenset(
    {
        Function.FREQUENCY,
        Function.FREQUENCY_RATIO,
        Function.PHASE,
        Function.PHASE_NULLED,
        Function.PHASE_UNWRAPPED,
        Function.TIME_PHASE,
        Function.TIME_PHASE_NULLED,
        Function.TIME_PHASE_UNWRAPPED,
    }
)


class Source(StrEnum):
    """What a counter measures: an input, or the OUT or REF signal."""

    A = "a"
    B = "b"
    OUT = "out"
    REF = "ref"


class Slope(StrEnum):
    """A trigger edge."""

    POSITIVE = "pos"
    NEGATIVE = "neg"


class Prescaler(StrEnum):
    """Direct, /8, the GHz prescaler (counter 1), or 12G (counter 1, ZC412)."""

    OFF = "off"
    DIVIDE_BY_8 = "on"
    GHZ = "GHz"
    TWELVE_GHZ = "12G"


class Lock(StrEnum):
    """What the internal reference locks to: nothing, input A or B, GPS, or
    the REF input; `extgps` and, during a switch, `hsi` are read only."""

    OFF = "off"
    A = "a"
    B = "b"
    GPS = "gps"
    EXTERNAL = "ext"
    EXTERNAL_GPS = "extgps"
    SWITCHING = "hsi"


class LockState(StrEnum):
    """`tbas:stat?`: unlocked (or not locking), hold, start, calibrating,
    searching, stabilizing, locked."""

    UNLOCKED = "UNL"
    HOLD = "HOLD"
    START = "START"
    CALIBRATING = "CAL"
    SEARCHING = "SEAR"
    STABILIZING = "STAB"
    LOCKED = "LOCK"


LOCK = Parameter(header="tbas:conf:lock", codec=keyword(Lock))
LOCK_STATE = Parameter(header="tbas:stat", codec=keyword(LockState))
OUTLIER_FILTER = Parameter(header="calc:outl", codec=BOOL)


def _source(c: int) -> Parameter[Source]:
    return Parameter(header=f"inp{c}:sour", codec=keyword(Source))


def _impedance(c: int) -> Parameter[float]:
    return Parameter(header=f"inp{c}:imp", codec=FLOAT)


def _level(c: int) -> Parameter[float]:
    return Parameter(header=f"inp{c}:lev", codec=FLOAT)


def _slope(c: int) -> Parameter[Slope]:
    return Parameter(header=f"inp{c}:slop", codec=keyword(Slope))


def _prescaler(c: int) -> Parameter[Prescaler]:
    return Parameter(header=f"inp{c}:presc", codec=keyword(Prescaler))


def _gate(c: int) -> Parameter[float]:
    return Parameter(header=f"inp{c}:gate", codec=FLOAT)


def _sample_count(c: int) -> Parameter[int]:
    return Parameter(header=f"samp{c}:coun", codec=INT)


def _continuous(c: int) -> Parameter[bool]:
    return Parameter(header=f"trig{c}:cont", codec=BOOL)


def _usb_log(c: int) -> Parameter[bool]:
    return Parameter(header=f"data{c}:log", codec=BOOL)


@dataclass(frozen=True, kw_only=True)
class Input:
    """An input's settings, as `set_input()` sends them.  The counter takes
    any impedance but 50 ohm for 1 Mohm."""

    impedance_ohm: float
    level_v: float
    slope: Slope = Slope.POSITIVE
    prescaler: Prescaler = Prescaler.OFF

    def __post_init__(self) -> None:
        if self.impedance_ohm not in IMPEDANCES_OHM:
            raise ValueError(
                f"impedance {self.impedance_ohm} not one of {IMPEDANCES_OHM}"
            )


@dataclass(frozen=True, kw_only=True)
class CounterState:
    """A counter's settings as the unit has them."""

    function: str
    source: Source
    impedance_ohm: float
    level_v: float
    slope: Slope
    prescaler: Prescaler
    gate_s: float
    sample_count: int
    continuous: bool
    usb_log: bool


def _check_counter(c: int) -> None:
    if c not in COUNTERS:
        raise ValueError(f"counter {c} not one of {COUNTERS}")


class TinyGtc(ScpiInstrument):
    def configure(
        self, c: int, function: Function, *, frequency_hz: float | None = None
    ) -> None:
        """Select a counter's function, on its own input; sets the sample
        count to 1 and stops the counter.  frequency_hz only for the
        functions in TAKES_FREQUENCY."""
        _check_counter(c)
        command = f"conf{c}:{function.value}"
        if frequency_hz is not None:
            if function not in TAKES_FREQUENCY:
                raise ValueError(f"{function.value} takes no frequency")
            command += f" {FLOAT.format(frequency_hz)}"
        self.set(command)

    def function(self, c: int) -> str:
        _check_counter(c)
        return self.query(f"conf{c}?")

    def set_input(self, c: int, settings: Input) -> None:
        """Counter c's input settings; its source, gate and function are
        left as they are."""
        _check_counter(c)
        self.set(
            _impedance(c).command(settings.impedance_ohm),
            _level(c).command(settings.level_v),
            _slope(c).command(settings.slope),
            _prescaler(c).command(settings.prescaler),
        )

    def set_source(self, c: int, source: Source) -> None:
        _check_counter(c)
        self.set(_source(c).command(source))

    def set_gate(self, c: int, gate_s: float) -> None:
        _check_counter(c)
        self.set(_gate(c).command(gate_s))

    def set_sample_count(self, c: int, count: int) -> None:
        _check_counter(c)
        self.set(_sample_count(c).command(count))

    def set_continuous(self, c: int, on: bool) -> None:
        _check_counter(c)
        self.set(_continuous(c).command(on))

    def set_usb_log(self, c: int, on: bool) -> None:
        """Stream every reading of counter c to the Logging port."""
        _check_counter(c)
        self.set(_usb_log(c).command(on))

    def counter_state(self, c: int) -> CounterState:
        _check_counter(c)
        return CounterState(
            function=self.function(c),
            source=self.get(_source(c)),
            impedance_ohm=self.get(_impedance(c)),
            level_v=self.get(_level(c)),
            slope=self.get(_slope(c)),
            prescaler=self.get(_prescaler(c)),
            gate_s=self.get(_gate(c)),
            sample_count=self.get(_sample_count(c)),
            continuous=self.get(_continuous(c)),
            usb_log=self.get(_usb_log(c)),
        )

    def readings(self, c: int, *, timeout_s: float | None = None) -> list[float | None]:
        """Restart counter c and return its next sample-count readings,
        waited for `timeout_s`, or if None, the gates and READ_MARGIN_S.
        Raises TimeoutError if they do not come in time, but only once the
        late answer has come and been dropped, or the gates and
        READ_MARGIN_S are over: a serial port has no device clear, and the
        next query would take it."""
        _check_counter(c)
        longest_s = self.get(_gate(c)) * self.get(_sample_count(c)) + READ_MARGIN_S
        asked_s = time.monotonic()
        try:
            with self._timeout(longest_s if timeout_s is None else timeout_s):
                answer = self.query(f"read{c}?")
        except TimeoutError:
            self._drop_late(asked_s + longest_s - time.monotonic())
            raise
        return [reading(value) for value in readings(answer)]

    def _drop_late(self, timeout_s: float) -> None:
        """Wait up to `timeout_s` for the answer still to come, and drop it
        and what follows."""
        if timeout_s > 0:
            try:
                with self._timeout(timeout_s):
                    late = self.read()
            except TimeoutError:
                logger.warning(
                    "%s: the late answer did not come; a later query may take it",
                    self.resource_name,
                )
            else:
                logger.warning(
                    "%s: dropped the late answer %r", self.resource_name, late
                )
        self.flush()

    def set_lock(self, lock: Lock) -> None:
        """A switch to or from the REF input takes effect 2 to 3 s later."""
        if lock in (Lock.EXTERNAL_GPS, Lock.SWITCHING):
            raise ValueError(f"{lock.value} is read only")
        self.set(LOCK.command(lock))

    def lock(self) -> Lock:
        return self.get(LOCK)

    def lock_state(self) -> LockState:
        return self.get(LOCK_STATE)

    def set_outlier_filter(self, on: bool) -> None:
        """Drops samples about 20 ppm from the average, on both counters;
        off for a signal that steps in frequency."""
        self.set(OUTLIER_FILTER.command(on))

    def outlier_filter(self) -> bool:
        return self.get(OUTLIER_FILTER)


def _status(gtc: TinyGtc, args: argparse.Namespace) -> None:
    for c in COUNTERS:
        state = gtc.counter_state(c)
        values = (
            f"{field.name} {getattr(state, field.name)}"
            for field in dataclasses.fields(state)
        )
        print(f"counter {c}: " + ", ".join(values))
    print(f"lock: {gtc.lock().value}, {gtc.lock_state().value}")
    print(f"outlier filter: {gtc.outlier_filter()}")


def _configure(gtc: TinyGtc, args: argparse.Namespace) -> None:
    gtc.configure(args.channel, Function(args.function), frequency_hz=args.frequency)
    if args.gate is not None:
        gtc.set_gate(args.channel, args.gate)


def _read(gtc: TinyGtc, args: argparse.Namespace) -> None:
    gtc.set_sample_count(args.channel, args.count)
    for value in gtc.readings(args.channel, timeout_s=args.timeout):
        counter_cli.print_reading(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A tinyGTC counter, by SCPI on its command port in SCPI"
        " SERIAL mode.",
        epilog=SI_EPILOG,
    )
    cli.add_config_argument(parser)
    add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    common_cli.add_verbs(verbs, reset_help=None)
    verb = verbs.add_parser(
        "status", help="print each counter's settings, the lock and the filter"
    )
    verb.set_defaults(act=_status)
    verb = verbs.add_parser(
        "configure",
        help="select a counter's function, which stops it and sets its sample"
        " count to 1, and set its gate time; read restarts it",
        epilog=SI_EPILOG,
    )
    verb.add_argument("function", choices=[f.value for f in Function])
    counter_cli.add_channel(verb, COUNTERS)
    verb.add_argument(
        "--frequency",
        type=si_number,
        metavar="HZ",
        help="the expected input frequency, or the NCO's for a phase",
    )
    verb.add_argument(
        "--gate", type=si_number, metavar="S", help="gate time (default: as it is)"
    )
    verb.set_defaults(act=_configure)
    verb = counter_cli.add_read(
        verbs,
        summary="restart a counter, 1 (input A) or 2 (input B), and print its"
        " next readings, one a line; none for no reading",
        timeout_help="for all the readings (default: their gates and"
        f" {READ_MARGIN_S:g} s, which it waits for late ones, to drop them)",
        channels=COUNTERS,
    )
    verb.set_defaults(act=_read)
    args = parser.parse_args(arguments(argv))
    resource = cli.resource(args.resource, args, section=CONFIG_SECTION)
    with TinyGtc.at(resource) as gtc:
        args.act(gtc, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
