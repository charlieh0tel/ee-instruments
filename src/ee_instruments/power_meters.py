"""The bench's power meters, by the name a command line gives each
(`--meter-model`).

The names are those of the calibration runs in rf_sensors/runs/.
"""

import argparse

from ee_instruments import cli, hp_436a, hp_e4418b
from ee_instruments.power_meter import PowerMeter

HP_436A = "hp436a"
HP_E4418B = "hpe4418b"
# Each meter's table in the site's settings.
SECTIONS = {
    HP_436A: hp_436a.CONFIG_SECTION,
    HP_E4418B: hp_e4418b.CONFIG_SECTION,
}
METERS = tuple(SECTIONS)
DEFAULT_METER = HP_436A


def power_meter(name: str, resource: str) -> PowerMeter:
    """The power meter of a name at a VISA resource, not opened.  Raises
    ValueError for a name not in METERS."""
    if name == HP_436A:
        return hp_436a.HP436A.at(resource)
    if name == HP_E4418B:
        return hp_e4418b.HPE4418B.at(resource)
    raise ValueError(f"no power meter {name!r}; one of {', '.join(METERS)}")


def add_meter_model_argument(parser: argparse.ArgumentParser) -> None:
    """`--meter-model`, one of METERS."""
    parser.add_argument(
        "--meter-model",
        choices=METERS,
        default=DEFAULT_METER,
        help="the power meter (default: %(default)s)",
    )


def add_meter_arguments(parser: argparse.ArgumentParser, option: str) -> None:
    """`--meter-model`, and `option`, the meter's VISA resource, which
    `resource()` reads."""
    add_meter_model_argument(parser)
    cli.add_resource_argument(
        parser, option, section="] or [".join(SECTIONS.values()), whose="the meter"
    )


def resource(given: str | None, args: argparse.Namespace) -> str:
    """`given`, a resource option's value, or if that is None, the
    settings' resource of the meter `--meter-model` names."""
    return cli.resource(given, args, section=SECTIONS[args.meter_model])
