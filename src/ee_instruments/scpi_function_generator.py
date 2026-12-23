"""What the SCPI function generators share: the codecs of a function, of
the load an output drives and of an amplitude's unit, and the order a low
and a high level are sent in."""

from ee_instruments.function_generator import Function, Load, Unit
from ee_instruments.scpi import INFINITY, Codec, Parameter, keyword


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


def level_commands(
    low: Parameter[float],
    high: Parameter[float],
    *,
    low_v: float,
    high_v: float,
    low_before_v: float,
) -> list[str]:
    """The low and high levels in the order that never sends one across
    the other: the low before the high when it is below the low the
    generator has, else the high before the low."""
    commands = [low.command(low_v), high.command(high_v)]
    return commands if low_v < low_before_v else commands[::-1]
