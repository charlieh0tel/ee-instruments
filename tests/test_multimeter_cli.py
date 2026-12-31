import argparse

import pytest
from fake_scpi import FakeManager, FakeResource

from ee_instruments import multimeter_cli
from ee_instruments.dmm import Dmm
from ee_instruments.hp_34401a import HP34401A

RESOURCE = "TCPIP::meter.example::inst0::INSTR"

# How a meter answers the status queries, DC volts on the 10 V range.
DC_VOLTS = {
    ":SENS:FUNC?": '"VOLT"',
    ":SENS:VOLT:DC:RANG?": "+1.00000000E+01",
    ":SENS:VOLT:DC:RANG:AUTO?": "1",
    ":SENS:VOLT:DC:NPLC?": "+1.00000000E+01",
    ":SENS:ZERO:AUTO?": "1",
    ":ROUT:TERM?": "FRON",
    ":TRIG:SOUR?": "IMM",
    ":TRIG:COUN?": "+1.00000000E+00",
    ":SAMP:COUN?": "+1",
    ":TRIG:DEL:AUTO?": "1",
    ":TRIG:DEL?": "+1.50000000E-03",
}
# The trigger lines status prints for DC_VOLTS.
TRIGGER_LINES = [
    "trigger source: immediate",
    "trigger count: 1",
    "samples: 1",
    "auto delay: on",
    "trigger delay: 0.0015 s",
]


def run(
    *argv: str,
    cls: type[Dmm] = Dmm,
    answers: dict[str, str] | None = None,
    resource: FakeResource | None = None,
) -> list[str]:
    """Parse and run a core verb on a fake meter of `cls`, by `resource`,
    not opened before; what it was sent.  The meter is closed after."""
    resource = resource or FakeResource()
    resource.answers.update(answers or {})

    def open_meter(args: argparse.Namespace) -> Dmm:
        return cls(FakeManager(resource), RESOURCE)

    parser = argparse.ArgumentParser()
    multimeter_cli.add_verbs(parser.add_subparsers(required=True), open_meter)
    args = parser.parse_args(argv)
    try:
        args.run(args)
    finally:
        assert resource.closed
    return resource.written


def test_read_triggers_once_and_prints_the_reading(
    capsys: pytest.CaptureFixture[str],
) -> None:
    sent = run("read", answers={":READ?": "-1.23456700E-03"})
    assert sent[-7:] == [
        ":TRIG:SOUR IMMediate",
        ":TRIG:COUN 1",
        ":SAMP:COUN 1",
        ":TRIG:DEL:AUTO ON",
        "*OPC?",
        "SYST:ERR?",
        ":READ?",
    ]
    assert capsys.readouterr().out == "-0.001234567\n"


def test_read_count_takes_that_many_readings(
    capsys: pytest.CaptureFixture[str],
) -> None:
    sent = run("read", "--count", "3", answers={":READ?": "+1.0E+00,+2.0E+00,+3.0E+00"})
    assert ":SAMP:COUN 3" in sent
    assert capsys.readouterr().out.splitlines() == ["1.0", "2.0", "3.0"]


def test_read_prints_none_for_an_overload(capsys: pytest.CaptureFixture[str]) -> None:
    run("read", "--count", "2", answers={":READ?": "+1.0E+00,+9.90000000E+37"})
    assert capsys.readouterr().out.splitlines() == ["1.0", "none"]


def test_read_passes_the_timeout() -> None:
    with pytest.raises(ValueError, match="Timeout 0.0 s"):
        run("read", "--timeout", "0", answers={":READ?": "+1.0E+00"})


@pytest.mark.parametrize("count", ["0", "50001"])
def test_read_refuses_a_count_past_the_models_limits_before_sending(
    count: str,
) -> None:
    resource = FakeResource()
    with pytest.raises(ValueError, match="sample count"):
        run("read", "--count", count, cls=HP34401A, resource=resource)
    assert not any(w.startswith((":TRIG", ":SAMP", ":READ")) for w in resource.written)


def test_status_prints_the_function_and_its_settings(
    capsys: pytest.CaptureFixture[str],
) -> None:
    run("status", answers=DC_VOLTS)
    assert capsys.readouterr().out.splitlines() == [
        "function: dc_volts",
        "range: 10 V",
        "auto range: on",
        "nplc: 10",
        "autozero: on",
        "terminals: front",
        *TRIGGER_LINES,
    ]


def test_status_of_frequency_prints_its_aperture(
    capsys: pytest.CaptureFixture[str],
) -> None:
    answers = {
        **DC_VOLTS,
        ":SENS:FUNC?": '"FREQ"',
        ":SENS:FREQ:APER?": "+1.00000000E-01",
        ":SENS:ZERO:AUTO?": "0",
        ":ROUT:TERM?": "REAR",
    }
    sent = run("status", answers=answers)
    assert capsys.readouterr().out.splitlines() == [
        "function: frequency",
        "aperture: 0.1 s",
        "autozero: off",
        "terminals: rear",
        *TRIGGER_LINES,
    ]
    assert not any(":RANG" in w or ":NPLC" in w for w in sent)


def test_status_leaves_out_an_integration_time_the_model_lacks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    answers = {
        **DC_VOLTS,
        ":SENS:FUNC?": '"VOLT:AC"',
        ":SENS:VOLT:AC:RANG?": "+1.00000000E+02",
        ":SENS:VOLT:AC:RANG:AUTO?": "0",
    }
    sent = run("status", cls=HP34401A, answers=answers)
    assert capsys.readouterr().out.splitlines()[:4] == [
        "function: ac_volts",
        "range: 100 V",
        "auto range: off",
        "autozero: on",
    ]
    assert not any(":NPLC" in w for w in sent)


def test_configure_selects_the_function_auto_ranged() -> None:
    sent = run("configure", "dc_volts", "--nplc", "10")
    assert sent[-5:] == [
        ":SENS:FUNC 'VOLTage:DC'",
        ":SENS:VOLT:DC:RANG:AUTO ON",
        ":SENS:VOLT:DC:NPLC 10.0",
        "*OPC?",
        "SYST:ERR?",
    ]


def test_configure_a_range() -> None:
    sent = run("configure", "resistance", "--range", "10k")
    assert ":SENS:RES:RANG 10000.0" in sent
    assert not any(":RANG:AUTO" in w for w in sent)


def test_configure_an_aperture() -> None:
    sent = run("configure", "period", "--aperture", "100m")
    assert ":SENS:PER:APER 0.1" in sent


@pytest.mark.parametrize(
    "argv, match",
    [
        (["frequency", "--range", "10"], "no range"),
        (["dc_volts", "--aperture", "0.1"], "no aperture"),
        (["ac_volts", "--nplc", "10"], "no NPLC"),
        (["dc_volts", "--nplc", "5"], "NPLC 5.0 not one of"),
    ],
)
def test_configure_refuses_what_the_function_or_model_lacks_before_sending(
    argv: list[str], match: str
) -> None:
    resource = FakeResource()
    with pytest.raises(ValueError, match=match):
        run("configure", *argv, cls=HP34401A, resource=resource)
    assert not any(w.startswith(":SENS") for w in resource.written)


def test_configure_refuses_a_function_not_of_the_class() -> None:
    with pytest.raises(SystemExit):
        run("configure", "distortion")


def test_status_is_the_models_own_when_given(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def status(meter: Dmm, args: argparse.Namespace) -> None:
        multimeter_cli.print_status(meter, args)
        print("more: 1")

    resource = FakeResource()
    resource.answers.update(DC_VOLTS)
    parser = argparse.ArgumentParser()
    multimeter_cli.add_verbs(
        parser.add_subparsers(required=True),
        lambda args: Dmm(FakeManager(resource), RESOURCE),
        status=status,
    )
    args = parser.parse_args(["status"])
    args.run(args)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "function: dc_volts"
    assert lines[-2:] == [TRIGGER_LINES[-1], "more: 1"]
