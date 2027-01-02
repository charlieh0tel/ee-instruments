"""check_instruments: every instrument is a fake, by its address."""

import errno
import http.client
import io
import signal
import socket
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NoReturn

import pytest
import pyvisa
import serial
from conftest import EXAMPLE_SETTINGS
from fake_dwf import FakeDevice, FakeDwf
from fake_hp_8560e import Fake8560E
from fake_labjack_t7 import SERIAL as T7_SERIAL
from fake_labjack_t7 import FakeT7
from fake_modbus import LOOPBACK
from fake_peak_dca75 import SERIAL as DCA75_SERIAL
from fake_peak_dca75 import FakeDca75
from fake_scpi import UNDEFINED_HEADER, FakeResource
from pyvisa.constants import StatusCode
from pyvisa_py.protocols import rpc, vxi11

from ee_instruments import (
    analog_discovery_3,
    check_instruments,
    cli,
    e5810a,
    hp_436a,
    hp_5334,
    hp_8560e,
    hp_8662a,
    hp_34401a,
    hp_53132a,
    hp_e3631a,
    keysight_33500b,
    keysight_53230a,
    keysight_mso,
    labjack_t7,
    peak_dca75,
    scpi,
    serial_port,
    tiny_gtc,
    tiny_pfa,
    vxi11_link,
)
from ee_instruments.check_instruments import (
    KINDS,
    LISTENING,
    LOCAL_ATTEMPTS,
    MACHINE,
    MAX_FAILURE_LENGTH,
    MAX_STALE_ANSWERS,
    NO_ADDRESS,
    NO_IDENTITY,
    NOTHING_LISTENS,
    POLLED,
    TRUNCATED,
    failure,
    lane,
)
from ee_instruments.config import RESOURCE, Config, ConfigError
from ee_instruments.dwf import Dwf
from ee_instruments.labjack_t7_modbus import ModbusBackend
from ee_instruments.units import MS_PER_S

METER = "TCPIP::meter.example::INSTR"
ANALYZER = "TCPIP::gateway.example::gpib0,18::INSTR"
SCOPE = "TCPIP::scope.example::5025::SOCKET"
POWER_METER = "TCPIP::gateway.example::gpib0,13::INSTR"
GENERATOR = "TCPIP::gateway.example::gpib0,25::INSTR"
BOARD = "GPIB0::22::INSTR"
GATEWAY = "gateway.example"
METER_IDN = "HEWLETT-PACKARD,34401A,0,10-5-2"
SCOPE_IDN = "KEYSIGHT TECHNOLOGIES,MSO-X 4054A,MY00000000,07.50"


class Bench:
    """The resource manager of every VISA name: each of `resources` by its
    name; any other name is no resource."""

    def __init__(self) -> None:
        self.resources: dict[str, object] = {}
        # What open_resource raises for a name, in place of opening it.
        self.raises: dict[str, Exception] = {}
        # Each name opened, in order.
        self.opened: list[str] = []
        # Whether anything listens at a gateway's GPIB address, by its name,
        # or the error asking raises; one not here the gateway does not say.
        self.listeners: dict[str, bool | Exception] = {}
        # Each name asked of, in order.
        self.asked: list[str] = []

    def has_listener(self, resource_name: str) -> bool | None:
        self.asked.append(resource_name)
        found = self.listeners.get(resource_name)
        if isinstance(found, Exception):
            raise found
        return found

    def open_resource(self, resource_name: str, **kwargs: Any) -> object:
        self.opened.append(resource_name)
        if resource_name in self.raises:
            raise self.raises[resource_name]
        if resource_name not in self.resources:
            raise pyvisa.errors.VisaIOError(StatusCode.error_resource_not_found)
        return self.resources[resource_name]


@pytest.fixture
def bench(monkeypatch: pytest.MonkeyPatch) -> Bench:
    found = Bench()
    monkeypatch.setattr(scpi, "resource_manager", lambda resource_name: found)
    monkeypatch.setattr(vxi11_link, "has_listener", found.has_listener)
    monkeypatch.setattr(keysight_mso, "OPEN_RETRY_S", 0)
    return found


def settings(tmp_path: Path, text: str) -> list[str]:
    """The options naming a settings file of `text`."""
    path = tmp_path / "instruments.toml"
    path.write_text(text, encoding="utf-8")
    return ["--config", str(path)]


def table(name: str, key: str, value: str) -> str:
    return f'[{name}]\n{key} = "{value}"\n'


def lines(capsys: pytest.CaptureFixture[str]) -> list[list[str]]:
    """Each line printed, as its columns: the table, the address, the
    text."""
    return [line.split(maxsplit=2) for line in capsys.readouterr().out.splitlines()]


def test_every_table_of_the_example_settings_has_a_driver() -> None:
    assert set(tomllib.loads(EXAMPLE_SETTINGS.read_text(encoding="utf-8"))) == set(
        KINDS
    )


def test_every_instrument_answers(
    bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    meter, analyzer, scope = FakeResource(METER_IDN), Fake8560E(), FakeResource()
    scope.idn = SCOPE_IDN
    bench.resources = {METER: meter, ANALYZER: analyzer, SCOPE: scope}
    text = (
        table(hp_34401a.CONFIG_SECTION, "resource", METER)
        + table(hp_8560e.CONFIG_SECTION, "resource", ANALYZER)
        + table(keysight_mso.CONFIG_SECTION, "resource", SCOPE)
    )
    assert check_instruments.main(settings(tmp_path, text)) == 0
    out, err = capsys.readouterr()
    assert out.splitlines() == [
        f"hp_34401a     {METER}              {METER_IDN}",
        f"hp_8560e      {ANALYZER}  {analyzer.idn}",
        f"keysight_mso  {SCOPE}       {SCOPE_IDN}",
    ]
    assert err == ""
    assert sorted(bench.opened) == sorted([METER, ANALYZER, SCOPE])
    assert meter.closed and analyzer.closed and scope.closed


def test_each_driver_has_its_own_timeout(bench: Bench, tmp_path: Path) -> None:
    counter, scope = FakeResource(), FakeResource()
    bench.resources = {METER: counter, SCOPE: scope}
    text = table(keysight_53230a.CONFIG_SECTION, "resource", METER) + table(
        keysight_mso.CONFIG_SECTION, "resource", SCOPE
    )
    assert check_instruments.main(settings(tmp_path, text)) == 0
    own = keysight_53230a.Keysight53230A.TIMEOUT_S
    assert counter.timeout == own * MS_PER_S
    assert scope.timeout == keysight_mso.KeysightMSO.TIMEOUT_S * MS_PER_S
    assert own != keysight_mso.KeysightMSO.TIMEOUT_S


def test_the_scope_is_sent_its_identity_query_alone(
    bench: Bench, tmp_path: Path
) -> None:
    scope = FakeResource()
    bench.resources = {SCOPE: scope}
    text = table(keysight_mso.CONFIG_SECTION, "resource", SCOPE)
    assert check_instruments.main(settings(tmp_path, text)) == 0
    assert scope.written == ["*IDN?"]
    assert scope.clears == 0


def test_one_that_times_out_fails_and_the_rest_are_checked(
    bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    meter, scope = FakeResource(), FakeResource()
    meter.silent = {"*IDN?"}
    bench.resources = {METER: meter, SCOPE: scope}
    text = table(hp_34401a.CONFIG_SECTION, "resource", METER) + table(
        keysight_mso.CONFIG_SECTION, "resource", SCOPE
    )
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    out, err = capsys.readouterr()
    first, second = (line.split(maxsplit=2) for line in out.splitlines())
    assert first == ["hp_34401a", METER, "timeout: *IDN?"]
    assert second == ["keysight_mso", SCOPE, scope.idn]
    assert err == "1 of 2 did not answer\n"
    assert meter.closed


# Each VISA table, the one message its instrument is sent, None if none, and
# an answer to it.
MESSAGES = {
    **dict.fromkeys(
        (table for table, kind in KINDS.items() if kind.key == RESOURCE),
        ("*IDN?", "MAKER,MODEL,0,1.0"),
    ),
    "hp_436a": (None, ""),
    "hp_5334": (None, ""),
    "hp_8560e": ("ID?;", "HP8560E,002"),
    "hp_8662a": (None, ""),
    "hp_8753a": ("IDN?;", "HEWLETT PACKARD,8753A,0,1.00"),
    "hp_8753d": ("IDN?;", "HEWLETT PACKARD,8753D,0,6.14"),
    "siglent_spd1000x": ("*IDN?", "Siglent Technologies,SPD1305X,0,2.1.1.9R1,V1.0"),
}


@pytest.mark.parametrize("name", MESSAGES)
def test_an_instrument_is_not_cleared_and_keeps_its_errors(
    name: str, bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    message, answer = MESSAGES[name]
    resource = FakeResource()
    resource.idn = answer
    if message is not None:
        resource.answers[message] = answer
    resource.errors.append(UNDEFINED_HEADER)
    bench.resources = {METER: resource}
    text = table(name, "resource", METER)
    assert check_instruments.main(settings(tmp_path, text)) == 0
    assert resource.written == ([] if message is None else [message])
    assert (resource.clears, resource.written_raw) == (0, [])
    assert list(resource.errors) == [UNDEFINED_HEADER]
    assert resource.closed
    ((_, _, said),) = lines(capsys)
    assert said in (answer, NO_IDENTITY, POLLED)


def test_a_5334_is_polled_and_fails_if_it_does_not_answer(
    bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Absent(FakeResource):
        def read_stb(self) -> int:
            raise pyvisa.errors.VisaIOError(StatusCode.error_timeout)

    counter = Absent()
    bench.resources = {ANALYZER: counter}
    text = table(hp_5334.CONFIG_SECTION, "resource", ANALYZER)
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    ((_, _, said),) = lines(capsys)
    assert said.startswith("timeout: ")
    assert counter.closed


def test_an_answer_left_unread_is_not_taken_for_the_identity(
    bench: Bench,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    meter = FakeResource(METER_IDN)
    # A tinyGTC's name, sent alone as its USB is set up, is no identity.
    meter.output.extend(["+1.0,+2.0,+3.0,+4.0", "tinyGTC"])
    bench.resources = {METER: meter}
    text = table(hp_34401a.CONFIG_SECTION, "resource", METER)
    assert check_instruments.main(settings(tmp_path, text)) == 0
    assert lines(capsys) == [["hp_34401a", METER, METER_IDN]]
    assert [record.message for record in caplog.records] == [
        f"{METER}: dropped stale output '+1.0,+2.0,+3.0,+4.0'",
        f"{METER}: dropped stale output 'tinyGTC'",
    ]


def test_an_answer_in_the_identitys_place_with_none_after_it_is_named(
    bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    meter = silent()
    meter.output.append("+1.0")
    bench.resources = {METER: meter}
    text = table(hp_34401a.CONFIG_SECTION, "resource", METER)
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    assert lines(capsys) == [["hp_34401a", METER, "timeout: no identity, but '+1.0'"]]


@pytest.mark.parametrize("extra", [0, 1])
def test_only_so_many_answers_left_unread_are_dropped(
    extra: int, bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """One more than the most, and the identity is not reached."""
    meter = FakeResource(METER_IDN)
    meter.output.extend(["+1.0"] * (MAX_STALE_ANSWERS + extra))
    bench.resources = {METER: meter}
    text = table(hp_34401a.CONFIG_SECTION, "resource", METER)
    assert check_instruments.main(settings(tmp_path, text)) == extra
    ((_, _, said),) = lines(capsys)
    assert said == ("failed: no identity, but '+1.0'" if extra else METER_IDN)


@pytest.mark.parametrize(
    ("name", "answer", "said"),
    [
        ("hp_8753d", "HEWLETT PACKARD,8753A,0,1.00", "not an 8753D"),
        ("siglent_spd1000x", "Siglent Technologies,SPD3303X,0,1.0", "not one of SPD"),
    ],
)
def test_an_instrument_its_driver_is_not_for_fails(
    name: str,
    answer: str,
    said: str,
    bench: Bench,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = FakeResource(answer)
    resource.answers["IDN?;"] = answer
    bench.resources = {METER: resource}
    text = table(name, "resource", METER)
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    assert said in capsys.readouterr().out
    assert resource.closed


class Clock:
    """check_instruments' time: `now_s`, which a pause advances; keeps each
    pause."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now_s = 1000.0
        self.slept: list[float] = []
        monkeypatch.setattr(check_instruments, "time", self)
        monkeypatch.setattr(check_instruments, "pause", self.pause)

    def monotonic(self) -> float:
        return self.now_s

    def pause(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now_s += seconds


def silent() -> FakeResource:
    """A resource that does not answer its identity query."""
    resource = FakeResource()
    resource.silent = {"*IDN?"}
    return resource


def test_a_gateway_is_waited_for_after_a_timeout_behind_it(
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clock = Clock(monkeypatch)
    # A host's name is the same whatever its case.
    other = POWER_METER.replace(GATEWAY, GATEWAY.upper())
    bench.resources = {ANALYZER: silent(), other: FakeResource()}
    text = table(hp_34401a.CONFIG_SECTION, "resource", ANALYZER) + table(
        hp_e3631a.CONFIG_SECTION, "resource", other
    )
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    assert clock.slept == [scpi.GATEWAY_BUSY_S]
    assert capsys.readouterr().err == (
        f"{GATEWAY.upper()}: busy after a timeout, waiting 10 s\n"
        "1 of 2 did not answer\n"
    )
    assert bench.opened == [ANALYZER, other]


def test_a_gateway_is_not_waited_for_by_another_host_or_after_the_last(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    clock = Clock(monkeypatch)
    bench.resources = {ANALYZER: silent(), METER: silent(), POWER_METER: silent()}
    text = (
        table(hp_34401a.CONFIG_SECTION, "resource", ANALYZER)
        + table(keysight_53230a.CONFIG_SECTION, "resource", METER)
        + table(e5810a.CONFIG_SECTION, "host", GATEWAY)
        + table(hp_e3631a.CONFIG_SECTION, "resource", POWER_METER)
    )
    options = settings(tmp_path, text)
    Pages(monkeypatch)
    named = ["hp_34401a", "keysight_53230a", "e5810a"]
    assert check_instruments.main([*options, *named]) == cli.FAILED
    assert check_instruments.main([*options, "hp_e3631a"]) == cli.FAILED
    assert clock.slept == []


@pytest.mark.parametrize("page_s", [4.0, scpi.GATEWAY_BUSY_S])
def test_a_gateway_is_waited_for_only_as_long_as_is_left(
    page_s: float, bench: Bench, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Its page is had meanwhile, in `page_s`, and is not waited for."""

    class SlowPages(Pages):
        def urlopen(self, url: str, timeout: float) -> io.BytesIO:
            clock.now_s += page_s
            return super().urlopen(url, timeout)

    clock = Clock(monkeypatch)
    pages = SlowPages(monkeypatch)
    bench.resources = {
        ANALYZER: silent(),
        POWER_METER: FakeResource(),
        GENERATOR: FakeResource(),
    }
    text = (
        table(hp_34401a.CONFIG_SECTION, "resource", ANALYZER)
        + table(e5810a.CONFIG_SECTION, "host", GATEWAY)
        + table(hp_e3631a.CONFIG_SECTION, "resource", POWER_METER)
        + table(hp_8662a.CONFIG_SECTION, "resource", GENERATOR)
    )
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    assert len(pages.requests) == 1
    # One that answered leaves no wait.
    left_s = scpi.GATEWAY_BUSY_S - page_s
    assert clock.slept == ([left_s] if left_s else [])


def test_a_driver_with_no_identity_query_is_opened_and_does_not_fail(
    bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    power_meter, generator = FakeResource(), FakeResource()
    bench.resources = {POWER_METER: power_meter, GENERATOR: generator}
    text = table(hp_436a.CONFIG_SECTION, "resource", POWER_METER) + table(
        hp_8662a.CONFIG_SECTION, "resource", GENERATOR
    )
    assert check_instruments.main(settings(tmp_path, text)) == 0
    assert lines(capsys) == [
        ["hp_436a", POWER_METER, NO_IDENTITY],
        ["hp_8662a", GENERATOR, NO_IDENTITY],
    ]
    # Nothing is asked of either, and the generator is sent nothing.
    assert power_meter.written == generator.written == []
    assert power_meter.written_raw == generator.written_raw == []
    assert power_meter.clears == generator.clears == 0
    assert power_meter.closed and generator.closed


class Front(FakeResource):
    """A resource whose go to local fails `failures` times; keeps each try,
    and the closing."""

    def __init__(self, idn: str = "FAKE,MODEL,0,1.0", *, failures: int = 0) -> None:
        super().__init__(idn)
        self.failures = failures
        self.events: list[str] = []

    def local(self) -> None:
        self.events.append("local")
        if self.failures:
            self.failures -= 1
            raise pyvisa.errors.VisaIOError(StatusCode.error_io)

    def close(self) -> None:
        self.events.append("close")
        super().close()


@pytest.mark.parametrize("name", [ANALYZER, BOARD])
@pytest.mark.parametrize("answers", [True, False])
def test_a_gpib_instrument_is_returned_to_local_then_closed(
    answers: bool, name: str, bench: Bench, tmp_path: Path
) -> None:
    meter = Front()
    if not answers:
        meter.silent = {"*IDN?"}
    bench.resources = {name: meter}
    text = table(hp_34401a.CONFIG_SECTION, "resource", name)
    assert check_instruments.main(settings(tmp_path, text)) == (not answers)
    assert meter.events == ["local", "close"]


def test_a_polled_counter_is_returned_to_local(bench: Bench, tmp_path: Path) -> None:
    counter = Front()
    bench.resources = {ANALYZER: counter}
    text = table(hp_5334.CONFIG_SECTION, "resource", ANALYZER)
    assert check_instruments.main(settings(tmp_path, text)) == 0
    assert counter.events == ["local", "close"]


@pytest.mark.parametrize("name", [METER, SCOPE])
def test_an_instrument_not_on_gpib_is_not_sent_to_local(
    name: str, bench: Bench, tmp_path: Path
) -> None:
    meter = Front()
    bench.resources = {name: meter}
    text = table(hp_34401a.CONFIG_SECTION, "resource", name)
    assert check_instruments.main(settings(tmp_path, text)) == 0
    assert meter.events == ["close"]


@pytest.mark.parametrize("failures", [LOCAL_ATTEMPTS - 1, LOCAL_ATTEMPTS])
def test_a_return_to_local_that_fails_is_tried_again_then_warned_of(
    failures: int,
    bench: Bench,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    meter = Front(METER_IDN, failures=failures)
    bench.resources = {ANALYZER: meter}
    text = table(hp_34401a.CONFIG_SECTION, "resource", ANALYZER)
    # Its line and the exit status are as they were.
    assert check_instruments.main(settings(tmp_path, text)) == 0
    assert lines(capsys) == [["hp_34401a", ANALYZER, METER_IDN]]
    assert meter.events == [*["local"] * LOCAL_ATTEMPTS, "close"]
    warned = [record.message for record in caplog.records]
    assert len(warned) == (failures == LOCAL_ATTEMPTS)
    assert all(f"{ANALYZER}: not returned to local: " in line for line in warned)


def test_ctrl_c_closes_and_does_not_wait_for_local(
    bench: Bench, tmp_path: Path
) -> None:
    class Interrupted(Front):
        def read(self) -> str:
            raise KeyboardInterrupt

    meter = Interrupted()
    bench.resources = {ANALYZER: meter}
    text = table(hp_34401a.CONFIG_SECTION, "resource", ANALYZER)
    with pytest.raises(KeyboardInterrupt):
        check_instruments.main(settings(tmp_path, text))
    assert meter.events == ["close"]


def test_a_gpib_address_is_asked_for_a_listener_before_it_is_opened(
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clock = Clock(monkeypatch)
    analyzer = Fake8560E()
    bench.resources = {
        POWER_METER: FakeResource(),
        ANALYZER: analyzer,
        METER: FakeResource(),
    }
    bench.listeners = {POWER_METER: True, GENERATOR: False, ANALYZER: True}
    text = (
        table(hp_436a.CONFIG_SECTION, "resource", POWER_METER)
        + table(hp_8662a.CONFIG_SECTION, "resource", GENERATOR)
        + table(hp_8560e.CONFIG_SECTION, "resource", ANALYZER)
        + table(hp_34401a.CONFIG_SECTION, "resource", METER)
    )
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    assert [line[2] for line in lines(capsys)][:3] == [
        LISTENING,
        NOTHING_LISTENS,
        analyzer.idn,
    ]
    # One on its own LAN port is not asked of, and nothing is waited for.
    assert bench.asked == [POWER_METER, GENERATOR, ANALYZER]
    assert sorted(bench.opened) == sorted([POWER_METER, ANALYZER, METER])
    assert clock.slept == []


def test_a_gateway_that_times_out_when_asked_is_a_timeout_and_waited_for(
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clock = Clock(monkeypatch)
    bench.listeners = {GENERATOR: TimeoutError("late")}
    bench.resources = {POWER_METER: FakeResource()}
    text = table(hp_8662a.CONFIG_SECTION, "resource", GENERATOR) + table(
        hp_436a.CONFIG_SECTION, "resource", POWER_METER
    )
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    assert [line[2] for line in lines(capsys)] == ["timeout: late", NO_IDENTITY]
    assert bench.opened == [POWER_METER]
    assert clock.slept == [scpi.GATEWAY_BUSY_S]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (table("hp_34401a", "resource", METER), "meter.example"),
        (table("hp_34401a", "resource", METER.upper()), "meter.example"),
        (table("keysight_mso", "resource", SCOPE), "scope.example"),
        (table("hp_8560e", "resource", ANALYZER), GATEWAY),
        (
            table("hp_8560e", "resource", ANALYZER.replace(GATEWAY, f"{GATEWAY},1024")),
            GATEWAY,
        ),
        (table("e5810a", "host", GATEWAY.upper()), GATEWAY),
        (table("labjack_t7", "host", "t7.example"), "t7.example"),
        ("[labjack_t7]\nserial = 470000000\n", NO_ADDRESS),
        (table("hp_34401a", "resource", BOARD), "GPIB0"),
        (table("hp_34401a", "resource", "gpib::22"), "GPIB0"),
        (table("hp_34401a", "resource", "GPIB1::22::INSTR"), "GPIB1"),
        (table("tiny_gtc", "resource", "ASRL/dev/ttyACM0::INSTR"), MACHINE),
        (table("keysight_mso", "resource", "USB0::1::2::3::INSTR"), MACHINE),
        (table("tiny_pfa", "port", "/dev/ttyACM1"), MACHINE),
        ("[analog_discovery_3]\n", MACHINE),
        ("[peak_dca75]\n", MACHINE),
        ("[hp_34401a]\n", NO_ADDRESS),
        (table("hp_8650e", "resource", METER), NO_ADDRESS),
    ],
)
def test_a_lane_is_what_instruments_share(
    text: str, expected: str, tmp_path: Path
) -> None:
    _, path = settings(tmp_path, text)
    found = Config.load(Path(path))
    ((name),) = found.tables
    assert lane(found, name) == expected


# How long a test waits for another thread before it fails.
DEADLINE_S = 30.0


def test_hosts_are_checked_at_once_and_printed_in_the_settings_order(
    bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The first is answered only once the second is closed."""
    second_closed = threading.Event()

    class First(FakeResource):
        def read(self) -> str:
            assert second_closed.wait(DEADLINE_S)
            return super().read()

    class Second(FakeResource):
        def close(self) -> None:
            super().close()
            second_closed.set()

    bench.resources = {METER: First(METER_IDN), SCOPE: Second(SCOPE_IDN)}
    text = table(hp_34401a.CONFIG_SECTION, "resource", METER) + table(
        keysight_mso.CONFIG_SECTION, "resource", SCOPE
    )
    assert check_instruments.main(settings(tmp_path, text)) == 0
    assert lines(capsys) == [
        ["hp_34401a", METER, METER_IDN],
        ["keysight_mso", SCOPE, SCOPE_IDN],
    ]


def test_a_gateways_instruments_are_checked_one_at_a_time_in_order(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Each is closed before the next is asked for, whatever its spelling."""
    events: list[str] = []

    class Shared(FakeResource):
        def close(self) -> None:
            super().close()
            events.append("close")

    monkeypatch.setattr(vxi11_link, "has_listener", lambda name: events.append("ask"))
    bench.resources = {
        name: Shared() for name in (ANALYZER, POWER_METER.upper(), GENERATOR)
    }
    text = (
        table(hp_34401a.CONFIG_SECTION, "resource", ANALYZER)
        + table(hp_e3631a.CONFIG_SECTION, "resource", POWER_METER.upper())
        + table(hp_8662a.CONFIG_SECTION, "resource", GENERATOR)
    )
    assert check_instruments.main(settings(tmp_path, text)) == 0
    assert events == ["ask", "close"] * 3
    assert bench.opened == [ANALYZER, POWER_METER.upper(), GENERATOR]


def interrupt_main() -> None:
    """Ctrl-C, as the main thread gets it."""
    signal.pthread_kill(threading.main_thread().ident or 0, signal.SIGINT)


def test_ctrl_c_closes_what_every_lane_has_open_and_checks_no_more(
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    both_read = threading.Barrier(2, action=interrupt_main)

    class Stuck(Front):
        """No answer, waited for in steps, as pyvisa-py does."""

        def read(self) -> str:
            both_read.wait(DEADLINE_S)
            deadline = time.monotonic() + DEADLINE_S
            while time.monotonic() < deadline:
                time.sleep(0.01)
            raise AssertionError("not interrupted")

    meter, analyzer = Stuck(), Stuck()
    bench.resources = {METER: meter, ANALYZER: analyzer, POWER_METER: FakeResource()}
    text = (
        table(hp_34401a.CONFIG_SECTION, "resource", METER)
        + table(hp_53132a.CONFIG_SECTION, "resource", ANALYZER)
        + table(hp_e3631a.CONFIG_SECTION, "resource", POWER_METER)
    )
    monkeypatch.setattr(sys, "argv", ["check_instruments", *settings(tmp_path, text)])
    assert cli.run(check_instruments.main) == cli.INTERRUPTED
    assert capsys.readouterr() == ("", "check_instruments: interrupted\n")
    assert meter.events == analyzer.events == ["close"]
    assert sorted(bench.opened) == sorted([METER, ANALYZER])


def test_ctrl_c_ends_a_pyvisa_py_read_and_its_connection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The scope's own 30 s timeout is not waited for."""
    with socket.create_server((LOOPBACK, 0)) as listener:
        listener.settimeout(DEADLINE_S)
        port = listener.getsockname()[1]
        heard: list[bytes] = []

        def serve() -> None:
            connection, _ = listener.accept()
            with connection:
                connection.settimeout(DEADLINE_S)
                heard.append(connection.recv(100))
                interrupt_main()
                heard.append(connection.recv(100))

        server = threading.Thread(target=serve, daemon=True)
        server.start()
        text = table(
            keysight_mso.CONFIG_SECTION,
            "resource",
            f"TCPIP::{LOOPBACK}::{port}::SOCKET",
        )
        began = time.monotonic()
        with pytest.raises(KeyboardInterrupt):
            check_instruments.main(settings(tmp_path, text))
        assert time.monotonic() - began < keysight_mso.KeysightMSO.TIMEOUT_S / 2
        server.join(DEADLINE_S)
    assert heard == [b"*IDN?\n", b""]


def test_only_the_tables_named_are_contacted(
    bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bench.resources = {METER: FakeResource(), SCOPE: FakeResource()}
    text = (
        table(hp_34401a.CONFIG_SECTION, "resource", METER)
        + table(hp_8560e.CONFIG_SECTION, "resource", ANALYZER)
        + table(keysight_mso.CONFIG_SECTION, "resource", SCOPE)
    )
    options = settings(tmp_path, text)
    named = [keysight_mso.CONFIG_SECTION, hp_34401a.CONFIG_SECTION]
    assert check_instruments.main([*options, *named, named[0]]) == 0
    assert [line[0] for line in lines(capsys)] == named
    assert sorted(bench.opened) == sorted([SCOPE, METER])


def test_tables_that_share_an_address_are_warned_of_first_and_checked(
    bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Warned(FakeResource):
        """A resource that keeps what stderr had when it was first asked."""

        def write(self, message: str) -> int:
            seen.append(capsys.readouterr().err)
            return super().write(message)

    seen: list[str] = []
    bench.resources = {
        METER: Warned(),
        SCOPE: FakeResource(),
        METER.lower(): FakeResource(),
    }
    text = (
        table(hp_34401a.CONFIG_SECTION, "resource", METER)
        + table(keysight_mso.CONFIG_SECTION, "resource", SCOPE)
        + table(hp_e3631a.CONFIG_SECTION, "resource", METER.lower())
    )
    assert check_instruments.main(settings(tmp_path, text)) == 0
    assert seen == [f"warning: hp_34401a and hp_e3631a share {METER}\n"]
    assert sorted(bench.opened) == sorted([METER, SCOPE, METER.lower()])
    assert bench.opened.index(METER) < bench.opened.index(METER.lower())


def test_tables_of_different_addresses_are_not_warned_of(
    bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bench.resources = {METER: FakeResource(), SCOPE: FakeResource()}
    text = table(hp_34401a.CONFIG_SECTION, "resource", METER) + table(
        keysight_mso.CONFIG_SECTION, "resource", SCOPE
    )
    options = settings(tmp_path, text + "[hp_8560e]\n[hp_e3631a]\n")
    assert check_instruments.main([*options, "hp_34401a", "keysight_mso"]) == 0
    assert capsys.readouterr().err == ""


def test_a_table_named_that_the_file_lacks_is_refused_before_any_is_opened(
    bench: Bench, tmp_path: Path
) -> None:
    bench.resources = {METER: FakeResource()}
    options = settings(tmp_path, table(hp_34401a.CONFIG_SECTION, "resource", METER))
    named = [hp_34401a.CONFIG_SECTION, hp_8560e.CONFIG_SECTION]
    with pytest.raises(ConfigError, match=r"no \[hp_8560e\] in "):
        check_instruments.main([*options, *named])
    assert bench.opened == []


def test_a_settings_file_named_that_is_not_there_is_refused(
    bench: Bench, tmp_path: Path
) -> None:
    missing = tmp_path / "missing.toml"
    with pytest.raises(ConfigError, match="no such file"):
        check_instruments.main(["--config", str(missing)])
    assert bench.opened == []


@pytest.mark.parametrize("text", ["", None])
def test_settings_with_no_table_check_nothing(
    text: str | None,
    bench: Bench,
    tmp_path: Path,
    xdg_config_home: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An empty file, and no file at the default path."""
    options = [] if text is None else settings(tmp_path, text)
    assert check_instruments.main(options) == 0
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith("no instrument in ")
    assert bench.opened == []


def test_a_name_that_is_no_resource_fails_as_one(
    bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = table(hp_34401a.CONFIG_SECTION, "resource", METER)
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    ((name, shown, said),) = lines(capsys)
    assert (name, shown) == ("hp_34401a", METER)
    assert said.startswith("no such resource: ")


def test_a_host_that_does_not_resolve_is_no_such_resource(
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Over VXI-11 pyvisa-py raises EBADF; over a socket, a bare Exception
    while handling the resolver's error."""
    unresolved = socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    def lookup(*args: object) -> NoReturn:
        raise unresolved

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    not_connected = Exception(f"could not connect: {unresolved}")
    not_connected.__context__ = unresolved
    bench.raises = {
        METER: OSError(errno.EBADF, "Bad file descriptor"),
        SCOPE: not_connected,
    }
    text = table(keysight_33500b.CONFIG_SECTION, "resource", METER) + table(
        hp_34401a.CONFIG_SECTION, "resource", SCOPE
    )
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    assert [line[2] for line in lines(capsys)] == [
        f"no such resource: meter.example: host not found: {unresolved}",
        f"no such resource: could not connect: {unresolved}",
    ]


def test_a_connection_refused_fails_as_refused(
    bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """As pyvisa-py raises it for a socket: a bare Exception, while
    handling the socket's error."""

    refused = Exception("could not connect: [Errno 111] Connection refused")
    refused.__context__ = ConnectionRefusedError(
        errno.ECONNREFUSED, "Connection refused"
    )
    bench.raises = {SCOPE: refused}
    text = table(keysight_mso.CONFIG_SECTION, "resource", SCOPE)
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    assert lines(capsys) == [
        [
            "keysight_mso",
            SCOPE,
            "refused: could not connect: [Errno 111] Connection refused",
        ]
    ]


def test_a_fault_of_the_program_is_not_a_failure_of_the_instrument(
    bench: Bench, tmp_path: Path
) -> None:
    bench.raises = {METER: KeyError("a bug")}
    text = table(hp_34401a.CONFIG_SECTION, "resource", METER)
    with pytest.raises(KeyError):
        check_instruments.main(settings(tmp_path, text))


@pytest.mark.parametrize(
    "error", [rpc.RPCError("no reply"), vxi11.Vxi11Error("no link")]
)
def test_a_librarys_own_error_fails_and_the_rest_are_checked(
    error: Exception, bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    scope = FakeResource()
    bench.resources = {SCOPE: scope}
    bench.raises = {METER: error}
    text = table(hp_34401a.CONFIG_SECTION, "resource", METER) + table(
        keysight_mso.CONFIG_SECTION, "resource", SCOPE
    )
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    out, err = capsys.readouterr()
    first, second = (line.split(maxsplit=2) for line in out.splitlines())
    assert first == ["hp_34401a", METER, f"failed: {error}"]
    assert second == ["keysight_mso", SCOPE, scope.idn]
    assert err == "1 of 2 did not answer\n"


def test_a_failure_of_many_lines_is_one_line_of_printing_ascii(
    bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bench.raises = {METER: RuntimeError("no\r\n  answer\x1b[0m\xb5\n")}
    text = table(hp_34401a.CONFIG_SECTION, "resource", METER)
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    assert capsys.readouterr().out.splitlines() == [
        f"hp_34401a  {METER}  failed: no answer\\x1b[0m\\xb5"
    ]


@pytest.mark.parametrize("extra", [0, 1])
def test_a_failure_longer_than_the_most_is_cut_and_marked(
    extra: int, bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """At the most, whole; one more, cut."""
    message = "x" * (MAX_FAILURE_LENGTH - len("failed: ") + extra)
    bench.raises = {METER: RuntimeError(message)}
    text = table(hp_34401a.CONFIG_SECTION, "resource", METER)
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    ((_, _, said),) = lines(capsys)
    assert len(said) == MAX_FAILURE_LENGTH
    assert said.endswith(TRUNCATED) == bool(extra)
    assert said.startswith("failed: xxx")


def test_failure_names_the_kind_by_the_first_error_that_is_one() -> None:
    assert failure(TimeoutError("late")) == "timeout: late"
    visa_timeout = pyvisa.errors.VisaIOError(StatusCode.error_timeout)
    assert failure(visa_timeout).startswith("timeout: ")
    assert failure(FileNotFoundError(errno.ENOENT, "No such file")).startswith(
        "no such resource: "
    )
    assert failure(ValueError("odd")) == "failed: odd"
    # The address a driver begins its messages with is left out.
    late = TimeoutError(f"{METER}: *IDN?")
    late.__cause__ = TimeoutError(METER)
    assert failure(late) == f"timeout: {METER}: *IDN?"
    assert failure(late, address=METER) == "timeout: *IDN?"
    assert failure(late.__cause__, address=METER) == "timeout"
    assert failure(ValueError(f"at {METER}: odd"), address=METER) == (
        f"failed: at {METER}: odd"
    )
    # An error that is its own cause's cause ends the chain.
    first, second = ValueError("first"), ValueError("second")
    first.__cause__, second.__cause__ = second, first
    assert failure(first) == "failed: first: second"


@pytest.mark.parametrize("name", ["hp_8650e", "HP_8560E", "bench"])
@pytest.mark.parametrize("named", [True, False])
def test_a_table_no_driver_is_named_for_fails_and_the_rest_are_checked(
    named: bool,
    name: str,
    bench: Bench,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bench.resources = {METER: FakeResource(METER_IDN)}
    options = settings(
        tmp_path,
        table(name, "resource", ANALYZER)
        + table(hp_34401a.CONFIG_SECTION, "resource", METER),
    )
    tables = [name, hp_34401a.CONFIG_SECTION] if named else []
    assert check_instruments.main([*options, *tables]) == cli.FAILED
    out, err = capsys.readouterr()
    assert [line.split(maxsplit=2) for line in out.splitlines()] == [
        [name, NO_ADDRESS, f"failed: no driver is named {name}"],
        ["hp_34401a", METER, METER_IDN],
    ]
    assert err == "1 of 2 did not answer\n"
    assert bench.opened == [METER]


def test_a_setting_outside_a_table_fails(
    bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    options = settings(tmp_path, 'fixture = "0001"\n')
    assert check_instruments.main(options) == cli.FAILED
    assert lines(capsys) == [
        ["fixture", NO_ADDRESS, "failed: no driver is named fixture"]
    ]


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ('[hp_34401a]\nfixture = "0001"\n', "failed: no [hp_34401a] resource in "),
        ("[hp_34401a]\nresource = 22\n", "failed: "),
        ("hp_34401a = 22\n", "failed: "),
    ],
)
def test_a_table_without_its_address_fails(
    text: str,
    said: str,
    bench: Bench,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    ((name, shown, found),) = lines(capsys)
    assert (name, shown) == ("hp_34401a", NO_ADDRESS)
    assert found.startswith(said)
    assert bench.opened == []


class Pages:
    """urlopen() for a gateway: `page`, or the error it raises; keeps each
    (URL, timeout) asked."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.page: str | Exception = "<html></html>"
        self.requests: list[tuple[str, float]] = []
        monkeypatch.setattr(urllib.request, "urlopen", self.urlopen)

    def urlopen(self, url: str, timeout: float) -> io.BytesIO:
        self.requests.append((url, timeout))
        if isinstance(self.page, Exception):
            raise self.page
        return io.BytesIO(self.page.encode(e5810a.ENCODING))


def test_a_gateway_is_asked_for_its_status_page_alone(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pages = Pages(monkeypatch)
    text = table(e5810a.CONFIG_SECTION, "host", GATEWAY)
    assert check_instruments.main(settings(tmp_path, text)) == 0
    assert lines(capsys) == [["e5810a", GATEWAY, NO_IDENTITY]]
    assert pages.requests == [
        (f"http://{GATEWAY}{e5810a.STATUS_PAGE}", e5810a.HTTP_TIMEOUT_S)
    ]


def test_a_gateway_that_refuses_fails_as_refused(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pages = Pages(monkeypatch)
    # urllib keeps the socket's error as the reason.
    pages.page = urllib.error.URLError("refused")
    pages.page.__context__ = ConnectionRefusedError(
        errno.ECONNREFUSED, "Connection refused"
    )
    text = table(e5810a.CONFIG_SECTION, "host", GATEWAY)
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    ((_, _, said),) = lines(capsys)
    assert said.startswith("refused: ")


def test_a_gateway_that_answers_no_http_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    Pages(monkeypatch).page = http.client.BadStatusLine("garbage")
    text = table(e5810a.CONFIG_SECTION, "host", GATEWAY)
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    assert lines(capsys) == [["e5810a", GATEWAY, "failed: garbage"]]


def test_a_serial_port_that_is_not_there_is_no_such_resource(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def absent(path: str, *args: object, **kwargs: object) -> NoReturn:
        raise serial.SerialException(errno.ENOENT, f"could not open port {path}")

    monkeypatch.setattr(serial, "Serial", absent)
    text = table(tiny_pfa.CONFIG_SECTION, "port", "/dev/ttyACM9")
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    ((name, shown, said),) = lines(capsys)
    assert (name, shown) == ("tiny_pfa", "/dev/ttyACM9")
    assert said.startswith("no such resource: ")


def test_a_serial_port_in_use_is_not_opened_and_does_not_fail(
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def never(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("the port was opened")

    monkeypatch.setattr(serial_port, "holders", lambda path: [42, 43])
    monkeypatch.setattr(serial, "Serial", never)
    text = table(tiny_pfa.CONFIG_SECTION, "port", "/dev/ttyACM1") + table(
        tiny_gtc.CONFIG_SECTION, "resource", "ASRL/dev/ttyACM0::INSTR"
    )
    assert check_instruments.main(settings(tmp_path, text)) == 0
    assert [line[2] for line in lines(capsys)] == [
        "in use: held by process 42, 43",
        "in use: /dev/ttyACM0: held by process 42, 43",
    ]
    assert bench.opened == []


def test_a_phase_analyzer_answers_its_version(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class Console:
        """A tinyPFA's console that answers `version`."""

        def __init__(self) -> None:
            self.written: list[bytes] = []
            self.closed = False

        def write(self, data: bytes) -> int:
            self.written.append(data)
            return len(data)

        def read_until(self, expected: bytes) -> bytes:
            if expected == tiny_pfa.PROMPT:
                return b"tinyPFA_v0.5\r\n" + tiny_pfa.PROMPT
            return expected

        def close(self) -> None:
            self.closed = True

    console = Console()
    monkeypatch.setattr(serial, "Serial", lambda *args, **kwargs: console)
    text = table(tiny_pfa.CONFIG_SECTION, "port", "/dev/ttyACM1")
    assert check_instruments.main(settings(tmp_path, text)) == 0
    assert lines(capsys) == [["tiny_pfa", "/dev/ttyACM1", "tinyPFA_v0.5"]]
    assert console.written == [b"version\r"]
    assert console.closed


def test_a_phase_analyzer_that_is_logging_fails_and_the_rest_are_checked(
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class Streaming:
        """A tinyPFA's console read while its log streams: the echo and
        the readings, with characters missing."""

        def write(self, data: bytes) -> int:
            return len(data)

        def read_until(self, expected: bytes) -> bytes:
            return b"vesion\r" + b"1.5e-08 Ch\r\n15e-08 ChA\r" * 40

        def close(self) -> None:
            pass

    monkeypatch.setattr(serial, "Serial", lambda *args, **kwargs: Streaming())
    meter = FakeResource(METER_IDN)
    bench.resources = {METER: meter}
    text = table(tiny_pfa.CONFIG_SECTION, "port", "/dev/ttyACM1") + table(
        hp_34401a.CONFIG_SECTION, "resource", METER
    )
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    out, err = capsys.readouterr()
    first, second = (line.split(maxsplit=2) for line in out.splitlines())
    start = "failed: 'version': no echo, got b'vesion\\r1.5e-08 Ch\\r\\n15e-08 ChA"
    assert first[:2] == ["tiny_pfa", "/dev/ttyACM1"]
    assert first[2].startswith(start) and first[2].endswith(TRUNCATED)
    assert len(first[2]) == MAX_FAILURE_LENGTH
    assert second == ["hp_34401a", METER, METER_IDN]
    assert err == "1 of 2 did not answer\n"


@pytest.fixture
def t7(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeT7]:
    """A T7 the driver's backend opens, whatever the host; a broadcast
    for one fails the test."""

    def never(serial_number: int) -> NoReturn:
        raise AssertionError("a broadcast")

    with FakeT7() as fake:

        def backend(host: str, *, timeout_s: float) -> ModbusBackend:
            return ModbusBackend(
                LOOPBACK,
                port=fake.port,
                stream_port=fake.stream_port,
                timeout_s=timeout_s,
            )

        monkeypatch.setattr(labjack_t7, "ModbusBackend", backend)
        monkeypatch.setattr(labjack_t7, "discover", never)
        yield fake


def test_a_t7_at_a_host_answers(
    t7: FakeT7, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = f'[labjack_t7]\nhost = "t7.example"\nserial = {T7_SERIAL}\n'
    assert check_instruments.main(settings(tmp_path, text)) == 0
    ((name, shown, said),) = lines(capsys)
    assert (name, shown) == ("labjack_t7", "t7.example")
    assert said.startswith(f"LabJack T7-Pro, serial {T7_SERIAL}, ")


def test_a_t7_of_another_serial_number_fails(
    t7: FakeT7, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = f'[labjack_t7]\nhost = "t7.example"\nserial = {T7_SERIAL + 1}\n'
    assert check_instruments.main(settings(tmp_path, text)) == cli.FAILED
    ((_, _, said),) = lines(capsys)
    assert said.startswith("failed: ")


def test_a_t7_by_its_serial_number_alone_is_skipped_with_no_broadcast(
    t7: FakeT7, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = f"[labjack_t7]\nserial = {T7_SERIAL}\n"
    assert check_instruments.main(settings(tmp_path, text)) == 0
    ((name, shown, said),) = lines(capsys)
    assert (name, shown) == ("labjack_t7", NO_ADDRESS)
    assert said.startswith("skipped: no host")


def test_a_dca75_of_any_firmware_is_identified(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = FakeDca75(firmware=0x0014)
    monkeypatch.setattr(peak_dca75, "find_device", lambda *, serial: serial)
    monkeypatch.setattr(peak_dca75, "UsbTransport", lambda device: fake)
    text = table(peak_dca75.CONFIG_SECTION, "serial", DCA75_SERIAL)
    assert check_instruments.main(settings(tmp_path, text)) == 0
    ((_, shown, said),) = lines(capsys)
    assert shown == DCA75_SERIAL
    assert said.endswith(f"serial {DCA75_SERIAL}, firmware 0014, hardware 0001")
    assert fake.closed


def test_an_analog_discovery_is_skipped_and_its_library_not_loaded(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def never(cls: type[Dwf]) -> NoReturn:
        raise AssertionError("libdwf loaded")

    monkeypatch.setattr(Dwf, "load", classmethod(never))
    text = table(analog_discovery_3.CONFIG_SECTION, "serial", "210415BFB128")
    assert check_instruments.main(settings(tmp_path, text)) == 0
    ((name, shown, said),) = lines(capsys)
    assert (name, shown) == ("analog_discovery_3", "210415BFB128")
    assert said.startswith("skipped: libdwf probes every FTDI device")


def test_an_analog_discovery_named_is_opened(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = FakeDwf()
    monkeypatch.setattr(Dwf, "load", classmethod(lambda cls: cls(fake)))
    serial_number = FakeDevice.serial.removeprefix("SN:")
    name = analog_discovery_3.CONFIG_SECTION
    options = settings(tmp_path, table(name, "serial", serial_number))
    assert check_instruments.main([*options, name]) == 0
    ((_, shown, said),) = lines(capsys)
    assert shown == serial_number
    assert said.startswith(f"Analog Discovery 3, serial {serial_number}, ")
    assert fake.handles == {}
