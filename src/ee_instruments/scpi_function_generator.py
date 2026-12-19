"""What the SCPI function generators share: the codecs of a function, of
the load an output drives and of an amplitude's unit."""

from ee_instruments.function_generator import Function, Load, Unit
from ee_instruments.scpi import INFINITY, Codec, keyword


def _parse_load(answer: str) -> Load:
    """A load query answers 50 or 9.9E+37.  Raises ValueError for any
    other load."""
    ohms = float(answer)
    if ohms == float(Load.FIFTY.value):
        return Load.FIFTY
    if ohms >= INFINITY:
        return Load.HIGH_IMPEDANCE
    raise ValueError(f"not a Load: {answer!r}")


FUNCTION = keyword(Function)
LOAD = Codec(str, _parse_load)
UNIT = keyword(Unit)
