"""The bench's generators, by the name a command line gives each: the signal
generators (`GENERATORS`), and with them the function generators as sources
of a sine (`CW_SOURCES`).

The names are those of the generator files in rf_sensors/generators/ and of
the calibration runs.
"""

from ee_instruments import hp_8662a, hp_33120a, keysight_33500b, rs_smb100a
from ee_instruments.config import Config
from ee_instruments.function_generator_source import (
    HP33120ASource,
    Keysight33500BSource,
)
from ee_instruments.signal_generator import CwSource, SignalGenerator

HP_8663A = "hp8663a"
RS_SMB100A = "rssmb100a"
GENERATORS = (HP_8663A, RS_SMB100A)
HP_33120A = "hp33120a"
KEYSIGHT_33500B = "keysight33500b"
CW_SOURCES = (*GENERATORS, HP_33120A, KEYSIGHT_33500B)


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


def cw_source(name: str, settings: Config) -> CwSource:
    """As generator(), for a name in CW_SOURCES."""
    if name == HP_33120A:
        resource = settings.resource(hp_33120a.CONFIG_SECTION)
        return HP33120ASource(hp_33120a.HP33120A.at(resource))
    if name == KEYSIGHT_33500B:
        resource = settings.resource(keysight_33500b.CONFIG_SECTION)
        return Keysight33500BSource(keysight_33500b.Keysight33500B.at(resource))
    if name in GENERATORS:
        return generator(name, settings)
    raise ValueError(f"no generator {name!r}; one of {', '.join(CW_SOURCES)}")
