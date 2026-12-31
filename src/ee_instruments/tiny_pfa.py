"""tinyPFA phase/frequency analyzer (Erik Kaashoek's firmware on nanoVNA-H4
hardware), by its USB serial console; command `tiny_pfa`.

The console echoes each command, prints its reply and ends with the prompt
`ch> `.  A command it does not know is echoed back with `?`; a setter given a
bad argument prints its usage.  Either raises `TinyPfaError`.  Given no
argument, `tau`, `decimation`, `log` and `mode` print their usage and a
`current:` line, and `sweep` prints its start, stop and points.

`log unwrapped` then `log usb` streams one line per tau, the unwrapped phase
in seconds and a channel tag: `4.609060585498809e-08 ChA`.  The line carries
no sequence number and no device time, so `LineClock` finds missing lines
from the host's monotonic clock; a log's gap row, which says how many, is
before the first line after them.  The phase rises as input 2 gains time on
input 1 (SIGN; docs/testing/tiny_pfa.md has the evidence).

The port is taken alone (serial_port): each verb refuses one that another
program, as a running `log`, has open.

A power cycle sets decimation back to 2; `log` sets every setting it depends
on each time it opens the port.  When the port is lost `log` opens it again
and goes on, if the unit there is the one it began with, by the port's USB
serial number and the firmware's version (`Identity`); another ends the log
(`AnotherUnit`), with nothing sent to it but `version`.
"""

import argparse
import csv
import datetime
import logging
import re
import sys
import time
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TextIO

import serial
import serial.tools.list_ports

from ee_instruments import cli, csv_comments
from ee_instruments.config import PORT
from ee_instruments.serial_port import open_port
from ee_instruments.units import SI_EPILOG, arguments, si_number

logger = logging.getLogger(__name__)

# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "tiny_pfa"
# The console's speed; a USB CDC port ignores it.
BAUD_RATE = 115200
PROMPT = b"ch> "
LINE_END = b"\r\n"
# How long a command's reply may take.
COMMAND_TIMEOUT_S = 2.0
# What `log` sets.
DEFAULT_TAU_S = 0.1
DEFAULT_DECIMATION = 10
DEFAULT_FREQUENCY_HZ = 10e6
# What the device logs: unwrapped phase, in seconds.
LOG_QUANTITY = "unwrapped"
# A read with no line for this long is reported on stderr.
LINE_TIMEOUT_S = 5.0
# How long to wait before reopening a port that went away.
REOPEN_DELAY_S = 5.0
# The settings read back into a log's header, each a command that prints its
# value when given no argument.
SETTING_COMMANDS = ("tau", "decimation", "sweep", "log", "mode")
# A log line: optional prompt (the first line follows `log usb`'s), the
# phase in seconds, the channel tag.
LOG_LINE = re.compile(r"^(?:ch> )?([-+0-9.eE]+) (Ch[A-Z])$")
# The one form a phase is sent in: a digit, 15 decimals, zeros kept, and an
# exponent of two digits.  A line that lost characters, or two run together,
# can still be a number, but not of this form.
PHASE = re.compile(r"-?[0-9]\.[0-9]{15}e[-+][0-9]{2}")
# A value line in a no-argument reply.
CURRENT = re.compile(r"^current: (.*)$", re.MULTILINE)
# The log's columns: host UTC, host monotonic seconds, channel tag, phase in
# seconds, and on a gap row only, the number of lines missing.
COLUMNS = ("utc", "monotonic_s", "channel", "phase_s", "missing")
# Which way the phase goes, as a log's header says.
SIGN = "rises as input 2 gains time on input 1: input 1's edge time minus input 2's"
# A log file's name: its start time in UTC.
LOG_NAME = "tiny_pfa_{:%Y%m%dT%H%M%SZ}.csv"
DEFAULT_OUT_DIR = Path("logs")
# What `analyze` averages each side of a frequency step.
DEFAULT_STEP_WINDOW_S = 100.0


class TinyPfaError(RuntimeError):
    """The tinyPFA refused a command, or did not answer."""


class BadLine(ValueError):
    """A log line that is not a phase and a channel tag."""


class AnotherUnit(RuntimeError):
    """The unit at the port is not the one a log began with."""


class Port(Protocol):
    """What TinyPfa uses of a serial.Serial."""

    def write(self, data: bytes, /) -> int | None: ...

    def read_until(self, expected: bytes = ..., size: int | None = ...) -> bytes: ...

    def readline(self, size: int = ..., /) -> bytes: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class Identity:
    """Which unit is at a port: the port's USB serial number, if it has
    one, and the firmware's version."""

    usb_serial: str | None
    version: str


@dataclass(frozen=True)
class Reading:
    """One log line: the channel tag and the phase, in seconds."""

    channel: str
    phase_s: float


def parse_line(line: str) -> Reading:
    """A log line, without its line end, as a Reading; BadLine if it is not
    one."""
    match = LOG_LINE.match(line)
    if match is None or PHASE.fullmatch(match.group(1)) is None:
        raise BadLine(f"not a log line: {line!r}")
    return Reading(channel=match.group(2), phase_s=float(match.group(1)))


def current(reply: str) -> str:
    """The value a no-argument reply's `current:` line gives."""
    match = CURRENT.search(reply)
    if match is None:
        raise TinyPfaError(f"no current value in {reply!r}")
    return match.group(1)


class TinyPfa:
    """The tinyPFA's console."""

    def __init__(self, port: Port) -> None:
        self._port = port

    @classmethod
    def open(cls, path: str) -> "TinyPfa":
        """Raises PortInUse, with nothing sent, if another program has the
        port."""
        return cls(open_port(path, baud_rate=BAUD_RATE, timeout_s=COMMAND_TIMEOUT_S))

    def close(self) -> None:
        self._port.close()

    def __enter__(self) -> "TinyPfa":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def command(self, text: str) -> str:
        """Send a command; its reply, without the echo and the prompt.  Log
        lines, which may come before the echo and before the prompt while the
        USB log runs, are dropped."""
        echo = text.encode() + LINE_END
        self._port.write(text.encode() + b"\r")
        before = self._port.read_until(echo)
        if not before.endswith(echo):
            raise TinyPfaError(f"{text!r}: no echo, got {before!r}")
        reply = self._port.read_until(PROMPT)
        if not reply.endswith(PROMPT):
            raise TinyPfaError(f"{text!r}: no prompt, got {reply!r}")
        text_reply = reply[: -len(PROMPT)].decode("ascii", "replace")
        result = "\n".join(
            line for line in text_reply.splitlines() if not LOG_LINE.match(line)
        ).rstrip()
        if result == f"{text}?" or (result.startswith("usage:") and " " in text):
            raise TinyPfaError(f"{text!r}: refused: {result!r}")
        return result

    def set(self, text: str) -> None:
        """Send a setting command, which replies with nothing."""
        reply = self.command(text)
        if reply:
            raise TinyPfaError(f"{text!r}: refused: {reply!r}")

    def version(self) -> str:
        return self.command("version")

    def info(self) -> str:
        return self.command("info")

    def settings(self) -> dict[str, str]:
        """Each of SETTING_COMMANDS's values; one the firmware does not have
        is left out and reported on stderr."""
        values = {}
        for name in SETTING_COMMANDS:
            try:
                reply = self.command(name)
            except TinyPfaError as error:
                logger.warning("setting %s not read: %s", name, error)
                continue
            values[name] = current(reply) if name != "sweep" else reply
        return values

    def configure(self, *, tau_s: float, decimation: int, frequency_hz: float) -> None:
        """Set what a log depends on."""
        hz = round(frequency_hz)
        self.set(f"decimation {decimation}")
        self.set(f"tau {tau_s:g}")
        self.set(f"sweep {hz} {hz}")
        self.set(f"log {LOG_QUANTITY}")

    def start_log(self) -> None:
        """Start the USB log; replies to commands are mixed with its lines
        until stop_log()."""
        self.set("log usb")

    def stop_log(self) -> None:
        self.set("log off")

    def lines(self) -> Iterator[str | None]:
        """The log's lines without line ends; None for a read that timed
        out.  A line a read timed out in the middle of is kept until its
        rest comes, and is then one line."""
        # The start of a line whose end has not come.
        partial = b""
        while True:
            raw = partial + self._port.readline()
            if not raw.endswith(b"\n"):
                if len(raw) > len(partial):
                    logger.warning("a read timed out within a line: %r so far", raw)
                partial = raw
                yield None
                continue
            partial = b""
            yield raw.decode("ascii", "replace").rstrip("\r\n")


class LineClock:
    """Finds missing log lines from when lines arrive.

    The device sends a line every tau, and a line arrives late or on time,
    never early.  So a line's lateness, its arrival less a tau for each line
    before it, has a floor, the least of the last HOLD_S of lines' (of one
    line's at least), which moves only as the two clocks drift apart, and
    steps up by a tau for each line lost.  A line LATE_LINES over the floor
    is held; if every line for HOLD_S is, the least of them over the floor,
    in taus, is the number missing before the first held.  Those still late
    by more than that stay held, for a gap of their own.

    What arrival times cannot tell: lines that all come more than half a
    tau late for HOLD_S are taken for a gap, and logged as too many lines
    once they come on time; so is a line period over 2.5% longer than a tau
    of 0.1 s, or less with jitter.  Lines lost while the host is suspended,
    as its monotonic clock is, are not seen.
    """

    LATE_LINES = 0.5
    HOLD_S = 2.0

    def __init__(self, tau_s: float) -> None:
        self._tau_s = tau_s
        # The first line's time, and lines since, those missing too.
        self._start_s: float | None = None
        self._count = 0
        # The lateness, in taus, of the last lines not held.
        self._on_time: deque[float] = deque(maxlen=max(round(self.HOLD_S / tau_s), 1))
        # Each line held: when it came, and its lateness, in taus.
        self._held: list[tuple[float, float]] = []
        # The last line's time, for resume().
        self._last_s: float | None = None
        self._resumed = False

    def resume(self) -> None:
        """The port was reopened: the next line's gap is the time since the
        last line."""
        self._resumed = True

    @property
    def held(self) -> int:
        """How many of the last lines are held: they are after a gap, if
        none comes on time."""
        return len(self._held)

    def line(self, now_s: float) -> int:
        """A line arrived at now_s; the number of lines missing before the
        first of the lines held, this one among them."""
        last_s, self._last_s = self._last_s, now_s
        if self._start_s is None or last_s is None:
            self._restart(now_s)
            return 0
        if self._resumed:
            self._resumed = False
            self._restart(now_s)
            return max(round((now_s - last_s) / self._tau_s) - 1, 0)
        self._count += 1
        late = (now_s - self._start_s) / self._tau_s - self._count
        floor = min(self._on_time)
        if late - floor <= self.LATE_LINES:
            if floor - late > self.LATE_LINES:
                logger.warning(
                    "%.1f lines more than expected: those before were late",
                    floor - late,
                )
            self._held.clear()
            self._on_time.append(late)
            return 0
        self._held.append((now_s, late))
        if now_s - self._held[0][0] < self.HOLD_S:
            return 0
        least = min(late for _, late in self._held)
        missing = round(least - floor)
        self._count += missing
        # The latest a line is on time, the least late being so.
        on_time = max(floor + missing + self.LATE_LINES, least)
        # Past the last on time.
        end = max(
            at for at, (_, late) in enumerate(self._held, start=1) if late <= on_time
        )
        shifted = [(at_s, late - missing) for at_s, late in self._held]
        self._on_time.clear()
        self._on_time.extend(late for _, late in shifted[:end])
        self._held = shifted[end:]
        return missing

    def _restart(self, now_s: float) -> None:
        """Count from the line at now_s."""
        self._start_s = now_s
        self._count = 0
        self._held.clear()
        self._on_time.clear()
        self._on_time.append(0.0)


def _utc(now: datetime.datetime) -> str:
    return now.isoformat(timespec="microseconds").replace("+00:00", "Z")


def usb_serial(path: str) -> str | None:
    """The USB serial number of the port at path, if it has one."""
    device = str(Path(path).resolve())
    for port in serial.tools.list_ports.comports():
        if port.device == device:
            serial_number: str | None = port.serial_number
            return serial_number
    return None


def identity(pfa: TinyPfa, path: str) -> Identity:
    """The unit at the port `path`, which `pfa` has open."""
    return Identity(usb_serial=usb_serial(path), version=pfa.version())


def write_header(
    out: TextIO, *, path: str, version: str, info: str, settings: dict[str, str]
) -> None:
    """The log's `#` comment lines: the revision, the port, firmware, info,
    settings read back."""
    out.write("# tinyPFA unwrapped phase log\n")
    out.write(csv_comments.revision())
    out.write(f"# port: {path}\n")
    out.write(f"# usb serial: {usb_serial(path)}\n")
    out.write(f"# version: {version}\n")
    for line in info.splitlines():
        out.write(f"# info: {line}\n")
    for name, value in settings.items():
        out.write(f"# {name}: {value}\n")
    out.write(
        f"# sign: {SIGN}\n"
        "# missing: lines inferred lost from the host's monotonic clock, those"
        f" since all late for {LineClock.HOLD_S:g} s\n"
    )


def begin(pfa: TinyPfa, out: TextIO, *, path: str) -> None:
    """Start the USB log, then write the header from what the unit reports
    with it running."""
    pfa.start_log()
    write_header(
        out,
        path=path,
        version=pfa.version(),
        info=pfa.info(),
        settings=pfa.settings(),
    )


def record(
    pfa: TinyPfa,
    writer: "csv.DictWriter[str]",
    out: TextIO,
    clock: LineClock,
    *,
    now: Callable[[], float] = time.monotonic,
    utc_now: Callable[[], datetime.datetime] = lambda: datetime.datetime.now(
        datetime.UTC
    ),
    max_lines: int | None = None,
) -> None:
    """Write pfa's log lines to writer, flushing out after each, until
    max_lines are taken (forever if None).  A line that is not a reading
    is reported on stderr and skipped; the clock then counts it missing.

    A gap row goes where the lines are missing, before the first line
    after them, with that line's times: the lines the clock holds are kept
    back, about HOLD_S of them, and written after the gap row if it is a
    gap, or as they are if it is not.  Lines kept back when this ends,
    however it does, are written with no gap row, and that is logged."""
    written = 0
    quiet_since_s = now()
    # The rows of the lines the clock holds.
    held: list[dict[str, object]] = []

    def write(rows: list[dict[str, object]]) -> None:
        writer.writerows(rows)
        out.flush()

    try:
        for line in pfa.lines():
            now_s = now()
            if line is None:
                if now_s - quiet_since_s >= LINE_TIMEOUT_S:
                    logger.warning("no log line for %.0f s", now_s - quiet_since_s)
                    quiet_since_s = now_s
                continue
            quiet_since_s = now_s
            try:
                reading = parse_line(line)
            except BadLine as error:
                logger.warning("%s", error)
                continue
            row: dict[str, object] = {
                "utc": _utc(utc_now()),
                "monotonic_s": f"{now_s:.6f}",
                "channel": reading.channel,
                "phase_s": repr(reading.phase_s),
            }
            held.append(row)
            missing = clock.line(now_s)
            if missing:
                after = held[0]
                logger.warning("gap: %d lines missing before %s", missing, after["utc"])
                write(
                    [
                        {
                            "utc": after["utc"],
                            "monotonic_s": after["monotonic_s"],
                            "missing": missing,
                        }
                    ]
                )
            released = len(held) - clock.held
            write(held[:released])
            del held[:released]
            written += 1
            if max_lines is not None and written >= max_lines:
                return
    finally:
        if held:
            logger.warning(
                "lines late from %s, not yet a gap when the log stopped:"
                " no gap row written",
                held[0]["utc"],
            )
            write(held)


def _identify(args: argparse.Namespace) -> None:
    with TinyPfa.open(args.port) as pfa:
        print(pfa.version())
        print(pfa.info())


def _status(args: argparse.Namespace) -> None:
    with TinyPfa.open(args.port) as pfa:
        for name, value in pfa.settings().items():
            print(f"{name}: {value}")


def _open_configured(
    args: argparse.Namespace, *, start: bool, unit: Identity | None = None
) -> TinyPfa:
    """Open the port and set what a log depends on.  With `unit`, raises
    AnotherUnit, before anything is set, unless the unit there is that
    one."""
    pfa = TinyPfa.open(args.port)
    try:
        if unit is not None and (found := identity(pfa, args.port)) != unit:
            raise AnotherUnit(
                f"{args.port}: now {found}, where the log began with {unit}"
            )
        pfa.configure(
            tau_s=args.tau, decimation=args.decimation, frequency_hz=args.frequency
        )
        if start:
            pfa.start_log()
    except BaseException:
        pfa.close()
        raise
    return pfa


def _log(args: argparse.Namespace) -> None:
    args.out_dir.mkdir(parents=True, exist_ok=True)
    clock = LineClock(args.tau)
    # Before the file is made: a port refused leaves none.
    pfa = _open_configured(args, start=False)
    # The port is lost, and `pfa` closed.
    lost = False
    try:
        unit = identity(pfa, args.port)
        path = args.out_dir / LOG_NAME.format(datetime.datetime.now(datetime.UTC))
        with path.open("x", newline="") as out:
            begin(pfa, out, path=args.port)
            writer = csv.DictWriter(out, COLUMNS)
            writer.writeheader()
            print(path, file=sys.stderr)
            while True:
                try:
                    record(pfa, writer, out, clock)
                except serial.SerialException as error:
                    logger.warning("port lost: %s; reopening", error)
                    pfa.close()
                    lost = True
                    clock.resume()
                    pfa = _reopen(args, unit)
                    lost = False
    except KeyboardInterrupt:
        logger.info("interrupted")
    finally:
        if not lost:
            try:
                pfa.stop_log()
            except (TinyPfaError, serial.SerialException) as error:
                logger.error("log not turned off: %s; run log-off", error)
            pfa.close()


def _reopen(args: argparse.Namespace, unit: Identity) -> TinyPfa:
    """Open and configure the port, retrying until it comes back.  Raises
    AnotherUnit, with nothing set, if what comes back is not `unit`: the
    log is of one unit."""
    while True:
        time.sleep(REOPEN_DELAY_S)
        try:
            return _open_configured(args, start=True, unit=unit)
        except (TinyPfaError, serial.SerialException) as error:
            logger.warning("reopen failed: %s", error)


def _log_off(args: argparse.Namespace) -> None:
    with TinyPfa.open(args.port) as pfa:
        pfa.stop_log()


def _analyze(args: argparse.Namespace) -> None:
    from ee_instruments import tiny_pfa_analysis  # noqa: PLC0415

    tiny_pfa_analysis.analyze(
        args.log, step_window_s=args.step_window, timezone=args.timezone
    )


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    parser = argparse.ArgumentParser(
        description="A tinyPFA phase/frequency analyzer, by its USB serial console.",
        epilog=SI_EPILOG,
    )
    cli.add_config_argument(parser)
    parser.add_argument(
        "--port", help=f"serial port (default: [{CONFIG_SECTION}] {PORT} in --config)"
    )
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("identify", help="print the version and info")
    verb.set_defaults(act=_identify)
    verb = verbs.add_parser(
        "status", help="print tau, decimation, sweep, log and mode as set"
    )
    verb.set_defaults(act=_status)
    verb = verbs.add_parser(
        "log",
        help="set tau, decimation and frequency, start the USB log of unwrapped"
        " phase and write it to a CSV until interrupted; turns the log off at"
        " the end",
    )
    verb.add_argument("--tau", type=si_number, default=DEFAULT_TAU_S, metavar="S")
    verb.add_argument("--decimation", type=int, default=DEFAULT_DECIMATION)
    verb.add_argument(
        "--frequency", type=si_number, default=DEFAULT_FREQUENCY_HZ, metavar="HZ"
    )
    verb.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    verb.set_defaults(act=_log)
    verb = verbs.add_parser("log-off", help="stop the USB log")
    verb.set_defaults(act=_log_off)
    verb = verbs.add_parser(
        "analyze",
        help="plot a log's phase, frequency and ADEV, MDEV and TDEV; write"
        " the deviations and the steps found as CSV, beside the log",
    )
    verb.add_argument("log", type=Path)
    verb.add_argument(
        "--step-window",
        type=si_number,
        default=DEFAULT_STEP_WINDOW_S,
        metavar="S",
        help="averaging time each side of a frequency step"
        f" (default {DEFAULT_STEP_WINDOW_S:g})",
    )
    verb.add_argument(
        "--timezone",
        help="an IANA time zone; adds each step's local time",
    )
    verb.set_defaults(act=_analyze)
    args = parser.parse_args(arguments(argv))
    # Every verb but analyze opens the port.
    if args.act is not _analyze:
        args.port = cli.setting(args.port, args, section=CONFIG_SECTION, key=PORT)
    args.act(args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
