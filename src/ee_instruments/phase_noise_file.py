"""A phase noise measurement as a file: everything a run of
`phase_noise.measure()` produced, and what it was asked.

The file is JSON, an object of:

    format        FORMAT, which says what the file is
    version       VERSION
    revision      the revision of ee-instruments that wrote it
                  (`provenance.revision()`); a file without one is read
    label         what was measured, a line of the user's text, or null
    measured_noise  null if the analyzer's own noise is the specified; else
                  the measured displayed noise it is of: file (the DANL
                  file's name), date (when that was measured, ISO 8601),
                  sha256 (of the file's bytes, in hex)
    date          when it was measured, ISO 8601, to the second
    analyzer      identity (the model and options as the analyzer names
                  them), serial_number, firmware
    settings      what was asked: carrier_hz, min_offset_hz, max_offset_hz,
                  points_per_decade, carrier_offscreen_dB, attenuation_dB
                  (null if left to the measurement), cross_check
    carrier       the carrier as first found: frequency_hz, level_dBm
    attenuation_dB  as given or chosen
    decades       each decade of offsets, by rising offset: offset_hz (its
                  first), carrier (as found just before it),
                  resolution_bandwidth_hz, video_bandwidth_hz,
                  reference_level_dBm, detector (a
                  `spectrum_analyzer.Detector`), sweep_time_s (each as the
                  analyzer had it), flags (the decade's), traces (each sweep's as the
                  analyzer gave it, a line each: start_hz, stop_hz, unit,
                  amplitudes, evenly spaced from the one frequency to the
                  other)
    points        the result, by rising offset, a point a line: offset_hz,
                  noise_dBc_Hz (null where every trace point was a
                  spur's), resolution_bandwidth_hz, trace_points,
                  analyzer_dBc_Hz (the analyzer's own noise there), flags
    spurs         each discrete signal found, by rising offset: offset_hz,
                  level_dBc (against the carrier, not corrected as noise
                  is), resolution_bandwidth_hz
    cross_checks  the noise marker's readings, empty unless asked for:
                  offset_hz, resolution_bandwidth_hz, noise_dBc_Hz (the
                  measurement's figure), marker_dBc_Hz, difference_dB
    integrals     null unless asked for: low_hz, high_hz (the limits used),
                  noise_to_carrier_dB, phase_jitter_rad, time_jitter_s,
                  residual_fm_hz (of the noise and the spurs between the
                  limits), spurs (how many those are), and the four of the
                  noise without them: noise_to_carrier_without_spurs_dB,
                  phase_jitter_without_spurs_rad,
                  time_jitter_without_spurs_s, residual_fm_without_spurs_hz

A flag is one of `phase_noise.Flag`'s values; flags are listed in order.
Nothing in the file names a computer or an instrument's address.

A decade's points and the spurs are worked out from its sweeps' traces, their
mean in power where there are several, so the file has what
`phase_noise.reduce_run()` needs to work them out again.

`as_json()` writes a `phase_noise.Run` and `parse()` reads one back, the
same: a number is written so that it reads back exactly.  `difference_dB`
and the two time jitters follow from the others; `parse()` requires them and
works them out again.  It refuses a file that is not of this form: a key
missing or one too many, a value of another type, a number not finite, a
label `phase_noise.check_label()` refuses.

The file is ASCII: a label's other characters are written as JSON's
escapes, and read back as they were.
"""

from typing import Any

from ee_instruments import json_fields
from ee_instruments.phase_noise import (
    Carrier,
    CrossCheck,
    Decade,
    Flag,
    Integrals,
    MeasuredNoise,
    PhaseNoise,
    Point,
    Run,
    Settings,
    Spur,
)
from ee_instruments.spectrum_analyzer import AmplitudeUnit, Detector, Trace

FORMAT = "ee-instruments phase noise"
# The format's version.
VERSION = 1


def _carrier(carrier: Carrier) -> dict[str, float]:
    return {"frequency_hz": carrier.frequency_hz, "level_dBm": carrier.level_dBm}


def _flags(flags: frozenset[Flag]) -> list[str]:
    return sorted(flags)


def as_json(run: Run) -> str:
    """The file's text: a key a line; a point, a spur and a cross-check a
    line; a decade a line and each of its sweeps' traces a line after."""
    measurement, settings = run.measurement, run.settings
    carrier_hz = measurement.carrier.frequency_hz
    decades = [
        {
            "offset_hz": decade.offset_hz,
            "carrier": _carrier(decade.carrier),
            "resolution_bandwidth_hz": decade.resolution_bandwidth_hz,
            "video_bandwidth_hz": decade.video_bandwidth_hz,
            "reference_level_dBm": decade.reference_level_dBm,
            "detector": str(decade.detector),
            "sweep_time_s": decade.sweep_time_s,
            "flags": _flags(decade.flags),
        }
        for decade in measurement.decades
    ]
    # Each decade's sweeps' traces, to go a line each after its line.
    traces = [
        [
            {
                "start_hz": trace.start_hz,
                "stop_hz": trace.stop_hz,
                "unit": str(trace.unit),
                "amplitudes": list(trace.amplitudes),
            }
            for trace in decade.traces
        ]
        for decade in measurement.decades
    ]
    points = [
        {
            "offset_hz": point.offset_hz,
            "noise_dBc_Hz": point.noise_dBc_Hz,
            "resolution_bandwidth_hz": point.resolution_bandwidth_hz,
            "trace_points": point.trace_points,
            "analyzer_dBc_Hz": point.analyzer_dBc_Hz,
            "flags": _flags(point.flags),
        }
        for point in measurement.points
    ]
    spurs = [
        {
            "offset_hz": spur.offset_hz,
            "level_dBc": spur.level_dBc,
            "resolution_bandwidth_hz": spur.resolution_bandwidth_hz,
        }
        for spur in measurement.spurs
    ]
    cross_checks = [
        {
            "offset_hz": check.offset_hz,
            "resolution_bandwidth_hz": check.resolution_bandwidth_hz,
            "noise_dBc_Hz": check.noise_dBc_Hz,
            "marker_dBc_Hz": check.marker_dBc_Hz,
            "difference_dB": check.difference_dB,
        }
        for check in measurement.cross_checks
    ]
    integrals = run.integrals and {
        "low_hz": run.integrals.low_hz,
        "high_hz": run.integrals.high_hz,
        "noise_to_carrier_dB": run.integrals.noise_to_carrier_dB,
        "phase_jitter_rad": run.integrals.phase_jitter_rad,
        "time_jitter_s": run.integrals.time_jitter_s(carrier_hz),
        "residual_fm_hz": run.integrals.residual_fm_hz,
        "spurs": run.integrals.spurs,
        "noise_to_carrier_without_spurs_dB": (
            run.integrals.noise_to_carrier_without_spurs_dB
        ),
        "phase_jitter_without_spurs_rad": run.integrals.phase_jitter_without_spurs_rad,
        "time_jitter_without_spurs_s": run.integrals.time_jitter_without_spurs_s(
            carrier_hz
        ),
        "residual_fm_without_spurs_hz": run.integrals.residual_fm_without_spurs_hz,
    }
    header = {
        **json_fields.header(format=FORMAT, version=VERSION),
        "label": run.label,
        "measured_noise": run.measured_noise
        and {
            "file": run.measured_noise.file,
            "date": run.measured_noise.when.isoformat(timespec="seconds"),
            "sha256": run.measured_noise.sha256,
        },
        "date": run.when.isoformat(timespec="seconds"),
        "analyzer": {
            "identity": run.identity,
            "serial_number": run.serial_number,
            "firmware": run.firmware,
        },
        "settings": {
            "carrier_hz": settings.carrier_hz,
            "min_offset_hz": settings.min_offset_hz,
            "max_offset_hz": settings.max_offset_hz,
            "points_per_decade": settings.points_per_decade,
            "carrier_offscreen_dB": settings.carrier_offscreen_dB,
            "attenuation_dB": settings.attenuation_dB,
            "cross_check": settings.cross_check,
        },
        "carrier": _carrier(measurement.carrier),
        "attenuation_dB": measurement.attenuation_dB,
    }
    lines = [
        f" {json_fields.dumps(key)}: {json_fields.dumps(value)},"
        for key, value in header.items()
    ]
    swept = []
    for decade, sweeps in zip(decades, traces, strict=True):
        listed = ",\n".join(f"   {json_fields.dumps(trace)}" for trace in sweeps)
        swept.append(
            f'  {json_fields.dumps(decade)[:-1]}, "traces": [\n{listed}\n  ]}}'
        )
    lines.append(
        ' "decades": [\n' + ",\n".join(swept) + "\n ]," if swept else ' "decades": [],'
    )
    for key, rows in (
        ("points", points),
        ("spurs", spurs),
        ("cross_checks", cross_checks),
    ):
        listed = ",\n".join(f"  {json_fields.dumps(row)}" for row in rows)
        lines.append(
            f" {json_fields.dumps(key)}: [\n{listed}\n ]," if rows else f' "{key}": [],'
        )
    lines.append(f' "integrals": {json_fields.dumps(integrals)}')
    return "\n".join(["{", *lines, "}"]) + "\n"


def _parse_flags(table: dict[str, Any], where: str) -> frozenset[Flag]:
    try:
        return frozenset(
            Flag(name) for name in json_fields.rows(table["flags"], f"{where}: flags")
        )
    except ValueError as error:
        raise ValueError(f"{where}: flags: {error}") from error


def _parse_carrier(value: object, where: str) -> Carrier:
    table = json_fields.table(value, where, ("frequency_hz", "level_dBm"))
    return Carrier(
        frequency_hz=json_fields.number(table, "frequency_hz", where),
        level_dBm=json_fields.number(table, "level_dBm", where),
    )


def _parse_settings(value: object) -> Settings:
    where = "settings"
    table = json_fields.table(
        value,
        where,
        (
            "carrier_hz",
            "min_offset_hz",
            "max_offset_hz",
            "points_per_decade",
            "carrier_offscreen_dB",
            "attenuation_dB",
            "cross_check",
        ),
    )
    if not isinstance(table["cross_check"], bool):
        raise ValueError(f"{where}: cross_check is not true or false")
    return Settings(
        carrier_hz=json_fields.number(table, "carrier_hz", where),
        min_offset_hz=json_fields.number(table, "min_offset_hz", where),
        max_offset_hz=json_fields.number(table, "max_offset_hz", where),
        points_per_decade=json_fields.whole(table, "points_per_decade", where),
        carrier_offscreen_dB=json_fields.number(table, "carrier_offscreen_dB", where),
        attenuation_dB=(
            None
            if table["attenuation_dB"] is None
            else json_fields.whole(table, "attenuation_dB", where)
        ),
        cross_check=table["cross_check"],
    )


def _parse_trace(value: object, where: str) -> Trace:
    table = json_fields.table(
        value, where, ("start_hz", "stop_hz", "unit", "amplitudes")
    )
    try:
        unit = AmplitudeUnit(json_fields.string(table, "unit", where))
    except ValueError as error:
        raise ValueError(f"{where}: unit: {error}") from error
    amplitudes = json_fields.rows(table["amplitudes"], f"{where}: amplitudes")
    return Trace(
        start_hz=json_fields.number(table, "start_hz", where),
        stop_hz=json_fields.number(table, "stop_hz", where),
        amplitudes=tuple(
            json_fields.finite(amplitude, f"{where}: amplitude {at}")
            for at, amplitude in enumerate(amplitudes, start=1)
        ),
        unit=unit,
    )


def _parse_decade(value: object, where: str) -> Decade:
    table = json_fields.table(
        value,
        where,
        (
            "offset_hz",
            "carrier",
            "resolution_bandwidth_hz",
            "video_bandwidth_hz",
            "reference_level_dBm",
            "detector",
            "sweep_time_s",
            "flags",
            "traces",
        ),
    )
    try:
        detector = Detector(json_fields.string(table, "detector", where))
    except ValueError as error:
        raise ValueError(f"{where}: detector: {error}") from error
    return Decade(
        offset_hz=json_fields.number(table, "offset_hz", where),
        carrier=_parse_carrier(table["carrier"], f"{where} carrier"),
        resolution_bandwidth_hz=json_fields.number(
            table, "resolution_bandwidth_hz", where
        ),
        video_bandwidth_hz=json_fields.number(table, "video_bandwidth_hz", where),
        reference_level_dBm=json_fields.number(table, "reference_level_dBm", where),
        detector=detector,
        sweep_time_s=json_fields.number(table, "sweep_time_s", where),
        flags=_parse_flags(table, where),
        traces=tuple(
            _parse_trace(row, f"{where} trace {at}")
            for at, row in enumerate(
                json_fields.rows(table["traces"], f"{where}: traces"), 1
            )
        ),
    )


def _parse_point(value: object, where: str) -> Point:
    table = json_fields.table(
        value,
        where,
        (
            "offset_hz",
            "noise_dBc_Hz",
            "resolution_bandwidth_hz",
            "trace_points",
            "analyzer_dBc_Hz",
            "flags",
        ),
    )
    return Point(
        offset_hz=json_fields.number(table, "offset_hz", where),
        noise_dBc_Hz=(
            None
            if table["noise_dBc_Hz"] is None
            else json_fields.number(table, "noise_dBc_Hz", where)
        ),
        resolution_bandwidth_hz=json_fields.number(
            table, "resolution_bandwidth_hz", where
        ),
        trace_points=json_fields.whole(table, "trace_points", where),
        analyzer_dBc_Hz=json_fields.number(table, "analyzer_dBc_Hz", where),
        flags=_parse_flags(table, where),
    )


def _parse_spur(value: object, where: str) -> Spur:
    table = json_fields.table(
        value, where, ("offset_hz", "level_dBc", "resolution_bandwidth_hz")
    )
    return Spur(
        offset_hz=json_fields.number(table, "offset_hz", where),
        level_dBc=json_fields.number(table, "level_dBc", where),
        resolution_bandwidth_hz=json_fields.number(
            table, "resolution_bandwidth_hz", where
        ),
    )


def _parse_cross_check(value: object, where: str) -> CrossCheck:
    table = json_fields.table(
        value,
        where,
        (
            "offset_hz",
            "resolution_bandwidth_hz",
            "noise_dBc_Hz",
            "marker_dBc_Hz",
            "difference_dB",
        ),
    )
    json_fields.number(table, "difference_dB", where)
    return CrossCheck(
        offset_hz=json_fields.number(table, "offset_hz", where),
        resolution_bandwidth_hz=json_fields.number(
            table, "resolution_bandwidth_hz", where
        ),
        noise_dBc_Hz=json_fields.number(table, "noise_dBc_Hz", where),
        marker_dBc_Hz=json_fields.number(table, "marker_dBc_Hz", where),
    )


def _parse_measured_noise(value: object) -> MeasuredNoise | None:
    if value is None:
        return None
    where = "measured_noise"
    table = json_fields.table(value, where, ("file", "date", "sha256"))
    file = json_fields.string(table, "file", where)
    when = json_fields.timestamp(table, "date", where)
    sha256 = json_fields.string(table, "sha256", where)
    try:
        return MeasuredNoise(file=file, when=when, sha256=sha256)
    except ValueError as error:
        raise ValueError(f"{where}: sha256: {error}") from error


def _parse_integrals(value: object) -> Integrals | None:
    if value is None:
        return None
    where = "integrals"
    table = json_fields.table(
        value,
        where,
        (
            "low_hz",
            "high_hz",
            "noise_to_carrier_dB",
            "phase_jitter_rad",
            "time_jitter_s",
            "residual_fm_hz",
            "spurs",
            "noise_to_carrier_without_spurs_dB",
            "phase_jitter_without_spurs_rad",
            "time_jitter_without_spurs_s",
            "residual_fm_without_spurs_hz",
        ),
    )
    json_fields.number(table, "time_jitter_s", where)
    json_fields.number(table, "time_jitter_without_spurs_s", where)
    return Integrals(
        low_hz=json_fields.number(table, "low_hz", where),
        high_hz=json_fields.number(table, "high_hz", where),
        noise_to_carrier_dB=json_fields.number(table, "noise_to_carrier_dB", where),
        phase_jitter_rad=json_fields.number(table, "phase_jitter_rad", where),
        residual_fm_hz=json_fields.number(table, "residual_fm_hz", where),
        spurs=json_fields.whole(table, "spurs", where),
        noise_to_carrier_without_spurs_dB=json_fields.number(
            table, "noise_to_carrier_without_spurs_dB", where
        ),
        phase_jitter_without_spurs_rad=json_fields.number(
            table, "phase_jitter_without_spurs_rad", where
        ),
        residual_fm_without_spurs_hz=json_fields.number(
            table, "residual_fm_without_spurs_hz", where
        ),
    )


def parse(text: str) -> Run:
    """A file's text as a run.  Raises ValueError for text that is not
    JSON, not this format or not a version of it, a key missing or not
    of the form, a value of the wrong type, a number not finite, a flag
    that is none or a label that is not a line of text."""
    file = json_fields.table(
        json_fields.document(text, format=FORMAT, version=VERSION),
        "the file",
        (
            "label",
            "measured_noise",
            "format",
            "version",
            "date",
            "analyzer",
            "settings",
            "carrier",
            "attenuation_dB",
            "decades",
            "points",
            "spurs",
            "cross_checks",
            "integrals",
        ),
    )
    when = json_fields.timestamp(file, "date")
    label = None
    if file["label"] is not None:
        label = json_fields.string(file, "label")
    analyzer = json_fields.table(
        file["analyzer"], "analyzer", ("identity", "serial_number", "firmware")
    )
    measurement = PhaseNoise(
        carrier=_parse_carrier(file["carrier"], "carrier"),
        attenuation_dB=json_fields.whole(file, "attenuation_dB"),
        points=tuple(
            _parse_point(row, f"point {at}")
            for at, row in enumerate(
                json_fields.rows(file["points"], "points"), start=1
            )
        ),
        cross_checks=tuple(
            _parse_cross_check(row, f"cross-check {at}")
            for at, row in enumerate(
                json_fields.rows(file["cross_checks"], "cross_checks"), 1
            )
        ),
        decades=tuple(
            _parse_decade(row, f"decade {at}")
            for at, row in enumerate(
                json_fields.rows(file["decades"], "decades"), start=1
            )
        ),
        spurs=tuple(
            _parse_spur(row, f"spur {at}")
            for at, row in enumerate(json_fields.rows(file["spurs"], "spurs"), start=1)
        ),
    )
    return Run(
        when=when,
        identity=json_fields.string(analyzer, "identity", "analyzer"),
        serial_number=json_fields.string(analyzer, "serial_number", "analyzer"),
        firmware=json_fields.string(analyzer, "firmware", "analyzer"),
        settings=_parse_settings(file["settings"]),
        measurement=measurement,
        integrals=_parse_integrals(file["integrals"]),
        label=label,
        measured_noise=_parse_measured_noise(file["measured_noise"]),
    )
