"""The site's settings: each instrument's address, from a TOML file outside
the repository.

The file is `$XDG_CONFIG_HOME/ee-instruments/instruments.toml`, by default
`~/.config/ee-instruments/instruments.toml`; a command's `--config FILE`
names another.  It has a table for each driver module, by the module's
name, with that instrument's `resource` (a VISA resource name), or `host`,
`port` or `serial` where the command takes one:

    [hp_8560e]
    resource = "TCPIP::gateway.example::gpib0,18::INSTR"

A table with a `resource` may also have `nicknames`, a list of short names:
where a command takes a VISA resource, it also takes a table's name or a
nickname (`Config.named_resource()`):

    [keysight_53230a]
    resource = "TCPIP::counter.example::INSTR"
    nicknames = ["53230a"]

A table may also name the instrument's default calibration or correction
file, `calibration`, a path relative to the settings file's directory
(`~` expanded) or absolute, and the ID of its default fixture, `fixture`
(a string, as "0001"); see ee_instruments.cli.

instruments.example.toml, at the top of the repository, has every key.  A
setting a command needs that the file lacks is refused (`ConfigError`),
naming the key and the file; an option on the command line is used in its
place.
"""

import os
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from ee_instruments import json_fields

# Where the file is: $XDG_CONFIG_HOME, by default ~/.config, then these.
XDG_CONFIG_HOME = "XDG_CONFIG_HOME"
DEFAULT_CONFIG_HOME = Path(".config")
DIRECTORY = "ee-instruments"
FILE_NAME = "instruments.toml"
# The keys of a table.
RESOURCE = "resource"
NICKNAMES = "nicknames"
HOST = "host"
PORT = "port"
SERIAL = "serial"
CALIBRATION = "calibration"
FIXTURE = "fixture"

# A setting's type, as its check returns it.
T = TypeVar("T")


class ConfigError(ValueError):
    """A setting missing from the file, of the wrong type, or a file that is
    not TOML."""


def default_path() -> Path:
    """The file, by XDG_CONFIG_HOME, or in ~/.config if that is unset or
    empty."""
    home = os.environ.get(XDG_CONFIG_HOME) or Path.home() / DEFAULT_CONFIG_HOME
    return Path(home) / DIRECTORY / FILE_NAME


@dataclass(frozen=True)
class Config:
    """A settings file, as read."""

    path: Path
    # The file's tables by name: empty if there is no file.
    tables: dict[str, Any]
    # False if there is no file at `path`.
    found: bool

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        """The file at `path`, by default `default_path()`; no file at the
        default is a file with no settings.  Raises ConfigError if a `path`
        given is not there, or the file is not TOML."""
        given = path is not None
        if path is None:
            path = default_path()
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            if given:
                # The message says it all: no cause for cli.run() to add.
                raise ConfigError(f"{path}: no such file") from None
            return cls(path, {}, found=False)
        try:
            tables = tomllib.loads(text)
        except tomllib.TOMLDecodeError as error:
            raise ConfigError(f"{path}: {error}") from error
        return cls(path, tables, found=True)

    def _optional(
        self,
        section: str,
        key: str,
        check: Callable[[dict[str, Any], str, str], T],
    ) -> T | None:
        """`key` of the table `section`, as `check` (a json_fields check)
        returns it, or None if the file, the table or the key is missing.
        Raises ConfigError if the table is not one, or `check` refuses the
        value."""
        try:
            table = json_fields.table(self.tables.get(section, {}), f"[{section}]")
            if key not in table:
                return None
            return check(table, key, f"[{section}]")
        except ValueError as error:
            raise ConfigError(f"{self.path}: {error}") from error

    def optional_string(self, section: str, key: str) -> str | None:
        """`key` of the table `section`, a string, or None if the file or the
        table lacks it.  Raises ConfigError if it is not a string."""
        return self._optional(section, key, json_fields.string)

    def optional_whole(self, section: str, key: str) -> int | None:
        """`key` of the table `section`, an integer, or None if the file or
        the table lacks it.  Raises ConfigError if it is not an integer."""
        return self._optional(section, key, json_fields.whole)

    def optional_path(self, section: str, key: str) -> Path | None:
        """`key` of the table `section`, a string naming a file, `~`
        expanded and relative to the settings file's directory, or None if
        the file or the table lacks it.  Raises ConfigError if it is not a
        string."""
        value = self.optional_string(section, key)
        if value is None:
            return None
        return self.path.parent / Path(value).expanduser()

    def missing(self, what: str) -> ConfigError:
        """The error for settings `what` (`[section] key`, say) neither the
        file nor the command gives."""
        if not self.found:
            return ConfigError(f"no {what}: {self.path} does not exist")
        return ConfigError(f"no {what} in {self.path}")

    def string(self, section: str, key: str) -> str:
        """`key` of the table `section`, a string.  Raises ConfigError if the
        file or the table lacks it, or it is not a string."""
        value = self.optional_string(section, key)
        if value is None:
            raise self.missing(f"[{section}] {key}")
        return value

    def resource(self, section: str) -> str:
        """The VISA resource name of the instrument of table `section`."""
        return self.string(section, RESOURCE)

    def _names(self) -> list[tuple[str, str]]:
        """Each name of an instrument with a `resource`, and its table: the
        table's own name, then its nicknames."""
        return [
            (name, section)
            for section in self.tables
            if self.optional_string(section, RESOURCE) is not None
            for name in (
                section,
                *(self._optional(section, NICKNAMES, json_fields.texts) or ()),
            )
        ]

    def named_resource(self, name: str) -> str:
        """The VISA resource name of the instrument `name`, a table's name or
        a nickname, as written.  Raises ConfigError for a name of no
        instrument, or of more than one."""
        names = self._names()
        sections = list(dict.fromkeys(at for known, at in names if known == name))
        if not sections:
            known = ", ".join(dict.fromkeys(known for known, _ in names)) or "none"
            raise self.missing(f"instrument named {name!r} (names: {known})")
        if len(sections) > 1:
            tables = ", ".join(f"[{section}]" for section in sections)
            raise ConfigError(f"{self.path}: {name!r} names more than one: {tables}")
        return self.resource(sections[0])
