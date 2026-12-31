"""The modes of an SSA3000X Plus: what is refused in another, and the change."""

from collections import deque
from pathlib import Path

import pytest
import pyvisa
from fake_scpi import FakeManager
from fake_siglent_ssa3000x import RESOURCE, Clock, FakeSSA

from ee_instruments import bitmap, siglent_ssa3000x
from ee_instruments.scpi import ScpiError, SettingsMismatch
from ee_instruments.siglent_ssa3000x import SiglentSSA3000X
from ee_instruments.siglent_ssa3000x_base import (
    MODE_SETTLE_S,
    POLL_S,
    AnalyzerMode,
    NoOption,
    SiglentAnalyzer,
    WrongMode,
)

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

SET_EMI = ":INSTrument EMI"


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    return Clock(monkeypatch)


def in_mode(answer: str) -> FakeSSA:
    resource = FakeSSA()
    resource.answers[":INSTrument?"] = answer
    return resource


def cli(monkeypatch: pytest.MonkeyPatch, resource: FakeSSA, *argv: str) -> None:
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert siglent_ssa3000x.main(list(argv)) == 0


@pytest.mark.parametrize(
    "argv",
    [
        ["sweep", "--center", "100M", "--span", "1M"],
        ["trace"],
        ["peak"],
        ["marker", "100M"],
        ["status"],
        ["preamp", "on"],
        ["tracking-generator", "on"],
        ["limit-test", "read"],
        ["measurement"],
    ],
)
@pytest.mark.parametrize("mode", ["MA", "DTF", "VNA", "EMI"])
def test_a_spectrum_verb_is_refused_in_another_mode_with_nothing_sent(
    monkeypatch: pytest.MonkeyPatch, mode: str, argv: list[str]
) -> None:
    resource = in_mode(mode)
    with pytest.raises(WrongMode, match="mode spectrum"):
        cli(monkeypatch, resource, *argv)
    assert resource.written == ["*ESR?", "*CLS", "*IDN?", ":INSTrument?"]
    assert resource.closed


@pytest.mark.parametrize(
    "verb",
    ["identify", "errors", "clear", "reset", "preset", "grab"],
)
def test_a_verb_of_every_mode_does_not_ask_the_mode(
    monkeypatch: pytest.MonkeyPatch, verb: str
) -> None:
    resource = in_mode("EMI")
    cli(monkeypatch, resource, verb)
    assert ":INSTrument?" not in resource.written


@pytest.mark.parametrize(
    ("answer", "printed"),
    [("SA", "spectrum"), ("sa", "spectrum"), ("MA", "modulation"), ("EMI", "emi")],
)
def test_mode_prints_the_mode(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: str,
    printed: str,
) -> None:
    resource = in_mode(answer)
    cli(monkeypatch, resource, "mode")
    assert capsys.readouterr().out == f"{printed}\n"
    assert not [sent for sent in resource.written if sent.startswith(":INSTrument ")]


def test_an_answer_that_is_no_mode_is_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = in_mode("EMIT")
    with pytest.raises(ValueError, match="answered 'EMIT'"):
        cli(monkeypatch, resource, "mode")
    with pytest.raises(ValueError, match="answered 'EMIT'"):
        SiglentSSA3000X(FakeManager(resource), RESOURCE).open()


def test_mode_changes_the_mode_and_reads_it_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeSSA()
    cli(monkeypatch, resource, "mode", "emi")
    sent = resource.written.index(SET_EMI)
    assert ":SYSTem:OPTions?" in resource.written[:sent]
    assert ":INSTrument?" in resource.written[sent:]
    cli(monkeypatch, resource, "mode", "spectrum")
    assert resource.answers[":INSTrument?"] == "SA"


def test_each_change_of_mode_is_followed_by_a_pause(
    monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    resource = FakeSSA()
    for mode in ("emi", "spectrum"):
        clock.slept.clear()
        cli(monkeypatch, resource, "mode", mode)
        assert clock.slept == [MODE_SETTLE_S]
    clock.slept.clear()
    cli(monkeypatch, resource, "mode", "spectrum")
    cli(monkeypatch, resource, "mode")
    assert clock.slept == []


def test_a_change_of_mode_that_fails_is_followed_by_the_pause_too(
    clock: Clock,
) -> None:
    resource = FakeSSA()
    analyzer = SiglentAnalyzer(FakeManager(resource), RESOURCE).open()
    resource.sequences[":INSTrument?"] = deque(["SA"])
    with pytest.raises(SettingsMismatch):
        analyzer.select_mode(mode=AnalyzerMode.EMI)
    assert clock.slept[-2:] == [POLL_S, MODE_SETTLE_S]


def test_the_mode_there_already_is_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = in_mode("EMI")
    cli(monkeypatch, resource, "mode", "emi")
    assert SET_EMI not in resource.written


@pytest.mark.parametrize("listed", ["Meas,,,REFL,,,,,,,", "", "Meas,EMIX,DM"])
@pytest.mark.parametrize(
    ("mode", "option"), [("emi", "SSA3000XP-EMI"), ("modulation", "SSA3000XP-AMA")]
)
def test_a_mode_without_its_option_is_refused_by_name(
    monkeypatch: pytest.MonkeyPatch, mode: str, option: str, listed: str
) -> None:
    resource = FakeSSA()
    resource.answers[":SYSTem:OPTions?"] = listed
    with pytest.raises(NoOption, match=option):
        cli(monkeypatch, resource, "mode", mode)
    assert resource.answers[":INSTrument?"] == "SA"


def test_a_mode_refused_or_not_reached_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeSSA()
    resource.refused.add(":INSTrument")
    with pytest.raises(ScpiError):
        cli(monkeypatch, resource, "mode", "emi")
    resource = FakeSSA()
    resource.sequences[":INSTrument?"] = deque(["SA"])
    monkeypatch.setattr(SiglentAnalyzer, "TIMEOUT_S", 0.0)
    analyzer = SiglentAnalyzer(FakeManager(resource), RESOURCE).open()
    with pytest.raises(SettingsMismatch, match="SA"):
        analyzer.select_mode(mode=AnalyzerMode.EMI)


def test_a_change_of_mode_is_waited_for() -> None:
    resource = FakeSSA()
    analyzer = SiglentAnalyzer(FakeManager(resource), RESOURCE).open()
    resource.sequences[":INSTrument?"] = deque(["SA", "SA", "EMI"])
    analyzer.select_mode(mode=AnalyzerMode.EMI)
    assert resource.written.count(":INSTrument?") >= 3


def test_the_modulation_analyzer_is_entered_from_the_spectrum_analyzer_sweeping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = in_mode("EMI")
    cli(monkeypatch, resource, "mode", "modulation")
    sent = [
        m for m in resource.written if m.startswith((":INST", ":INIT")) and " " in m
    ]
    assert sent == [":INSTrument SA", ":INITiate:CONTinuous ON", ":INSTrument MA"]


def opened(resource: FakeSSA) -> SiglentAnalyzer:
    driver = SiglentAnalyzer(FakeManager(resource), RESOURCE).open()
    resource.written.clear()
    return driver


@pytest.mark.parametrize("mode", ["SA", "MA", "EMI"])
def test_grab_writes_the_screen_as_a_png(
    monkeypatch: pytest.MonkeyPatch,
    capsysbinary: pytest.CaptureFixture[bytes],
    tmp_path: Path,
    mode: str,
) -> None:
    resource = in_mode(mode)
    picture = bitmap.png(resource.screen.removesuffix(b"\n"))
    cli(monkeypatch, resource, "grab", str(tmp_path / "screen.png"))
    assert (tmp_path / "screen.png").read_bytes() == picture
    cli(monkeypatch, resource, "grab")
    assert capsysbinary.readouterr().out == picture


def test_a_screenshot_leaves_nothing_unread_and_the_timeout_as_it_was() -> None:
    resource = FakeSSA()
    driver = opened(resource)
    timeout = resource.timeout
    driver.screenshot()
    assert resource.written == [":HCOPy:SDUMp:DATA?"]
    assert not resource.raw
    assert resource.timeout == timeout


@pytest.mark.parametrize("missing", [1, 10])
def test_a_screenshot_cut_short_raises_and_clears_the_device(missing: int) -> None:
    resource = FakeSSA()
    driver = opened(resource)
    clears = resource.clears
    resource.screen = resource.screen[:-missing]
    with pytest.raises(TimeoutError):
        driver.screenshot()
    assert resource.clears == clears + 1
    assert not resource.raw


def test_an_answer_that_is_no_bitmap_raises_and_is_dropped() -> None:
    resource = FakeSSA()
    driver = opened(resource)
    resource.screen = b"#9001843254" + bytes(100)
    with pytest.raises(ValueError, match="not a bitmap"):
        driver.screenshot()
    assert not resource.raw
