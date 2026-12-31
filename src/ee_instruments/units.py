"""Scale factors between units, and `si_number`, the argparse
type of the commands' numbers in base units: a number that may end in an
SI prefix, as `1M` or `10n`.

`si_number` takes what `float` takes, or a number without an exponent
followed at once by one of `SI_EXPONENTS`' letters.  Case matters, as in
SI: `1m` is 0.001 and `1M` is 1e6.  No unit follows the prefix: `300MHz`
and `10ms` are refused, since `m` alone could be milli or meters.  The
value is `float`'s of the number with the prefix's exponent, so `1.5M` is
exactly `1.5e6`.  `si_numbers` takes a list of them, and `numbers` one of
numbers without prefixes, separated by commas.

`arguments` is what a command gives its parser: the command line, with
a negative number joined to the option before it, `--start -10n` as
`--start=-10n`.  argparse alone takes `-10` after an option and takes
`-10n`, `-10e-9` and `-5,5` for options.

An option whose unit is not a base unit (`--mhz`, a width in ns, a
percentage, dBm) stays a `float`: a prefix on it would scale a unit
already scaled, or read as another unit (`10m` dBm as 10 mW).
"""

import argparse
import re
import sys
from collections.abc import Sequence

MS_PER_S = 1000
US_PER_S = 1e6
NS_PER_S = 1e9
PS_PER_S = 1e12
PS_PER_NS = 1e3
PS_PER_US = 1e6
S_PER_DAY = 86400.0
HZ_PER_MHZ = 1e6
PERCENT = 100.0


def check_range(
    what: str, value: float, limits: tuple[float, float], *, unit: str = ""
) -> None:
    """Raises ValueError for a value outside `limits`, ends included:
    `what value unit not from least to most`."""
    least, most = limits
    if not least <= value <= most:
        shown = f"{value} {unit}" if unit else f"{value}"
        raise ValueError(f"{what} {shown} not from {least} to {most}")


# An SI prefix as it is typed after a number, and its power of ten.  ASCII
# only: `u` is micro.
SI_EXPONENTS = {"G": 9, "M": 6, "k": 3, "m": -3, "u": -6, "n": -9, "p": -12}

# For a command's help, as its parser's epilog; wrapped, for a parser
# whose formatter does not.
SI_EPILOG = (
    "A number of hertz, seconds, volts, amperes or ohms may end in an SI\n"
    f"prefix, one of {' '.join(SI_EXPONENTS)}: 300M, 10n.  Case matters (1m is"
    " 0.001) and\nno unit follows it."
)


# How a negative number starts: an argument that is one, or a list of
# them, and no option.
NEGATIVE_NUMBER = re.compile(r"-\.?[0-9]")
# The start of a long option, its value's separator, and the argument
# after which none is an option.
LONG_OPTION, OPTION_VALUE, END_OF_OPTIONS = "--", "=", "--"


class SINumberError(argparse.ArgumentTypeError, ValueError):
    """What `si_number` raises: argparse prints its message whole, and it
    is a `ValueError` to a parser of a larger argument."""


def si_number(text: str) -> float:
    """`text` as a number: what `float` takes, or a number without an
    exponent and one of `SI_EXPONENTS`' letters straight after it."""
    try:
        return float(text)
    except ValueError:
        try:
            return float(f"{text[:-1]}e{SI_EXPONENTS[text[-1:]]}")
        except (KeyError, ValueError):
            raise SINumberError(
                f"invalid value: {text!r}; want a number, with at most one SI"
                f" prefix after it ({' '.join(SI_EXPONENTS)}; case matters, no"
                " space, no unit)"
            ) from None


def numbers(text: str) -> tuple[float, ...]:
    """Numbers separated by commas, as `-60,-50`."""
    return tuple(float(number) for number in text.split(","))


def si_numbers(text: str) -> tuple[float, ...]:
    """Numbers separated by commas, as `10,1k`, each as `si_number`
    takes."""
    return tuple(si_number(number) for number in text.split(","))


def arguments(argv: Sequence[str] | None = None) -> list[str]:
    """`argv`, the command line's by default, for `parse_args`: an argument
    that starts as a negative number, straight after a long option given
    without a value, is joined to it as its value.  Arguments after `--`
    are left alone, so a negative positional still goes after `--`; an
    option that takes no value must not come straight before one, which
    argparse then refuses as an argument to it."""
    joined: list[str] = []
    given = sys.argv[1:] if argv is None else argv
    for at, argument in enumerate(given):
        if argument == END_OF_OPTIONS:
            return [*joined, *given[at:]]
        option = joined[-1] if joined else ""
        if (
            NEGATIVE_NUMBER.match(argument)
            and option.startswith(LONG_OPTION)
            and OPTION_VALUE not in option
        ):
            joined[-1] = f"{option}{OPTION_VALUE}{argument}"
        else:
            joined.append(argument)
    return joined
