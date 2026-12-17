"""Touchstone files (.s1p, .s2p) of S-parameters, version 1.

The format is from the Touchstone File Format Specification, version 1.1
(IBIS Open Forum): an option line, `# HZ S RI R 50` here (frequencies in
hertz, S-parameters, each as real then imaginary part, 50 ohm reference),
then one line a frequency, lowest first.  A two-port line is

    frequency  S11  S21  S12  S22

S21 before S12: only two-port files are in this order, a file of more ports
is by rows.  Comment lines start with `!`; the first says the revision
that wrote the file (`provenance.labeled()`).

Numbers are written with `repr()`, the shortest text that reads back as the
same float.
"""

import math
from collections.abc import Sequence

from ee_instruments import provenance

# A two-port file's S-parameters, in the order of its columns.
TWO_PORT_ORDER = ("S11", "S21", "S12", "S22")
# How many S-parameters a file of each number of ports has.
PARAMETERS = {1: 1, 2: len(TWO_PORT_ORDER)}
# A file's suffix, by its number of ports.
SUFFIXES = {ports: f".s{ports}p" for ports in PARAMETERS}
# A comment line starts with this, and has no other within it.
COMMENT = "!"


def ports_of(suffix: str) -> int:
    """How many ports a file with this suffix (".s2p", any case) has.
    Raises ValueError for any other suffix."""
    for ports, known in SUFFIXES.items():
        if suffix.lower() == known:
            return ports
    raise ValueError(f"{suffix!r}: not one of {', '.join(SUFFIXES.values())}")


def _number(value: float) -> str:
    if not math.isfinite(value):
        raise ValueError(f"not a finite number: {value!r}")
    return repr(float(value))


def check_frequencies(frequencies_hz: Sequence[float]) -> None:
    """Raises ValueError unless each frequency is above the one before:
    a file has each frequency once, lowest first."""
    if any(b <= a for a, b in zip(frequencies_hz, frequencies_hz[1:], strict=False)):
        raise ValueError("frequencies not rising")


def touchstone(
    frequencies_hz: Sequence[float],
    parameters: Sequence[Sequence[complex]],
    *,
    comments: Sequence[str] = (),
    reference_ohm: float = 50.0,
) -> str:
    """A Touchstone file's text, its comments after the revision's.
    `parameters` is one S-parameter for a
    one-port file, or four in TWO_PORT_ORDER for a two-port file, each with
    a value a frequency.  Raises ValueError for another number of
    parameters, a parameter not as long as the frequencies, frequencies
    not rising, a number not finite, or a comment of more than one line."""
    if len(parameters) not in PARAMETERS.values():
        raise ValueError(
            f"{len(parameters)} S-parameters: a file has"
            f" {' or '.join(map(str, PARAMETERS.values()))}"
        )
    for parameter in parameters:
        if len(parameter) != len(frequencies_hz):
            raise ValueError(
                f"{len(parameter)} values for {len(frequencies_hz)} frequencies"
            )
    check_frequencies(frequencies_hz)
    if any("\n" in comment or "\r" in comment for comment in comments):
        raise ValueError("a comment of more than one line")
    described = [provenance.labeled(), *comments]
    lines = [f"{COMMENT} {comment}".rstrip() for comment in described]
    lines.append(f"# HZ S RI R {_number(reference_ohm)}")
    for index, frequency in enumerate(frequencies_hz):
        fields = [_number(frequency)]
        for parameter in parameters:
            value = complex(parameter[index])
            fields += [_number(value.real), _number(value.imag)]
        lines.append(" ".join(fields))
    return "\n".join(lines) + "\n"
