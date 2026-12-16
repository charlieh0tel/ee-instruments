"""The bench's signal generators, by the name a command line gives each.

The names are those of the generator files in rf_sensors/generators/ and of
the calibration runs.
"""

from ee_instruments import hp_8662a, rs_smb100a
from ee_instruments.config import Config
from ee_instruments.signal_generator import SignalGenerator

HP_8663A = "hp8663a"
RS_SMB100A = "rssmb100a"
GENERATORS = (HP_8663A, RS_SMB100A)


def generator(name: str, settings: Config) -> SignalGenerator:
    """The bench's generator of a name, at its resource in `settings`, not
    opened.  Raises ValueError for a name not in GENERATORS, and
    ConfigError if `settings` lacks its resource."""
    if name == RS_SMB100A:
        resource = settings.resource(rs_smb100a.CONFIG_SECTION)
        return rs_smb100a.RhodeSchwarzSMB100A.at(resource)
    if name == HP_8663A:
        resource = settings.resource(hp_8662a.CONFIG_SECTION)
        return hp_8662a.HP8663A.at(resource)
    raise ValueError(f"no generator {name!r}; one of {', '.join(GENERATORS)}")
