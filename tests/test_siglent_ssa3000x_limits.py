"""The limit lines of an SSA3000X Plus."""

import pytest
import pyvisa
from fake_scpi import FakeManager
from fake_siglent_ssa3000x import RESOURCE, FakeSSA

from ee_instruments import siglent_ssa3000x
from ee_instruments.siglent_ssa3000x import (
    LimitType,
    SiglentSSA3000X,
)
from ee_instruments.siglent_ssa3000x_base import (
    LimitPoint,
    limit_points,
)

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

RESULT = ":CALCulate:LLINe:FAIL?"


def limits_sent(resource: FakeSSA) -> list[str]:
    """The limit lines' commands, not their queries."""
    return [
        sent for sent in resource.written if ":LLINe" in sent and not sent.endswith("?")
    ]


def analyzer(resource: FakeSSA) -> SiglentSSA3000X:
    return SiglentSSA3000X(FakeManager(resource), RESOURCE).open()


def cli(monkeypatch: pytest.MonkeyPatch, resource: FakeSSA, *argv: str) -> None:
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert siglent_ssa3000x.main(list(argv)) == 0


def point(frequency_hz: float, level_dBm: float = -50.0) -> LimitPoint:
    return LimitPoint(frequency_hz=frequency_hz, level=level_dBm)


def test_limit_line_sets_a_level_and_turns_it_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeSSA()
    cli(monkeypatch, resource, "limit-line", "2", "lower", "--level", "-80")
    assert limits_sent(resource) == [
        ":CALCulate:LLINe2:TYPE LOWer",
        ":CALCulate:LLINe2:MODE LINE",
        ":CALCulate:LLINe2:Y -80.0 DBM",
        ":CALCulate:LLINe2:STATe ON",
    ]


def test_limit_line_sets_points_and_turns_it_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeSSA()
    cli(
        monkeypatch,
        resource,
        *["limit-line", "1", "upper", "--points", "88M:-50,108M:-50,108M:-20"],
    )
    assert limits_sent(resource) == [
        ":CALCulate:LLINe1:TYPE UPPer",
        ":CALCulate:LLINe1:MODE POINt",
        ":CALCulate:LLINe1:DATA 88000000.0,-50.0,108000000.0,-50.0,108000000.0,-20.0",
        ":CALCulate:LLINe1:STATe ON",
    ]


def test_limit_line_off_changes_nothing_else(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = FakeSSA()
    cli(monkeypatch, resource, "limit-line", "1", "off")
    assert limits_sent(resource) == [":CALCulate:LLINe1:STATe OFF"]


@pytest.mark.parametrize("argv", [["1", "upper"], ["1", "off", "--level", "0"]])
def test_limit_line_wants_a_shape_unless_off(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    resource = FakeSSA()
    with pytest.raises(ValueError, match="--level or --points"):
        cli(monkeypatch, resource, "limit-line", *argv)
    assert resource.written == []


@pytest.mark.parametrize("text", ["", "88M", "88M:", ":-50", "88M:-50,", "88M:-50:1"])
def test_points_that_are_none_are_refused(text: str) -> None:
    with pytest.raises(ValueError, match="invalid value|could not convert"):
        limit_points(text)


@pytest.mark.parametrize(
    ("points", "message"),
    [
        ([], "0 limit points"),
        ([point(1e6)] * 101, "101 limit points"),
        ([point(2.2e9)], "limit point"),
        ([point(1e6, 331.0)], "limit 331"),
        ([point(2e6), point(1e6)], "below the one before it"),
    ],
)
def test_points_out_of_range_set_nothing(
    points: list[LimitPoint], message: str
) -> None:
    resource = FakeSSA()
    with pytest.raises(ValueError, match=message):
        analyzer(resource).set_limit_points(
            line=1, limit_type=LimitType.UPPER, points=points
        )
    assert limits_sent(resource) == []


def test_as_many_points_as_the_line_holds_are_set() -> None:
    resource = FakeSSA()
    analyzer(resource).set_limit_points(
        line=1, limit_type=LimitType.UPPER, points=[point(1e6)] * 100
    )
    assert limits_sent(resource)[-1].count(",") == 199


def test_points_are_refused_against_time_and_the_domain_is_left() -> None:
    resource = FakeSSA()
    resource.answers[":CALCulate:LLINe:CONTrol:DOMain?"] = "TIME"
    with pytest.raises(ValueError, match="against time"):
        analyzer(resource).set_limit_points(
            line=1, limit_type=LimitType.UPPER, points=[point(1e6)]
        )
    assert limits_sent(resource) == []


def test_a_level_out_of_range_or_another_line_sets_nothing() -> None:
    resource = FakeSSA()
    driver = analyzer(resource)
    with pytest.raises(ValueError, match="limit -401"):
        driver.set_limit_level(line=1, limit_type=LimitType.UPPER, level_dBm=-401)
    with pytest.raises(ValueError, match="no limit line 3"):
        driver.turn_limit_line(line=3, on=True)
    assert limits_sent(resource) == []


@pytest.mark.parametrize(
    ("answer", "printed"), [("PASS", "pass\n"), ("FAIL", "fail\n")]
)
def test_limit_test_reads_the_result(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: str,
    printed: str,
) -> None:
    resource = FakeSSA()
    resource.answers[RESULT] = answer
    cli(monkeypatch, resource, "limit-line", "2", "upper", "--level", "0")
    cli(monkeypatch, resource, "limit-test", "on")
    cli(monkeypatch, resource, "limit-test", "read")
    assert capsys.readouterr().out == printed


def test_a_result_with_nothing_tested_is_refused() -> None:
    resource = FakeSSA()
    resource.answers[RESULT] = "PASS"
    driver = analyzer(resource)
    with pytest.raises(ValueError, match="the limit test is off"):
        driver.limit_test_passed()
    driver.turn_limit_test(on=True)
    with pytest.raises(ValueError, match="no limit line is on"):
        driver.limit_test_passed()
    driver.turn_limit_line(line=1, on=True)
    assert driver.limit_test_passed()
    driver.turn_limit_test(on=False)
    assert not driver.limit_test_on()


def test_the_beep_and_the_stop_are_set() -> None:
    resource = FakeSSA()
    driver = analyzer(resource)
    driver.set_limit_beep(on=False)
    driver.set_limit_fail_stop(on=True)
    assert limits_sent(resource) == [
        ":CALCulate:LLINe:CONTrol:BEEP OFF",
        ":CALCulate:LLINe:FAIL:STOP ON",
    ]
