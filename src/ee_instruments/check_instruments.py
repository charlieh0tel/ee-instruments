"""Check that the instruments of the site's settings are there.

    check_instruments [--config FILE] [TABLE ...]

Each table of the settings file (ee_instruments.config), or each TABLE
named, is an instrument: its driver connects to it at the table's address
(scpi.Connection.connect()) and asks for its identity.  A line is
printed for each: the table, the address, and the identity answered or
one of

    opened: no identity query    the driver has none; nothing was asked
    listening: no identity query as that, and something listens at its GPIB
                                 address
    polled: WHY                  it answered a serial poll; WHY says what its
                                 identity query would do
    skipped: WHY                 not contacted
    in use: ...                  its serial port is another program's; not
                                 contacted
    timeout: ...                 opened, or not, and no answer in time
    refused: ...                 the connection was refused
    no such resource: ...        no such port or device, or a host name
                                 that does not resolve
    nothing listens              no instrument at its GPIB address
    failed: ...                  anything else, as the driver reports it

A driver's own error on opening or identifying (DRIVER_ERRORS) is such a
line, and the tables after it are checked.  A failure's text is one line
of printing ASCII, of MAX_FAILURE_LENGTH characters at most: a longer one
ends in TRUNCATED.  It leaves out the address where a driver's message
begins with it: the line has it.  The exit status is 1 if any line is one of the last
five, else 0.

A gateway is asked first whether anything listens at a GPIB instrument's
address (vxi11_link.has_listener()), and one where nothing does is not
opened.  A gateway that does not say, which a line on stderr tells, leaves
the driver to find out: `opened: no identity query` then says only that the
gateway took the address.

Tables that share an address are named in a warning on stderr before
anything is opened, and each is checked: they are one instrument with two
drivers, or two instruments set to one GPIB address, which answer for
neither.

The tables are checked in parallel lanes (ee_instruments.lanes), one at a
time in each: a lane for each host, whatever its case, that is a LAN
instrument's or a gateway's, its GPIB instruments and its web page; for each
GPIB board; and one for the rest of this machine, its serial ports and USB.
A host under two names, or a name and an address, is two lanes.  The lines
are printed in the settings' order, each as soon as it and those before it
are known; stderr's come as they come.  Ctrl-C closes what is open, for
CLOSE_TIMEOUT_S at most, and a second one ends at once.

After a timeout behind a gateway (a resource of a host's GPIB device), the
next table behind the same host is not opened until scpi.GATEWAY_BUSY_S
after it, which a line on stderr says: an E5810A is busy that long after
a timed-out read, and fails what is sent it.

Only the addresses in the file are contacted: nothing is scanned or
broadcast.  A table no driver is named for, and a table without its
address, fail.  A TABLE named that the file lacks is refused before
anything is opened.

Nothing is sent but the bus commands of the gateway's question, the identity
query, and go to local to a GPIB instrument: no device clear, and no
read of the error queue.  A measurement in progress goes on, as far as the
instrument lets it with a query sent it, and the errors queued stay.

    the VISA instruments but these       `*IDN?`
    hp_8753a, hp_8753d                   `IDN?`
    hp_8560e                             `ID?`
    hp_5334                              a serial poll: its identity query,
                                         `ID`, restarts the measurement and
                                         zeroes a totalize count
    hp_436a, hp_8662a                    none: no identity query
    e5810a                               an HTTP GET of its status page; no
                                         identity query
    tiny_pfa                             the port opened; `version`; `in use`,
                                         with neither, while a `tiny_pfa log`
                                         runs
    labjack_t7                           Modbus reads of its identity
                                         registers, and only with a `host`:
                                         a serial number alone is found by
                                         a broadcast, so it is skipped
    peak_dca75                           a STATE frame
    analog_discovery_3                   skipped unless named as a TABLE:
                                         libdwf probes every FTDI device of
                                         the machine to list its own

An answer left unread from before is read in the identity's place: it is
dropped, which a line on stderr says, and the next read, MAX_STALE_ANSWERS
at most.  An IEEE 488.2 instrument may instead drop it itself, and queue a
query error.

A GPIB instrument connected to, on a board or behind a gateway, is returned
to local as its check ends, whether it answered or failed, within
LOCAL_TIMEOUT_S an attempt: after a read that timed out an E5810A fails the
first, so there are LOCAL_ATTEMPTS.  One that cannot be returned is a warning
on stderr, and its line is what it was, but `failed` for a 436A or an 8662A,
whose driver has it a failure.  Ctrl-C leaves the instrument it
interrupts in remote.  One that the gateway says listens and refuses a
connection to is left in remote too.

Each driver has its own timeout (its `TIMEOUT_S`, scpi's 10 s unless it
sets one; e5810a.HTTP_TIMEOUT_S; labjack_t7.TIMEOUT_S), as in its own
command: an instrument that is not there takes that long, or pyvisa-py's
own time to connect.
"""

import argparse
import errno
import http.client
import logging
import re
import socket
import sys
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import closing, contextmanager
from dataclasses import dataclass
from enum import Enum
from functools import partial
from typing import NoReturn

import pyvisa
from pyvisa.constants import StatusCode
from pyvisa_py.protocols import rpc, vxi11

from ee_instruments import (
    analog_discovery_3,
    cli,
    e5810a,
    hp_436a,
    hp_4263b,
    hp_5334,
    hp_8560e,
    hp_8662a,
    hp_8753a,
    hp_8753d,
    hp_33120a,
    hp_34401a,
    hp_34970a,
    hp_53132a,
    hp_e3631a,
    hp_e4418b,
    keithley_2015,
    keysight_33500b,
    keysight_53230a,
    keysight_b2901a,
    keysight_mso,
    labjack_t7,
    peak_dca75,
    rs_smb100a,
    siglent_spd1000x,
    siglent_ssa3000x,
    tiny_gtc,
    tiny_pfa,
    vxi11_link,
)
from ee_instruments.config import HOST, PORT, RESOURCE, SERIAL, Config
from ee_instruments.lanes import Lane, Task, pause, running
from ee_instruments.scpi import (
    GATEWAY_BUSY_S,
    Connection,
    gateway_host,
    gpib_board,
    lan_host,
    on_gpib,
)
from ee_instruments.serial_port import PortInUse
from ee_instruments.units import MS_PER_S

logger = logging.getLogger(__name__)

# Shown for a table with no address.
NO_ADDRESS = "-"
# What a line says of an instrument whose driver has no identity query.
NO_IDENTITY = "opened: no identity query"
# The same, where something is known to listen at its GPIB address.
LISTENING = "listening: no identity query"
# What a line says of a 5334, which is not asked for its identity.
POLLED = "polled: its identity query restarts a measurement"
# What a line says of a GPIB address where nothing listens.
NOTHING_LISTENS = "nothing listens"
# What begins a line's text for an instrument not contacted.
SKIPPED = "skipped"
# The same, for one whose serial port another program has.
IN_USE = "in use"
# What begins a line's text for a failure, by its kind.
TIMEOUT = "timeout"
REFUSED = "refused"
NO_RESOURCE = "no such resource"
FAILED = "failed"
# The lane of what is connected to this machine but to a GPIB board: its
# serial ports and USB, where libdwf probes every FTDI device.
MACHINE = "this machine"
# How long Ctrl-C waits for the instruments being checked to be closed: a
# pyvisa-py select, then its 5 s for a VXI-11 link's end.
CLOSE_TIMEOUT_S = 8.0
# Between a line's columns.
COLUMN_GAP = "  "
# Between the parts of a failure's text: its kind, and the error's and
# its cause's messages, each of which a driver may begin with its address.
PART_GAP = ": "
# The most characters of a failure's text, and what ends one cut to that.
MAX_FAILURE_LENGTH = 120
TRUNCATED = " ..."
# How an identity begins, `*IDN?`'s and an 8753's `IDN?`'s: the maker, in
# letters, then three fields or more.  No reading begins so.
IDN = re.compile(r"[A-Za-z][^,]*(,[^,]*){3}")
# The most answers left unread from before that are dropped for an identity.
MAX_STALE_ANSWERS = 10
# How long an instrument's return to local may take, and how often it is
# tried.
LOCAL_TIMEOUT_S = 2.0
LOCAL_ATTEMPTS = 2
# What a driver raises for its instrument or its connection.  The drivers'
# own errors share no base class but are each one of cli.REPORTED; the
# rest are what the libraries under them raise that is none of those:
# pyvisa-py's for a VXI-11 link, and http.client's for a gateway's page.
DRIVER_ERRORS = (
    *cli.REPORTED,
    rpc.RPCError,
    vxi11.Vxi11Error,
    http.client.HTTPException,
)


class Outcome(Enum):
    """What came of checking an instrument."""

    # Its identity query was answered.
    ANSWERED = "answered"
    # Its driver connected to it, and has no identity query or did not ask.
    OPENED = "opened"
    # Not contacted.
    SKIPPED = "skipped"
    # Not opened, or no answer.
    FAILED = "failed"


@dataclass(frozen=True)
class Result:
    """A table's line."""

    table: str
    # The table's address, or NO_ADDRESS.
    address: str
    outcome: Outcome
    # The identity answered, or why there is none.
    text: str
    # Failed, as a TIMEOUT.
    timed_out: bool = False


class NotContacted(Exception):
    """An instrument that is checked only by what is not to be done; the
    message says why."""


class NotIdentified(Exception):
    """An instrument that is there and is not asked for its identity; the
    message is its line's text."""


# The identity of a table's instrument: the settings, the table and its
# address, None if the table has none, to the answer, None if the driver
# has no identity query.  Raises NotContacted for one skipped, and
# NotIdentified for one there and not asked.
Identify = Callable[[Config, str, str | None], str | None]


@dataclass(frozen=True)
class Kind:
    """How a table's instrument is addressed and identified."""

    # The table's key with the address.
    key: str
    identify: Identify
    # Why it is contacted only when its table is named; empty if always.
    named_only: str = ""


def _required(settings: Config, table: str, key: str, address: str | None) -> str:
    """`address`.  Raises ConfigError if the table has none."""
    if address is None:
        raise settings.missing(f"[{table}] {key}")
    return address


def _return_to_local(instrument: Connection) -> None:
    """A GPIB instrument back to its front panel, a failure logged; nothing
    for any other."""
    if not on_gpib(instrument.resource_name) or instrument.inst is None:
        return
    instrument.inst.timeout = LOCAL_TIMEOUT_S * MS_PER_S
    for attempt in range(1, LOCAL_ATTEMPTS + 1):
        try:
            instrument.local()
        except DRIVER_ERRORS as error:
            if not _reported(error):
                raise
            if attempt == LOCAL_ATTEMPTS:
                logger.warning(
                    "%s: not returned to local: %s",
                    instrument.resource_name,
                    one_line(cli.describe(error)),
                )
        else:
            return


@contextmanager
def _connected(
    driver: type[Connection], settings: Config, table: str, address: str | None
) -> Iterator[Connection]:
    """The VISA instrument of `table`, connected to, and returned to local
    and closed however what is within ends, but closed alone on Ctrl-C."""
    instrument = driver.at(_required(settings, table, RESOURCE, address))
    with closing(instrument.connect()):
        try:
            yield instrument
        except Exception:
            _return_to_local(instrument)
            raise
        _return_to_local(instrument)


def _identity(instrument: Connection, pattern: re.Pattern[str]) -> str | None:
    """The instrument's identity, which `pattern` begins, the answers left
    unread from before dropped; None if the driver has no identity query.
    Raises ValueError for an identity the driver is not for, or for none
    within MAX_STALE_ANSWERS, and TimeoutError if no answer comes."""
    if not isinstance(instrument, cli.Identified):
        return None
    answer = instrument.identity()
    dropped = 0
    while not pattern.match(answer):
        if dropped == MAX_STALE_ANSWERS:
            raise ValueError(f"no identity, but {answer!r}")
        dropped += 1
        logger.warning("%s: dropped stale output %r", instrument.resource_name, answer)
        try:
            answer = instrument.read()
        except TimeoutError as error:
            raise TimeoutError(f"no identity, but {answer!r}") from error
    instrument.check_identity(answer)
    return answer


def _visa(driver: type[Connection], *, pattern: re.Pattern[str] = IDN) -> Kind:
    """A VISA instrument of `driver`, whose identity `pattern` begins."""

    def identify(settings: Config, table: str, address: str | None) -> str | None:
        with _connected(driver, settings, table, address) as instrument:
            return _identity(instrument, pattern)

    return Kind(RESOURCE, identify)


def _polled(settings: Config, table: str, address: str | None) -> NoReturn:
    with _connected(Connection, settings, table, address) as instrument:
        instrument.serial_poll()
    raise NotIdentified(POLLED)


def _gateway(settings: Config, table: str, address: str | None) -> None:
    host = _required(settings, table, HOST, address)
    e5810a.fetch(host, e5810a.STATUS_PAGE)


def _phase_analyzer(settings: Config, table: str, address: str | None) -> str:
    with tiny_pfa.TinyPfa.open(_required(settings, table, PORT, address)) as pfa:
        return pfa.version()


def _labjack(settings: Config, table: str, address: str | None) -> str:
    if address is None:
        raise NotContacted(f"no {HOST}: a serial number alone is found by a broadcast")
    serial = settings.optional_whole(table, SERIAL)
    with labjack_t7.connect(host=address, serial=serial) as t7:
        return t7.identity()


def _discovery(settings: Config, table: str, address: str | None) -> str:
    with analog_discovery_3.connect(serial=address) as device:
        return device.identity()


def _semiconductor_analyzer(settings: Config, table: str, address: str | None) -> str:
    with peak_dca75.connect(serial=address, any_firmware=True) as unit:
        return unit.identity()


# Each table's instrument.
KINDS: dict[str, Kind] = {
    analog_discovery_3.CONFIG_SECTION: Kind(
        SERIAL,
        _discovery,
        named_only="libdwf probes every FTDI device; name the table to check it",
    ),
    e5810a.CONFIG_SECTION: Kind(HOST, _gateway),
    hp_33120a.CONFIG_SECTION: _visa(hp_33120a.HP33120A),
    hp_34401a.CONFIG_SECTION: _visa(hp_34401a.HP34401A),
    hp_34970a.CONFIG_SECTION: _visa(hp_34970a.HP34970A),
    hp_4263b.CONFIG_SECTION: _visa(hp_4263b.HP4263B),
    hp_436a.CONFIG_SECTION: _visa(hp_436a.HP436A),
    hp_53132a.CONFIG_SECTION: _visa(hp_53132a.HP53132A),
    hp_5334.CONFIG_SECTION: Kind(RESOURCE, _polled),
    hp_8560e.CONFIG_SECTION: _visa(hp_8560e.HP8560E, pattern=hp_8560e.MODEL_NUMBER),
    hp_8662a.CONFIG_SECTION: _visa(hp_8662a.MODELS[hp_8662a.DEFAULT_MODEL]),
    hp_8753a.CONFIG_SECTION: _visa(hp_8753a.HP8753A),
    hp_8753d.CONFIG_SECTION: _visa(hp_8753d.HP8753D),
    hp_e3631a.CONFIG_SECTION: _visa(hp_e3631a.HPE3631A),
    hp_e4418b.CONFIG_SECTION: _visa(hp_e4418b.HPE4418B),
    keithley_2015.CONFIG_SECTION: _visa(keithley_2015.Keithley2015),
    keysight_33500b.CONFIG_SECTION: _visa(keysight_33500b.Keysight33500B),
    keysight_53230a.CONFIG_SECTION: _visa(keysight_53230a.Keysight53230A),
    keysight_b2901a.CONFIG_SECTION: _visa(keysight_b2901a.KeysightB2901A),
    keysight_mso.CONFIG_SECTION: _visa(keysight_mso.KeysightMSO),
    labjack_t7.CONFIG_SECTION: Kind(HOST, _labjack),
    peak_dca75.CONFIG_SECTION: Kind(SERIAL, _semiconductor_analyzer),
    rs_smb100a.CONFIG_SECTION: _visa(rs_smb100a.RhodeSchwarzSMB100A),
    siglent_spd1000x.CONFIG_SECTION: _visa(siglent_spd1000x.SiglentSPD1000X),
    siglent_ssa3000x.CONFIG_SECTION: _visa(siglent_ssa3000x.SiglentSSA3000X),
    tiny_gtc.CONFIG_SECTION: _visa(tiny_gtc.TinyGtc),
    tiny_pfa.CONFIG_SECTION: Kind(PORT, _phase_analyzer),
}


def _chain(error: BaseException) -> Iterator[BaseException]:
    """The error, then what it was raised from or while handling, in turn."""
    seen: set[int] = set()
    link: BaseException | None = error
    while link is not None and id(link) not in seen:
        seen.add(id(link))
        yield link
        link = link.__cause__ or link.__context__


def _failure_kind(error: BaseException) -> str:
    """TIMEOUT, REFUSED or NO_RESOURCE, by the first error of the chain
    that is one; else FAILED."""
    for link in _chain(error):
        code = link.error_code if isinstance(link, pyvisa.errors.VisaIOError) else None
        number = link.errno if isinstance(link, OSError) else None
        if isinstance(link, TimeoutError) or code == StatusCode.error_timeout:
            return TIMEOUT
        if number == errno.ECONNREFUSED:
            return REFUSED
        if (
            isinstance(link, socket.gaierror)
            or number == errno.ENOENT
            or code == StatusCode.error_resource_not_found
        ):
            return NO_RESOURCE
    return FAILED


def failure(error: BaseException, *, address: str | None = None) -> str:
    """A failure's text: its kind, then the error as a command reports it,
    less each part of that which is `address` alone, as a driver begins
    its messages; the kind alone if nothing is left."""
    parts = cli.describe(error).split(PART_GAP)
    return PART_GAP.join(
        [_failure_kind(error), *(part for part in parts if part != address)]
    )


def _reported(error: Exception) -> bool:
    """Whether the error is an instrument's failure, not the program's:
    one of DRIVER_ERRORS, or the bare Exception pyvisa-py raises for a
    socket or a VXI-11 link it cannot open (pyvisa_py/tcpip.py)."""
    if isinstance(error, cli.UNREPORTED):
        return False
    return isinstance(error, DRIVER_ERRORS) or type(error) is Exception


def one_line(text: str) -> str:
    """`text` on a line: each run of blanks a space, and any other
    character that is not printing ASCII as its escape."""
    return "".join(
        char
        if char.isascii() and char.isprintable()
        else char.encode("unicode_escape").decode("ascii")
        for char in " ".join(text.split())
    )


def shortened(text: str) -> str:
    """`text`, cut to MAX_FAILURE_LENGTH with TRUNCATED at its end if it is
    longer."""
    if len(text) <= MAX_FAILURE_LENGTH:
        return text
    return text[: MAX_FAILURE_LENGTH - len(TRUNCATED)] + TRUNCATED


def address(settings: Config, table: str) -> str:
    """The address of `table` as its line shows it; NO_ADDRESS if it has
    none, no driver is named for it, or it is not a string."""
    kind = KINDS.get(table)
    if kind is None:
        return NO_ADDRESS
    try:
        return settings.optional_string(table, kind.key) or NO_ADDRESS
    except ValueError:
        return NO_ADDRESS


def shared_addresses(settings: Config, tables: list[str]) -> dict[str, list[str]]:
    """Each address that more than one of `tables` has, whatever its case,
    as the first of them has it, to those tables in order."""
    sharing: dict[str, list[str]] = {}
    for table in tables:
        if (shown := address(settings, table)) != NO_ADDRESS:
            sharing.setdefault(shown.casefold(), []).append(table)
    return {
        address(settings, found[0]): found
        for found in sharing.values()
        if len(found) > 1
    }


def check(settings: Config, table: str, *, named: bool) -> Result:
    """Check the instrument of `table`; `named` if the command names the
    table."""
    shown = address(settings, table)
    kind = KINDS.get(table)
    if kind is None:
        text = f"{FAILED}: no driver is named {table}"
        return Result(table, shown, Outcome.FAILED, text)
    if kind.named_only and not named:
        text = f"{SKIPPED}: {kind.named_only}"
        return Result(table, shown, Outcome.SKIPPED, text)
    listening: bool | None = None
    try:
        if gateway_host(shown) is not None:
            listening = vxi11_link.has_listener(shown)
            if listening is False:
                return Result(table, shown, Outcome.FAILED, NOTHING_LISTENS)
        identity = kind.identify(
            settings, table, settings.optional_string(table, kind.key)
        )
    except NotIdentified as found:
        return Result(table, shown, Outcome.OPENED, str(found))
    except NotContacted as skipped:
        return Result(table, shown, Outcome.SKIPPED, f"{SKIPPED}: {skipped}")
    except PortInUse as held:
        # The instrument is presumably there: not a failure.
        parts = str(held).split(PART_GAP)
        text = PART_GAP.join([IN_USE, *(part for part in parts if part != shown)])
        return Result(table, shown, Outcome.SKIPPED, one_line(text))
    # Narrowed by _reported(): pyvisa-py's bare Exception is among them.
    except Exception as error:
        if not _reported(error):
            raise
        said = failure(error, address=None if shown == NO_ADDRESS else shown)
        text = shortened(one_line(said))
        timed_out = _failure_kind(error) == TIMEOUT
        return Result(table, shown, Outcome.FAILED, text, timed_out=timed_out)
    if identity is None:
        text = LISTENING if listening else NO_IDENTITY
        return Result(table, shown, Outcome.OPENED, text)
    return Result(table, shown, Outcome.ANSWERED, one_line(identity))


def lane(settings: Config, table: str) -> str:
    """What the instrument of `table` shares with others, which are checked
    one at a time: a host's name in lower case, a GPIB board, or MACHINE for
    the rest that is connected here; NO_ADDRESS for a table that nothing is
    contacted for."""
    kind = KINDS.get(table)
    if kind is None or kind.key in (PORT, SERIAL):
        return NO_ADDRESS if kind is None else MACHINE
    shown = address(settings, table)
    if shown == NO_ADDRESS:
        return NO_ADDRESS
    host = shown if kind.key == HOST else lan_host(shown)
    if host is not None:
        return host.casefold()
    board = gpib_board(shown)
    return MACHINE if board is None else f"GPIB{board}"


def _has_session(table: str) -> bool:
    """Whether checking `table` opens a VISA session, which is to be closed
    even on Ctrl-C."""
    kind = KINDS.get(table)
    return kind is not None and kind.key == RESOURCE


class _Checks:
    """The checks of one lane, made in turn."""

    def __init__(self, settings: Config, *, named: list[str]) -> None:
        self._settings = settings
        # The tables the command names.
        self._named = named
        # When, by time.monotonic(), the lane's gateway is no longer busy.
        self._busy_until = 0.0

    def check(self, table: str) -> Result:
        """check(), once the gateway the table is behind, if any, is no
        longer busy from a timeout."""
        gateway = gateway_host(address(self._settings, table))
        if gateway is not None:
            wait_s = self._busy_until - time.monotonic()
            if wait_s > 0:
                # In one write, as another lane may write too.
                sys.stderr.write(
                    f"{gateway}: busy after a timeout, waiting {wait_s:.0f} s\n"
                )
                pause(wait_s)
        result = check(self._settings, table, named=table in self._named)
        if gateway is not None and result.timed_out:
            self._busy_until = time.monotonic() + GATEWAY_BUSY_S
        return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check that the instruments of the site's settings are there:"
        " each is connected to and asked for its identity, with no device clear"
        " and its error queue left as it is.  Only the"
        " addresses in the settings are contacted."
    )
    cli.add_config_argument(parser)
    parser.add_argument(
        "tables",
        nargs="*",
        metavar="TABLE",
        help="a table of the settings to check (default: every table, but"
        f" [{analog_discovery_3.CONFIG_SECTION}], which is checked only when"
        " named: libdwf probes every FTDI device of the machine)",
    )
    args = parser.parse_args(argv)
    settings = Config.load(args.config)
    for table in args.tables:
        if table not in settings.tables:
            raise settings.missing(f"[{table}]")
    tables = list(dict.fromkeys(args.tables)) or list(settings.tables)
    if not tables:
        print(f"no instrument in {settings.path}", file=sys.stderr)
        return 0
    for shared, sharing in shared_addresses(settings, tables).items():
        print(f"warning: {' and '.join(sharing)} share {shared}", file=sys.stderr)
    addresses = [address(settings, table) for table in tables]
    table_width = max(map(len, tables))
    address_width = max(map(len, addresses))
    lanes: dict[str, _Checks] = {}
    tasks: dict[str, list[Task[Result]]] = {}
    results: list[Future[Result]] = []
    for table in tables:
        name = lane(settings, table)
        checks = lanes.setdefault(name, _Checks(settings, named=args.tables))
        task = Task(partial(checks.check, table), holds=_has_session(table))
        tasks.setdefault(name, []).append(task)
        results.append(task.result)
    failed = 0
    with running(
        [Lane(name, tasks[name]) for name in lanes], close_timeout_s=CLOSE_TIMEOUT_S
    ):
        for pending in results:
            result = pending.result()
            print(
                result.table.ljust(table_width),
                result.address.ljust(address_width),
                result.text,
                sep=COLUMN_GAP,
                flush=True,
            )
            failed += result.outcome is Outcome.FAILED
    if failed:
        print(f"{failed} of {len(tables)} did not answer", file=sys.stderr)
        return cli.FAILED
    return 0
