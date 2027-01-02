"""The shape every command's command line shares (issue #301): the
instrument named by `--resource`, and the universal verbs, `identify`,
`errors` and `status`; and a class's commands have exactly its builder's
core verbs.

Each command's parser is the one its `main` builds: `parse_args()` is
replaced by a stand-in that raises with the parser, so nothing is parsed
and no instrument is opened.
"""

import argparse
import importlib
import pkgutil
from collections.abc import Sequence
from typing import Any, NoReturn

import pytest

import ee_instruments
from ee_instruments import (
    analog_discovery_3,
    common_cli,
    counter_cli,
    function_generator_cli,
    hp_8560e,
    hp_e3631a,
    keysight_33500b,
    keysight_mso,
    multimeter_cli,
    oscilloscope_cli,
    power_supply_cli,
    siglent_spd1000x,
    siglent_ssa3000x,
    signal_generator_cli,
    spectrum_analyzer_cli,
    tiny_gtc,
)
from ee_instruments.power_supply import PowerSupply
from ee_instruments.spectrum_analyzer import SpectrumAnalyzer

# Every module of the package with a `main`: the commands.
COMMANDS = sorted(
    module.name
    for module in pkgutil.iter_modules(ee_instruments.__path__)
    if hasattr(
        importlib.import_module(f"{ee_instruments.__name__}.{module.name}"), "main"
    )
)

# The option naming a VISA instrument, and its value's name.
RESOURCE_OPTION = "--resource"
RESOURCE_METAVAR = "RESOURCE"
# The verbs every instrument's command has, but where an exception below
# says otherwise.
UNIVERSAL_VERBS = frozenset({*common_cli.VERBS, "status"})
# The commands of the instruments that take `*RST`.
RESETTABLE = frozenset(
    {
        "hp_33120a",
        "hp_34401a",
        "hp_34970a",
        "hp_4263b",
        "hp_53132a",
        "hp_e3631a",
        "hp_e4418b",
        "keithley_2015",
        "keysight_33500b",
        "keysight_53230a",
        "keysight_b2901a",
        "keysight_mso",
        "rs_smb100a",
        "scpi_command",
        "siglent_spd1000x",
        "siglent_ssa3000x",
    }
)
# Those of the instruments that have a preset, `SYST:PRES` or their own.
PRESETTABLE = frozenset(
    {
        "hp_34401a",
        "hp_34970a",
        "hp_4263b",
        "hp_8560e",
        "hp_8662a",
        "hp_8753a",
        "hp_8753d",
        "hp_e4418b",
        "keithley_2015",
        "keysight_53230a",
        "keysight_b2901a",
        "keysight_mso",
        "rs_smb100a",
        "siglent_ssa3000x",
    }
)
# Options and verbs the shape replaced.
REPLACED_OPTIONS = frozenset(
    {"--analyzer", "--counter", "--meter", "--scope", "--supply"}
)
REPLACED_VERBS = frozenset({"state"})

# Commands not checked, each with why: they drive no instrument, or more
# than one, each by its role's option, or have verbs that need none.
UNCHECKED = {
    "bjt": "several instruments, each by its role's option",
    "cal_rf_sensor": "a generator and a power meter, both from the settings",
    "canfd_trigger_check": "a CAN FD tool: two of its verbs take files alone",
    "check_instruments": "every instrument of the settings, each by its table",
    "check_sensors": "no instrument: the sensors' files and runs",
    "hp_e4418b_flash": "a meter's boot ROM, which answers nothing; a verb takes a"
    " file alone",
    "keysight_mso_serial": "no instrument: a CSV the scope saved",
    "peak_dca75_curves": "peak_dca75's unit: its verbs are curves alone",
    "report_sensors": "no instrument: the sensors' files and runs",
    "tic_setup": "a scope and a counter, --scope and --counter",
}
# Commands whose instrument is not VISA: the option naming it.
ADDRESS_OPTIONS = {
    "analog_discovery_3": "--serial",
    "e5810a": "--host",
    "labjack_t7": "--host",
    "peak_dca75": "--serial",
    "peak_dca75_flash": "--serial",
    "tiny_pfa": "--port",
}
# Commands with no settings section: --resource is required.
# firmware_update has none either, but takes --usb in its place.
REQUIRED_RESOURCE = frozenset({"scpi_command"})
# Commands that do one thing, with no verbs.  canfd_eye_test and
# canfd_frame_gen do without the scope when --resource is left out: they
# write the masks, or print the frame.
ONE_ACTION = frozenset(
    {
        "canfd_eye_test",
        "canfd_frame_gen",
        "canfd_monitor",
        "firmware_update",
        "measure_power",
        "peak_dca75_flash",
    }
)
# The verbs that take messages in the instrument's language: a command with
# no error queue to say whether one was refused lacks them.
MESSAGE_VERBS = frozenset({"query", "send"})
# The universal verbs a command lacks, each with why.
LACKING = {
    # No error queue; and no status: the library reads back no waveform
    # a run before set.
    # Of the function generators' core verbs, it has set and output.
    "analog_discovery_3": frozenset({"errors", "status"}) | MESSAGE_VERBS,
    # HP-IB program codes: no identity query, no error queue.  status
    # prints its status message.
    "hp_8662a": frozenset({"identify", "errors"}) | MESSAGE_VERBS,
    # Its web pages: no model or serial number to identify it by, no
    # error queue.  status prints its firmware revision.
    "e5810a": frozenset({"identify", "errors"}) | MESSAGE_VERBS,
    # Modbus registers: no error queue.
    "labjack_t7": frozenset({"errors"}) | MESSAGE_VERBS,
    # Frames of its own: no error queue.
    "peak_dca75": frozenset({"errors"}) | MESSAGE_VERBS,
    # A serial console: no error queue.
    "tiny_pfa": frozenset({"errors"}) | MESSAGE_VERBS,
}

# The function generators' commands, each with the outputs `--channel`
# chooses among, none where there is one.
FUNCTION_GENERATORS: dict[str, Sequence[int]] = {
    "analog_discovery_3": analog_discovery_3.WAVEGEN_CHANNELS,
    "hp_33120a": (),
    "keysight_33500b": keysight_33500b.CHANNELS,
}

# The oscilloscopes' commands, each with the channels `--channel` chooses
# among and whether `--samples` is required.
OSCILLOSCOPES: dict[str, tuple[Sequence[int], bool]] = {
    "analog_discovery_3": (analog_discovery_3.CHANNELS, True),
    "keysight_mso": (keysight_mso.CHANNELS, False),
}

# The multimeters' commands.
MULTIMETERS = ("hp_34401a", "keithley_2015")

# The counters' commands, each with the channels `--channel` chooses
# among, none where there is one.
COUNTERS: dict[str, Sequence[int]] = {
    "hp_5334": (),
    "hp_53132a": (),
    "keysight_53230a": (),
    "tiny_gtc": tiny_gtc.COUNTERS,
}

# The signal generators' commands.
SIGNAL_GENERATORS = ("hp_8662a", "rs_smb100a")

# The power supplies' commands, each with its model, whose channels
# `--channel` chooses among.
POWER_SUPPLIES: dict[str, type[PowerSupply]] = {
    "hp_e3631a": hp_e3631a.HPE3631A,
    "siglent_spd1000x": siglent_spd1000x.SiglentSPD1000X,
}

# The commands of the spectrum analyzers that can have a tracking
# generator.
TRACKING_GENERATORS = ("hp_8560e", "siglent_ssa3000x")

# The spectrum analyzers' commands, each with its model, whose detectors
# `--detector` chooses among.
SPECTRUM_ANALYZERS: dict[str, type[SpectrumAnalyzer]] = {
    "hp_8560e": hp_8560e.HP8560E,
    "siglent_ssa3000x": siglent_ssa3000x.SiglentSSA3000X,
}

CHECKED = [command for command in COMMANDS if command not in UNCHECKED]
VERB_COMMANDS = [command for command in CHECKED if command not in ONE_ACTION]


class Parsed(Exception):
    """Raised in place of parsing, with the parser."""

    def __init__(self, parser: argparse.ArgumentParser) -> None:
        super().__init__()
        self.parser = parser


def parser_of(command: str, monkeypatch: pytest.MonkeyPatch) -> argparse.ArgumentParser:
    """The parser `command`'s `main` builds."""

    def parse_args(self: argparse.ArgumentParser, *args: Any) -> NoReturn:
        raise Parsed(self)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parse_args)
    module = importlib.import_module(f"{ee_instruments.__name__}.{command}")
    with pytest.raises(Parsed) as raised:
        module.main()
    return raised.value.parser


def options(parser: argparse.ArgumentParser) -> dict[str, argparse.Action]:
    """The parser's own options, each by each of its spellings."""
    return {
        name: action for action in parser._actions for name in action.option_strings
    }


def verb_parsers(
    parser: argparse.ArgumentParser,
) -> dict[str, argparse.ArgumentParser]:
    """The parser's verbs, each with its parser."""
    return {
        verb: verb_parser
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
        for verb, verb_parser in action.choices.items()
    }


def verbs(parser: argparse.ArgumentParser) -> set[str]:
    """The parser's verbs."""
    return set(verb_parsers(parser))


def signature(parser: argparse.ArgumentParser) -> list[tuple[Any, ...]]:
    """What a parser's arguments take: each one's spellings, destination,
    choices, default, whether it is required, its count and type."""
    return [
        (
            action.option_strings,
            action.dest,
            None if action.choices is None else list(action.choices),
            action.default,
            action.required,
            action.nargs,
            action.type,
        )
        for action in parser._actions
        if not isinstance(action, argparse._HelpAction)
    ]


def never_opened(args: argparse.Namespace) -> NoReturn:
    """An opener for a parser that is only compared."""
    raise AssertionError("not to be opened")


def test_each_exception_names_a_command() -> None:
    named = {*UNCHECKED, *ADDRESS_OPTIONS, *REQUIRED_RESOURCE, *ONE_ACTION, *LACKING}
    assert named <= set(COMMANDS)
    assert not set(UNCHECKED) & (named - set(UNCHECKED))


@pytest.mark.parametrize("command", CHECKED)
def test_a_command_names_its_instrument_by_its_option(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = options(parser_of(command, monkeypatch))
    assert not REPLACED_OPTIONS & set(found)
    option = ADDRESS_OPTIONS.get(command, RESOURCE_OPTION)
    assert option in found
    if option == RESOURCE_OPTION:
        assert found[option].metavar == RESOURCE_METAVAR
        assert found[option].required == (command in REQUIRED_RESOURCE)
    else:
        assert RESOURCE_OPTION not in found


@pytest.mark.parametrize("command", VERB_COMMANDS)
def test_a_command_has_the_universal_verbs(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = verbs(parser_of(command, monkeypatch))
    lacking = LACKING.get(command, frozenset())
    assert UNIVERSAL_VERBS - lacking <= found
    # An exception no longer needed is dropped.
    assert not lacking & found
    assert not REPLACED_VERBS & found


@pytest.mark.parametrize("command", VERB_COMMANDS)
def test_a_command_has_exactly_the_common_verbs(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = verb_parsers(parser_of(command, monkeypatch))
    expected = argparse.ArgumentParser().add_subparsers()
    common_cli.add_verbs(expected)
    for verb in set(common_cli.VERBS) - LACKING.get(command, frozenset()):
        assert signature(found[verb]) == signature(expected.choices[verb]), verb


@pytest.mark.parametrize("command", VERB_COMMANDS)
def test_a_command_has_the_resets_its_instrument_does(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = verbs(parser_of(command, monkeypatch))
    # The tinyGTC's notes give no *RST.
    scpi = command in RESETTABLE or command == "tiny_gtc"
    assert (common_cli.CLEAR_VERB in found) == scpi
    assert (common_cli.RESET_VERB in found) == (command in RESETTABLE)
    assert (common_cli.PRESET_VERB in found) == (command in PRESETTABLE)


@pytest.mark.parametrize("command", sorted(ONE_ACTION))
def test_a_one_action_command_has_no_verbs(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert verbs(parser_of(command, monkeypatch)) == set()


@pytest.mark.parametrize("command", sorted(FUNCTION_GENERATORS))
def test_a_function_generator_has_exactly_the_core_verbs(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = verb_parsers(parser_of(command, monkeypatch))
    expected = argparse.ArgumentParser().add_subparsers()
    function_generator_cli.add_verbs(
        expected, never_opened, channels=FUNCTION_GENERATORS[command]
    )
    core = set(function_generator_cli.VERBS) - LACKING.get(command, frozenset())
    assert core <= set(found)
    for verb in core:
        assert signature(found[verb]) == signature(expected.choices[verb]), verb


@pytest.mark.parametrize("command", sorted(OSCILLOSCOPES))
def test_an_oscilloscope_has_the_core_acquire(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = verb_parsers(parser_of(command, monkeypatch))[oscilloscope_cli.VERB]
    channels, samples_required = OSCILLOSCOPES[command]
    expected = oscilloscope_cli.add_acquire(
        argparse.ArgumentParser().add_subparsers(),
        channels=channels,
        samples_help="",
        samples_required=samples_required,
    )
    core = signature(expected)
    assert signature(found)[: len(core)] == core


@pytest.mark.parametrize("command", MULTIMETERS)
def test_a_multimeter_has_exactly_the_core_verbs(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = verb_parsers(parser_of(command, monkeypatch))
    expected = argparse.ArgumentParser().add_subparsers()
    multimeter_cli.add_verbs(expected, never_opened)
    for verb in multimeter_cli.VERBS:
        assert signature(found[verb]) == signature(expected.choices[verb]), verb


@pytest.mark.parametrize("command", SIGNAL_GENERATORS)
def test_a_signal_generator_has_exactly_the_core_verbs(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = verb_parsers(parser_of(command, monkeypatch))
    expected = argparse.ArgumentParser().add_subparsers()
    signal_generator_cli.add_verbs(expected, never_opened)
    for verb in signal_generator_cli.VERBS:
        assert signature(found[verb]) == signature(expected.choices[verb]), verb


@pytest.mark.parametrize("command", sorted(POWER_SUPPLIES))
def test_a_power_supply_has_exactly_the_core_verbs(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = verb_parsers(parser_of(command, monkeypatch))
    expected = argparse.ArgumentParser().add_subparsers()
    power_supply_cli.add_verbs(expected, POWER_SUPPLIES[command])
    for verb in power_supply_cli.VERBS:
        assert signature(found[verb]) == signature(expected.choices[verb]), verb


@pytest.mark.parametrize("command", sorted(COUNTERS))
def test_a_counter_has_the_core_read(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = verb_parsers(parser_of(command, monkeypatch))[counter_cli.VERB]
    expected = counter_cli.add_read(
        argparse.ArgumentParser().add_subparsers(),
        summary="",
        timeout_help="",
        channels=COUNTERS[command],
    )
    core = signature(expected)
    assert signature(found)[: len(core)] == core


@pytest.mark.parametrize("command", TRACKING_GENERATORS)
def test_a_spectrum_analyzer_has_exactly_the_tracking_generator_verb(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    verb = spectrum_analyzer_cli.TRACKING_GENERATOR_VERB
    found = verb_parsers(parser_of(command, monkeypatch))[verb]
    expected = spectrum_analyzer_cli.add_tracking_generator(
        argparse.ArgumentParser().add_subparsers()
    )
    assert signature(found) == signature(expected)
    parsers = verb_parsers(parser_of(command, monkeypatch))
    more = argparse.ArgumentParser().add_subparsers()
    spectrum_analyzer_cli.add_power_offset(more)
    spectrum_analyzer_cli.add_normalization(more, SPECTRUM_ANALYZERS[command])
    for verb in (
        spectrum_analyzer_cli.POWER_OFFSET_VERB,
        *spectrum_analyzer_cli.NORMALIZATION_VERBS,
    ):
        assert signature(parsers[verb]) == signature(more.choices[verb]), verb


@pytest.mark.parametrize("command", sorted(SPECTRUM_ANALYZERS))
def test_a_spectrum_analyzer_has_exactly_the_core_verbs(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = verb_parsers(parser_of(command, monkeypatch))
    expected = argparse.ArgumentParser().add_subparsers()
    spectrum_analyzer_cli.add_verbs(expected, SPECTRUM_ANALYZERS[command])
    for verb in spectrum_analyzer_cli.VERBS:
        assert signature(found[verb]) == signature(expected.choices[verb]), verb
