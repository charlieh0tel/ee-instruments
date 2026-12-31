"""A spectrum analyzer's own noise floor under a run of `phase_noise`, as
`noise_floor.measure()` measured it, as a file.

The file is JSON, an object of:

    format      FORMAT, which says what the file is
    version     VERSION
    revision    the revision of ee-instruments that wrote it
                (`provenance.revision()`); a file without one is read
    date        when it was measured, ISO 8601, UTC, to the second
    analyzer    identity (the model and options as the analyzer names
                them), serial_number, firmware
    run         the run it is of: file (its file's name), date (when it
                was measured, as its file has it), sha256 (of the file's
                bytes, in hex, which says which run it is)
    points      by rising offset, a point a line: offset_hz and
                resolution_bandwidth_hz (the run's point's, which together
                say which it is), floor_dBc_Hz (against the carrier the run's
                decade was against, in 1 Hz), bounded (whether it is a
                bound, the floor at or below it: a trace point it
                averages pinned at the display's bottom edge, or their
                mean by it, clipped)

`as_json()` writes a `noise_floor.Floor` and `parse()` reads one back, the
same.  It refuses a file that is not of this form: a key missing or one
too many, a value of another type, a number not finite, or what
`noise_floor.Floor` refuses.
"""

from ee_instruments import json_fields
from ee_instruments.noise_floor import Floor, Point

FORMAT = "ee-instruments analyzer noise floor"
# The format's version.
VERSION = 1
# The keys of the file, of its analyzer, of its run and of a point.
KEYS = ("format", "version", "date", "analyzer", "run", "points")
ANALYZER_KEYS = ("identity", "serial_number", "firmware")
RUN_KEYS = ("file", "date", "sha256")
POINT_KEYS = ("offset_hz", "resolution_bandwidth_hz", "floor_dBc_Hz", "bounded")


def as_json(floor: Floor) -> str:
    """The file's text: a key a line, and a point a line."""
    header = {
        **json_fields.header(format=FORMAT, version=VERSION),
        "date": floor.when.isoformat(timespec="seconds"),
        "analyzer": {
            "identity": floor.identity,
            "serial_number": floor.serial_number,
            "firmware": floor.firmware,
        },
        "run": {
            "file": floor.run_file,
            "date": floor.run_when.isoformat(timespec="seconds"),
            "sha256": floor.run_sha256,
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
                "offset_hz": point.offset_hz,
                "resolution_bandwidth_hz": point.resolution_bandwidth_hz,
                "floor_dBc_Hz": point.floor_dBc_Hz,
                "bounded": point.bounded,
            }
        )
        for point in floor.points
    )
    return "\n".join(["{", *lines, ' "points": [', points, " ]", "}"]) + "\n"


def _parse_point(value: object, where: str) -> Point:
    table = json_fields.table(value, where, POINT_KEYS)
    return Point(
        offset_hz=json_fields.number(table, "offset_hz", where),
        resolution_bandwidth_hz=json_fields.number(
            table, "resolution_bandwidth_hz", where
        ),
        floor_dBc_Hz=json_fields.number(table, "floor_dBc_Hz", where),
        bounded=json_fields.truth(table.get("bounded"), f"{where}: bounded"),
    )


def parse(text: str) -> Floor:
    """A file's text as a measurement.  Raises ValueError for text that is
    not JSON, not this format or not its version, a key missing or not of
    the form, a value of the wrong type, a number not finite, or what
    `noise_floor.Floor` refuses."""
    file = json_fields.table(
        json_fields.document(text, format=FORMAT, version=VERSION), "the file", KEYS
    )
    analyzer = json_fields.table(file["analyzer"], "analyzer", ANALYZER_KEYS)
    run = json_fields.table(file["run"], "run", RUN_KEYS)
    return Floor(
        when=json_fields.timestamp(file, "date"),
        identity=json_fields.string(analyzer, "identity", "analyzer"),
        serial_number=json_fields.string(analyzer, "serial_number", "analyzer"),
        firmware=json_fields.string(analyzer, "firmware", "analyzer"),
        run_file=json_fields.string(run, "file", "run"),
        run_when=json_fields.timestamp(run, "date", "run"),
        run_sha256=json_fields.string(run, "sha256", "run"),
        points=tuple(
            _parse_point(row, f"point {at}")
            for at, row in enumerate(json_fields.rows(file["points"], "points"), 1)
        ),
    )
