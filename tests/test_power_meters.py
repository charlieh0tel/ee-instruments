import argparse

import pytest

from ee_instruments import cli, power_meters
from ee_instruments.config import Config
from ee_instruments.hp_436a import HP436A
from ee_instruments.hp_e4418b import HPE4418B
from ee_instruments.power_meters import METERS, SECTIONS, power_meter

RESOURCE = "TCPIP::gateway::gpib0,13::INSTR"


def test_each_name_is_its_driver() -> None:
    assert isinstance(power_meter("hp436a", RESOURCE), HP436A)
    assert isinstance(power_meter("hpe4418b", RESOURCE), HPE4418B)
    with pytest.raises(ValueError, match="no power meter 'hp437b'; one of hp436a, hpe"):
        power_meter("hp437b", RESOURCE)


def parsed(*argv: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    cli.add_config_argument(parser)
    power_meters.add_meter_arguments(parser, "--meter")
    return parser.parse_args(argv)


def test_the_resource_is_the_settings_for_the_model(site_settings: Config) -> None:
    assert parsed().meter_model == "hp436a"
    for name in METERS:
        args = parsed("--meter-model", name)
        assert power_meters.resource(args.meter, args) == site_settings.resource(
            SECTIONS[name]
        )
    args = parsed("--meter", RESOURCE)
    assert power_meters.resource(args.meter, args) == RESOURCE
