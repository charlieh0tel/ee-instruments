"""A power sensor's cal factors as a power meter's memory holds them, and as
a file.

The file is JSON, an object of:

    format      FORMAT, which says what the file is
    version     VERSION
    revision    the revision of ee-instruments that wrote it
                (`provenance.revision()`); a file without one is read
    model       the meter's model and firmware revision, by its identity;
    firmware    not its serial number
    date        when the table was read, ISO 8601
    name        the table's name in the meter
    reference_cal_factor_percent
                the cal factor at POWER REF
    points      [frequency in Hz, cal factor in %] pairs, by frequency

`from_sensor()` makes a table of a sensor file's label (rf_sensors/).
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Self

from ee_instruments import json_fields
from ee_instruments.rf_sensor import SensorInfo

FORMAT = "ee-instruments power meter table"
# The version written and read.
VERSION = 1


@dataclass(frozen=True, kw_only=True)
class CorrectionTable:
    """A sensor calibration table."""

    name: str
    # The cal factor at POWER REF, 50 MHz, which a calibration uses.
    reference_cal_factor_percent: float
    # (frequency in Hz, cal factor in %), by frequency.
    points: tuple[tuple[float, float], ...]


@dataclass(frozen=True, kw_only=True)
class SavedTable:
    """A table read from a meter."""

    table: CorrectionTable
    model: str
    firmware: str
    when: datetime

    def json(self) -> str:
        """The file's text, a point a line.  Raises ValueError for a number
        that is not finite, which `parse()` refuses."""
        header = {
            **json_fields.header(format=FORMAT, version=VERSION),
            "model": self.model,
            "firmware": self.firmware,
            "date": self.when.isoformat(timespec="seconds"),
            "name": self.table.name,
            "reference_cal_factor_percent": self.table.reference_cal_factor_percent,
        }
        lines = [
            f" {json_fields.dumps(key)}: {json_fields.dumps(value)},"
            for key, value in header.items()
        ]
        points = ",\n".join(f"  {json_fields.dumps(p)}" for p in self.table.points)
        return "\n".join(["{", *lines, ' "points": [', points, " ]", "}"]) + "\n"

    @classmethod
    def parse(cls, text: str) -> Self:
        """A file's text.  Raises ValueError for text that is not JSON, not
        this format or not its version, or a field missing or of the wrong
        type."""
        file = json_fields.document(text, format=FORMAT, version=VERSION)
        points = []
        for index, pair in enumerate(json_fields.rows(file.get("points"), "points")):
            where = f"point {index}"
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError(f"{where} is not a pair: {pair!r}")
            points.append(
                (json_fields.finite(pair[0], where), json_fields.finite(pair[1], where))
            )
        return cls(
            table=CorrectionTable(
                name=json_fields.string(file, "name"),
                reference_cal_factor_percent=json_fields.number(
                    file, "reference_cal_factor_percent"
                ),
                points=tuple(points),
            ),
            model=json_fields.string(file, "model"),
            firmware=json_fields.string(file, "firmware"),
            when=json_fields.timestamp(file, "date"),
        )


def from_sensor(sensor: SensorInfo, *, name: str) -> CorrectionTable:
    """The label's REF CF and points as a table called `name`.  Raises
    ValueError for a sensor whose REF CF is not known.  Frequencies are
    rounded to 1 Hz: the file has them in MHz."""
    if sensor.ref_cf_percent is None:
        raise ValueError(f"{sensor.model} {sensor.serial}: its REF CF is not known")
    return CorrectionTable(
        name=name,
        reference_cal_factor_percent=float(sensor.ref_cf_percent),
        points=tuple(
            (float(round(point.hz)), point.cf_percent)
            for point in sorted(sensor.cal_points)
        ),
    )
