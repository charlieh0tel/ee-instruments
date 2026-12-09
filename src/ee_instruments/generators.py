"""The bench's signal generators, by the name a command line gives each.

The names are those of the generator files in rf_sensors/generators/ and of
the calibration runs.
"""

from ee_instruments import hp_8662a, rs_smb100a
from ee_instruments.scpi import resource_manager
from ee_instruments.signal_generator import SignalGenerator

HP_8663A = "hp8663a"
RS_SMB100A = "rssmb100a"
GENERATORS = (HP_8663A, RS_SMB100A)


def generator(name: str) -> SignalGenerator:
    """The bench's generator of a name, at its default resource, not
    opened.  Raises ValueError for a name not in GENERATORS."""
    if name == RS_SMB100A:
        resource = rs_smb100a.DEFAULT_RESOURCE
        return rs_smb100a.RhodeSchwarzSMB100A(resource_manager(resource), resource)
    if name == HP_8663A:
        resource = hp_8662a.DEFAULT_RESOURCE
        return hp_8662a.HP8663A(resource_manager(resource), resource)
    raise ValueError(f"no generator {name!r}; one of {', '.join(GENERATORS)}")
