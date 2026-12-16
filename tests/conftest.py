import os
import shutil
from pathlib import Path

import pytest

from ee_instruments import config
from ee_instruments.config import Config

# matplotlib picks a backend at import time; force the headless one before
# any test module pulls in pyplot.
os.environ.setdefault("MPLBACKEND", "Agg")

# The settings file checked in, of placeholders.
EXAMPLE_SETTINGS = Path(__file__).parents[1] / "instruments.example.toml"


@pytest.fixture(autouse=True)
def xdg_config_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> Path:
    """No test reads the user's settings file: XDG_CONFIG_HOME is an empty
    directory, not the test's tmp_path, whose files tests count."""
    home = tmp_path_factory.mktemp("xdg")
    monkeypatch.setenv(config.XDG_CONFIG_HOME, str(home))
    return home


@pytest.fixture
def site_settings(xdg_config_home: Path) -> Config:
    """The example settings, as the default file."""
    path = xdg_config_home / config.DIRECTORY / config.FILE_NAME
    path.parent.mkdir()
    shutil.copy(EXAMPLE_SETTINGS, path)
    return Config.load(path)
