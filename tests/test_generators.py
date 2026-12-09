import pytest

from ee_instruments import generators
from ee_instruments.hp_8662a import HP8663A
from ee_instruments.rs_smb100a import RhodeSchwarzSMB100A


@pytest.mark.parametrize(
    ("name", "kind"),
    [(generators.HP_8663A, HP8663A), (generators.RS_SMB100A, RhodeSchwarzSMB100A)],
)
def test_each_name_is_its_generator(name: str, kind: type) -> None:
    assert isinstance(generators.generator(name), kind)


def test_an_unknown_name_is_refused() -> None:
    with pytest.raises(ValueError, match="no generator 'hp8662a'"):
        generators.generator("hp8662a")
