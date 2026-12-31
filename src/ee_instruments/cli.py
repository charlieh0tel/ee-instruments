"""What the instruments' command lines share.

`run()` is every command's entry point: a failure of the command's input,
the instrument, the connection or a file (`REPORTED`) is printed as one
line, `COMMAND: message`, and the command exits 1; Ctrl-C exits 130.  Any
other exception is a fault of the program and keeps its traceback, as
every exception does with `TRACEBACK_VARIABLE` set in the environment.

An instrument's address left off the command line is the site's settings
file's (`setting()`, ee_instruments.config).  One given may be a name
from that file in place of a VISA resource name (`named_resource()`).

An instrument whose readings depend on a calibration (or correction) file
takes `--calibration FILE` or `--no-calibration`, and `--fixture ID`
(`add_calibration_arguments()`).  `calibration()` is the file to load: a
verb's own FILE, else `--calibration`, else none with `--no-calibration`,
else the settings' `calibration`, else none.  `fixture()` is the fixture's
ID: `--fixture`, else the settings' `fixture`, else none.  A file named
that does not exist, or that is not for the instrument or the fixture, is
the driver's error to raise; nothing named is skipped.
"""

import argparse
import importlib
import os
import sys
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import Protocol, TypeVar, runtime_checkable

import pyvisa

from ee_instruments.config import (
    CALIBRATION,
    FIXTURE,
    HOST,
    RESOURCE,
    Config,
    ConfigError,
    default_path,
)
from ee_instruments.scpi import MessageInstrument

# The failures reported in a line; the domain's own errors derive from
# these (InstrumentError and TimeoutError among them).
REPORTED = (ValueError, OSError, EOFError, RuntimeError, pyvisa.errors.Error)
# Within REPORTED, but a fault of the program.
UNREPORTED = (NotImplementedError, RecursionError)
# What every VISA resource name of an instrument has, and no name in the
# settings.
RESOURCE_SEPARATOR = "::"
# Set (to anything), a reported failure keeps its traceback.
TRACEBACK_VARIABLE = "EE_INSTRUMENTS_TRACEBACK"
# Exit statuses: a reported failure, and Ctrl-C (128 + SIGINT).
FAILED = 1
INTERRUPTED = 130
# A verb's on or off argument: its choices, and the state each names.
ON_OFF = {"on": True, "off": False}
# A member of an enumeration, for choices().
M = TypeVar("M", bound=Enum)


def choices(enum: type[M]) -> dict[str, M]:
    """An enumeration's members by their names in lower case, for an
    option's choices."""
    return {member.name.lower(): member for member in enum}


@runtime_checkable
class Identified(Protocol):
    """An instrument with an identity query."""

    def identity(self) -> str: ...


def add_config_argument(parser: argparse.ArgumentParser) -> None:
    """`--config FILE`, the site's settings file (ee_instruments.config) in
    place of the default, which `setting()` reads."""
    parser.add_argument(
        "--config",
        type=Path,
        metavar="FILE",
        help=f"the site's settings, TOML (default {default_path()})",
    )


def setting(
    given: str | None, args: argparse.Namespace, *, section: str, key: str
) -> str:
    """`given`, an option's value, or if that is None, `key` of the table
    `section` in the settings file `--config` names.  Raises ConfigError if
    that file lacks it."""
    if given is not None:
        return given
    path: Path | None = args.config
    return Config.load(path).string(section, key)


def add_resource_argument(
    parser: argparse.ArgumentParser,
    option: str,
    *,
    section: str | None,
    whose: str = "",
    optional: bool = False,
) -> None:
    """An option naming an instrument, `whose` if given, by its VISA
    resource or its name in the settings (`named_resource()`).  Left out,
    None, and `resource()` reads it from the settings' table `section`.
    With no `section`, the option is required, but where `optional`: then
    left out, None, the command does without the instrument."""
    owner = f"{whose}'s " if whose else ""
    default = f" (default: [{section}] {RESOURCE} in --config)" if section else ""
    parser.add_argument(
        option,
        metavar="RESOURCE",
        required=section is None and not optional,
        help=f"{owner}VISA resource, or its name in --config{default}",
    )


def named_resource(given: str, args: argparse.Namespace) -> str:
    """The VISA resource name a resource option's value gives: `given` if it
    has a RESOURCE_SEPARATOR, else that of the instrument of that name in the
    settings file `--config` names (`Config.named_resource()`)."""
    if RESOURCE_SEPARATOR in given:
        return given
    return Config.load(args.config).named_resource(given)


def resource(given: str | None, args: argparse.Namespace, *, section: str) -> str:
    """`given`, a resource option's value, as `named_resource()`, or if that
    is None, the settings' `resource` of the table `section`, as
    `setting()`."""
    if given is not None:
        return named_resource(given, args)
    return setting(None, args, section=section, key=RESOURCE)


def add_host_argument(
    parser: argparse.ArgumentParser, *, section: str | None = None, whose: str = ""
) -> None:
    """`--host`, the host name or address of a networked instrument, `whose`
    if given; None when left out, and with a `section`, `setting()` reads
    it from the settings' table `section`."""
    owner = f"{whose}'s " if whose else ""
    shown = f" (default: [{section}] {HOST} in --config)" if section else ""
    parser.add_argument("--host", metavar="HOST", help=f"{owner}host{shown}")


def add_calibration_arguments(parser: argparse.ArgumentParser, *, section: str) -> None:
    """`--calibration FILE` or `--no-calibration`, which `calibration()`
    reads, and `--fixture ID`, which `fixture()` reads, their defaults from
    the settings' table `section`."""
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--calibration",
        type=Path,
        metavar="FILE",
        help=f"the calibration file to load (default: [{section}] {CALIBRATION}"
        " in --config, relative to it)",
    )
    group.add_argument(
        "--no-calibration",
        action="store_true",
        help=f"load no calibration, whatever [{section}] {CALIBRATION} names",
    )
    parser.add_argument(
        "--fixture",
        metavar="ID",
        help="the fixture's ID, which a calibration taken names and one loaded"
        f" must name (default: [{section}] {FIXTURE} in --config)",
    )


def calibration(
    given: Path | None, args: argparse.Namespace, *, section: str
) -> Path | None:
    """The calibration file to load: `given` (a verb's FILE), else
    `--calibration`, else None with `--no-calibration`, else the settings'
    `calibration` of the table `section`, else None.  Raises ConfigError
    for a setting that is not a string."""
    if given is not None:
        return given
    if args.calibration is not None:
        path: Path = args.calibration
        return path
    if args.no_calibration:
        return None
    return Config.load(args.config).optional_path(section, CALIBRATION)


def required_calibration(
    given: Path | None, args: argparse.Namespace, *, section: str
) -> Path:
    """`calibration()`, for a verb that loads one.  Raises ConfigError if
    there is none."""
    path = calibration(given, args, section=section)
    if path is None:
        raise ConfigError(
            f"no calibration file: give FILE, --calibration, or [{section}]"
            f" {CALIBRATION} in the settings"
        )
    return path


def fixture(args: argparse.Namespace, *, section: str) -> str | None:
    """The fixture's ID: `--fixture`, else the settings' `fixture` of the
    table `section`, else None.  Raises ConfigError for a setting that is
    not a string."""
    if args.fixture is not None:
        given: str = args.fixture
        return given
    return Config.load(args.config).optional_string(section, FIXTURE)


def print_identity(instrument: Identified, args: argparse.Namespace) -> None:
    """The identify verb: the instrument's identity."""
    print(instrument.identity())


def print_errors(instrument: MessageInstrument, args: argparse.Namespace) -> None:
    """The errors verb: those read, and so cleared, when the connection
    opened, then those queued since, each once."""
    for error in dict.fromkeys([*instrument.errors_at_open, *instrument.errors()]):
        print(error)


def ask(message: str) -> None:
    """Ask the operator on standard error, and wait for Enter.  Raises
    EOFError if standard input has ended: nobody is there."""
    print(f"{message}, then press Enter: ", end="", file=sys.stderr, flush=True)
    if not sys.stdin.readline():
        raise EOFError("standard input has ended: no operator")


def describe(error: BaseException) -> str:
    """The error's message, or its type's name if it has none, and its
    cause's, unless the message has it already."""
    text = str(error) or type(error).__name__
    cause = error.__cause__
    if cause is not None and (more := str(cause) or type(cause).__name__) not in text:
        text += f": {more}"
    return text


def run(main: Callable[[], int] | None = None) -> int:
    """Run a command's `main`, by default that of the module the command is
    named for, under the error policy above; its exit status."""
    command = Path(sys.argv[0]).stem
    if main is None:
        main = importlib.import_module(f"ee_instruments.{command}").main
    try:
        return main()
    except KeyboardInterrupt:
        if os.environ.get(TRACEBACK_VARIABLE):
            raise
        print(f"{command}: interrupted", file=sys.stderr)
        return INTERRUPTED
    except REPORTED as error:
        if isinstance(error, UNREPORTED) or os.environ.get(TRACEBACK_VARIABLE):
            raise
        print(f"{command}: {describe(error)}", file=sys.stderr)
        return FAILED
