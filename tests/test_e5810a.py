import io
import urllib.request
from pathlib import Path

import pytest

from ee_instruments import e5810a
from ee_instruments.config import Config, ConfigError
from ee_instruments.e5810a import (
    Client,
    Instrument,
    PageError,
    Status,
    _find_query,
    _parse_clients,
    _parse_instruments,
    main,
    parse_status,
)

# Pages of a gateway with firmware A.01.10, its host name, addresses and
# serial number replaced.
PAGES = Path(__file__).parent / "e5810a"
STATUS_HTML = (PAGES / "statuspage.html").read_text()
CONFIG_HTML = (PAGES / "get_lan_config.html").read_text()
INSTRUMENTS_HTML = (PAGES / "instrumentspage.html").read_text()
HOST = "gateway"
CLIENT = Client("192.0.2.21", 1, "WRITE", "", "gpib0,11")
# The client table's heading and rule, as the page has them.
TABLE = (
    "<pre>\n"
    "Client IP Addr  Session ID Operation Lock Device/Intf   \n"
    "--------------- ---------- --------- ---- -----------   \n"
    "{rows}</pre>"
)


# A page with another select before the list, and no end tags.
TWO_SELECTS = (
    '<select name="other"><option>x</select>'
    '<select name="devices"><option selected>gpib0,1\n<option>gpib0,2'
)


class FakeGateway:
    """urlopen() for a gateway's pages, by path; keeps each URL asked."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.pages = {
            e5810a.STATUS_PAGE: STATUS_HTML,
            e5810a.CONFIG_PAGE: CONFIG_HTML,
            e5810a.INSTRUMENTS_PAGE: INSTRUMENTS_HTML,
        }
        # (URL, timeout) of each request, in order.
        self.requests: list[tuple[str, float]] = []
        monkeypatch.setattr(urllib.request, "urlopen", self.urlopen)

    def urlopen(self, url: str, timeout: float) -> io.BytesIO:
        self.requests.append((url, timeout))
        path = url.removeprefix(f"http://{HOST}").partition("?")[0]
        if path not in self.pages:
            raise OSError(f"no page {url}")
        return io.BytesIO(self.pages[path].encode(e5810a.ENCODING))


@pytest.fixture
def gateway(monkeypatch: pytest.MonkeyPatch) -> FakeGateway:
    return FakeGateway(monkeypatch)


def test_status_of_the_saved_pages() -> None:
    assert parse_status(STATUS_HTML, CONFIG_HTML) == Status(
        firmware_revision="A.01.10",
        io_timeout_s=120,
        lan_keepalive_s=7200,
        gpib_address=21,
        clients=(CLIENT,),
    )


def test_a_page_without_a_setting_raises() -> None:
    with pytest.raises(PageError, match="I/O Timeout"):
        parse_status(STATUS_HTML, CONFIG_HTML.replace("I/O Timeout", "Timeout"))
    with pytest.raises(PageError, match="Firmware Revision"):
        parse_status("<html></html>", CONFIG_HTML)


def test_a_setting_that_is_not_a_number_raises() -> None:
    config = "<td>GPIB Address:<td>none<td>" + CONFIG_HTML
    with pytest.raises(PageError, match="GPIB Address: 'none' is not a number"):
        parse_status(STATUS_HTML, config)


def test_clients_with_a_lock_and_without_and_idle() -> None:
    rows = (
        "192.0.2.21              1  WRITE          gpib0,11\n"
        "192.0.2.200            12  READ      YES  gpib0,3\n"
        "\n"
        "192.0.2.7               3                 COM1,488\n"
    )
    assert _parse_clients(TABLE.format(rows=rows)) == (
        CLIENT,
        Client("192.0.2.200", 12, "READ", "YES", "gpib0,3"),
        Client("192.0.2.7", 3, "", "", "COM1,488"),
    )
    assert str(CLIENT) == "192.0.2.21 session 1 WRITE gpib0,11"


def test_no_clients() -> None:
    assert _parse_clients(TABLE.format(rows="")) == ()


def test_a_row_that_does_not_fit_is_skipped_and_said(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rows = "No clients connected\n192.0.2.21              1  WRITE          gpib0,11\n"
    assert _parse_clients(TABLE.format(rows=rows)) == (CLIENT,)
    assert "skipped client row 'No clients connected'" in capsys.readouterr().err


@pytest.mark.parametrize(
    "html, message",
    [
        ("<html><pre>uptime</pre></html>", "no client table"),
        ("<pre>Client IP Addr\n192.0.2.21 1</pre>", "no rule"),
        ("<pre>Client IP Addr\n</pre>", "no rule"),
        ("<pre>Client IP Addr\n----- -----\n</pre>", "2 columns"),
    ],
)
def test_a_client_table_of_another_shape_raises(html: str, message: str) -> None:
    with pytest.raises(PageError, match=message):
        _parse_clients(html)


def test_instruments_of_the_saved_page() -> None:
    instruments = _parse_instruments(INSTRUMENTS_HTML, HOST)
    assert [i.sicl_address for i in instruments] == ["COM1,488", "gpib0,3", "gpib0,11"]
    assert instruments[2].resource_name == "TCPIP::gateway::gpib0,11::INSTR"
    assert str(instruments[1]) == "gpib0,3  TCPIP::gateway::gpib0,3::INSTR"


@pytest.mark.parametrize(
    "html, addresses",
    [
        ('<select name="devices" size="14"></select>', []),
        (
            "<SELECT NAME=devices><OPTION>gpib0,5</OPTION><option> </SELECT>",
            ["gpib0,5"],
        ),
        (
            TWO_SELECTS,
            ["gpib0,1", "gpib0,2"],
        ),
    ],
)
def test_instruments_of_other_markup(html: str, addresses: list[str]) -> None:
    assert _parse_instruments(html, HOST) == tuple(
        Instrument(address, HOST) for address in addresses
    )


def test_a_page_without_the_list_raises() -> None:
    with pytest.raises(PageError, match="devices"):
        _parse_instruments("<html><select name='other'></select></html>", HOST)


def test_find_query_is_the_form_s_fields() -> None:
    assert _find_query() == "whichbutton=find&timeout=2&responsearea=&instrcmd="
    assert _find_query(timeout_s=60).startswith("whichbutton=find&timeout=60&")


@pytest.mark.parametrize("timeout_s", [0, 61])
def test_find_refuses_a_timeout_the_page_would(timeout_s: int) -> None:
    with pytest.raises(ValueError, match="1 to 60"):
        _find_query(timeout_s=timeout_s)


def test_the_saved_form_has_the_fields_find_sends() -> None:
    assert '<form method="GET" name="deviceform">' in INSTRUMENTS_HTML
    assert "form.whichbutton.value = 'find';" in INSTRUMENTS_HTML
    for field in ("whichbutton", "devices", "timeout", "responsearea", "instrcmd"):
        assert f'name="{field}"' in INSTRUMENTS_HTML.lower()


def test_main_status(gateway: FakeGateway, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--host", HOST, "status"]) == 0
    assert capsys.readouterr().out == (
        "firmware revision: A.01.10\n"
        "I/O timeout: 120 s\n"
        "LAN keepalive: 7200 s\n"
        "GPIB address: 21\n"
        "clients: 1\n"
        "  192.0.2.21 session 1 WRITE gpib0,11\n"
    )
    assert gateway.requests == [
        ("http://gateway/html/statuspage.html", e5810a.HTTP_TIMEOUT_S),
        ("http://gateway/html/get_lan_config.html", e5810a.HTTP_TIMEOUT_S),
    ]


def test_main_list_asks_for_the_page_alone(
    gateway: FakeGateway, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--host", HOST, "list"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "COM1,488  TCPIP::gateway::COM1,488::INSTR",
        "gpib0,3  TCPIP::gateway::gpib0,3::INSTR",
        "gpib0,11  TCPIP::gateway::gpib0,11::INSTR",
    ]
    assert gateway.requests == [
        ("http://gateway/html/instrumentspage.html", e5810a.HTTP_TIMEOUT_S)
    ]


def test_main_find_submits_the_form(
    gateway: FakeGateway, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--host", HOST, "find", "--timeout", "5"]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 3
    url = (
        "http://gateway/html/instrumentspage.html"
        "?whichbutton=find&timeout=5&responsearea=&instrcmd="
    )
    assert gateway.requests == [(url, e5810a.FIND_HTTP_TIMEOUT_S)]


def test_find_waits_for_the_form_s_timeout_at_every_address(
    gateway: FakeGateway,
) -> None:
    e5810a.find(HOST, timeout_s=60)
    ((_, waited),) = gateway.requests
    assert waited == 60 * e5810a.FIND_ADDRESSES + e5810a.HTTP_TIMEOUT_S
    assert waited > e5810a.FIND_HTTP_TIMEOUT_S


def test_main_find_with_a_bad_timeout_asks_nothing(
    gateway: FakeGateway, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--host", HOST, "find", "--timeout", "0"]) == 1
    assert "1 to 60" in capsys.readouterr().err
    assert gateway.requests == []


def test_main_with_nothing_listed(
    gateway: FakeGateway, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway.pages[e5810a.INSTRUMENTS_PAGE] = '<select name="devices"></select>'
    assert main(["--host", HOST, "list"]) == 1
    assert "no instruments listed" in capsys.readouterr().err


def test_main_when_the_gateway_cannot_be_reached(
    gateway: FakeGateway, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway.pages.clear()
    assert main(["--host", HOST, "status"]) == 1
    assert capsys.readouterr().err.startswith("gateway: no page")


def test_the_default_host_is_the_settings(
    gateway: FakeGateway, site_settings: Config
) -> None:
    main(["list"])
    host = site_settings.string(e5810a.CONFIG_SECTION, "host")
    assert gateway.requests[0][0].startswith(f"http://{host}/")


def test_without_a_host_or_its_setting_nothing_is_fetched(
    gateway: FakeGateway, tmp_path: Path
) -> None:
    with pytest.raises(ConfigError, match=r"^no \[e5810a\] host: .* does not exist$"):
        main(["--config", str(tmp_path / "none.toml"), "list"])
    assert gateway.requests == []
