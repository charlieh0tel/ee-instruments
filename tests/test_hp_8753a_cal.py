"""The HP 8753A's calibration kits, calibrations and their files."""

import dataclasses
import io
import json
import logging
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fake_hp_8753a import Fake8753A
from fake_scpi import FakeManager
from test_calibration_file import SAVED
from test_calibration_kit import KIT
from test_hp_8753a import CHECKED, PRESET_ANSWERS, analyzer, cli, sent

from ee_instruments import hp_8753a
from ee_instruments.calibration import CalibrationMismatch
from ee_instruments.calibration_file import SavedCalibration
from ee_instruments.calibration_kit import Kit, Standard, StandardType, parse
from ee_instruments.config import ConfigError
from ee_instruments.hp_8753a import (
    ARRAY_TIMEOUT_S,
    HP8753A,
    CalibrationType,
    CalKit,
    NotRestorable,
    ResponseStandard,
    Sex,
    Step,
    _coefficient_messages,
    calibration_steps,
    kit_commands,
)
from ee_instruments.network_analyzer import Measurement, Sweep
from ee_instruments.scpi import InstrumentError, SettingsMismatch

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

# What KIT's definition is sent as.
KIT_COMMANDS = [
    "CALKN50",
    "MODI1",
    "DEFS 1",
    "STDTSHOR",
    "OFSD 0.000000000060208",
    "OFSL 1000000000.0",
    "OFSZ 50.0",
    "MINF 0.0",
    "MAXF 3000000000.0",
    "COAX",
    'LABS"SHORT (M)"',
    "STDD",
    "DEFS 2",
    "STDTOPEN",
    "C0 79.4",
    "C1 0.0",
    "C2 40.0",
    "C3 -1.5",
    "OFSD 0.0",
    "OFSL 0.0",
    "OFSZ 50.0",
    "MINF 0.0",
    "MAXF 3000000000.0",
    "COAX",
    "STDD",
    'LABK"MYKIT"',
    "KITD",
]
# A standard the analyzer takes.
STANDARD = Standard(
    type=StandardType.LOAD,
    offset_delay_s=0.0,
    offset_loss_ohm_per_s=0.0,
    offset_z0_ohm=50.0,
    min_frequency_hz=0.0,
    max_frequency_hz=3e9,
)


def kit(
    *, name: str = "KIT", base: str = "7mm", number: int = 3, **changes: object
) -> Kit:
    """A kit of STANDARD, changed."""
    standard = Standard(**{**vars(STANDARD), **changes})
    return Kit(label=name, base=base, standards={number: standard})


def test_kit_commands_modify_the_base_kit_and_end_at_kit_done() -> None:
    assert kit_commands(parse(KIT)) == KIT_COMMANDS


@pytest.mark.parametrize(
    ("standard_type", "mnemonic"),
    [
        (StandardType.SHORT, "STDTSHOR"),
        (StandardType.OPEN, "STDTOPEN"),
        (StandardType.LOAD, "STDTLOAD"),
        (StandardType.THRU, "STDTDELA"),
    ],
)
def test_kit_commands_give_each_standard_its_type(
    standard_type: StandardType, mnemonic: str
) -> None:
    terms = (0.0, 0.0, 0.0, 0.0) if standard_type is StandardType.OPEN else None
    assert kit_commands(kit(type=standard_type, capacitance=terms))[:4] == [
        "CALK7MM",
        "MODI1",
        "DEFS 3",
        mnemonic,
    ]


def test_kit_commands_say_a_load_is_fixed_and_each_standard_coaxial() -> None:
    assert kit_commands(kit(type=StandardType.LOAD))[-5:-2] == ["FIXE", "COAX", "STDD"]
    assert kit_commands(kit(type=StandardType.SHORT))[-4:-2] == ["COAX", "STDD"]
    assert "FIXE" not in kit_commands(kit(type=StandardType.SHORT))


@pytest.mark.parametrize(
    ("base", "mnemonic"),
    [
        ("7mm", "CALK7MM"),
        ("3.5mm", "CALK35MM"),
        ("n50", "CALKN50"),
        ("n75", "CALKN75"),
        ("user", "CALKUSED"),
    ],
)
def test_kit_commands_select_the_base_kit(base: str, mnemonic: str) -> None:
    assert kit_commands(kit(base=base))[0] == mnemonic


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"base": "sma"}, "base 'sma': not one of 7mm, 3.5mm, n50, n75, user"),
        ({"number": 9}, "standard 9: not from 1 to 8"),
        ({"offset_delay_s": 1.1}, "offset_delay_s 1.1 not from -1.0 to 1.0"),
        ({"offset_loss_ohm_per_s": -1.0}, "offset_loss_ohm_per_s"),
        ({"offset_z0_ohm": 0.0}, "offset_z0_ohm 0.0 not from 0.1 to 500.0"),
        ({"min_frequency_hz": -1.0}, "min_frequency_hz"),
        ({"max_frequency_hz": 1.1e12}, "max_frequency_hz"),
        (
            {"type": StandardType.OPEN, "capacitance": (10001.0, 0.0, 0.0, 0.0)},
            "standard 3: c0 beyond",
        ),
        ({"capacitance": (0.0, 0.0, 0.0, 0.0)}, "only an open has a capacitance"),
        ({"type": StandardType.OPEN}, "only an open has a capacitance"),
        ({"name": "ELEVEN CHAR"}, "not of 1 to 10 characters"),
        ({"name": 'A"B'}, "a character a label cannot have"),
        ({"label": "ELEVEN CHAR"}, "not of 1 to 10 characters"),
        ({"label": ""}, "not of 1 to 10 characters"),
        ({"label": 'A"B'}, "a character a label cannot have"),
        ({"label": "A;B"}, "a character a label cannot have"),
        ({"label": "A\nB"}, "a character a label cannot have"),
        ({"label": "\N{OHM SIGN}"}, "a character a label cannot have"),
    ],
)
def test_a_kit_the_analyzer_would_not_take_raises(
    changes: dict[str, object], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        kit_commands(kit(**changes))  # type: ignore[arg-type]


def test_a_kit_at_its_limits_is_taken() -> None:
    limits = kit(
        offset_delay_s=-1.0,
        offset_loss_ohm_per_s=1e15,
        offset_z0_ohm=500.0,
        min_frequency_hz=0.0,
        max_frequency_hz=1e12,
        type=StandardType.OPEN,
        capacitance=(-10000.0, 0.0, 0.0, 0.0),
        label="TEN CHARS.",
    )
    assert kit_commands(limits)[4:-2] == [
        "C0 -10000.0",
        "C1 0.0",
        "C2 0.0",
        "C3 0.0",
        "OFSD -1.0",
        "OFSL 1000000000000000.0",
        "OFSZ 500.0",
        "MINF 0.0",
        "MAXF 1000000000000.0",
        "COAX",
        'LABS"TEN CHARS."',
        "STDD",
    ]


@pytest.mark.parametrize(
    ("selected", "mnemonic"), [(CalKit.N_50, "CALKN50"), (CalKit.USER, "CALKUSED")]
)
def test_select_kit_sends_it_and_checks_it_is_selected(
    selected: CalKit, mnemonic: str
) -> None:
    vna, resource = analyzer()
    resource.answers[mnemonic] = "1"
    since = len(resource.written)
    vna.select_kit(selected)
    assert sent(resource, since) == [f"{mnemonic};", *CHECKED, f"{mnemonic}?;"]
    assert vna.kit() is selected


def test_a_kit_not_then_selected_raises() -> None:
    vna, _ = analyzer()
    with pytest.raises(SettingsMismatch, match="CALKN75: expected True, read False"):
        vna.select_kit(CalKit.N_75)


def test_no_kit_selected_raises() -> None:
    vna, _ = analyzer()
    with pytest.raises(ValueError, match="none of CALK7MM"):
        vna.kit()


def test_define_kit_sends_the_kit_then_selects_the_user_kit() -> None:
    vna, resource = analyzer()
    resource.answers["CALKUSED"] = "1"
    since = len(resource.written)
    vna.define_kit(parse(KIT))
    assert sent(resource, since) == [
        *(f"{command};" for command in KIT_COMMANDS),
        *CHECKED,
        # Only after the definition's errors are read.
        "SAVEUSEK;",
        *CHECKED,
        "CALKUSED;",
        *CHECKED,
        "CALKUSED?;",
    ]


def test_a_kit_the_analyzer_would_not_take_is_not_sent() -> None:
    vna, resource = analyzer()
    since = len(resource.written)
    with pytest.raises(ValueError, match="standard 9"):
        vna.define_kit(kit(number=9))
    assert sent(resource, since) == []


@pytest.mark.parametrize("refused", ["MODI1", "STDTOPEN", "KITD"])
def test_a_definition_the_analyzer_refuses_is_not_saved(refused: str) -> None:
    vna, resource = analyzer()
    resource.unknown.add(refused)
    since = len(resource.written)
    with pytest.raises(InstrumentError, match="SYNTAX ERROR"):
        vna.define_kit(parse(KIT))
    assert "SAVEUSEK;" not in sent(resource, since)
    assert "CALKUSED;" not in sent(resource, since)


def test_a_save_the_analyzer_refuses_raises() -> None:
    vna, resource = analyzer()
    resource.unknown.add("SAVEUSEK")
    since = len(resource.written)
    with pytest.raises(InstrumentError, match="SYNTAX ERROR"):
        vna.define_kit(parse(KIT))
    assert "CALKUSED;" not in sent(resource, since)


def test_cli_cal_kit_defines_the_kit_of_a_file(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    file = tmp_path / "kit.toml"
    file.write_text(KIT, encoding="ascii")
    resource = Fake8753A()
    resource.answers["CALKUSED"] = "1"
    cli(monkeypatch, "cal-kit", str(file), resource=resource)
    assert resource.written[: len(KIT_COMMANDS)] == [f"{c};" for c in KIT_COMMANDS]
    assert "CALKUSED;" in resource.written
    assert capsys.readouterr().out == "calibration kit: user\n"


def test_cli_cal_kit_selects_a_kit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = Fake8753A()
    resource.answers["CALK35MM"] = "1"
    cli(monkeypatch, "cal-kit", "--select", "3.5mm", resource=resource)
    assert resource.written[0] == "CALK35MM;"
    assert capsys.readouterr().out == "calibration kit: 3.5mm\n"


@pytest.mark.parametrize("argv", [[], ["kit.toml", "--select", "n50"]])
def test_cli_cal_kit_needs_a_file_or_a_kit_to_select(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    with pytest.raises(SystemExit, match="one of them"):
        cli(monkeypatch, "cal-kit", *argv)


def held(command: str, connect: str | None = None) -> Step:
    return Step(command=command, connect=connect, held=True)


def plain(command: str) -> Step:
    return Step(command=command)


# A port's open, short and load with a kit of one of each, and with a kit
# with an open and a short for each sex of port, the port female.
PORT1 = [
    held("CLASS11A", "the open to port 1"),
    held("CLASS11B", "the short to port 1"),
    held("CLASS11C", "the load to port 1"),
]
PORT2 = [
    held("CLASS22A", "the open to port 2"),
    held("CLASS22B", "the short to port 2"),
    held("CLASS22C", "the load to port 2"),
]
PORT1_FEMALE = [
    plain("CLASS11A"),
    held("STANB", "the open to port 1"),
    plain("CLASS11B"),
    held("STANB", "the short to port 1"),
    held("CLASS11C", "the load to port 1"),
]
THRU = "the thru between the two ports"


@pytest.mark.parametrize(
    ("standard", "command"),
    [
        (ResponseStandard.SHORT, "STANA"),
        (ResponseStandard.OPEN, "STANB"),
        (ResponseStandard.THRU, "STANC"),
    ],
)
def test_a_response_calibration_measures_one_standard(
    standard: ResponseStandard, command: str
) -> None:
    steps = calibration_steps(CalibrationType.RESPONSE, standard=standard)
    assert steps == [held(command, f"the {standard}")]


def test_a_one_port_calibration_calls_each_class_of_one_standard() -> None:
    assert calibration_steps(CalibrationType.S11_ONE_PORT) == PORT1
    assert calibration_steps(CalibrationType.S22_ONE_PORT) == PORT2


def test_a_sexed_kit_has_its_open_and_short_chosen_and_one_load() -> None:
    steps = calibration_steps(CalibrationType.S11_ONE_PORT, sex=Sex.FEMALE)
    assert steps == PORT1_FEMALE
    male = calibration_steps(CalibrationType.S22_ONE_PORT, sex=Sex.MALE)
    assert [step.command for step in male] == [
        "CLASS22A",
        "STANA",
        "CLASS22B",
        "STANA",
        "CLASS22C",
    ]


def test_a_full_two_port_calibration_omits_isolation_unless_told() -> None:
    assert calibration_steps(CalibrationType.FULL_TWO_PORT) == [
        plain("REFL"),
        *PORT1,
        *PORT2,
        held("REFD"),
        plain("TRAN"),
        held("FWDT", THRU),
        held("FWDM"),
        held("REVT"),
        held("REVM"),
        held("TRAD"),
        plain("ISOL"),
        plain("OMII"),
        held("ISOD"),
    ]
    isolated = calibration_steps(CalibrationType.FULL_TWO_PORT, isolation=True)
    assert isolated[-4:] == [
        plain("ISOL"),
        held("FWDI", "a load to each port"),
        held("REVI"),
        held("ISOD"),
    ]


def test_a_full_two_port_calibration_takes_each_ports_sex() -> None:
    steps = calibration_steps(
        CalibrationType.FULL_TWO_PORT, sex=Sex.FEMALE, port2_sex=Sex.MALE
    )
    assert steps[1:6] == PORT1_FEMALE
    assert [step.command for step in steps[6:11]] == [
        "CLASS22A",
        "STANA",
        "CLASS22B",
        "STANA",
        "CLASS22C",
    ]
    same = calibration_steps(CalibrationType.FULL_TWO_PORT, sex=Sex.FEMALE)
    assert [step.command for step in same[6:11]] == [
        "CLASS22A",
        "STANB",
        "CLASS22B",
        "STANB",
        "CLASS22C",
    ]


def test_a_one_path_calibration_has_only_the_forward_classes() -> None:
    steps = calibration_steps(CalibrationType.ONE_PATH_TWO_PORT, isolation=True)
    assert steps == [
        plain("REFL"),
        *PORT1,
        held("REFD"),
        plain("TRAN"),
        held("FWDT", THRU),
        held("FWDM"),
        held("TRAD"),
        plain("ISOL"),
        held("FWDI", "a load to each port"),
        held("ISOD"),
    ]


@pytest.mark.parametrize(
    ("calibration", "arguments", "match"),
    [
        (CalibrationType.RESPONSE_ISOLATION, {}, "no sequence"),
        (CalibrationType.RESPONSE, {}, "a standard is for a response"),
        (
            CalibrationType.S11_ONE_PORT,
            {"standard": ResponseStandard.SHORT},
            "a standard is for a response",
        ),
        (
            CalibrationType.RESPONSE,
            {"standard": ResponseStandard.SHORT, "sex": Sex.MALE},
            "no standard is chosen by a port's sex",
        ),
        (CalibrationType.S11_ONE_PORT, {"isolation": True}, "isolation is for"),
        (
            CalibrationType.S22_ONE_PORT,
            {"sex": Sex.MALE, "port2_sex": Sex.MALE},
            "port 2's sex is for",
        ),
        (CalibrationType.FULL_TWO_PORT, {"port2_sex": Sex.MALE}, "port 2's sex"),
    ],
)
def test_arguments_a_calibration_has_no_use_for_raise(
    calibration: CalibrationType, arguments: dict[str, object], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        calibration_steps(calibration, **arguments)  # type: ignore[arg-type]


def calibrating(selected: str = "CALK7MM") -> tuple[HP8753A, Fake8753A]:
    """An analyzer with a kit selected and a test set, on which saving a
    calibration turns correction on."""
    vna, resource = analyzer()
    resource.answers.update({selected: "1", "TESS": "1"})
    for save in ("RESPDONE", "SAV1", "SAV2"):
        resource.effects[save] = {"CORR": "1"}
    return vna, resource


def run(
    vna: HP8753A,
    resource: Fake8753A,
    calibration: CalibrationType,
    **arguments: object,
) -> list[str]:
    """Make a calibration; returns the messages sent and what the operator
    is asked, in order, from the calibration's beginning."""
    log: list[str] = []
    cursor = len(resource.written)

    def prompt(message: str) -> None:
        nonlocal cursor
        log.extend(resource.written[cursor:])
        cursor = len(resource.written)
        log.append(message)

    vna.calibrate(
        calibration,
        prompt=prompt,
        timeout_s=30.0,
        **arguments,  # type: ignore[arg-type]
    )
    log.extend(resource.written[cursor:])
    return log[log.index(f"{hp_8753a.CALIBRATIONS[calibration]};") :]


# What is sent once a calibration is saved.
CORRECTED = ["CORRON;", *CHECKED, "CORR?;"]
# What is sent after a command waited for.
ERRORS = CHECKED[1:]


def test_an_s11_calibration_asks_for_each_standard_then_measures_it() -> None:
    vna, resource = calibrating("CALKN50")
    assert run(vna, resource, CalibrationType.S11_ONE_PORT, sex=Sex.FEMALE) == [
        "CALIS111;",
        "CLASS11A;",
        "connect the open to port 1",
        "OPC?;STANB;",
        *ERRORS,
        "CLASS11B;",
        "connect the short to port 1",
        "OPC?;STANB;",
        *ERRORS,
        "connect the load to port 1",
        "OPC?;CLASS11C;",
        *ERRORS,
        "OPC?;SAV1;",
        *ERRORS,
        *CORRECTED,
    ]


def test_a_response_calibration_is_saved_with_respdone() -> None:
    vna, resource = calibrating()
    sequence = run(
        vna, resource, CalibrationType.RESPONSE, standard=ResponseStandard.THRU
    )
    assert sequence == [
        "CALIRESP;",
        "connect the thru",
        "OPC?;STANC;",
        *ERRORS,
        "OPC?;RESPDONE;",
        *ERRORS,
        *CORRECTED,
    ]


def test_a_full_two_port_calibration_is_made_in_its_three_parts() -> None:
    vna, resource = calibrating()
    sequence = run(vna, resource, CalibrationType.FULL_TWO_PORT)
    assert [entry for entry in sequence if entry not in ERRORS] == [
        "CALIFUL2;",
        "REFL;",
        "connect the open to port 1",
        "OPC?;CLASS11A;",
        "connect the short to port 1",
        "OPC?;CLASS11B;",
        "connect the load to port 1",
        "OPC?;CLASS11C;",
        "connect the open to port 2",
        "OPC?;CLASS22A;",
        "connect the short to port 2",
        "OPC?;CLASS22B;",
        "connect the load to port 2",
        "OPC?;CLASS22C;",
        "OPC?;REFD;",
        "TRAN;",
        "connect the thru between the two ports",
        "OPC?;FWDT;",
        "OPC?;FWDM;",
        "OPC?;REVT;",
        "OPC?;REVM;",
        "OPC?;TRAD;",
        "ISOL;",
        "OMII;",
        "OPC?;ISOD;",
        "OPC?;SAV2;",
        "CORRON;",
        "OPC?;NOOP;",
        "CORR?;",
    ]


def test_each_standard_is_waited_for_within_the_bound_given() -> None:
    vna, resource = calibrating()
    run(vna, resource, CalibrationType.S11_ONE_PORT)
    waits = dict(zip(resource.written, resource.timeouts, strict=True))
    for message in ("OPC?;CLASS11A;", "OPC?;CLASS11C;", "OPC?;SAV1;"):
        assert waits[message] == 30_000
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_a_standard_that_is_not_measured_in_time_times_out_and_settles() -> None:
    vna, resource = calibrating()
    resource.silent.add("CLASS11B")
    clears = resource.clears
    with pytest.raises(TimeoutError, match="CLASS11B"):
        run(vna, resource, CalibrationType.S11_ONE_PORT)
    assert resource.clears == clears + 1
    assert "OPC?;SAV1;" not in resource.written


def test_an_error_in_a_calibration_step_raises() -> None:
    vna, resource = calibrating()
    resource.unknown.add("SAV1")
    with pytest.raises(InstrumentError, match="SAV1 failed.*SYNTAX ERROR"):
        run(vna, resource, CalibrationType.S11_ONE_PORT)


def test_a_calibration_that_leaves_correction_off_raises() -> None:
    vna, resource = calibrating()
    resource.effects.clear()
    with pytest.raises(SettingsMismatch, match="CORR: expected True, read False"):
        run(vna, resource, CalibrationType.S11_ONE_PORT)


@pytest.mark.parametrize(
    ("selected", "arguments", "error", "match"),
    [
        ("CALKN50", {}, ValueError, "the n50 kit: needs the test port's sex"),
        ("CALKN75", {}, ValueError, "the n75 kit: needs the test port's sex"),
        ("CALK7MM", {"sex": Sex.MALE}, ValueError, "the 7mm kit: has no standards"),
        ("CALK35MM", {"sex": Sex.MALE}, ValueError, "the 3.5mm kit: has no"),
        ("CALK7MM", {"isolation": True}, ValueError, "isolation is for"),
    ],
)
def test_a_calibration_that_cannot_be_made_raises_before_it_begins(
    selected: str, arguments: dict[str, object], error: type[Exception], match: str
) -> None:
    vna, resource = calibrating(selected)
    with pytest.raises(error, match=match):
        run(vna, resource, CalibrationType.S11_ONE_PORT, **arguments)
    assert "CALIS111;" not in resource.written


@pytest.mark.parametrize("timeout_s", [0.0, -1.0])
def test_a_timeout_that_is_not_positive_raises(timeout_s: float) -> None:
    vna, resource = calibrating()
    with pytest.raises(ValueError, match="not positive"):
        vna.calibrate(
            CalibrationType.S11_ONE_PORT,
            prompt=lambda message: None,
            timeout_s=timeout_s,
        )
    assert "CALIS111;" not in resource.written


def test_the_user_kit_is_calibrated_with_or_without_a_sex() -> None:
    for arguments in ({}, {"sex": Sex.MALE}):
        vna, resource = calibrating("CALKUSED")
        run(vna, resource, CalibrationType.S11_ONE_PORT, **arguments)
        assert "OPC?;SAV1;" in resource.written


@pytest.mark.parametrize(
    "calibration", [CalibrationType.S22_ONE_PORT, CalibrationType.FULL_TWO_PORT]
)
def test_a_reverse_calibration_needs_an_s_parameter_test_set(
    calibration: CalibrationType,
) -> None:
    vna, resource = calibrating()
    resource.answers["TESS"] = "0"
    with pytest.raises(RuntimeError, match="takes an S-parameter test set"):
        run(vna, resource, calibration)
    assert f"{hp_8753a.CALIBRATIONS[calibration]};" not in resource.written


def test_a_one_path_calibration_needs_no_test_set() -> None:
    vna, resource = calibrating()
    resource.answers["TESS"] = "0"
    run(vna, resource, CalibrationType.ONE_PATH_TWO_PORT)
    assert "OPC?;SAV2;" in resource.written


def waited(resource: Fake8753A, message: str) -> float:
    """The timeout, ms, a message of a cli() run was written with: cli()
    drops what open() wrote, but not its timeouts."""
    timeouts = resource.timeouts[-len(resource.written) :]
    return timeouts[resource.written.index(message)]


def calibrated() -> Fake8753A:
    """An analyzer at its preset with the 7 mm kit, on which saving a
    calibration turns correction on."""
    resource = Fake8753A()
    resource.answers.update({**PRESET_ANSWERS, "CALK7MM": "1"})
    resource.effects["SAV1"] = {"CORR": "1"}
    return resource


def test_cli_cal_asks_the_operator_and_calibrates(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(hp_8753a, "_ask", asked.append)
    resource = cli(
        monkeypatch,
        *("cal", "s11-1-port", "--timeout", "5"),
        resource=calibrated(),
    )
    assert asked == [
        "connect the open to port 1",
        "connect the short to port 1",
        "connect the load to port 1",
    ]
    assert waited(resource, "OPC?;SAV1;") == 5000
    assert capsys.readouterr().out.splitlines()[-1] == (
        "s11-1-port calibration made, correction on"
    )


def _interrupt(message: str) -> None:
    raise KeyboardInterrupt


def _nobody(message: str) -> None:
    raise EOFError("standard input has ended: no operator")


@pytest.mark.parametrize(
    ("ask", "silent", "reason"),
    [
        (_interrupt, None, "interrupted"),
        (_nobody, None, "standard input has ended: no operator"),
        (None, "CLASS11B", "OPC\\?;CLASS11B"),
    ],
)
def test_cli_cal_that_stops_part_way_says_how_the_analyzer_is_left(
    monkeypatch: pytest.MonkeyPatch,
    ask: Callable[[str], None] | None,
    silent: str | None,
    reason: str,
) -> None:
    monkeypatch.setattr(hp_8753a, "_ask", ask or (lambda message: None))
    resource = calibrated()
    if silent is not None:
        resource.silent.add(silent)
    with pytest.raises(SystemExit) as raised:
        cli(monkeypatch, "cal", "s11-1-port", resource=resource)
    message = str(raised.value)
    assert re.match(f"cal: s11-1-port calibration not finished: .*{reason}", message)
    assert "RESUME CAL SEQUENCE" in message
    assert "p. 5-11" in message
    assert "OPC?;SAV1;" not in resource.written


def test_cli_cal_that_leaves_correction_off_is_not_called_unfinished(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(hp_8753a, "_ask", lambda message: None)
    resource = calibrated()
    resource.effects.clear()
    with pytest.raises(SettingsMismatch, match="CORR"):
        cli(monkeypatch, "cal", "s11-1-port", resource=resource)


def test_cli_cal_passes_the_sexes_the_standard_and_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(hp_8753a, "_ask", lambda message: None)
    resource = calibrated()
    resource.answers.update({"CALK7MM": "0", "CALKN50": "1", "TESS": "1"})
    resource.effects["SAV2"] = {"CORR": "1"}
    cli(
        monkeypatch,
        *("cal", "full-2-port", "--sex", "female", "--port2-sex", "male"),
        "--isolation",
        resource=resource,
    )
    chosen = [m for m in resource.written if m.startswith("OPC?;STAN")]
    assert chosen == ["OPC?;STANB;"] * 2 + ["OPC?;STANA;"] * 2
    assert "OPC?;REVI;" in resource.written
    resource = calibrated()
    resource.effects["RESPDONE"] = {"CORR": "1"}
    cli(
        monkeypatch,
        *("cal", "response", "--standard", "open"),
        resource=resource,
    )
    assert "OPC?;STANB;" in resource.written


def test_cli_cal_does_not_offer_response_and_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(SystemExit):
        cli(monkeypatch, "cal", "response-isolation")


def test_ask_prompts_on_standard_error_and_waits_for_enter(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n"))
    hp_8753a._ask("connect the open to port 1")
    captured = capsys.readouterr()
    assert captured.err == "connect the open to port 1, then press Enter: "
    assert captured.out == ""


def test_ask_with_nobody_there_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    with pytest.raises(EOFError, match="no operator"):
        hp_8753a._ask("connect the open to port 1")


# SAVED's arrays as the analyzer outputs them, a point a line.
OUTPUT = {
    "OUTPCALC01": [
        "  5.000000000000000E-01, -2.500000000000000E-01",
        "  2.500000000000000E-01,  0.000000000000000E+00",
        "  0.000000000000000E+00,  1.250000000000000E-01",
    ],
    "OUTPCALC02": [
        "  1.000000000000000E-07,  1.000000000000000E+00",
        " -1.000000000000000E+00,  0.000000000000000E+00",
        "  0.000000000000000E+00,  0.000000000000000E+00",
    ],
    "OUTPCALC03": ["1,0", "1,0", "1,0"],
}
# SAVED's arrays as they are sent.
INPUT = [
    "INPUCALC01;",
    "0.5,-0.25,0.25,0.0,0.0,0.125;",
    "INPUCALC02;",
    "0.0000001,1.0,-1.0,0.0,0.0,0.0;",
    "INPUCALC03;",
    "1.0,0.0,1.0,0.0,1.0,0.0;",
]
# The analyzer's settings with SAVED in use.
SAVED_ANSWERS = {
    **PRESET_ANSWERS,
    "STAR": "1E6",
    "STOP": "2E6",
    "POIN": "3",
    "CORR": "1",
    "CALIS111": "1",
    "S11": "1",
    "CALKN50": "1",
    "IDN": "HEWLETT PACKARD,8753A,0,1.01",
}


def holding() -> Fake8753A:
    """An analyzer with SAVED in use."""
    resource = Fake8753A()
    resource.answers.update(SAVED_ANSWERS)
    resource.outputs.update(OUTPUT)
    return resource


def restoring() -> Fake8753A:
    """An analyzer of three points, on which a sweep after SAVC leaves
    correction on."""
    resource = Fake8753A()
    resource.answers["POIN"] = "3"
    resource.answers["IDN"] = SAVED.identity
    resource.effects["SAVC"] = {"CORR": "1"}
    return resource


def opened(resource: Fake8753A) -> HP8753A:
    return HP8753A(FakeManager(resource), "TCPIP::gateway::gpib0,16::INSTR").open()


def test_coefficient_messages_are_each_array_after_its_number() -> None:
    assert [f"{message};" for message in _coefficient_messages(SAVED.arrays)] == INPUT


@pytest.mark.parametrize("value", [complex("nan"), complex(0, float("inf"))])
def test_a_coefficient_that_is_not_finite_raises(value: complex) -> None:
    with pytest.raises(ValueError, match="not a finite number"):
        _coefficient_messages([[value]])


@pytest.mark.parametrize(
    ("calibration", "mnemonic"),
    [
        (CalibrationType.RESPONSE, "CALIRESP"),
        (CalibrationType.RESPONSE_ISOLATION, "CALIRAI"),
        (CalibrationType.S11_ONE_PORT, "CALIS111"),
        (CalibrationType.S22_ONE_PORT, "CALIS221"),
        (CalibrationType.FULL_TWO_PORT, "CALIFUL2"),
        (CalibrationType.ONE_PATH_TWO_PORT, "CALIONE2"),
    ],
)
def test_calibration_type(calibration: CalibrationType, mnemonic: str) -> None:
    vna, resource = analyzer()
    resource.answers[mnemonic] = "1"
    assert vna.calibration_type() is calibration


def test_no_calibration_raises() -> None:
    vna, _ = analyzer()
    with pytest.raises(ValueError, match="none of CALIRESP"):
        vna.calibration_type()


def test_read_calibration_reads_each_array_in_ascii() -> None:
    resource = holding()
    vna = opened(resource)
    since = len(resource.written)
    assert vna.read_calibration(when=SAVED.when) == SAVED
    assert [m for m in sent(resource, since) if "CALC" in m] == [
        "FORM4;OUTPCALC01;",
        "FORM4;OUTPCALC02;",
        "FORM4;OUTPCALC03;",
    ]


@pytest.mark.parametrize(
    ("mnemonic", "arrays"),
    [("CALIRESP", 1), ("CALIRAI", 2), ("CALIS221", 3), ("CALIFUL2", 12)],
)
def test_read_calibration_reads_as_many_arrays_as_the_type_has(
    mnemonic: str, arrays: int
) -> None:
    resource = holding()
    resource.answers["CALIS111"] = "0"
    resource.answers[mnemonic] = "1"
    for number in range(1, 13):
        resource.outputs[f"OUTPCALC{number:02d}"] = ["1,0,1,0,1,0"]
    saved = opened(resource).read_calibration(when=SAVED.when)
    assert len(saved.arrays) == arrays
    assert set(saved.arrays) == {(1 + 0j, 1 + 0j, 1 + 0j)}


def test_read_calibration_with_correction_off_raises_before_reading() -> None:
    resource = holding()
    resource.answers["CORR"] = "0"
    vna = opened(resource)
    with pytest.raises(RuntimeError, match="correction is off"):
        vna.read_calibration(when=SAVED.when)
    assert not any("OUTPCALC" in message for message in resource.written)


def test_restore_calibration_sets_nothing_with_the_transform_on() -> None:
    resource = restoring()
    resource.answers["TIMDTRAN"] = "1"
    vna = opened(resource)
    since = len(resource.written)
    with pytest.raises(ValueError, match="a calibration's stimulus: the transform"):
        vna.restore_calibration(SAVED, fixture=None, timeout_s=30.0)
    assert sent(resource, since) == ["IDN?;", "TIMDTRAN?;"]


def test_read_calibration_with_the_transform_on_raises_before_reading() -> None:
    resource = holding()
    resource.answers["TIMDTRAN"] = "1"
    vna = opened(resource)
    with pytest.raises(NotRestorable, match="the start and stop are times"):
        vna.read_calibration(when=SAVED.when)
    assert not any("OUTPCALC" in message for message in resource.written)
    assert "STAR?;" not in resource.written


def test_cli_cal_save_writes_nothing_with_the_transform_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "cal.json"
    resource = holding()
    resource.answers["TIMDTRAN"] = "1"
    with pytest.raises(SystemExit, match="the transform to the time domain is on"):
        cli(monkeypatch, "cal-save", str(file), resource=resource)
    assert not file.exists()


def test_restore_calibration_sets_the_stimulus_sends_the_arrays_and_corrects() -> None:
    resource = restoring()
    vna = opened(resource)
    since = len(resource.written)
    vna.restore_calibration(SAVED, fixture=None, timeout_s=30.0)
    assert sent(resource, since) == [
        "IDN?;",
        "TIMDTRAN?;",
        "LINFREQ;",
        "POIN 3;",
        "IFBW 3000;",
        "POWE 0.0;",
        "STAR 1000000.0;",
        "STOP 2000000.0;",
        "SWET 0.1;",
        *CHECKED,
        "POIN?;",
        "S11;",
        *CHECKED,
        "FORM4;",
        "CALIS111;",
        *INPUT,
        *CHECKED,
        "OPC?;SAVC;",
        *ERRORS,
        "OPC?;SING;",
        *ERRORS,
        *CORRECTED,
    ]
    waits = dict(zip(resource.written, resource.timeouts, strict=True))
    assert waits["OPC?;SAVC;"] == waits["OPC?;SING;"] == 30_000
    assert {waits[message] for message in INPUT} == {ARRAY_TIMEOUT_S * 1000}
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_restore_calibration_refuses_another_fixture_before_sending() -> None:
    resource = restoring()
    vna = opened(resource)
    since = len(resource.written)
    with pytest.raises(CalibrationMismatch, match="fixture is None, not '0001'"):
        vna.restore_calibration(SAVED, fixture="0001", timeout_s=30.0)
    assert resource.written[since:] == []


def test_restore_calibration_of_the_fixture_asked_for_is_restored() -> None:
    resource = restoring()
    saved = dataclasses.replace(SAVED, fixture="0001")
    opened(resource).restore_calibration(saved, fixture="0001", timeout_s=30.0)
    assert [m for m in resource.written if m in INPUT] == INPUT


@pytest.mark.parametrize(
    ("identity", "message"),
    [
        (
            "HEWLETT PACKARD,8753A,1,1.01",
            "model and serial number 8753A '1', the file's 8753A '0'",
        ),
        (
            "HEWLETT PACKARD,8753B,0,1.01",
            "model and serial number 8753B '0', the file's 8753A '0'",
        ),
    ],
)
def test_restore_calibration_refuses_another_analyzer_before_setting(
    identity: str, message: str
) -> None:
    resource = restoring()
    resource.answers["IDN"] = identity
    vna = opened(resource)
    since = len(resource.written)
    with pytest.raises(CalibrationMismatch, match=message):
        vna.restore_calibration(SAVED, fixture=None, timeout_s=30.0)
    assert [m for m in resource.written[since:] if "?" not in m] == []


def test_restore_calibration_of_another_firmware_warns_and_restores(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resource = restoring()
    resource.answers["IDN"] = "HEWLETT-PACKARD,8753A,0,2.00"
    with caplog.at_level(logging.WARNING):
        opened(resource).restore_calibration(SAVED, fixture=None, timeout_s=30.0)
    assert [m for m in resource.written if m in INPUT] == INPUT
    assert "firmware 2.00, the file's 1.01; restoring it" in caplog.text


def test_restore_calibration_refuses_an_identity_not_of_four_fields() -> None:
    resource = restoring()
    resource.answers["IDN"] = "HEWLETT PACKARD,8753A"
    vna = opened(resource)
    since = len(resource.written)
    with pytest.raises(ValueError, match="not an identity"):
        vna.restore_calibration(SAVED, fixture=None, timeout_s=30.0)
    assert [m for m in resource.written[since:] if "?" not in m] == []


def test_an_array_the_analyzer_does_not_take_times_out_and_is_cleared() -> None:
    resource = restoring()
    resource.stalled.add(INPUT[3])
    vna = opened(resource)
    clears = resource.clears
    with pytest.raises(TimeoutError, match="INPUCALC02: array not taken in 60.0 s"):
        vna.restore_calibration(SAVED, fixture=None, timeout_s=30.0)
    assert resource.clears == clears + 1
    assert resource.written[-1] == INPUT[3]
    assert resource.timeout == HP8753A.TIMEOUT_S * 1000


def test_a_read_calibration_restores_as_it_was_read() -> None:
    read = opened(holding()).read_calibration(when=SAVED.when)
    resource = restoring()
    opened(resource).restore_calibration(
        SavedCalibration.parse(read.json()), fixture=None, timeout_s=30.0
    )
    assert [m for m in resource.written if m in INPUT] == INPUT


def restored(**changes: object) -> SavedCalibration:
    return dataclasses.replace(SAVED, **changes)  # type: ignore[arg-type]


# A thru response calibration made on S21.
RESPONSE = restored(
    type="response",
    arrays=SAVED.arrays[:1],
    measurement=Measurement.S21,
    standard="thru",
)


def test_a_response_calibration_is_restored_on_the_measurement_it_was_made_on() -> None:
    resource = restoring()
    opened(resource).restore_calibration(RESPONSE, fixture=None, timeout_s=30.0)
    assert resource.written.index("S21;") < resource.written.index("CALIRESP;")
    assert resource.measurement == "S21"


def test_a_calibration_that_selects_its_own_measurement_has_it_selected_too() -> None:
    resource = restoring()
    opened(resource).restore_calibration(SAVED, fixture=None, timeout_s=30.0)
    assert resource.written.index("S11;") < resource.written.index("CALIS111;")


def test_read_calibration_notes_the_measurement_and_a_response_standard() -> None:
    resource = holding()
    resource.answers.update({"CALIS111": "0", "CALIRESP": "1", "S11": "0", "S21": "1"})
    saved = opened(resource).read_calibration(
        when=SAVED.when, standard=ResponseStandard.THRU
    )
    assert (saved.measurement, saved.standard) == (Measurement.S21, "thru")
    assert opened(resource).read_calibration(when=SAVED.when).standard is None


def test_a_standard_for_a_calibration_that_is_not_a_response_raises() -> None:
    resource = holding()
    with pytest.raises(ValueError, match="a standard is for a response calibration"):
        opened(resource).read_calibration(
            when=SAVED.when, standard=ResponseStandard.OPEN
        )
    assert not any("OUTPCALC" in message for message in resource.written)


@pytest.mark.parametrize(
    ("saved", "match"),
    [
        (restored(type="trl"), "calibration type 'trl': not one of response"),
        (restored(type="response"), "3 arrays: a response calibration has 1"),
        (restored(arrays=SAVED.arrays[:2]), "2 arrays: a s11-1-port"),
        (
            restored(stimulus=dataclasses.replace(SAVED.stimulus, points=4)),
            "4 points: not one of",
        ),
        (
            restored(stimulus=dataclasses.replace(SAVED.stimulus, points=11)),
            "an array of 3 points: the sweep has 11",
        ),
        (
            restored(stimulus=dataclasses.replace(SAVED.stimulus, stop=4e9)),
            "not within",
        ),
        (
            restored(stimulus=dataclasses.replace(SAVED.stimulus, sweep=Sweep.POWER)),
            "not a sweep over a frequency range",
        ),
        (
            restored(arrays=(*SAVED.arrays[:2], (1j, complex("nan"), 0j))),
            "not a finite number",
        ),
    ],
)
def test_a_calibration_the_analyzer_cannot_take_raises_before_sending(
    saved: SavedCalibration, match: str
) -> None:
    resource = restoring()
    vna = opened(resource)
    since = len(resource.written)
    with pytest.raises(ValueError, match=match):
        vna.restore_calibration(saved, fixture=None, timeout_s=30.0)
    assert sent(resource, since) == []


def test_restoring_with_a_timeout_that_is_not_positive_raises() -> None:
    resource = restoring()
    vna = opened(resource)
    since = len(resource.written)
    with pytest.raises(ValueError, match="not positive"):
        vna.restore_calibration(SAVED, fixture=None, timeout_s=0.0)
    assert sent(resource, since) == []


def test_a_reverse_calibration_is_not_restored_without_a_test_set() -> None:
    resource = restoring()
    vna = opened(resource)
    since = len(resource.written)
    with pytest.raises(RuntimeError, match="s22-1-port takes an S-parameter test set"):
        vna.restore_calibration(
            restored(type="s22-1-port"), fixture=None, timeout_s=30.0
        )
    assert sent(resource, since) == ["IDN?;", "TESS?;"]
    resource.answers["TESS"] = "1"
    vna.restore_calibration(restored(type="s22-1-port"), fixture=None, timeout_s=30.0)
    assert "CALIS221;" in resource.written


def test_an_analyzer_without_the_points_is_sent_no_arrays() -> None:
    resource = restoring()
    resource.answers["POIN"] = "201"
    with pytest.raises(SettingsMismatch, match="POIN: expected 3, read 201"):
        opened(resource).restore_calibration(SAVED, fixture=None, timeout_s=30.0)
    assert "CALIS111;" not in resource.written


def test_coefficients_the_analyzer_refuses_raise() -> None:
    resource = restoring()
    resource.unknown.add("INPUCALC02")
    with pytest.raises(InstrumentError, match="SYNTAX ERROR"):
        opened(resource).restore_calibration(SAVED, fixture=None, timeout_s=30.0)
    assert "OPC?;SAVC;" not in resource.written


def test_a_restore_that_leaves_correction_off_raises() -> None:
    resource = restoring()
    resource.effects.clear()
    with pytest.raises(SettingsMismatch, match="CORR: expected True, read False"):
        opened(resource).restore_calibration(SAVED, fixture=None, timeout_s=30.0)


def test_a_restore_that_does_not_finish_times_out_and_settles() -> None:
    resource = restoring()
    resource.silent.add("SAVC")
    vna = opened(resource)
    clears = resource.clears
    with pytest.raises(TimeoutError, match="SAVC"):
        vna.restore_calibration(SAVED, fixture=None, timeout_s=30.0)
    assert resource.clears == clears + 1


def test_cli_cal_save_writes_the_calibration_with_the_date(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    file = tmp_path / "cal.json"
    cli(monkeypatch, "cal-save", str(file), resource=holding())
    saved = SavedCalibration.parse(file.read_text(encoding="ascii"))
    assert dataclasses.replace(saved, when=SAVED.when) == SAVED
    assert abs((datetime.now(UTC) - saved.when).total_seconds()) < 60
    assert json.loads(file.read_text())["date"].endswith("+00:00")
    assert capsys.readouterr().out == (
        "s11-1-port calibration of S11, 3 points, 3 arrays, kit n50\n"
    )


@pytest.mark.parametrize("sweep", ["LISFREQ", "POWS", "CWTIME"])
def test_cli_cal_save_refuses_a_calibration_cal_restore_could_not_restore(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, sweep: str
) -> None:
    file = tmp_path / "cal.json"
    resource = holding()
    resource.answers.update({"LINFREQ": "0", sweep: "1"})
    with pytest.raises(
        SystemExit, match="could not be restored: .*not a sweep over a frequency range"
    ):
        cli(monkeypatch, "cal-save", str(file), resource=resource)
    assert not any("OUTPCALC" in message for message in resource.written)
    assert not file.exists()


def test_cli_cal_save_writes_no_file_for_a_coefficient_that_is_not_finite(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "cal.json"
    arrays = ((complex("nan"), 0j, 0j), *SAVED.arrays[1:])
    monkeypatch.setattr(
        HP8753A,
        "read_calibration",
        lambda *_args, **_keywords: dataclasses.replace(SAVED, arrays=arrays),
    )
    with pytest.raises(SystemExit, match="not finite .*; nothing written"):
        cli(monkeypatch, "cal-save", str(file), resource=holding())
    assert not file.exists()


def test_cli_cal_save_does_not_write_over_a_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "cal.json"
    file.write_text("before")
    with pytest.raises(FileExistsError):
        cli(monkeypatch, "cal-save", str(file), resource=holding())
    assert file.read_text() == "before"


def test_cli_cal_save_notes_a_response_standard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "cal.json"
    resource = holding()
    resource.answers.update({"CALIS111": "0", "CALIRESP": "1"})
    cli(monkeypatch, "cal-save", str(file), "--standard", "short", resource=resource)
    assert SavedCalibration.parse(file.read_text(encoding="ascii")).standard == "short"


def test_cli_cal_restore_sends_a_files_calibration(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    file = tmp_path / "cal.json"
    file.write_text(SAVED.json(), encoding="ascii")
    resource = restoring()
    resource.answers.update(SAVED_ANSWERS)
    resource.answers["CORR"] = "0"
    cli(monkeypatch, "cal-restore", str(file), "--timeout", "7", resource=resource)
    assert [m for m in resource.written if m in INPUT] == INPUT
    assert waited(resource, "OPC?;SAVC;") == 7000
    out = capsys.readouterr().out.splitlines()
    assert out[0] == ("s11-1-port calibration of 2026-12-03T09:30:00+00:00 restored,")
    assert out[1].startswith("correction on, kit then n50; now StimulusState(")


def test_cli_cal_restore_refuses_a_file_that_is_not_a_calibration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "cal.json"
    file.write_text("{}", encoding="ascii")
    resource = restoring()
    with pytest.raises(ValueError, match="not a file of the format"):
        cli(monkeypatch, "cal-restore", str(file), resource=resource)
    assert resource.written == ["OUTPERRO;", "ESR?;", "CLES;"]


def test_cli_cal_save_names_the_fixture(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "cal.json"
    cli(monkeypatch, "--fixture", "0002", "cal-save", str(file), resource=holding())
    assert SavedCalibration.parse(file.read_text(encoding="ascii")).fixture == "0002"


def test_cli_cal_restore_takes_the_calibration_option(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "cal.json"
    file.write_text(dataclasses.replace(SAVED, fixture="0002").json(), encoding="ascii")
    resource = restoring()
    resource.answers.update(SAVED_ANSWERS)
    argv = ["--calibration", str(file), "--fixture", "0002", "cal-restore"]
    cli(monkeypatch, *argv, resource=resource)
    assert [m for m in resource.written if m in INPUT] == INPUT


@pytest.mark.parametrize(
    "verb", [["touchstone", "dut.s1p"], ["trace"], ["status"], ["cal-save", "new.json"]]
)
def test_cli_refuses_a_calibration_file_no_verb_but_cal_restore_loads(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    verb: list[str],
) -> None:
    file = tmp_path / "cal.json"
    file.write_text(SAVED.json(), encoding="ascii")
    resource = holding()
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        cli(monkeypatch, "--calibration", str(file), *verb, resource=resource)
    assert "only cal-restore loads a calibration file" in capsys.readouterr().err
    # Before the analyzer is opened.
    assert resource.written == []
    assert sorted(path.name for path in tmp_path.iterdir()) == ["cal.json"]


def test_cli_no_calibration_is_taken_with_any_verb(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = cli(monkeypatch, "--no-calibration", "identify")
    assert resource.written == ["IDN?;"]


def test_cli_cal_restore_refuses_another_fixture(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "cal.json"
    file.write_text(SAVED.json(), encoding="ascii")
    resource = restoring()
    with pytest.raises(CalibrationMismatch, match="fixture is None, not '0002'"):
        cli(
            monkeypatch,
            "--fixture",
            "0002",
            "cal-restore",
            str(file),
            resource=resource,
        )
    assert not [m for m in resource.written if m in INPUT]


def test_cli_cal_restore_needs_a_file(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ConfigError, match="no calibration file"):
        cli(monkeypatch, "cal-restore", resource=restoring())
