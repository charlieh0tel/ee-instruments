"""A spectrum analyzer's displayed average noise level, as `danl.measure()`
measured it, as a file.

The file is JSON, an object of:

    format      FORMAT, which says what the file is
    version     VERSION
    revision    the revision of ee-instruments that wrote it
                (`provenance.revision()`); a file without one is read
    date        when it was measured, ISO 8601, UTC, to the second
    analyzer    identity (the model and options as the analyzer names
                them), serial_number, firmware
    settings    what was asked: start_hz, stop_hz, points_per_decade,
                resolution_bandwidths_hz (a list, by rising bandwidth),
                reference_levels_dBm (a list, by rising level),
                attenuation_dB
    points      by rising frequency, a point a line: frequency_hz (the
                grid's, clear of the frequency reference's harmonics),
                noise_dBm_Hz (a list for each of
                resolution_bandwidths_hz in its order, of the noise
                marker's reading less the attenuation, dBm in 1 Hz with
                none, at each of reference_levels_dBm in its order),
                measured_hz (lists of the same form, where the analyzer
                was tuned for each: frequency_hz, or off it for one read
                again off a line),
                bounded (lists of the same form, whether each is a bound,
                the noise at or below it: a trace point the marker
                averaged was pinned at the display's bottom edge, or
                their mean by it, clipped), residual (lists of the same form, whether a
                discrete line stood among those, read again off it too):
                a table of frequency by
                resolution bandwidth by reference level

`as_json()` writes a `danl.Danl` and `parse()` reads one back, the same.
It refuses a file that is not of this form: a key missing or one too
many, a value of another type, a number not finite, or what `danl.Danl`
refuses.
"""

from collections.abc import Callable
from typing import Any, TypeVar

from ee_instruments import json_fields
from ee_instruments.danl import Danl, Point, Settings

FORMAT = "ee-instruments displayed average noise level"
# The format's version.
VERSION = 1
# The keys of the file, of its settings and of a point.
KEYS = ("format", "version", "date", "analyzer", "settings", "points")
ANALYZER_KEYS = ("identity", "serial_number", "firmware")
SETTINGS_KEYS = (
    "start_hz",
    "stop_hz",
    "points_per_decade",
    "resolution_bandwidths_hz",
    "reference_levels_dBm",
    "attenuation_dB",
)
POINT_KEYS = ("frequency_hz", "noise_dBm_Hz", "measured_hz", "bounded", "residual")
# A row of a point's table, as read.
T = TypeVar("T")


def as_json(measured: Danl) -> str:
    """The file's text: a key a line, and a point a line."""
    settings = measured.settings
    header = {
        **json_fields.header(format=FORMAT, version=VERSION),
        "date": measured.when.isoformat(timespec="seconds"),
        "analyzer": {
            "identity": measured.identity,
            "serial_number": measured.serial_number,
            "firmware": measured.firmware,
        },
        "settings": {
            "start_hz": settings.start_hz,
            "stop_hz": settings.stop_hz,
            "points_per_decade": settings.points_per_decade,
            "resolution_bandwidths_hz": list(settings.resolution_bandwidths_hz),
            "reference_levels_dBm": list(settings.reference_levels_dBm),
            "attenuation_dB": settings.attenuation_dB,
        },
    }
    lines = [
        f" {json_fields.dumps(key)}: {json_fields.dumps(value)},"
        for key, value in header.items()
    ]
    points = ",\n".join(
        "  "
        + json_fields.dumps(
            {
                "frequency_hz": point.frequency_hz,
                "noise_dBm_Hz": [list(row) for row in point.noise_dBm_Hz],
                "measured_hz": [list(row) for row in point.measured_hz],
                "bounded": [list(row) for row in point.bounded],
                "residual": [list(row) for row in point.residual],
            }
        )
        for point in measured.points
    )
    return "\n".join(["{", *lines, ' "points": [', points, " ]", "}"]) + "\n"


def _numbers(value: object, name: str) -> tuple[float, ...]:
    """A list of finite numbers."""
    return tuple(
        json_fields.finite(number, f"{name} {at}")
        for at, number in enumerate(json_fields.rows(value, name), start=1)
    )


def _truths(value: object, name: str) -> tuple[bool, ...]:
    """A list of booleans."""
    return tuple(
        json_fields.truth(truth, f"{name} {at}")
        for at, truth in enumerate(json_fields.rows(value, name), start=1)
    )


def _rows(
    table: dict[str, Any], key: str, where: str, parse: Callable[[object, str], T]
) -> tuple[T, ...]:
    """`table[key]`, a list of lists, each as `parse` reads it."""
    name = f"{where}: {key}"
    return tuple(
        parse(row, f"{name} {at}")
        for at, row in enumerate(json_fields.rows(table.get(key), name), start=1)
    )


def _parse_settings(value: object) -> Settings:
    where = "settings"
    table = json_fields.table(value, where, SETTINGS_KEYS)
    return Settings(
        start_hz=json_fields.number(table, "start_hz", where),
        stop_hz=json_fields.number(table, "stop_hz", where),
        points_per_decade=json_fields.whole(table, "points_per_decade", where),
        resolution_bandwidths_hz=_numbers(
            table.get("resolution_bandwidths_hz"), f"{where}: resolution_bandwidths_hz"
        ),
        reference_levels_dBm=_numbers(
            table.get("reference_levels_dBm"), f"{where}: reference_levels_dBm"
        ),
        attenuation_dB=json_fields.whole(table, "attenuation_dB", where),
    )


def _parse_point(value: object, where: str) -> Point:
    table = json_fields.table(value, where, POINT_KEYS)
    return Point(
        frequency_hz=json_fields.number(table, "frequency_hz", where),
        noise_dBm_Hz=_rows(table, "noise_dBm_Hz", where, _numbers),
        measured_hz=_rows(table, "measured_hz", where, _numbers),
        bounded=_rows(table, "bounded", where, _truths),
        residual=_rows(table, "residual", where, _truths),
    )


def parse(text: str) -> Danl:
    """A file's text as a measurement.  Raises ValueError for text that is
    not JSON, not this format or not its version, a key missing or not of
    the form, a value of the wrong type, a number not finite, or what
    `danl.Danl` refuses."""
    file = json_fields.table(
        json_fields.document(text, format=FORMAT, version=VERSION), "the file", KEYS
    )
    when = json_fields.timestamp(file, "date")
    analyzer = json_fields.table(file["analyzer"], "analyzer", ANALYZER_KEYS)
    return Danl(
        when=when,
        identity=json_fields.string(analyzer, "identity", "analyzer"),
        serial_number=json_fields.string(analyzer, "serial_number", "analyzer"),
        firmware=json_fields.string(analyzer, "firmware", "analyzer"),
        settings=_parse_settings(file["settings"]),
        points=tuple(
            _parse_point(row, f"point {at}")
            for at, row in enumerate(json_fields.rows(file["points"], "points"), 1)
        ),
    )
