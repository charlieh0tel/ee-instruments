"""HP/Agilent E4418B single-channel power meter, by SCPI.

Commands are from the E4418B/E4419B programming guide, E4418-90029
(third_party/hp/); page numbers here are its.  The meter has to be in its
SCPI language, not HP 437B.  Of the E4419B, the two-channel model, only
what is the E4418B's is here: channel A, in the upper window.

Readings are in dBm: each sets the upper window's unit to dBm first.
`triggered_dBm()` is a new measurement (READ?), which the meter delays until
its filter has settled (TRIG:DEL:AUTO, on after a preset).  The guide warns
that after a large change of power the delay may not be enough, and to
compare two readings (12-9): `read_with_settling_dBm()` triggers until two
in a row are within `SETTLED_DB`.  `latest_dBm()` is the measurement the
meter has (FETCh?), in free run the last one.

After each reading the error queue is read: the meter marks a reading
taken over range, or of a power below zero, which has no logarithm, only by
an error (-231).  An error, or an answer that stands for no number
(9.91E37), raises `InvalidReading`; no answer raises `NoReading`.

READ? is refused in free run, and *OPC? may never answer there (INIT is an
overlapped command, 12-4).  So a triggered reading, a zero and a
calibration turn free run (INIT:CONT) off, and back on after if it was on;
one that times out leaves it off, and closing, which returns the meter to
its front panel, turns it on.  Settings are not waited for: the
meter carries out commands in order, the overlapped ones apart.

`zero_meter()` and `calibrate()` wait by *OPC?, as the guide does (1-90),
and raise `ScpiError` for the meter's ZERO ERROR or CAL ERROR (-231).
Zeroing turns POWER REF off and puts it back as it was after (1-11), so the
sensor may stay on POWER REF; it needs no power at the sensor from anything
else.  Calibrating takes the sensor to be on POWER REF, turns it on, and
puts it back as it was.  Neither does the other: zero first.

Two factors correct a sensor of the 8480 series.  The reference cal factor
is used by calibrate() alone: set the REF CF of the sensor's label first.
The cal factor corrects every reading.  With it at 100% and nothing else
on, the meter reads what a 436A does with its cal factor off: on POWER REF,
10 log10(REF CF) dBm (rf_sensor.expected_reference_dBm()).  measure_power,
cal_rf_sensor and the 8560E's flatness measurement correct by the sensor's
file, so they refuse a meter that `check_uncorrected()` finds correcting: a
cal factor other than 100%, a sensor calibration table or a frequency
dependent offset table on, a channel or display offset or a duty cycle on.
They change none of these.  A preset sets both factors to 100% and turns the
offsets and the duty cycle off, and leaves the tables as they are (11-28).

With a sensor table on, the meter takes a cal factor and a reference cal
factor, though the guide has it refuse one (-221, 9-28).  Turning the table
off sets both to 100%: set the reference cal factor after, then calibrate.

Opening sends a device clear, which ends a measurement and changes no
setting (1-92), and reads nothing unasked: the meter queues -420 for such a
read, and it leaves an E5810A busy for 8.5 s.

The command, `hp_e4418b`, does each of these from the shell; `--help`
lists its verbs.

Not here: the sensor tables' contents, relative readings, limits, the
recorder and TTL outputs, saved states, and the E-series sensors' ranges
and 200 readings a second.

# Testing

.. include:: ../../docs/testing/hp_e4418b.md
   :start-line: 2
"""

import argparse
import logging
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import IntFlag, StrEnum
from typing import ClassVar

import pyvisa

from ee_instruments import cli, power_meter
from ee_instruments.cli import ON_OFF, add_resource_argument
from ee_instruments.power_meter import CorrectionOn, NoReading
from ee_instruments.rf_sensor import PERCENT
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INFINITY,
    INT,
    Parameter,
    ScpiError,
    ScpiInstrument,
    keyword,
)
from ee_instruments.units import SI_EPILOG, arguments, check_range, si_number

logger = logging.getLogger(__name__)

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_e4418b"

# What the meter takes (9-37, 9-27 and 4-12, 9-6, 5-14).
FREQUENCY_RANGE_HZ = (1e3, 999.999e9)
CAL_FACTOR_RANGE_PERCENT = (1.0, 150.0)
AVERAGING_RANGE = (1, 1024)
RESOLUTION_RANGE = (1, 4)

# How long a reading may take: the longest filter, 1024 readings at 20 a
# second (9-54), is 51 s.
READING_TIMEOUT_S = 70.0
# How long read_with_settling_dBm() may take, and how near two readings in a
# row have to be: the 436A's one count.
SETTLE_TIMEOUT_S = 100.0
SETTLED_DB = 0.01
# How long a zero, about 10 s (1-11), or a calibration may take.
ZERO_TIMEOUT_S = 40.0
CALIBRATE_TIMEOUT_S = 40.0


class Unit(StrEnum):
    """A window's unit."""

    DBM = "DBM"
    W = "W"


UNIT = Parameter(header="UNIT1:POW", codec=keyword(Unit))
FREQUENCY = Parameter(header="SENS1:FREQ", codec=FLOAT)
CAL_FACTOR = Parameter(header="SENS1:CORR:CFAC", codec=FLOAT)
REFERENCE_CAL_FACTOR = Parameter(header="CAL1:RCF", codec=FLOAT)
REFERENCE_OUTPUT = Parameter(header="OUTP:ROSC", codec=BOOL)
AVERAGING_ON = Parameter(header="SENS1:AVER", codec=BOOL)
AVERAGING_COUNT = Parameter(header="SENS1:AVER:COUN", codec=INT)
AVERAGING_AUTO = Parameter(header="SENS1:AVER:COUN:AUTO", codec=BOOL)
RESOLUTION = Parameter(header="DISP:WIND1:RES", codec=INT)
FREE_RUN = Parameter(header="INIT1:CONT", codec=BOOL)

ZERO_COMMAND = "CAL1:ZERO:AUTO ONCE"
CALIBRATE_COMMAND = "CAL1:AUTO ONCE"
PRESET_COMMAND = "SYST:PRES"
TRIGGERED_QUERY = "READ1?"
LATEST_QUERY = "FETC1?"

# What corrects a reading besides the cal factor, by what each is called.
CORRECTIONS = {
    "a sensor calibration table": Parameter(header="SENS1:CORR:CSET1:STAT", codec=BOOL),
    "a frequency dependent offset table": Parameter(
        header="SENS1:CORR:CSET2:STAT", codec=BOOL
    ),
    "a channel offset": Parameter(header="SENS1:CORR:GAIN2:STAT", codec=BOOL),
    "a duty cycle": Parameter(header="SENS1:CORR:DCYC:STAT", codec=BOOL),
    "a display offset": Parameter(header="CALC1:GAIN:STAT", codec=BOOL),
}

# The condition registers of the device status and of the questionable power
# and calibration status.
DEVICE_CONDITION = "STAT:DEV:COND?"
POWER_CONDITION = "STAT:QUES:POW:COND?"
CALIBRATION_CONDITION = "STAT:QUES:CAL:COND?"


class DeviceBit(IntFlag):
    """Of the device status register, channel A's (10-8)."""

    CONNECTED = 1 << 1
    ERROR = 1 << 3


class PowerBit(IntFlag):
    """Of the questionable power register, channel A's (10-22)."""

    QUESTIONABLE = 1 << 1
    PLEASE_ZERO = 1 << 5


class CalibrationBit(IntFlag):
    """Of the questionable calibration register, channel A's (10-21)."""

    FAILED = 1 << 1


@dataclass(frozen=True, kw_only=True)
class Status:
    """What the meter's condition registers say now."""

    sensor_connected: bool
    sensor_error: bool
    # The last reading is questionable: over range, stale.
    power_questionable: bool
    # The meter asks to be zeroed.
    please_zero: bool
    # The last zero or calibration failed.
    calibration_failed: bool


class InvalidReading(ScpiError, power_meter.InvalidReading):
    """The meter queued an error with the reading, or answered that there
    is none; `errors` has them."""


class HPE4418B(ScpiInstrument):
    # The device clear drops stale output; a read with nothing to say queues
    # -420 and costs 10 s behind an E5810A.
    FLUSH_ON_OPEN = False
    REFERENCE_ADJUSTMENT: ClassVar[str] = "the reference cal factor, and calibrate"

    def close(self) -> None:
        """Return the meter to its front panel, which starts free run, and
        close.  A meter that cannot be returned is logged."""
        try:
            if self.inst:
                self.local()
        except (pyvisa.errors.VisaIOError, OSError) as error:
            logger.warning("%s: not returned to local (%r)", self.resource_name, error)
        finally:
            super().close()

    def wait(self) -> None:
        """Nothing: a setting is done before the next command is read, and
        *OPC? may not answer in free run."""

    # Readings.

    def triggered_dBm(self, *, timeout_s: float = READING_TIMEOUT_S) -> float:
        """A new measurement, dBm, delayed until the filter has settled if
        the trigger delay is on, as a preset leaves it."""
        return self._reading_dBm(TRIGGERED_QUERY, timeout_s=timeout_s)

    def latest_dBm(self, *, timeout_s: float = READING_TIMEOUT_S) -> float:
        """The measurement the meter has, dBm.  Raises InvalidReading if it
        has none."""
        return self._reading_dBm(LATEST_QUERY, timeout_s=timeout_s)

    def read_with_settling_dBm(self, *, timeout_s: float = SETTLE_TIMEOUT_S) -> float:
        """The second of two triggered measurements in a row within
        SETTLED_DB, dBm.  Raises TimeoutError if there are none in
        `timeout_s`."""
        deadline = time.monotonic() + timeout_s
        last_dBm = self.triggered_dBm()
        while time.monotonic() < deadline:
            reading_dBm = self.triggered_dBm()
            if abs(reading_dBm - last_dBm) <= SETTLED_DB:
                return reading_dBm
            last_dBm = reading_dBm
        raise TimeoutError(f"{self.resource_name}: not settled in {timeout_s:g} s")

    def _reading_dBm(self, query: str, *, timeout_s: float) -> float:
        self.write(UNIT.command(Unit.DBM))
        try:
            if query == TRIGGERED_QUERY:
                with self._free_run_off():
                    answer = self._answer(query, timeout_s)
            else:
                answer = self._answer(query, timeout_s)
        except TimeoutError as error:
            # An error can be why: a meter that has to be zeroed and
            # calibrated first answers no reading (4-11).
            if errors := self._errors_if_any():
                raise InvalidReading(f"{self.resource_name}: {query}", errors) from None
            raise NoReading(f"{self.resource_name}: {query}") from error
        self.check_errors(query, raises=InvalidReading)
        try:
            value = float(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error
        # Written so that a NaN is refused too.
        if not abs(value) < INFINITY:
            raise InvalidReading(f"{self.resource_name}: {query}", [f"read {answer}"])
        return value

    def _answer(self, query: str, timeout_s: float) -> str:
        with self._timeout(timeout_s, settle=True):
            return self.query(query)

    def _errors_if_any(self) -> list[str]:
        """The errors after a reading that did not come; none, logged, if
        the meter does not answer for them either."""
        try:
            return self.errors()
        except TimeoutError as error:
            logger.warning("%s: no answer for its errors", error)
            return []

    @contextmanager
    def _free_run_off(self) -> Iterator[None]:
        """Free run off within, then on again if it was on; left off by
        what raises within."""
        free_running = self.free_run()
        if free_running:
            self.write(FREE_RUN.command(False))
        yield
        if free_running:
            self.write(FREE_RUN.command(True))

    # Zero and calibration.

    def zero_meter(self, *, timeout_s: float = ZERO_TIMEOUT_S) -> None:
        """Zero, with no power at the sensor but POWER REF's, which is off
        meanwhile.  Raises ScpiError if the meter reports that it failed,
        TimeoutError if it is not done in `timeout_s`."""
        self._calibration(ZERO_COMMAND, timeout_s=timeout_s)

    def calibrate(self, *, timeout_s: float = CALIBRATE_TIMEOUT_S) -> None:
        """Set the gain on POWER REF, 1 mW at 50 MHz, the sensor on it, by
        the reference cal factor set.  Raises as zero_meter() does."""
        self._calibration(CALIBRATE_COMMAND, timeout_s=timeout_s)

    def _calibration(self, command: str, *, timeout_s: float) -> None:
        try:
            with self._free_run_off(), self._timeout(timeout_s, settle=True):
                self.write(command)
                self.query("*OPC?")
        except TimeoutError as error:
            raise TimeoutError(
                f"{self.resource_name}: {command} not done in {timeout_s:g} s"
            ) from error
        self.check_errors(command)

    # Settings.

    def set_dBm(self) -> None:
        self.set(UNIT.command(Unit.DBM))

    def set_frequency(self, frequency_hz: float) -> None:
        """The signal's frequency, by which the meter takes a cal factor from
        a table that is on.  It changes no reading otherwise."""
        check_range("frequency", frequency_hz, FREQUENCY_RANGE_HZ, unit="Hz")
        self.set(FREQUENCY.command(frequency_hz))

    def frequency(self) -> float:
        return self.get(FREQUENCY)

    def set_cal_factor(self, percent: float) -> None:
        """The cal factor every reading is corrected by."""
        check_range("cal factor", percent, CAL_FACTOR_RANGE_PERCENT, unit="%")
        self.set(CAL_FACTOR.command(percent))

    def cal_factor(self) -> float:
        """The cal factor in use, %: a table's, if one is on."""
        return self.get(CAL_FACTOR)

    def set_reference_cal_factor(self, percent: float) -> None:
        """The cal factor at POWER REF, which calibrate() uses."""
        check_range("reference cal factor", percent, CAL_FACTOR_RANGE_PERCENT, unit="%")
        self.set(REFERENCE_CAL_FACTOR.command(percent))

    def reference_cal_factor(self) -> float:
        return self.get(REFERENCE_CAL_FACTOR)

    def set_reference_output(self, on: bool) -> None:
        """Turn the POWER REF output on or off."""
        self.set(REFERENCE_OUTPUT.command(on))

    def reference_output(self) -> bool:
        return self.get(REFERENCE_OUTPUT)

    def set_averaging(self, count: int | None) -> None:
        """Average `count` readings, or with None as many as the meter
        chooses by the level and the resolution."""
        if count is None:
            self.set(AVERAGING_AUTO.command(True))
            return
        check_range("averaging", count, AVERAGING_RANGE)
        self.set(AVERAGING_COUNT.command(count))

    def averaging(self) -> int | None:
        """The count averaged, 1 if averaging is off; None if the meter
        chooses it."""
        if not self.get(AVERAGING_ON):
            return 1
        if self.get(AVERAGING_AUTO):
            return None
        return self.get(AVERAGING_COUNT)

    def set_resolution(self, resolution: int) -> None:
        """The upper window's resolution: 1 to 4 for 1, 0.1, 0.01 and
        0.001 dB.  It rounds the display, not the readings, and sets how
        much automatic averaging averages."""
        check_range("resolution", resolution, RESOLUTION_RANGE)
        self.set(RESOLUTION.command(resolution))

    def resolution(self) -> int:
        return self.get(RESOLUTION)

    def free_run(self) -> bool:
        """Whether the meter measures without being triggered."""
        return self.get(FREE_RUN)

    def preset(self) -> None:
        """The preset settings, in free run (SYST:PRES)."""
        self.set(PRESET_COMMAND)

    # What the meter says of itself.

    def corrections(self) -> list[str]:
        """What the meter corrects its readings by, in words; empty if by
        nothing."""
        found = [
            f"{name} is on"
            for name, parameter in CORRECTIONS.items()
            if self.get(parameter)
        ]
        if (percent := self.cal_factor()) != PERCENT:
            found.append(f"the cal factor is {percent:g}%, not {PERCENT:g}%")
        return found

    def check_uncorrected(self) -> None:
        if found := self.corrections():
            raise CorrectionOn(
                f"{self.resource_name}: the meter corrects its readings:"
                f" {'; '.join(found)}"
            )

    def status(self) -> Status:
        device = self._condition(DEVICE_CONDITION)
        power = self._condition(POWER_CONDITION)
        calibration = self._condition(CALIBRATION_CONDITION)
        return Status(
            sensor_connected=bool(device & DeviceBit.CONNECTED),
            sensor_error=bool(device & DeviceBit.ERROR),
            power_questionable=bool(power & PowerBit.QUESTIONABLE),
            please_zero=bool(power & PowerBit.PLEASE_ZERO),
            calibration_failed=bool(calibration & CalibrationBit.FAILED),
        )

    def _condition(self, query: str) -> int:
        answer = self.query(query)
        try:
            return INT.parse(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error


# How `read` reads.
TRIGGERED, SETTLED, LATEST = "triggered", "settled", "latest"
READERS = {
    TRIGGERED: HPE4418B.triggered_dBm,
    SETTLED: HPE4418B.read_with_settling_dBm,
    LATEST: HPE4418B.latest_dBm,
}
# `averaging`'s word for the count the meter chooses.
AUTO = "auto"


def _averaging(text: str) -> int | None:
    return None if text == AUTO else int(text)


def _yes(state: bool) -> str:
    return "yes" if state else "no"


def _status(meter: HPE4418B, args: argparse.Namespace) -> None:
    status = meter.status()
    print(f"sensor connected: {_yes(status.sensor_connected)}")
    print(f"sensor error: {_yes(status.sensor_error)}")
    print(f"last reading questionable: {_yes(status.power_questionable)}")
    print(f"zero wanted: {_yes(status.please_zero)}")
    print(f"zero or calibration failed: {_yes(status.calibration_failed)}")
    print(f"frequency: {meter.frequency():g} Hz")
    print(f"cal factor: {meter.cal_factor():g}%")
    print(f"reference cal factor: {meter.reference_cal_factor():g}%")
    print(f"corrects its readings: {'; '.join(meter.corrections()) or 'no'}")
    print(f"averaging: {meter.averaging() or AUTO}")
    print(f"resolution: {meter.resolution()}")
    print(f"POWER REF: {'on' if meter.reference_output() else 'off'}")
    print(f"free run: {'on' if meter.free_run() else 'off'}")


def _read(meter: HPE4418B, args: argparse.Namespace) -> None:
    for _ in range(args.count):
        print(f"{READERS[args.how](meter):.3f}")


def _zero(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.zero_meter()


def _calibrate(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.calibrate()


def _reference(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_reference_output(ON_OFF[args.state])


def _frequency(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_frequency(args.frequency)


def _cal_factor(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_cal_factor(args.percent)


def _reference_cal_factor(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_reference_cal_factor(args.percent)


def _set_averaging(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_averaging(args.averaging)


def _resolution(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.set_resolution(args.resolution)


def _preset(meter: HPE4418B, args: argparse.Namespace) -> None:
    meter.preset()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An HP E4418B power meter, by SCPI.  Opening it changes no"
        " setting.",
        epilog=SI_EPILOG,
    )
    cli.add_config_argument(parser)
    add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("identify", help="print the meter's *IDN? answer")
    verb.set_defaults(act=cli.print_identity)
    verb = verbs.add_parser("errors", help="print and empty the error queue")
    verb.set_defaults(act=cli.print_errors)
    verb = verbs.add_parser(
        "status",
        help="print whether a sensor is connected and what the meter flags, and"
        " its settings",
    )
    verb.set_defaults(act=_status)
    verb = verbs.add_parser(
        "read", help="print readings, dBm, as the meter's own corrections leave them"
    )
    verb.add_argument(
        "--how",
        choices=READERS,
        default=TRIGGERED,
        help=f"a new measurement; the second of two within {SETTLED_DB:g} dB; or the"
        " one the meter has (default: %(default)s)",
    )
    verb.add_argument("--count", type=int, default=1, help="default: %(default)s")
    verb.set_defaults(act=_read)
    verb = verbs.add_parser(
        "zero",
        help="zero, about 10 s; the sensor may be on POWER REF, which is off"
        " meanwhile, but on no other source",
    )
    verb.set_defaults(act=_zero)
    verb = verbs.add_parser(
        "calibrate",
        help="set the gain with the sensor on POWER REF, by the reference cal"
        " factor; zero first",
    )
    verb.set_defaults(act=_calibrate)
    verb = verbs.add_parser("reference", help="turn POWER REF on or off")
    verb.add_argument("state", choices=ON_OFF)
    verb.set_defaults(act=_reference)
    verb = verbs.add_parser(
        "reference-cal-factor",
        help="set the cal factor calibrate uses, REF CF on the sensor's label",
    )
    verb.add_argument("percent", type=float, metavar="PERCENT")
    verb.set_defaults(act=_reference_cal_factor)
    verb = verbs.add_parser(
        "cal-factor",
        help="set the cal factor the meter corrects readings by; 100 for"
        " measure_power, which corrects them itself",
    )
    verb.add_argument("percent", type=float, metavar="PERCENT")
    verb.set_defaults(act=_cal_factor)
    verb = verbs.add_parser(
        "frequency", help="set the frequency a table's cal factor is taken at"
    )
    verb.add_argument("frequency", type=si_number, metavar="HZ")
    verb.set_defaults(act=_frequency)
    verb = verbs.add_parser("averaging", help="set how many readings are averaged")
    verb.add_argument(
        "averaging",
        type=_averaging,
        metavar="COUNT",
        help=f"1 to {AVERAGING_RANGE[1]}, or {AUTO}",
    )
    verb.set_defaults(act=_set_averaging)
    verb = verbs.add_parser(
        "resolution",
        help="set the display's resolution, which automatic averaging goes by",
    )
    verb.add_argument(
        "resolution",
        type=int,
        choices=range(RESOLUTION_RANGE[0], RESOLUTION_RANGE[1] + 1),
        help="1, 0.1, 0.01 or 0.001 dB",
    )
    verb.set_defaults(act=_resolution)
    verb = verbs.add_parser(
        "preset",
        help="the preset settings: both cal factors 100%%, POWER REF off, free run;"
        " tables stay as they are",
    )
    verb.set_defaults(act=_preset)
    args = parser.parse_args(arguments(argv))
    resource = cli.resource(args.resource, args, section=CONFIG_SECTION)
    with HPE4418B.at(resource) as meter:
        args.act(meter, args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
