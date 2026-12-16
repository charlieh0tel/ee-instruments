import os
from pathlib import Path

import pytest

from ee_instruments import config

# matplotlib picks a backend at import time; force the headless one before
# any test module pulls in pyplot.
os.environ.setdefault("MPLBACKEND", "Agg")


@pytest.fixture(autouse=True)
def _no_site_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No test reads the user's settings file: the default is an empty
    directory's."""
    monkeypatch.setenv(config.XDG_CONFIG_HOME, str(tmp_path / "xdg"))
