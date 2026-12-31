import pytest

from ee_instruments import generators
from ee_instruments.config import Config, ConfigError
from ee_instruments.function_generator_source import (
    HP33120ASource,
    Keysight33500BSource,
)
from ee_instruments.hp_8662a import HP8663A
from ee_instruments.rs_smb100a import RhodeSchwarzSMB100A
from ee_instruments.scpi import Connection


@pytest.mark.parametrize(
    ("name", "kind", "section"),
    [
        (generators.HP_8663A, HP8663A, "hp_8662a"),
        (generators.RS_SMB100A, RhodeSchwarzSMB100A, "rs_smb100a"),
    ],
)
def test_each_name_is_its_generator_at_its_settings_resource(
    site_settings: Config, name: str, kind: type[Connection], section: str
) -> None:
    siggen = generators.generator(name, site_settings)
    assert isinstance(siggen, kind)
    assert siggen.resource_name == site_settings.resource(section)


def test_each_function_generator_is_its_source_at_its_settings_resource(
    site_settings: Config,
) -> None:
    hp = generators.cw_source(generators.HP_33120A, site_settings)
    assert isinstance(hp, HP33120ASource)
    assert hp.generator.resource_name == site_settings.resource("hp_33120a")
    keysight = generators.cw_source(generators.KEYSIGHT_33500B, site_settings)
    assert isinstance(keysight, Keysight33500BSource)
    assert keysight.generator.resource_name == site_settings.resource("keysight_33500b")


def test_a_cw_source_is_a_signal_generator_too(site_settings: Config) -> None:
    source = generators.cw_source(generators.RS_SMB100A, site_settings)
    assert isinstance(source, RhodeSchwarzSMB100A)


def test_a_function_generator_is_no_signal_generator(site_settings: Config) -> None:
    with pytest.raises(ValueError, match="no generator 'hp33120a'"):
        generators.generator(generators.HP_33120A, site_settings)
    with pytest.raises(ValueError, match="no generator 'x'.*keysight33500b"):
        generators.cw_source("x", site_settings)


def test_a_generator_the_settings_lack_is_refused() -> None:
    with pytest.raises(ConfigError, match=r"no \[rs_smb100a\] resource"):
        generators.generator(generators.RS_SMB100A, Config.load())


def test_an_unknown_name_is_refused(site_settings: Config) -> None:
    with pytest.raises(ValueError, match="no generator 'hp8662a'"):
        generators.generator("hp8662a", site_settings)
