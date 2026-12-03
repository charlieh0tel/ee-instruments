"""Agilent E5810A LAN/GPIB gateway, by its web pages.

  e5810a [--host HOST] status
  e5810a [--host HOST] list
  e5810a [--host HOST] find [--timeout S]

Source: the pages of a gateway with firmware A.01.10, read as HTML;
tests/e5810a/ has copies.  Nothing here uses VXI-11.

- status: `/html/statuspage.html` (firmware revision, and a table of the
  clients connected, one row per session) and `/html/get_lan_config.html`
  (I/O timeout, LAN keepalive, GPIB address).  Plain GETs.
- list: the SICL addresses in the `devices` list of
  `/html/instrumentspage.html`, which is what the gateway lists; a
  plain GET, with no query, so no button of the page is pressed.  That
  the gateway then drives nothing on the bus is not checked (below).
- find: that page's Find button.  Its form (`deviceform`, method GET, no
  action, so the page's own address) is submitted with the hidden field
  `whichbutton` set to `find`; the other fields are `devices` (the address
  selected, left out here as when none is), `timeout` (s, 1 to 60, 2 on
  the page), `responsearea` (the history shown; empty here) and `instrcmd`
  (empty).  The answer is the same page with the list filled in.

Tried on a gateway with two instruments on its bus, an hour after a
third had been unplugged: listed() and find() each answered within 0.3 s
with the two.  So the list is of the bus as it is, not as a scan once left
it, and whether find()'s request starts a scan of its own is not
established (the page's JavaScript also writes "Looking for
instruments..." into `responsearea` first).  A scan addresses every
address of the bus, which disturbs whatever else is using it.  Not tried:
a bus with no instrument on it.

Also to check: the client table with no client, with several, and with a
lock held (one row, with an empty lock, is all that was seen); that a
plain GET of the instruments page drives nothing (its hidden
`whichbutton` holds the last action).

The other buttons of the page (`*IDN?`, device clear, send, query, read
STB, clear all pending operations) are not here.
"""

import argparse
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser

DEFAULT_HOST = "e5810a"
STATUS_PAGE = "/html/statuspage.html"
CONFIG_PAGE = "/html/get_lan_config.html"
INSTRUMENTS_PAGE = "/html/instrumentspage.html"
# The pages say iso-8859-1.
ENCODING = "iso-8859-1"
# How long a page may take, s.
HTTP_TIMEOUT_S = 15.0
# A find scans the bus before it answers: the least waited for it, s, and
# the addresses its timeout is taken to be spent on, the primary addresses
# of a GPIB.
FIND_HTTP_TIMEOUT_S = 180.0
FIND_ADDRESSES = 31
# The form's timeout, s: the page's default and its limits.
DEFAULT_FIND_TIMEOUT_S = 2
FIND_TIMEOUT_RANGE_S = (1, 60)
# The instruments form's list of addresses.
DEVICES = "devices"
# Labels of the settings read, as the pages spell them, blanks collapsed.
FIRMWARE_REVISION = "Firmware Revision:"
IO_TIMEOUT = "I/O Timeout (sec):"
LAN_KEEPALIVE = "LAN Keepalive (sec):"
GPIB_ADDRESS = "GPIB Address:"
# The first word of the client table's heading line.
CLIENT_HEADING = "Client"
# What the rule under the client table's heading is made of.
RULE = "-"
# The client table's columns.
CLIENT_COLUMNS = 5


class PageError(ValueError):
    """A page does not hold what was looked for."""


@dataclass(frozen=True)
class Client:
    """A row of the status page's connection table."""

    address: str
    session: int
    operation: str
    lock: str
    device: str

    def __str__(self) -> str:
        lock = f" lock {self.lock}" if self.lock else ""
        operation = self.operation or "idle"
        return f"{self.address} session {self.session} {operation}{lock} {self.device}"


@dataclass(frozen=True)
class Status:
    """What the status and configuration pages say."""

    firmware_revision: str
    io_timeout_s: int
    lan_keepalive_s: int
    gpib_address: int
    clients: tuple[Client, ...]


@dataclass(frozen=True)
class Instrument:
    """An entry of the instruments page's list: a SICL address, as
    `gpib0,11` (or `COM1,488`, the gateway's serial port)."""

    sicl_address: str
    host: str

    @property
    def resource_name(self) -> str:
        return f"TCPIP::{self.host}::{self.sicl_address}::INSTR"

    def __str__(self) -> str:
        return f"{self.sicl_address}  {self.resource_name}"


def _collapsed(text: str) -> str:
    """Runs of blanks, no-break spaces among them, as one space."""
    return " ".join(text.replace("\xa0", " ").split())


class _Page(HTMLParser):
    """The parts of a page read here: table cells, preformatted blocks and
    the options of each select.  End tags may be missing, as the pages'
    option tags' are."""

    def __init__(self, html: str) -> None:
        super().__init__(convert_charrefs=True)
        # Each table cell's text, blanks collapsed, in order.
        self.cells: list[str] = []
        # Each <pre> block's text as it is.
        self.blocks: list[str] = []
        # Select name -> its options' text, in order.
        self.options: dict[str, list[str]] = {}
        # Where text goes now: the open cell, block and select.
        self._cell = False
        self._block = False
        self._select: str | None = None
        self._option = False
        self.feed(html)
        self.close()
        self.cells = [_collapsed(cell) for cell in self.cells]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("td", "th"):
            self.cells.append("")
            self._cell = True
        elif tag == "pre":
            self.blocks.append("")
            self._block = True
        elif tag == "select":
            self._select = dict(attrs).get("name") or ""
            self.options.setdefault(self._select, [])
        elif tag == "option" and self._select is not None:
            self.options[self._select].append("")
            self._option = True

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th"):
            self._cell = False
        elif tag == "pre":
            self._block = False
        elif tag == "select":
            self._select, self._option = None, False
        elif tag == "option":
            self._option = False

    def handle_data(self, data: str) -> None:
        if self._block:
            self.blocks[-1] += data
        elif self._option and self._select is not None:
            self.options[self._select][-1] += data
        elif self._cell:
            self.cells[-1] += data

    def setting(self, label: str) -> str:
        """The cell after the one that says `label`."""
        for cell, value in zip(self.cells, self.cells[1:], strict=False):
            if cell == label:
                return value
        raise PageError(f"no {label!r} in the page")

    def number(self, label: str) -> int:
        value = self.setting(label)
        try:
            return int(value)
        except ValueError as error:
            raise PageError(f"{label} {value!r} is not a number") from error


def _parse_clients(html: str) -> tuple[Client, ...]:
    """The rows of the status page's connection table.  Columns are where
    the rule under the heading puts them, since a row's lock may be empty.
    A row that does not fit is skipped, and said on stderr."""
    for block in _Page(html).blocks:
        lines = [line for line in block.splitlines() if line.strip()]
        if lines and lines[0].split()[:1] == [CLIENT_HEADING]:
            break
    else:
        raise PageError("no client table in the page")
    if len(lines) < 2 or set(lines[1].split()[0]) != {RULE}:
        raise PageError(f"no rule under the client table's heading: {lines[1:2]}")
    starts = [
        i
        for i, c in enumerate(lines[1])
        if c == RULE and (i == 0 or lines[1][i - 1] != RULE)
    ]
    if len(starts) != CLIENT_COLUMNS:
        raise PageError(f"the client table has {len(starts)} columns")
    clients = []
    for line in lines[2:]:
        fields = [
            line[start:end].strip()
            for start, end in zip(starts, [*starts[1:], None], strict=True)
        ]
        address, session, operation, lock, device = fields
        if not address or not session.isdecimal():
            print(f"skipped client row {line!r}", file=sys.stderr)
            continue
        clients.append(Client(address, int(session), operation, lock, device))
    return tuple(clients)


def parse_status(status_html: str, config_html: str) -> Status:
    """Raises PageError for a page without one of the settings."""
    config = _Page(config_html)
    return Status(
        firmware_revision=_Page(status_html).setting(FIRMWARE_REVISION),
        io_timeout_s=config.number(IO_TIMEOUT),
        lan_keepalive_s=config.number(LAN_KEEPALIVE),
        gpib_address=config.number(GPIB_ADDRESS),
        clients=_parse_clients(status_html),
    )


def _parse_instruments(html: str, host: str) -> tuple[Instrument, ...]:
    """The addresses in the instruments page's list, in its order.  Raises
    PageError for a page without the list."""
    options = _Page(html).options.get(DEVICES)
    if options is None:
        raise PageError(f"no {DEVICES!r} list in the page")
    return tuple(
        Instrument(address, host) for option in options if (address := option.strip())
    )


def _find_query(*, timeout_s: int = DEFAULT_FIND_TIMEOUT_S) -> str:
    """The query string the page's form makes of its Find button."""
    low, high = FIND_TIMEOUT_RANGE_S
    if not low <= timeout_s <= high:
        raise ValueError(f"timeout {timeout_s} s: the page takes {low} to {high}")
    return urllib.parse.urlencode(
        {
            "whichbutton": "find",
            "timeout": timeout_s,
            "responsearea": "",
            "instrcmd": "",
        }
    )


def _find_http_timeout_s(*, timeout_s: int) -> float:
    """How long a find's answer is waited for: the form's timeout at every
    address and a page's own time, and FIND_HTTP_TIMEOUT_S at least."""
    return max(FIND_HTTP_TIMEOUT_S, timeout_s * FIND_ADDRESSES + HTTP_TIMEOUT_S)


def fetch(
    host: str, path: str, *, query: str = "", timeout_s: float = HTTP_TIMEOUT_S
) -> str:
    """A page of the gateway.  Raises OSError if it cannot be had."""
    url = f"http://{host}{path}" + (f"?{query}" if query else "")
    with urllib.request.urlopen(url, timeout=timeout_s) as response:
        body: bytes = response.read()
    return body.decode(ENCODING)


def status(host: str = DEFAULT_HOST) -> Status:
    return parse_status(fetch(host, STATUS_PAGE), fetch(host, CONFIG_PAGE))


def listed(host: str = DEFAULT_HOST) -> tuple[Instrument, ...]:
    """The instruments the gateway lists, by a plain GET of the
    instruments page."""
    return _parse_instruments(fetch(host, INSTRUMENTS_PAGE), host)


def find(
    host: str = DEFAULT_HOST, *, timeout_s: int = DEFAULT_FIND_TIMEOUT_S
) -> tuple[Instrument, ...]:
    """Have the gateway scan its bus, and the instruments it then lists.
    A scan addresses every address of the bus."""
    page = fetch(
        host,
        INSTRUMENTS_PAGE,
        query=_find_query(timeout_s=timeout_s),
        timeout_s=_find_http_timeout_s(timeout_s=timeout_s),
    )
    return _parse_instruments(page, host)


def _status(args: argparse.Namespace) -> int:
    found = status(args.host)
    print(f"firmware revision: {found.firmware_revision}")
    print(f"I/O timeout: {found.io_timeout_s} s")
    print(f"LAN keepalive: {found.lan_keepalive_s} s")
    print(f"GPIB address: {found.gpib_address}")
    print(f"clients: {len(found.clients)}")
    for client in found.clients:
        print(f"  {client}")
    return 0


def _print_instruments(instruments: tuple[Instrument, ...]) -> int:
    for instrument in instruments:
        print(instrument)
    if not instruments:
        print("no instruments listed", file=sys.stderr)
    return 0 if instruments else 1


def _list(args: argparse.Namespace) -> int:
    return _print_instruments(listed(args.host))


def _find(args: argparse.Namespace) -> int:
    return _print_instruments(find(args.host, timeout_s=args.timeout))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An Agilent E5810A LAN/GPIB gateway, by its web pages."
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"default {DEFAULT_HOST}")
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser(
        "status", help="firmware revision, timeouts, GPIB address and clients"
    )
    verb.set_defaults(act=_status)
    verb = verbs.add_parser("list", help="the instruments the gateway lists on its bus")
    verb.set_defaults(act=_list)
    verb = verbs.add_parser(
        "find",
        help="scan the bus and list the instruments: the gateway addresses"
        " every bus address",
    )
    verb.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_FIND_TIMEOUT_S,
        metavar="S",
        help="the gateway's timeout for each instrument, {} to {} (default {})".format(
            *FIND_TIMEOUT_RANGE_S, DEFAULT_FIND_TIMEOUT_S
        ),
    )
    verb.set_defaults(act=_find)
    args = parser.parse_args(argv)
    try:
        return int(args.act(args))
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    except OSError as error:
        print(f"{args.host}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
