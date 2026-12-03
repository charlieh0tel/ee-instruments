"""A network analyzer's calibration as a file: its error coefficients and
what they were made with.

The file is JSON, an object of:

    format      FORMAT, which says what the file is
    version     VERSION; a version 1 file, which has no measurement and
                no standard, is read too
    identity    the analyzer's answer to its identity query
    date        when it was read, ISO 8601
    type        the calibration's type, as the analyzer's driver names it
    kit         the calibration kit selected when it was read, as the
                driver names it, or null
    measurement what was measured when it was read, a Measurement, or
                null: a response calibration is of one measurement, and
                corrects no other
    standard    what a response calibration measured, as the driver names
                it, or null: no analyzer is asked, so whoever saves the
                file says
    stimulus    the sweep the calibration was made at: sweep, start, stop,
                points, power_dbm, if_bandwidth_hz, sweep_time_s
    arrays      the error coefficient arrays by number, "01" first, each a
                list of [real, imaginary] pairs, one a point

What each array is depends on the type, and is the analyzer's to say.
"""

import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Self

from ee_instruments.network_analyzer import Measurement, StimulusState, Sweep

FORMAT = "ee-instruments network analyzer calibration"
# The version written.
VERSION = 2
# The version without `measurement` and `standard`.
VERSION_WITHOUT_MEASUREMENT = 1
VERSIONS = (VERSION_WITHOUT_MEASUREMENT, VERSION)


@dataclass(frozen=True, kw_only=True)
class SavedCalibration:
    """A calibration read from an analyzer."""

    identity: str
    when: datetime
    # As the analyzer's driver names them.
    type: str
    kit: str | None
    stimulus: StimulusState
    # The error coefficient arrays in the analyzer's order, a value a point.
    arrays: tuple[tuple[complex, ...], ...]
    # What was measured when it was read; None if the file does not say.
    measurement: Measurement | None = None
    # What a response calibration measured, as the driver names it.
    standard: str | None = None

    def json(self) -> str:
        """The file's text, an array a line."""
        header = {
            "format": FORMAT,
            "version": VERSION,
            "identity": self.identity,
            "date": self.when.isoformat(timespec="seconds"),
            "type": self.type,
            "kit": self.kit,
            "measurement": self.measurement,
            "standard": self.standard,
            "stimulus": {**asdict(self.stimulus), "sweep": str(self.stimulus.sweep)},
        }
        arrays = ",\n".join(
            f'  "{number:02d}": '
            + json.dumps([[value.real, value.imag] for value in array])
            for number, array in enumerate(self.arrays, start=1)
        )
        lines = [
            f" {json.dumps(key)}: {json.dumps(value)}," for key, value in header.items()
        ]
        return "\n".join(["{", *lines, ' "arrays": {', arrays, " }", "}"]) + "\n"

    @classmethod
    def parse(cls, text: str) -> Self:
        """A file's text as a calibration.  Raises ValueError for text
        that is not JSON, not this format or a version of it, a field missing or
        of the wrong type, a number not finite, or arrays not numbered
        from 01 without a gap."""
        try:
            file = json.loads(text)
        except json.JSONDecodeError as error:
            raise ValueError(f"not JSON: {error}") from error
        if not isinstance(file, dict) or file.get("format") != FORMAT:
            raise ValueError(f"not a file of the format {FORMAT!r}")
        version = file.get("version")
        if isinstance(version, bool) or version not in VERSIONS:
            raise ValueError(
                f"version {version!r}: not one of {', '.join(map(str, VERSIONS))}"
            )
        kit = _optional_string(file, "kit")
        measurement, standard = None, None
        if version != VERSION_WITHOUT_MEASUREMENT:
            for key in ("measurement", "standard"):
                if key not in file:
                    raise ValueError(f"{key} is missing")
            standard = _optional_string(file, "standard")
            name = _optional_string(file, "measurement")
            try:
                measurement = None if name is None else Measurement(name)
            except ValueError as error:
                raise ValueError(f"measurement: {error}") from error
        try:
            when = datetime.fromisoformat(_string(file, "date"))
        except ValueError as error:
            raise ValueError(f"date: {error}") from error
        return cls(
            identity=_string(file, "identity"),
            when=when,
            type=_string(file, "type"),
            kit=kit,
            stimulus=_stimulus(file.get("stimulus")),
            arrays=_arrays(file.get("arrays")),
            measurement=measurement,
            standard=standard,
        )


def _string(table: dict[str, Any], key: str) -> str:
    value = table.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{key} is not a string: {value!r}")
    return value


def _optional_string(table: dict[str, Any], key: str) -> str | None:
    value = table.get(key)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{key} is not a string or null: {value!r}")
    return value


def _number(value: object, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{where} is not a number: {value!r}")
    if not math.isfinite(value):
        raise ValueError(f"{where} is not finite: {value!r}")
    return float(value)


def _stimulus(table: object) -> StimulusState:
    if not isinstance(table, dict):
        raise ValueError("stimulus is not an object")
    try:
        sweep = Sweep(_string(table, "sweep"))
    except ValueError as error:
        raise ValueError(f"stimulus: {error}") from error
    points = table.get("points")
    if isinstance(points, bool) or not isinstance(points, int):
        raise ValueError(f"stimulus: points is not an integer: {points!r}")
    return StimulusState(
        sweep=sweep,
        points=points,
        **{
            key: _number(table.get(key), f"stimulus: {key}")
            for key in ("start", "stop", "power_dbm", "if_bandwidth_hz", "sweep_time_s")
        },
    )


def _arrays(table: object) -> tuple[tuple[complex, ...], ...]:
    if not isinstance(table, dict):
        raise ValueError("arrays is not an object")
    names = [f"{number:02d}" for number in range(1, len(table) + 1)]
    if sorted(table) != names:
        raise ValueError(f"arrays {sorted(table)}: not {names}")
    arrays = []
    for name in names:
        pairs = table[name]
        if not isinstance(pairs, list):
            raise ValueError(f"array {name} is not a list")
        values = []
        for index, pair in enumerate(pairs):
            where = f"array {name}, point {index}"
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError(f"{where} is not a pair: {pair!r}")
            values.append(complex(_number(pair[0], where), _number(pair[1], where)))
        arrays.append(tuple(values))
    return tuple(arrays)
