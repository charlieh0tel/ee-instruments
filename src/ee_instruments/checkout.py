"""The repository's directories that commands read and write by default,
which a checkout has and an installed wheel does not.

An option whose default is in one takes `type=checkout.path` and the
default as text, which argparse converts only if the option is left out: so
a command run from a wheel is refused by the directory's name unless told
another.
"""

import argparse
from pathlib import Path

CHECKOUT = Path(__file__).resolve().parents[2]
BJT = CHECKOUT / "bjt"
CAL_BACKUPS = CHECKOUT / "cal_backups"
RF_SENSORS = CHECKOUT / "rf_sensors"
DIRECTORIES = (BJT, CAL_BACKUPS, RF_SENSORS)


def path(text: str) -> Path:
    """An argparse type: the path, refused if it is one of DIRECTORIES or in
    it and that is not there."""
    found = Path(text)
    for directory in DIRECTORIES:
        if found.is_relative_to(directory) and not directory.is_dir():
            raise argparse.ArgumentTypeError(
                f"no {directory}: the default is in a checkout of ee-instruments;"
                " name another"
            )
    return found
