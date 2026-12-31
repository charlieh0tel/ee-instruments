"""A network analyzer's calibration as a file: its error coefficients and
what they were made with.

The file is JSON, an object of:

    format      FORMAT, which says what the file is
    version     VERSION
    revision    the revision of ee-instruments that wrote it
                (`provenance.revision()`); a file without one is read
    identity    the analyzer's answer to its identity query, its serial
                number put in if it is asked for apart
    date        when it was read, ISO 8601
    type        the calibration's type, as the analyzer's driver names it
    kit         the calibration kit selected when it was read, as the
                driver names it, or null
    measurement what was measured when it was read, a Measurement: a
                response calibration is of one measurement, and corrects no
                other
    standard    what a response calibration measured, as the driver names
                it, or null: no analyzer is asked, so whoever saves the
                file says
    fixture     the ID of the fixture it was made with, as "0001", or
                null: whoever saves the file says
    stimulus    the sweep the calibration was made at: sweep, start, stop,
                points, power_dbm, if_bandwidth_hz, sweep_time_s
    arrays      the error coefficient arrays by number, "01" first, each a
                list of [real, imaginary] pairs, one a point

What each array is depends on the type, and is the analyzer's to say.
"""

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Self

from ee_instruments import json_fields
from ee_instruments.network_analyzer import Measurement, StimulusState, Sweep

FORMAT = "ee-instruments network analyzer calibration"
# The version written and read.
VERSION = 3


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
    # What was measured when it was read.
    measurement: Measurement
    # What a response calibration measured, as the driver names it.
    standard: str | None = None
    # The ID of the fixture it was made with.
    fixture: str | None = None

    def json(self) -> str:
        """The file's text, an array a line.  Raises ValueError for a
        number that is not finite, which `parse()` refuses."""
        header = {
            **json_fields.header(format=FORMAT, version=VERSION),
            "identity": self.identity,
            "date": self.when.isoformat(timespec="seconds"),
            "type": self.type,
            "kit": self.kit,
            "measurement": self.measurement,
            "standard": self.standard,
            "fixture": self.fixture,
            "stimulus": {**asdict(self.stimulus), "sweep": str(self.stimulus.sweep)},
        }
        arrays = ",\n".join(
            f'  "{number:02d}": '
            + json_fields.dumps([[value.real, value.imag] for value in array])
            for number, array in enumerate(self.arrays, start=1)
        )
        lines = [
            f" {json_fields.dumps(key)}: {json_fields.dumps(value)},"
            for key, value in header.items()
        ]
        return "\n".join(["{", *lines, ' "arrays": {', arrays, " }", "}"]) + "\n"

    @classmethod
    def parse(cls, text: str) -> Self:
        """A file's text as a calibration.  Raises ValueError for text
        that is not JSON, not this format or not its version, a field missing or
        of the wrong type, a number not finite, or arrays not numbered
        from 01 without a gap."""
        file = json_fields.document(text, format=FORMAT, version=VERSION)
        kit = json_fields.optional_string(file, "kit")
        if "standard" not in file:
            raise ValueError("standard is missing")
        standard = json_fields.optional_string(file, "standard")
        if "fixture" not in file:
            raise ValueError("fixture is missing")
        fixture = json_fields.optional_string(file, "fixture")
        name = json_fields.string(file, "measurement")
        try:
            measurement = Measurement(name)
        except ValueError as error:
            raise ValueError(f"measurement: {error}") from error
        when = json_fields.timestamp(file, "date")
        return cls(
            identity=json_fields.string(file, "identity"),
            when=when,
            type=json_fields.string(file, "type"),
            kit=kit,
            stimulus=_stimulus(file.get("stimulus")),
            arrays=_arrays(file.get("arrays")),
            measurement=measurement,
            standard=standard,
            fixture=fixture,
        )


def _stimulus(value: object) -> StimulusState:
    table = json_fields.table(value, "stimulus")
    name = json_fields.string(table, "sweep", "stimulus")
    try:
        sweep = Sweep(name)
    except ValueError as error:
        raise ValueError(f"stimulus: {error}") from error
    points = json_fields.whole(table, "points", "stimulus")
    return StimulusState(
        sweep=sweep,
        points=points,
        **{
            key: json_fields.number(table, key, "stimulus")
            for key in ("start", "stop", "power_dbm", "if_bandwidth_hz", "sweep_time_s")
        },
    )


def _arrays(value: object) -> tuple[tuple[complex, ...], ...]:
    table = json_fields.table(value, "arrays")
    names = [f"{number:02d}" for number in range(1, len(table) + 1)]
    if sorted(table) != names:
        raise ValueError(f"arrays {sorted(table)}: not {names}")
    arrays = []
    for name in names:
        pairs = json_fields.rows(table[name], f"array {name}")
        values = []
        for index, pair in enumerate(pairs):
            where = f"array {name}, point {index}"
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError(f"{where} is not a pair: {pair!r}")
            values.append(
                complex(
                    json_fields.finite(pair[0], where),
                    json_fields.finite(pair[1], where),
                )
            )
        arrays.append(tuple(values))
    return tuple(arrays)
