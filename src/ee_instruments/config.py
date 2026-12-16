"""The site's settings: each instrument's address, from a TOML file outside
the repository.

The file is `$XDG_CONFIG_HOME/ee-instruments/instruments.toml`, by default
`~/.config/ee-instruments/instruments.toml`; a command's `--config FILE`
names another.  It has a table for each driver module, by the module's
name, and for the canfd-eye-report skill, with that instrument's
`resource` (a VISA resource name), or `host` or `port` where the command
takes one:

    [hp_8560e]
    resource = "TCPIP::gateway.example::gpib0,18::INSTR"

instruments.example.toml, at the top of the repository, has every key.  A
setting a command needs that the file lacks is refused (`ConfigError`),
naming the key and the file; an option on the command line is used in its
place.
"""

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ee_instruments import json_fields

# Where the file is: $XDG_CONFIG_HOME, by default ~/.config, then these.
XDG_CONFIG_HOME = "XDG_CONFIG_HOME"
DEFAULT_CONFIG_HOME = Path(".config")
DIRECTORY = "ee-instruments"
FILE_NAME = "instruments.toml"
# The keys of a table.
RESOURCE = "resource"
HOST = "host"
PORT = "port"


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
        """The file at `path`, by default `default_path()`; none there is a
        file with no settings.  Raises ConfigError if it is not TOML."""
        if path is None:
            path = default_path()
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls(path, {}, found=False)
        try:
            tables = tomllib.loads(text)
        except tomllib.TOMLDecodeError as error:
            raise ConfigError(f"{path}: {error}") from error
        return cls(path, tables, found=True)

    def string(self, section: str, key: str) -> str:
        """`key` of the table `section`, a string.  Raises ConfigError if the
        file or the table lacks it, or it is not a string."""
        name = f"[{section}] {key}"
        if not self.found:
            raise ConfigError(f"no {name}: {self.path} does not exist")
        try:
            table = json_fields.table(self.tables.get(section, {}), f"[{section}]")
        except ValueError as error:
            raise ConfigError(f"{self.path}: {error}") from error
        if key not in table:
            raise ConfigError(f"no {name} in {self.path}")
        try:
            return json_fields.string(table, key, f"[{section}]")
        except ValueError as error:
            raise ConfigError(f"{self.path}: {error}") from error

    def resource(self, section: str) -> str:
        """The VISA resource name of the instrument of table `section`."""
        return self.string(section, RESOURCE)
