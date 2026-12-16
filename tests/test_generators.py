from pathlib import Path

import pytest

from ee_instruments import generators
from ee_instruments.config import Config, ConfigError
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


def test_a_generator_the_settings_lack_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"no \[rs_smb100a\] resource"):
        generators.generator(generators.RS_SMB100A, Config.load(tmp_path / "x"))


def test_an_unknown_name_is_refused(site_settings: Config) -> None:
    with pytest.raises(ValueError, match="no generator 'hp8662a'"):
        generators.generator("hp8662a", site_settings)
