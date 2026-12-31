"""tiny_pfa against a fake console replaying the bench unit's replies."""

import argparse
import csv
import datetime
import io
import math
import random
import sys
import time
from pathlib import Path
from typing import ClassVar

import pytest
import serial

from ee_instruments import cli, serial_port, tiny_pfa
from ee_instruments.config import Config, ConfigError
from ee_instruments.tiny_pfa import (
    BadLine,
    LineClock,
    Reading,
    TinyPfa,
    TinyPfaError,
    parse_line,
)

# The bench unit's `log usb` echo and its first 30 lines, as sent.
LOG_USB = (Path(__file__).parent / "tiny_pfa" / "log_usb.bin").read_bytes()

# The bench unit's replies (v1.2.00-234-g8d2dc65), by command, without echo
# and prompt.
REPLIES = {
    "version": "v1.2.00-234-g8d2dc65",
    "info": "Board: tinyPFA on NanoVNA-H4\r\nSynthesizer: Si5351? (00 00 00 00)",
    "tau": "usage: tau {time(s)}\r\ncurrent: 0.100",
    "decimation": "usage: decimation {factor}\r\ncurrent: 2",
    "sweep": "10000000 10000000 101",
    "log": "usage: log {phase|unwrapped|frequency|off|usb}\r\ncurrent: unwrapped off",
    "mode": "usage: mode {normal|bulk|audio|pn}\r\ncurrent: normal",
    "decimation 10": "",
    "tau 0.1": "",
    "sweep 10000000 10000000": "",
    "log unwrapped": "",
    "log usb": "",
    "log off": "",
    "decimation x": "usage: decimation {factor}\r\ncurrent: 2",
}
TAU_S = 0.1


class FakePort:
    """A console: each command written queues its echo, reply and prompt."""

    def __init__(self, replies: dict[str, str], pending: bytes = b"") -> None:
        self.replies = replies
        self.buffer = bytearray(pending)
        self.sent: list[str] = []
        self.closed = False

    def write(self, data: bytes, /) -> int:
        text = data.decode().rstrip("\r")
        self.sent.append(text)
        reply = self.replies.get(text, f"{text}?")
        self.buffer += text.encode() + b"\r\n"
        if reply:
            self.buffer += reply.encode() + b"\r\n"
        self.buffer += b"ch> "
        return len(data)

    def read_until(self, expected: bytes = b"\n", size: int | None = None) -> bytes:
        end = self.buffer.find(expected)
        cut = len(self.buffer) if end < 0 else end + len(expected)
        out = bytes(self.buffer[:cut])
        del self.buffer[:cut]
        return out

    def readline(self, size: int = -1, /) -> bytes:
        return self.read_until(b"\n")

    def close(self) -> None:
        self.closed = True


def test_parse_line_takes_the_first_line_after_the_prompt() -> None:
    assert parse_line("ch> 4.609060585498809e-08 ChA") == Reading(
        "ChA", 4.609060585498809e-08
    )


def test_parse_line_takes_a_negative_phase_and_one_with_zeros_at_its_end() -> None:
    assert parse_line("-9.253750000000000e-05 ChA") == Reading("ChA", -9.25375e-05)


@pytest.mark.parametrize(
    "line",
    [
        "",
        "ch> ",
        "log usb",
        "4.609060585498809e-08",
        "4.609060585498809e-08 chA",
        "x ChA",
        # Numbers, but of lines that lost characters: the point, a digit,
        # the sign of the exponent, a digit of it; the start of a line.
        "-924612344e-05 ChA",
        "4.60906058549880e-08 ChA",
        "4.609060585498809e08 ChA",
        "4.609060585498809e-0 ChA",
        "5498809e-08 ChA",
        # Two run together.
        "4.6094.609060585498809e-08 ChA",
        "4.6090604.609060585498809e-08 ChA",
        "44.609060585498809e-08 ChA",
        "4.6090605854988094e-08 ChA",
    ],
)
def test_parse_line_refuses_what_is_not_a_reading(line: str) -> None:
    with pytest.raises(BadLine):
        parse_line(line)


def test_command_strips_echo_and_prompt() -> None:
    assert TinyPfa(FakePort(REPLIES)).version() == "v1.2.00-234-g8d2dc65"


def test_command_skips_log_lines_before_the_echo() -> None:
    port = FakePort(REPLIES, pending=b"4.6e-08 ChA\r\n4.7e-08 ChA\r\n")
    TinyPfa(port).stop_log()
    assert port.sent == ["log off"]
    assert port.buffer == b""


def test_an_unknown_command_raises() -> None:
    with pytest.raises(TinyPfaError, match="refused"):
        TinyPfa(FakePort(REPLIES)).command("bogus")


def test_a_console_that_does_not_echo_is_reported_as_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Mute(FakePort):
        """A console that answers nothing."""

        def write(self, data: bytes, /) -> int:
            return len(data)

    monkeypatch.setattr(serial, "Serial", lambda *args, **kwargs: Mute(REPLIES))
    monkeypatch.setattr(sys, "argv", ["/venv/bin/tiny_pfa"])
    monkeypatch.delenv(cli.TRACEBACK_VARIABLE, raising=False)
    status = cli.run(lambda: tiny_pfa.main(["--port", "/dev/null", "identify"]))
    assert status == cli.FAILED
    assert capsys.readouterr().err == "tiny_pfa: 'version': no echo, got b''\n"


def test_a_setter_given_a_bad_argument_raises() -> None:
    with pytest.raises(TinyPfaError, match="refused"):
        TinyPfa(FakePort(REPLIES)).set("decimation x")


def test_settings_reads_each_current_value() -> None:
    assert TinyPfa(FakePort(REPLIES)).settings() == {
        "tau": "0.100",
        "decimation": "2",
        "sweep": "10000000 10000000 101",
        "log": "unwrapped off",
        "mode": "normal",
    }


def test_settings_leaves_out_one_the_firmware_lacks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    replies = {k: v for k, v in REPLIES.items() if k != "mode"}
    assert "mode" not in TinyPfa(FakePort(replies)).settings()
    assert "setting mode not read" in caplog.text


def test_configure_sends_every_setting_then_start_log_starts_it() -> None:
    port = FakePort(REPLIES)
    pfa = TinyPfa(port)
    pfa.configure(tau_s=TAU_S, decimation=10, frequency_hz=10e6)
    pfa.start_log()
    assert port.sent == [
        "decimation 10",
        "tau 0.1",
        "sweep 10000000 10000000",
        "log unwrapped",
        "log usb",
    ]


@pytest.mark.parametrize("command", ["log usb", "log off"])
def test_a_log_line_before_the_prompt_is_dropped(command: str) -> None:
    # Seen on the bench unit after both.
    replies = REPLIES | {command: "5.911893844604492e-08 ChA"}
    TinyPfa(FakePort(replies)).set(command)


def test_start_log_refuses_another_reply() -> None:
    replies = REPLIES | {"log usb": "usage: log {phase}"}
    with pytest.raises(TinyPfaError, match="refused"):
        TinyPfa(FakePort(replies)).start_log()


class Slow(FakePort):
    """A port whose reads return what `chunks` give, one a read: a read
    that timed out returns what had come, without a line end."""

    def __init__(self, chunks: list[bytes]) -> None:
        super().__init__(REPLIES)
        self.chunks = chunks

    def readline(self, size: int = -1, /) -> bytes:
        return self.chunks.pop(0)


def test_a_line_a_read_timed_out_within_is_one_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    port = Slow(
        [
            b"4.6e-08 ChA\r\n",
            b"4.60906058",
            b"",
            b"5498809e-08 ChA\r\n",
            b"4.7e-08 ChA\r\n",
        ]
    )
    lines = TinyPfa(port).lines()
    assert [next(lines) for _ in range(5)] == [
        "4.6e-08 ChA",
        None,
        None,
        "4.609060585498809e-08 ChA",
        "4.7e-08 ChA",
    ]
    assert caplog.text.count("a read timed out within a line") == 1


def test_a_line_whose_start_is_not_its_own_is_a_bad_line() -> None:
    port = Slow([b"ch> garb", b"4.6e-08 ChA\r\n", b"4.7e-08 ChA\r\n"])
    lines = TinyPfa(port).lines()
    assert next(lines) is None
    with pytest.raises(BadLine):
        parse_line(next(lines) or "")
    assert next(lines) == "4.7e-08 ChA"


def _clock_results(times: list[float]) -> list[int]:
    clock = LineClock(TAU_S)
    return [clock.line(t) for t in times]


def test_line_clock_finds_no_gap_on_steady_lines() -> None:
    assert not any(_clock_results([i * TAU_S for i in range(1000)]))


def test_line_clock_finds_no_gap_in_a_late_batch() -> None:
    # Lines 10-14 held up 0.4 s, then delivered together.
    times = (
        [i * TAU_S for i in range(10)] + [1.4] * 5 + [i * TAU_S for i in range(15, 40)]
    )
    assert not any(_clock_results(times))


def test_line_clock_counts_missing_lines_after_its_hold() -> None:
    # Lines 10-14 lost.
    times = [i * TAU_S for i in range(10)] + [i * TAU_S for i in range(15, 60)]
    results = _clock_results(times)
    assert sum(results) == 5
    hold_lines = round(LineClock.HOLD_S / TAU_S)
    assert results.index(5) == 10 + hold_lines


def _arrivals(
    sent: list[int], *, tau_s: float = TAU_S, drift: float = 0.0, jitter_s: float = 0.0
) -> list[float]:
    """When the lines numbered `sent` arrive: the device's tau longer by
    `drift`, as a fraction, and each line late by up to `jitter_s`."""
    late = random.Random(1)
    return [i * tau_s * (1 + drift) + late.uniform(0, jitter_s) for i in sent]


def _gaps(times: list[float], *, tau_s: float = TAU_S) -> list[int]:
    clock = LineClock(tau_s)
    return [missing for t in times if (missing := clock.line(t))]


@pytest.mark.parametrize("drift", [0.0, 1e-4, -1e-4, 1e-3, -1e-3])
@pytest.mark.parametrize("jitter_s", [0.0, 0.04])
def test_line_clock_finds_each_lost_line_and_no_other_gap(
    drift: float, jitter_s: float, caplog: pytest.LogCaptureFixture
) -> None:
    # 1000 s: 0.1 s of drift at 1e-4, 1 s at 1e-3.
    sent = list(range(10000))
    times = _arrivals(sent, drift=drift, jitter_s=jitter_s)
    assert not _gaps(times)
    lost = {1000, 3000, 3001, 3002, 7000}
    assert _gaps([times[i] for i in sent if i not in lost]) == [1, 3, 1]
    assert not caplog.records


@pytest.mark.parametrize("tau_s", [0.01, 0.1, 1.0, 10.0])
def test_line_clock_finds_a_lost_line_at_any_tau(tau_s: float) -> None:
    sent = [i for i in range(1000) if i != 500]
    assert _gaps(_arrivals(sent, tau_s=tau_s), tau_s=tau_s) == [1]


@pytest.mark.parametrize("lost", [0, 1, 7])
def test_line_clock_counts_only_lines_lost_in_a_stall(lost: int) -> None:
    # The host stalls 5 s from line 100 and takes the lines at once; the
    # stall's last `lost` are not among them.
    times = [
        max(i * TAU_S, 15.0) if i >= 100 else i * TAU_S
        for i in range(400)
        if not 150 - lost <= i < 150
    ]
    assert _gaps(times) == ([lost] if lost else [])


def test_line_clock_finds_a_line_lost_after_a_late_first_one() -> None:
    times = _arrivals([i for i in range(200) if i != 100])
    times[0] = 0.09
    assert _gaps(times) == [1]


@pytest.mark.parametrize("late", [1.5, 2.5, 3.5])
def test_line_clock_takes_a_delay_of_half_a_line_over(late: float) -> None:
    times = [(i + (late if i >= 100 else 0.0)) * TAU_S for i in range(200)]
    assert _gaps(times) in ([math.floor(late)], [math.ceil(late)])


def test_line_clock_counts_two_losses_within_a_hold() -> None:
    assert _gaps(_arrivals([i for i in range(200) if i not in (100, 105)])) == [1, 1]


def test_line_clock_takes_a_lasting_delay_for_a_gap_and_logs_its_end(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Lines 100-149, 5 s, each a line late.
    times = [(i + (100 <= i < 150)) * TAU_S for i in range(300)]
    assert _gaps(times) == [1]
    assert caplog.text.count("1.0 lines more than expected") == 1


def test_line_clock_counts_the_time_since_the_last_line_on_resume() -> None:
    clock = LineClock(TAU_S)
    for i in range(10):
        clock.line(i * TAU_S)
    clock.resume()
    assert clock.line(0.9 + 3.0) == 29
    assert clock.line(0.9 + 3.1) == 0


def _phase(i: int) -> str:
    """Line i's phase, as the unit sends one."""
    return f"{4.6e-8 + i * 1e-12:.15e}"


def _record(
    port: FakePort, line_times: list[float], *, lines: int
) -> list[dict[str, str]]:
    """Record until `lines` rows of readings, line k arriving at
    line_times[k]."""
    out = io.StringIO()
    writer = csv.DictWriter(out, tiny_pfa.COLUMNS)
    writer.writeheader()
    ticks = iter([line_times[0], *line_times])
    utc = datetime.datetime(2026, 12, 12, 22, 0, tzinfo=datetime.UTC)
    tiny_pfa.record(
        TinyPfa(port),
        writer,
        out,
        LineClock(TAU_S),
        now=lambda: next(ticks),
        utc_now=lambda: utc,
        max_lines=lines,
    )
    return list(csv.DictReader(io.StringIO(out.getvalue())))


def test_record_writes_the_capture_with_the_echo_skipped() -> None:
    # The echo, then 29 readings.
    rows = _record(
        FakePort(REPLIES, pending=LOG_USB),
        [i * TAU_S for i in range(30)],
        lines=29,
    )
    assert len(rows) == 29
    assert rows[0] == {
        "utc": "2026-12-12T22:00:00.000000Z",
        "monotonic_s": "0.100000",
        "channel": "ChA",
        "phase_s": "4.609060585498809e-08",
        "missing": "",
    }


def test_record_skips_a_bad_line_and_writes_a_gap_row(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sent = [i for i in range(60) if not 20 <= i < 25]
    lines = [f"{_phase(i)} ChA\r\n" for i in sent]
    lines[5] = "garbage\r\n"
    rows = _record(
        FakePort(REPLIES, pending="".join(lines).encode()),
        [i * TAU_S for i in sent],
        lines=len(sent) - 1,
    )
    # The bad line counts as missing, by itself.
    assert [r["missing"] for r in rows if r["missing"]] == ["1", "5"]
    bad = next(i for i, r in enumerate(rows) if r["missing"])
    assert rows[bad + 1]["phase_s"] == repr(float(_phase(6)))
    # The gap row is where the five are missing: after line 19's row,
    # before line 25's, and at its time.
    at = next(i for i, r in enumerate(rows) if r["missing"] == "5")
    assert rows[at - 1]["phase_s"] == repr(float(_phase(19)))
    assert rows[at + 1]["phase_s"] == repr(float(_phase(25)))
    assert rows[at]["monotonic_s"] == rows[at + 1]["monotonic_s"] == "2.500000"
    # Every reading is in the file once, in order.
    phases = [float(r["phase_s"]) for r in rows if r["channel"]]
    assert phases == sorted(phases)
    assert len(set(phases)) == len(phases)
    assert len([r for r in rows if r["channel"]]) == len(sent) - 1
    assert "not a log line: 'garbage'" in caplog.text
    assert "gap: 1 lines missing" in caplog.text
    assert "gap: 5 lines missing" in caplog.text


def test_record_puts_each_gap_row_of_one_lost_line_at_its_place() -> None:
    # Lines 20 and 26 lost, within one hold.
    sent = [i for i in range(80) if i not in (20, 26)]
    rows = _record(
        FakePort(REPLIES, pending=_log_lines(sent)),
        [i * TAU_S for i in sent],
        lines=len(sent),
    )
    assert [(i, r["missing"]) for i, r in enumerate(rows) if r["missing"]] == [
        (20, "1"),
        (26, "1"),
    ]
    phases = [r["phase_s"] for r in rows if r["channel"]]
    assert phases == [repr(float(_phase(i))) for i in sent]


def test_record_puts_two_gaps_with_a_line_between_each_at_its_place() -> None:
    # The second gap longer than the clock's hold.
    sent = [*range(50), 63, *range(118, 180)]
    rows = _record(
        FakePort(REPLIES, pending=_log_lines(sent)),
        [i * TAU_S for i in sent],
        lines=len(sent),
    )
    assert [(i, r["missing"]) for i, r in enumerate(rows) if r["missing"]] == [
        (50, "13"),
        (52, "54"),
    ]


def _log_lines(sent: list[int]) -> bytes:
    return "".join(f"{_phase(i)} ChA\r\n" for i in sent).encode()


def test_record_writes_a_late_batch_in_order_with_no_gap_row() -> None:
    # Lines 10-14 held up 0.4 s, then delivered together.
    times = (
        [i * TAU_S for i in range(10)] + [1.4] * 5 + [i * TAU_S for i in range(15, 40)]
    )
    rows = _record(
        FakePort(REPLIES, pending=_log_lines(list(range(40)))), times, lines=40
    )
    assert not any(r["missing"] for r in rows)
    assert [float(r["phase_s"]) for r in rows] == [float(_phase(i)) for i in range(40)]


def test_record_writes_the_lines_kept_back_when_it_stops(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Lines 10-14 lost, and the log stopped 0.5 s after, within the hold.
    sent = [i for i in range(30) if not 10 <= i < 15]
    rows = _record(
        FakePort(REPLIES, pending=_log_lines(sent)),
        [i * TAU_S for i in sent],
        lines=15,
    )
    assert len(rows) == 15
    assert not any(r["missing"] for r in rows)
    assert "not yet a gap when the log stopped" in caplog.text


def test_record_writes_the_lines_kept_back_when_the_port_is_lost() -> None:
    sent = [i for i in range(20) if not 10 <= i < 15]

    class Lost(FakePort):
        def readline(self, size: int = -1, /) -> bytes:
            if not self.buffer:
                raise OSError("port lost")
            return super().readline(size)

    out = io.StringIO()
    writer = csv.DictWriter(out, tiny_pfa.COLUMNS)
    ticks = iter([0.0, *(i * TAU_S for i in sent)])
    with pytest.raises(OSError, match="port lost"):
        tiny_pfa.record(
            TinyPfa(Lost(REPLIES, pending=_log_lines(sent))),
            writer,
            out,
            LineClock(TAU_S),
            now=lambda: next(ticks),
        )
    assert len(out.getvalue().splitlines()) == len(sent)


def test_write_header_records_firmware_and_settings() -> None:
    out = io.StringIO()
    tiny_pfa.write_header(
        out,
        path="/dev/null",
        version="v1",
        info="Board: tinyPFA\nSynthesizer: Si5351? (00 00 00 00)",
        settings={"tau": "0.100"},
    )
    text = out.getvalue()
    assert text.splitlines()[1] == "# revision: abc1234"
    assert "# version: v1\n" in text
    assert "# info: Synthesizer: Si5351? (00 00 00 00)\n" in text
    assert "# tau: 0.100\n" in text
    assert "# sign: rises as input 2 gains time on input 1" in text


class LoggingPort(FakePort):
    """`log usb` turns the log on: `log` then reports it, and a log line
    comes before each later reply."""

    def write(self, data: bytes, /) -> int:
        if self.replies["log"].endswith(" usb"):
            self.buffer += b"4.6e-08 ChA\r\n"
        written = super().write(data)
        if data == b"log usb\r":
            self.replies["log"] = self.replies["log"].replace(" off", " usb")
        return written


def test_begin_writes_the_header_with_the_log_running() -> None:
    port = LoggingPort(dict(REPLIES))
    out = io.StringIO()
    tiny_pfa.begin(TinyPfa(port), out, path="/dev/null")
    assert port.sent[0] == "log usb"
    text = out.getvalue()
    assert "# log: unwrapped usb\n" in text
    assert "# version: v1.2.00-234-g8d2dc65\n" in text
    assert "# info: Synthesizer: Si5351? (00 00 00 00)\n" in text
    assert "ChA" not in text


def log_arguments(tmp_path: Path) -> argparse.Namespace:
    return argparse.Namespace(
        port="/dev/pfa", tau=TAU_S, decimation=10, frequency=10e6, out_dir=tmp_path
    )


@pytest.fixture
def ports(monkeypatch: pytest.MonkeyPatch) -> list[FakePort]:
    """The ports serial.Serial opens, in turn; no waiting between tries,
    and each port's USB serial number its `usb` attribute's."""
    queue: list[FakePort] = []
    opened: list[FakePort] = []

    def open_next(*args: object, **keywords: object) -> FakePort:
        opened.append(queue.pop(0))
        return opened[-1]

    monkeypatch.setattr(serial, "Serial", open_next)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr(
        tiny_pfa, "usb_serial", lambda path: getattr(opened[-1], "usb", "400")
    )
    return queue


UNIT = tiny_pfa.Identity(usb_serial="400", version="v1.2.00-234-g8d2dc65")


def test_a_port_reopened_on_the_same_unit_is_configured_and_logs(
    ports: list[FakePort], tmp_path: Path
) -> None:
    port = FakePort(REPLIES)
    ports.append(port)
    tiny_pfa._reopen(log_arguments(tmp_path), UNIT)
    assert port.sent == [
        "version",
        "decimation 10",
        "tau 0.1",
        "sweep 10000000 10000000",
        "log unwrapped",
        "log usb",
    ]
    assert not port.closed


@pytest.mark.parametrize(
    ("replies", "usb"),
    [
        (REPLIES | {"version": "v1.2.00-224-g0000000"}, "400"),
        (REPLIES, "401"),
        (REPLIES, None),
    ],
)
def test_a_port_reopened_on_another_unit_ends_the_log_and_sets_nothing(
    ports: list[FakePort], tmp_path: Path, replies: dict[str, str], usb: str | None
) -> None:
    port = FakePort(replies)
    port.usb = usb  # type: ignore[attr-defined]
    ports.append(port)
    with pytest.raises(tiny_pfa.AnotherUnit, match="/dev/pfa: now Identity"):
        tiny_pfa._reopen(log_arguments(tmp_path), UNIT)
    assert port.sent == ["version"]
    assert port.closed


def test_a_port_that_does_not_answer_is_tried_again(
    ports: list[FakePort], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    class Silent(FakePort):
        def write(self, data: bytes, /) -> int:
            return len(data)

    silent, port = Silent(REPLIES), FakePort(REPLIES)
    ports.extend([silent, port])
    tiny_pfa._reopen(log_arguments(tmp_path), UNIT)
    assert silent.closed
    assert "reopen failed: 'version': no echo" in caplog.text
    assert port.sent[-1] == "log usb"


def test_log_ends_when_the_port_comes_back_as_another_unit(
    ports: list[FakePort], tmp_path: Path
) -> None:
    class Lost(LoggingPort):
        def readline(self, size: int = -1, /) -> bytes:
            if not self.buffer:
                raise serial.SerialException("port lost")
            return super().readline(size)

    first = Lost(dict(REPLIES))
    other = FakePort(REPLIES | {"version": "v0"})
    ports.extend([first, other])
    with pytest.raises(tiny_pfa.AnotherUnit, match="where the log began with"):
        tiny_pfa._log(log_arguments(tmp_path))
    assert first.closed
    assert other.closed
    assert other.sent == ["version"]
    # Nothing is sent to the first port once it is lost.
    assert first.sent[-1] != "log off"
    (log,) = tmp_path.glob("tiny_pfa_*.csv")
    assert "# version: v1.2.00-234-g8d2dc65\n" in log.read_text()


def test_log_of_a_port_in_use_makes_no_file(
    ports: list[FakePort], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(serial_port, "holders", lambda path: [42])
    ports.append(FakePort(REPLIES))
    with pytest.raises(serial_port.PortInUse, match="held by process 42"):
        tiny_pfa._log(log_arguments(tmp_path))
    # Nor is the port opened.
    assert len(ports) == 1
    assert list(tmp_path.iterdir()) == []


def test_log_of_a_unit_that_does_not_answer_makes_no_file(
    ports: list[FakePort], tmp_path: Path
) -> None:
    port = FakePort({})
    ports.append(port)
    with pytest.raises(TinyPfaError):
        tiny_pfa._log(log_arguments(tmp_path))
    assert port.closed
    assert list(tmp_path.iterdir()) == []


def test_log_whose_file_cannot_be_made_closes_the_port(
    ports: list[FakePort], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    port = FakePort(REPLIES)
    ports.append(port)
    monkeypatch.setattr(tiny_pfa, "LOG_NAME", "missing/log.csv")
    with pytest.raises(FileNotFoundError):
        tiny_pfa._log(log_arguments(tmp_path))
    assert port.closed
    assert "log usb" not in port.sent


class Opened:
    """What main() opens in place of the port: its path, and stop_log."""

    paths: ClassVar[list[str]] = []

    @classmethod
    def open(cls, path: str) -> "Opened":
        cls.paths.append(path)
        return cls()

    def __enter__(self) -> "Opened":
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def stop_log(self) -> None:
        pass


def test_main_opens_the_port_given_else_the_settings(
    monkeypatch: pytest.MonkeyPatch, site_settings: Config
) -> None:
    monkeypatch.setattr(tiny_pfa, "TinyPfa", Opened)
    Opened.paths = []
    assert tiny_pfa.main(["--port", "/dev/null", "log-off"]) == 0
    assert tiny_pfa.main(["log-off"]) == 0
    assert Opened.paths == [
        "/dev/null",
        site_settings.string(tiny_pfa.CONFIG_SECTION, "port"),
    ]


def test_main_without_a_port_or_its_setting_opens_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tiny_pfa, "TinyPfa", Opened)
    Opened.paths = []
    with pytest.raises(ConfigError, match=r"^no \[tiny_pfa\] port: "):
        tiny_pfa.main(["log-off"])
    assert Opened.paths == []


def test_analyze_needs_no_port(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from ee_instruments import tiny_pfa_analysis  # noqa: PLC0415

    analyzed: list[Path] = []
    monkeypatch.setattr(
        tiny_pfa_analysis, "analyze", lambda log, **_: analyzed.append(log)
    )
    assert tiny_pfa.main(["analyze", str(tmp_path / "log.csv")]) == 0
    assert analyzed == [tmp_path / "log.csv"]
