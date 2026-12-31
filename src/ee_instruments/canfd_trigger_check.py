"""Check that the CAN FD eye test's trigger catches the BRS bit, and only it.

segments: capture N segments in segmented memory with the mask test off,
save them, and classify each one offline.
  --trigger glitch  the eye test's BRS window (as canfd_eye_test sets it):
                    is every trigger a real BRS?
  --trigger sof     CAN start of frame, any frame: the BRS width of every
                    frame, whether or not it falls in the window.
analyze: re-run the classification on a saved .npz. A capture's metadata
         is JSON text; nothing in a file is unpickled. With no wrong
         trigger it prints the 95 % upper bound on their fraction, over
         every segment: with ambiguous ones, the bound if each is wrong
         and the bound if none is.
suggest: from sof captures, propose a BRS window (--window LO-HI) that clears
         the other recessive pulses, optionally at another --level.  A
         window canfd_eye_test would refuse (canfd.window_conflict, at the
         captures' sample points) is not proposed.

Over USB the scope wedges until power-cycled if a query times out or a
running eye test is turned off over SCPI. segments refuses to start while the
mask test is on, waits for the capture by polling status queries that answer
at once (`KeysightMSO`.acquire_single), and fetches waveform data only once the
capture is complete. A setting the scope refuses stops the run; none is read
back. However the capture ends (Ctrl-C too, taken between queries), the
acquisition is ended and the scope leaves segmented memory, unless a query
went unanswered: then nothing more is sent.

The capture's span and the pulse widths the classification looks for follow
the bit rates. A data rate under twice the nominal one is refused, and a
record with fewer than 10 samples in a data-phase bit is not classified.

    canfd_trigger_check.py segments 1M 2M --trigger glitch -o runs
    canfd_trigger_check.py analyze runs/trig-glitch-....npz
    canfd_trigger_check.py suggest runs/trig-sof-....npz --level 1.2
"""

import argparse
import contextlib
import csv
import io
import json
import math
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import numpy as np

from ee_instruments import cli, csv_comments
from ee_instruments.canfd import (
    GLITCH_LEVEL,
    IMPEDANCES,
    POLARITIES,
    Window,
    add_input_arguments,
    brs_window,
    crc_delimiter,
    dominant_sign,
    interrupt_flag,
    parse_rate,
    parse_window,
    window_conflict,
)
from ee_instruments.keysight_mso import (
    CONFIG_SECTION,
    CanFdBus,
    CanTrigger,
    GlitchTrigger,
    KeysightMSO,
    Polarity,
    Preamble,
    Timebase,
)
from ee_instruments.sampled import FloatArray
from ee_instruments.units import NS_PER_S, SI_EPILOG, US_PER_S, arguments, si_number

HYSTERESIS = 0.05  # volts each side of the threshold, for pulses()
# suggest: highest trigger level as a fraction of the weakest dominant level,
# and the levels --auto tries, lowest first. On the wavegen, 68 % (1.4 V on
# 2.05 V) caught every frame; 78 % (0.7 V on 0.9 V) missed half.
LEVEL_FRACTION = 0.7
AUTO_LEVELS = (
    0.7,
    0.85,
    1.0,
    1.1,
    1.2,
    1.3,
    1.4,
    1.5,
)

# What a capture shows around the trigger, in bit times.  Glitch: nominal
# bits before, back to the idle before a base frame's SOF, and data-phase
# bits after.  SOF: nominal bits before, the idle, and after, through ESI.
GLITCH_BEFORE_BITS = 34
GLITCH_AFTER_BITS = 12
SOF_BEFORE_BITS = 12
SOF_AFTER_BITS = 40
# A frame's SOF is looked for from this many nominal bits before the SOF
# trigger.
SOF_SEARCH_BITS = 2
# A pulse of one bit is within this fraction of the bit time of it; the
# glitch trigger is within it, of a data-phase bit, of the pulse's end.
BIT_TOLERANCE = 0.2
# A BRS pulse is at most this fraction of a data-phase bit outside the
# window, and ends within END_TOLERANCE of one of the trigger's pulse.
WINDOW_SLACK = 0.1
END_TOLERANCE = 0.04
# Data-phase bits after the trigger in which a data-rate bit is looked for,
# and after BRS in which dominant levels are measured.
DATA_BITS_AFTER = 10
LEVEL_BITS_AFTER = 12
# analyze's bound on the fraction of wrong triggers: its confidence, and
# the halvings that find it, to well under the two decimals printed.
BOUND_CONFIDENCE = 0.95
BOUND_BISECTIONS = 50
# suggest lists the other recessive pulses between these fractions of a
# nominal bit, in bins of NEAR_BIN of one.
NEAR_BITS = (0.6, 1.2)
NEAR_BIN = 1 / 40
# Lowest data rate, as a multiple of the nominal one, whose bits are told
# from nominal bits by their width.
MIN_RATE_RATIO = 2
# Fewest samples in a data-phase bit that time its edges.
MIN_SAMPLES_PER_BIT = 10

# (level, start, end): level 1 dominant, 0 recessive; times in s.
Pulse = tuple[int, float, float]
# A decoded frame header: _decode_header() lists the keys.
Header = dict[str, Any]
# (nominal bit/s, data bit/s, nominal sample point, data sample point), the
# sample points as fractions.
Timing = tuple[float, float, float, float]


def _check_rates(nominal: float, data: float) -> None:
    """Raises ValueError for bit rates the classification cannot handle: a
    data-rate bit is told from a nominal one by its width."""
    if data < MIN_RATE_RATIO * nominal:
        raise ValueError(
            f"data rate {data:g} bit/s is under {MIN_RATE_RATIO} times the "
            f"nominal {nominal:g} bit/s: its bits cannot be told from nominal "
            "ones by their width"
        )


def _check_sampling(sample_s: float, data: float) -> None:
    """Raises ValueError for a record sampled too coarsely to time a
    data-phase bit's edges."""
    samples = 1 / (data * sample_s)
    if samples < MIN_SAMPLES_PER_BIT:
        raise ValueError(
            f"{samples:.1f} samples in a data-phase bit, under "
            f"{MIN_SAMPLES_PER_BIT}: too few to time its edges"
        )


def _trigger_setup(
    args: argparse.Namespace, sign: int, window: Window
) -> GlitchTrigger | CanFdBus:
    """What a capture triggers on: the glitch trigger on the BRS window,
    (shortest, longest) pulse in s, or the bus whose start of frame the
    decoder triggers on.  Raises ValueError for one the scope does not
    take."""
    if args.trigger == "glitch":
        brs_min, brs_max = window
        return GlitchTrigger(
            channel=args.channel,
            level_v=sign * args.level,
            polarity=Polarity.POSITIVE if sign < 0 else Polarity.NEGATIVE,
            min_s=brs_min,
            max_s=brs_max,
        )
    return CanFdBus(
        nominal_bps=args.nominal,
        data_bps=args.data,
        sample_point_pct=args.sp,
        data_sample_point_pct=args.dsp,
        level_v=sign * args.level,
    )


def _setup_capture(
    scope: KeysightMSO,
    args: argparse.Namespace,
    sign: int,
    trigger: GlitchTrigger | CanFdBus,
) -> None:
    """Channel, timebase, trigger (_trigger_setup()) and segmented
    acquisition, after Default Setup (*RST) unless args.reset is false."""
    scope.stop()
    probe = scope.prepare_channel(
        args.channel,
        reset=args.reset,
        input=IMPEDANCES[args.impedance],
        attenuation=args.probe,
    )
    scope.set_canfd_channel(channel=args.channel, dominant_high=sign > 0)
    if isinstance(trigger, GlitchTrigger):
        scope.set_decode_display(bus=False, lister=False)  # left on by a sof capture
        scope.set_glitch_trigger(trigger)
        # With the CAN lister showing, this is a settings conflict.
        scope.set_main_timebase()
        start_s, end_s = (
            -GLITCH_BEFORE_BITS / args.nominal,
            GLITCH_AFTER_BITS / args.data,
        )
    else:
        scope.setup_canfd_decode(trigger, channel=args.channel, trigger=CanTrigger.SOF)
        scope.stop()
        # Decoding every segment into the lister kept the scope busy for
        # over 30 s after the capture; the trigger doesn't need it.
        scope.set_decode_display(bus=True, lister=False)
        start_s, end_s = -SOF_BEFORE_BITS / args.nominal, SOF_AFTER_BITS / args.nominal
    scope.set_timebase(Timebase.spanning(start_s=start_s, end_s=end_s))
    scope.set_segmented(args.segments)
    scope.check_probe(args.channel, before=probe)


def acquire(
    scope: KeysightMSO,
    nseg: int,
    *,
    timeout_s: float,
    cancelled: Callable[[], bool] | None = None,
) -> int:
    """A single acquisition (KeysightMSO.acquire_single).

    Returns the number of segments captured: 0 if they did not all trigger
    within timeout_s, or `cancelled` answered True (the acquisition is then
    ended and nothing is fetched).
    """
    if not scope.acquire_single(timeout_s=timeout_s, cancelled=cancelled):
        return 0
    n = scope.segment_count()
    if n != nseg:
        raise RuntimeError(f"asked for {nseg} segments, scope has {n}")
    return n


def fetch(
    scope: KeysightMSO,
    channel: int,
    nseg: int,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """(times, volts per segment, time tags) for the completed acquisition;
    a clipped sample is infinite.  Raises RuntimeError for a segment with
    samples not acquired, and KeyboardInterrupt, between segments, once
    `cancelled` answers True."""
    scope.setup_waveform(channel)
    segs: list[FloatArray] = []
    tags: list[float] = []
    first: Preamble | None = None
    for i in range(1, nseg + 1):
        if cancelled is not None and cancelled():
            raise KeyboardInterrupt
        scope.select_segment(i)
        p = scope.waveform_preamble()
        timing = (p.points, p.x_increment, p.x_origin, p.x_reference)
        if first is None:
            first = p
        elif timing != (
            first.points,
            first.x_increment,
            first.x_origin,
            first.x_reference,
        ):
            raise RuntimeError(f"segment {i} preamble differs: {p} vs {first}")
        tags.append(scope.segment_time_tag())
        try:
            volts = p.volts(scope.waveform_data())
        except RuntimeError as error:
            raise RuntimeError(f"segment {i}: {error}") from error
        if holes := np.count_nonzero(np.isnan(volts)):
            raise RuntimeError(f"segment {i}: {holes} samples not acquired")
        segs.append(volts)
    if first is None:
        raise ValueError("no segments to fetch")
    return first.times(), np.array(segs), np.array(tags)


def pulses(
    t: FloatArray,
    v: FloatArray,
    sign: int,
    threshold: float = GLITCH_LEVEL,
    hysteresis: float = HYSTERESIS,
) -> list[Pulse]:
    """[(level, start, end)] at the threshold (differential volts, magnitude;
    sign gives the dominant direction); level 1 dominant, 0 recessive.

    The level changes only once the signal is hysteresis volts past the
    threshold, so noise on a slow edge doesn't split it into runt pulses; the
    edge time is still where it last crossed the threshold itself,
    interpolated, or halfway between two samples of which one is clipped.
    The first and last runs are open-ended (start or end at the
    record's edge).
    """
    s = sign * v
    # Schmitt state: 1 above threshold + h, 0 below threshold - h, else held.
    mark = np.full(len(s), -1)
    mark[s > threshold + hysteresis] = 1
    mark[s < threshold - hysteresis] = 0
    known = np.flatnonzero(mark >= 0)
    if len(known) == 0:
        return [(int(s[0] > threshold), t[0], t[-1])]
    state = mark[
        known[np.maximum(np.searchsorted(known, np.arange(len(s)), "right") - 1, 0)]
    ]
    flips = np.flatnonzero(state[1:] != state[:-1]) + 1
    cross = np.flatnonzero((s[1:] > threshold) != (s[:-1] > threshold))
    edges: list[float] = []
    for f in flips:
        k = np.searchsorted(cross, f, "right") - 1  # last crossing before f
        i = cross[k] if k >= 0 else f - 1
        v0, v1 = s[i] - threshold, s[i + 1] - threshold
        if not (np.isfinite(v0) and np.isfinite(v1)):
            part = 0.5
        else:
            part = v0 / (v0 - v1) if v0 != v1 else 0.0
        edges.append(t[i] + (t[i + 1] - t[i]) * part)
    out: list[Pulse] = []
    start = float(t[0])
    level = int(state[0])
    for e in edges:
        out.append((level, start, e))
        level, start = 1 - level, e
    out.append((level, start, t[-1]))
    return out


def _decode_header(
    ps: list[Pulse],
    nominal: float,
    data: float,
    sp: float,
    dsp: float,
    t_from: float | None = None,
    t_to: float | None = None,
) -> Header | None:
    """Read a frame from its SOF: a dominant edge after at least 11 recessive
    bits. With t_from, the first such edge from t_from on; with t_to, the last
    one before t_to. Samples at the nominal sample
    point, hard-syncing on every recessive-to-dominant edge, and checks each
    stuff bit. Returns a dict, or None if no SOF or a stuff error.

    Keys: id (11 or 29 bits), ide, fdf, brs, esi (sampled at the data-phase
    sample point; None if classical or no BRS), brs_width (s, the recessive
    pulse holding the BRS sample; None if ESI is recessive too, so the pulse
    is BRS+ESI), brs_end (s).
    """
    tb, td = 1 / nominal, 1 / data
    sofs = [
        b
        for a, b in zip(ps, ps[1:], strict=False)
        if a[0] == 0
        and b[0] == 1
        and a[2] - a[1] >= 11 * tb * 0.95
        and (t_from is None or b[1] >= t_from)
        and (t_to is None or b[1] < t_to)
    ]
    if not sofs:
        return None
    sof = sofs[-1] if t_to is not None else sofs[0]
    falls = [p[1] for p in ps if p[0] == 1 and p[1] >= sof[1]]

    def level_at(x: float) -> int | None:
        for p in ps:
            if p[1] <= x < p[2]:
                return p[0]
        return None

    bits: list[int] = []
    sync, n, run = sof[1], 0, 0
    run_bit: int | None = None
    sample_t: list[float] = []

    def need() -> int:
        if len(bits) >= 14 and bits[13] == 1:  # IDE: extended
            return 1 + 11 + 1 + 1 + 18 + 1 + 1 + 1 + 1  # ..SRR IDE id RRS FDF res BRS
        return 1 + 11 + 1 + 1 + 1 + 1 + 1  # SOF id RRS IDE FDF res BRS

    while len(bits) < need():
        x = sync + (n + sp) * tb
        lvl = level_at(x)
        if lvl is None:
            return None
        b = 1 - lvl  # 1 = recessive
        n += 1
        nxt = [f for f in falls if sync + (n - 0.5) * tb < f < sync + (n + 0.5) * tb]
        if nxt:
            sync, n = nxt[0], 0
        if run == 5:  # this must be a stuff bit of the opposite level
            if b == run_bit:
                return None
            run_bit, run = b, 1
            continue
        bits.append(b)
        sample_t.append(x)
        run = run + 1 if b == run_bit else 1
        run_bit = b
        if len(bits) >= 15 and need() == 17 and bits[14] == 0:
            break  # classical frame: FDF dominant
        if need() > 17 and len(bits) >= 34 and bits[33] == 0:
            break  # classical extended frame
    ext = len(bits) > 13 and bits[13] == 1
    if ext:
        can_id = int("".join(map(str, bits[1:12] + bits[14:32])), 2)
        fdf_i = 33
    else:
        can_id = int("".join(map(str, bits[1:12])), 2)
        fdf_i = 14
    out: Header = {"id": can_id, "ide": int(ext), "fdf": bits[fdf_i]}
    out.update(brs=None, esi=None, brs_width=None, brs_end=None)
    if not out["fdf"] or len(bits) < fdf_i + 3:
        return out
    out["brs"] = bits[fdf_i + 2]
    if not out["brs"]:
        return out
    t_sp = sample_t[fdf_i + 2]  # BRS sample point: the rate switches here
    esi_lvl = level_at(t_sp + (1 - dsp) * td + dsp * td)
    if esi_lvl is None:
        return out
    out["esi"] = 1 - esi_lvl
    brs = next((p for p in ps if p[0] == 0 and p[1] <= t_sp < p[2]), None)
    if brs is not None and not out["esi"]:
        out["brs_width"] = brs[2] - brs[1]
        out["brs_end"] = brs[2]
    return out


def _at_data_rate(width: float, tn: float, td: float) -> bool:
    """Whether a pulse is one only the data rate makes: a whole number of
    data-phase bits (`td` each, s) wide and not a whole number of nominal
    ones (`tn`), each within BIT_TOLERANCE of a data-phase bit.  One
    data-phase bit is; at twice the nominal rate so are 3 and 5, and 2 and
    4 are not."""

    def whole(bit: float) -> bool:
        bits = round(width / bit)
        return bits >= 1 and abs(width - bits * bit) < BIT_TOLERANCE * td

    return whole(td) and not whole(tn)


def _classify_glitch(
    ps: list[Pulse],
    hdr: Header | None,
    window: Window,
    t_end: float,
    nominal: float,
    data: float,
) -> tuple[str, float | None, str]:
    """A glitch-triggered segment is a BRS trigger when the frame decodes as
    CAN FD with BRS, its BRS pulse ends at the trigger (t = 0, within
    BIT_TOLERANCE of a data-phase bit) with a width near the window, and
    data-rate bits follow: some pulse only the data rate makes
    (`_at_data_rate()`) in the DATA_BITS_AFTER after it. Returns (verdict,
    trigger width, why); verdict is "brs", "wrong" or "ambiguous": the
    frame start not captured, but the bits around the trigger look like a
    BRS; or the frame decoded with its BRS at the trigger, and every pulse
    after it as wide as nominal bits, which data-phase bits can be too."""
    lo, hi = window
    tn, td = 1 / nominal, 1 / data
    near = BIT_TOLERANCE * td
    one_bit = (1 - BIT_TOLERANCE, 1 + BIT_TOLERANCE)
    trig = min(
        (p for p in ps if p[0] == 0 and p[1] > ps[0][1] and p[2] < t_end),
        key=lambda p: abs(p[2]),
        default=None,
    )
    if trig is None or abs(trig[2]) > near:
        return "wrong", None, "no recessive pulse ending at the trigger"
    width = trig[2] - trig[1]
    # From just before t = 0: the ESI bit starts where BRS ends, at the
    # trigger, which can fall a few ns before t = 0; dropping it misses the
    # one data-rate bit a frame whose payload opens with long runs is sure
    # to have.
    after = [
        p[2] - p[1] for p in ps if -near <= p[1] < DATA_BITS_AFTER * td and p[2] < t_end
    ]
    data_bits = any(_at_data_rate(w, tn, td) for w in after)
    why = f"width {width * NS_PER_S:.0f} ns, data-rate bits {data_bits}"
    if not lo - WINDOW_SLACK * td < width < hi + WINDOW_SLACK * td:
        return "wrong", width, why + ", width far outside window"
    if hdr is None:
        # No SOF in the record: judge by the bits around the trigger. A BRS
        # follows FDF (recessive) and res (dominant, one nominal bit).
        k = ps.index(trig)
        res_w = ps[k - 1][2] - ps[k - 1][1] if k >= 2 else 0
        fdf_w = ps[k - 2][2] - ps[k - 2][1] if k >= 2 else 0
        why += f", res {res_w * NS_PER_S:.0f} ns, FDF {fdf_w * NS_PER_S:.0f} ns"
        res = one_bit[0] * tn < res_w < one_bit[1] * tn
        if res and fdf_w > one_bit[0] * tn and data_bits:
            return "ambiguous", width, why + ", frame start not decoded"
        return "wrong", width, why + ", frame start not decoded"
    why += f", fdf {hdr['fdf']} brs {hdr['brs']}"
    at_trigger = (
        hdr["fdf"] == 1
        and hdr["brs"] == 1
        and hdr["brs_end"] is not None
        and abs(hdr["brs_end"] - trig[2]) < END_TOLERANCE * td
    )
    if not at_trigger:
        return "wrong", width, why
    if not data_bits:
        return "ambiguous", width, why + ", no pulse only the data rate makes"
    return "brs", width, why


def _wrong_bound(wrong: int, segments: int) -> float:
    """The upper bound, at BOUND_CONFIDENCE and one-sided (Clopper and
    Pearson's), on the fraction of triggers that are wrong, with `wrong`
    found in `segments`: the fraction at which so few would be found one
    time in 20.  With none wrong, about 3 / segments."""
    if wrong >= segments:
        return 1.0

    def at_most(fraction: float) -> float:
        """The chance of `wrong` or fewer in `segments` at a fraction."""
        return sum(
            math.exp(
                math.lgamma(segments + 1)
                - math.lgamma(found + 1)
                - math.lgamma(segments - found + 1)
                + found * math.log(fraction)
                + (segments - found) * math.log1p(-fraction)
            )
            for found in range(wrong + 1)
        )

    low, high = wrong / segments, 1.0
    for _ in range(BOUND_BISECTIONS):
        middle = (low + high) / 2
        if at_most(middle) > 1 - BOUND_CONFIDENCE:
            low = middle
        else:
            high = middle
    return high


def _save_capture(
    path: str | Path,
    t: FloatArray,
    segs: FloatArray,
    tags: FloatArray,
    meta: dict[str, Any],
) -> None:
    """Write a capture: its times, volts per segment and time tags as
    arrays, its metadata as JSON text.  Raises FileExistsError for a file
    there already."""
    with open(path, "xb") as file:
        np.savez_compressed(
            file, t=t, segs=segs, tags=tags, meta=np.array(json.dumps(meta))
        )


def _load_capture(
    path: str | Path,
) -> tuple[FloatArray, FloatArray, FloatArray, dict[str, Any]]:
    """(times, volts per segment, time tags, metadata) of a saved capture.

    Nothing is unpickled.  Raises ValueError for a file that is not a
    capture, as one whose metadata is pickled is not.
    """
    with np.load(path) as d:
        t, segs, tags = d["t"], d["segs"], d["tags"]
        try:
            text = d["meta"]
        except ValueError as error:
            # An object array, which numpy does not load unpickled.
            raise ValueError(f"{path}: metadata is not JSON text") from error
        meta = json.loads(str(text[()]))
    if not isinstance(meta, dict):
        raise ValueError(f"{path}: metadata is not a dict")
    meta["window"] = tuple(meta["window"])
    return t, segs, tags, meta


def _analyze(path: str | Path) -> int:
    t, segs, tags, meta = _load_capture(path)
    sign, window = meta["sign"], meta["window"]
    level = meta["level"]
    lo, hi = window
    nominal, data = meta["nominal"], meta["data"]
    timing = (nominal, data, meta["sp"] / 100, meta["dsp"] / 100)
    try:
        _check_rates(nominal, data)
        _check_sampling(float(t[1] - t[0]), data)
    except ValueError as error:
        print(f"{path}: not classified: {error}", file=sys.stderr)
        return 1
    rows: list[dict[str, Any]] = []
    for i, v in enumerate(segs):
        ps = pulses(t, v, sign, level)
        if meta["trigger"] == "glitch":
            hdr = _decode_header(ps, *timing, t_to=0)
            verdict, width, why = _classify_glitch(
                ps, hdr, window, t[-1], nominal, data
            )
        else:
            hdr = _decode_header(ps, *timing, t_from=-SOF_SEARCH_BITS / nominal)
            verdict, width, why = None, None, ""
        h = hdr or {}
        brs_w = h.get("brs_width")
        rows.append(
            {
                "segment": i + 1,
                "ttag_s": tags[i],
                "verdict": verdict,
                "trigger_width_ns": None
                if width is None
                else round(width * NS_PER_S, 1),
                "id": None if not hdr else f"0x{h['id']:X}",
                "ide": h.get("ide"),
                "fdf": h.get("fdf"),
                "brs": h.get("brs"),
                "esi": h.get("esi"),
                "brs_width_ns": None if brs_w is None else round(brs_w * NS_PER_S, 1),
                "why": why,
            }
        )
    out = Path(path).with_suffix(".csv")
    with open(out, "w", newline="") as f:
        f.write(csv_comments.revision())
        wr = csv.DictWriter(f, fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)
    print(out)
    dt = t[1] - t[0]
    print(
        f"{len(segs)} segments, {len(t)} points each, {dt * NS_PER_S:.2f} ns apart, "
        f"{t[0] * US_PER_S:.1f} to {t[-1] * US_PER_S:.1f} us"
    )
    span = tags.max() - tags.min() if len(tags) > 1 else 0
    if span > 0:
        print(f"segments over {span:.3f} s: {(len(segs) - 1) / span:.0f}/s")
    print(f"window {lo * NS_PER_S:.1f}-{hi * NS_PER_S:.1f} ns, level {level:g} V")
    n = len(rows)
    if meta["trigger"] == "glitch":
        counts = {
            k: sum(r["verdict"] == k for r in rows)
            for k in ("brs", "wrong", "ambiguous")
        }
        print(", ".join(f"{k} {v}" for k, v in counts.items()))
        if counts["wrong"] == 0 and counts["brs"]:
            ambiguous = counts["ambiguous"]
            if ambiguous:
                # Neither BRS nor wrong: the bound holds for either.
                print(
                    f"0 wrong and {ambiguous} ambiguous in {n}: {BOUND_CONFIDENCE:.0%}"
                    f" upper bound {_wrong_bound(ambiguous, n):.2%} if every"
                    f" ambiguous one is wrong, {_wrong_bound(0, n):.2%} if none is"
                )
            else:
                print(
                    f"0 wrong in {n}: {BOUND_CONFIDENCE:.0%} upper bound"
                    f" {_wrong_bound(0, n):.2%}"
                )
        for r in [r for r in rows if r["verdict"] != "brs"][:10]:
            print(f"  segment {r['segment']} {r['verdict']}: {r['why']}")
        key = "trigger_width_ns"
        groups = [r for r in rows if r["verdict"] == "brs"]
    else:
        unread = sum(r["id"] is None for r in rows)
        classic = sum(r["fdf"] == 0 for r in rows)
        no_brs = sum(r["fdf"] == 1 and r["brs"] == 0 for r in rows)
        esi = sum(r["esi"] == 1 for r in rows)
        print(
            f"unreadable {unread}, classical {classic}, FD without BRS {no_brs}, "
            f"ESI recessive (error passive) {esi}, of {n}"
        )
        key = "brs_width_ns"
        groups = rows
    by_id: dict[str | None, list[float]] = {}
    for r in groups:
        if r.get(key) is not None:
            by_id.setdefault(r["id"], []).append(r[key])
    print(f"{'id':>10} {'n':>5} {'min':>7} {'median':>7} {'max':>7}  in window")
    for k in sorted(by_id, key=str):
        w = np.array(by_id[k])
        inside = np.mean((w > lo * NS_PER_S) & (w < hi * NS_PER_S))
        print(
            f"{k!s:>10} {len(w):5d} {w.min():7.1f} {np.median(w):7.1f} "
            f"{w.max():7.1f}  {inside:6.1%}"
        )
    return 0


def _dominant_levels(paths: Iterable[str]) -> dict[int, float]:
    """Median dominant level (V, magnitude) per CAN ID, from SOF captures.

    Measured where only the sender drives: the res bit before BRS and the
    data-phase dominant bits after it, middle half of each pulse.  Infinite
    where most of it is clipped.
    """
    by_id: dict[int, list[float]] = {}
    for path in paths:
        t, segs, _, meta = _load_capture(path)
        timing = (meta["nominal"], meta["data"], meta["sp"] / 100, meta["dsp"] / 100)
        sign = meta["sign"]
        for v in segs:
            ps = pulses(t, v, sign, meta["level"])
            hdr = _decode_header(ps, *timing, t_from=-SOF_SEARCH_BITS / timing[0])
            if not hdr or hdr["brs_end"] is None:
                continue
            start = hdr["brs_end"] - hdr["brs_width"]
            vals: list[FloatArray] = []
            for p in ps:
                res = abs(p[2] - start) < 1e-12
                after = LEVEL_BITS_AFTER / timing[1]
                data = hdr["brs_end"] <= p[1] < hdr["brs_end"] + after
                if p[0] == 1 and (res or data) and p[2] < t[-1]:
                    a, b = np.searchsorted(t, [p[1], p[2]])
                    q = (b - a) // 4
                    vals.append(sign * v[a + q : b - q])
            if vals:
                by_id.setdefault(hdr["id"], []).append(np.median(np.concatenate(vals)))
    return {k: float(np.median(v)) for k, v in by_id.items()}


def suggest(args: argparse.Namespace) -> int:
    """Check the level against the senders' dominant levels, then propose a
    window at that level, or with --auto at the lowest level that has one."""
    doms = _dominant_levels(args.npz)
    if not doms:
        print("no error-active CAN FD frames with BRS decoded")
        return 1
    print("dominant level, V (res and data-phase bits)")
    for k in sorted(doms):
        print(f"{f'0x{k:X}':>10} {doms[k]:7.2f}")
    weakest = min(doms.values())
    if not math.isfinite(weakest):
        print("the weakest dominant level is clipped: no usable level known")
        return 1
    limit = LEVEL_FRACTION * weakest
    print(
        f"highest usable level {limit:.2f} V "
        f"({LEVEL_FRACTION:.0%} of the weakest dominant level)"
    )
    if not args.auto:
        if args.level and args.level > limit:
            print(f"--level {args.level:g} is above that: weak senders would be missed")
            return 1
        return _suggest_at(args)
    tried: list[float] = []
    for level in AUTO_LEVELS:
        if level > limit:
            break
        args.level = level
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = _suggest_at(args)
        if rc == 0:
            for lv in tried:
                print(f"level {lv:g} V: no safe window")
            print(out.getvalue(), end="")
            return 0
        tried.append(level)
    print(
        "no safe window at any level up to "
        f"{limit:.2f} V (tried {', '.join(f'{x:g}' for x in tried) or 'none'})"
    )
    return 1


def _suggest_at(args: argparse.Namespace) -> int:
    """Propose a BRS trigger window from SOF captures: the BRS widths of
    error-active frames, and the nearest other recessive pulses on each side
    (CRC delimiter below; lone nominal bits, FDF, 2-bit data runs above)."""
    timing: Timing | None = None
    by_id: dict[int, list[float]] = {}
    others: list[float] = []
    skipped = no_brs = passive = 0
    for path in args.npz:
        t, segs, _, meta = _load_capture(path)
        if meta["trigger"] != "sof":
            print(f"{path}: not a --trigger sof capture", file=sys.stderr)
            return 2
        tm = (meta["nominal"], meta["data"], meta["sp"] / 100, meta["dsp"] / 100)
        if timing is None:
            timing = tm
        elif tm != timing:
            print(f"{path}: bit rates or sample points differ", file=sys.stderr)
            return 2
        level = args.level or meta["level"]
        for v in segs:
            ps = pulses(t, v, meta["sign"], level)
            hdr = _decode_header(ps, *timing, t_from=-SOF_SEARCH_BITS / timing[0])
            if hdr is None or (hdr["brs"] and hdr["esi"] is None):
                skipped += 1  # can't tell which pulse is the BRS
                continue
            no_brs += bool(hdr["fdf"] and not hdr["brs"])
            passive += bool(hdr["esi"])
            if hdr["brs_width"] is not None:
                by_id.setdefault(hdr["id"], []).append(hdr["brs_width"])
            others += [
                p[2] - p[1]
                for p in ps
                if p[0] == 0
                and t[0] < p[1]
                and p[2] < t[-1]
                and (hdr["brs_end"] is None or abs(p[2] - hdr["brs_end"]) > 1e-12)
            ]
    # npz takes one or more files, and each one either sets timing or returns.
    assert timing is not None
    nominal = timing[0]
    lvl = f"{args.level:g} V" if args.level else "as captured"
    print(
        f"level {lvl}; {skipped} segments not decoded, left out; "
        f"{no_brs} FD without BRS, {passive} error passive (BRS+ESI one pulse)"
    )
    if not by_id:
        print("no error-active CAN FD frames with BRS decoded")
        return 1
    print("BRS width, ns (error-active frames with BRS)")
    print(f"{'id':>10} {'n':>5} {'min':>7} {'median':>7} {'max':>7}")
    for k in sorted(by_id):
        w = np.array(by_id[k]) * NS_PER_S
        print(
            f"{f'0x{k:X}':>10} {len(w):5d} {w.min():7.1f} {np.median(w):7.1f} "
            f"{w.max():7.1f}"
        )
    brs = np.concatenate([by_id[k] for k in by_id])
    b_lo, b_hi = brs.min(), brs.max()
    other_widths = np.array(others)
    near_lo, near_hi = (f * NS_PER_S / nominal for f in NEAR_BITS)
    step = NEAR_BIN * NS_PER_S / nominal
    widths_ns = other_widths * NS_PER_S
    near = np.sort(widths_ns[(widths_ns > near_lo) & (widths_ns < near_hi)])
    print(f"other recessive pulses {near_lo:.0f}-{near_hi:.0f} ns: {len(near)}")
    for b in np.unique(np.floor(near / step) * step):
        n = np.sum((near >= b) & (near < b + step))
        print(f"  {b:6.0f}-{b + step:<6.0f} {n:5d}")
    inside = other_widths[(other_widths >= b_lo) & (other_widths <= b_hi)]
    below = other_widths[other_widths < b_lo]
    above = other_widths[other_widths > b_hi]
    m = args.margin / NS_PER_S
    lo, hi = b_lo - m, b_hi + m
    ok = True
    if len(inside):
        print(
            f"{len(inside)} other pulses as wide as BRS pulses "
            f"({inside.min() * NS_PER_S:.1f}-{inside.max() * NS_PER_S:.1f} ns)"
        )
        ok = False
    # The CRC delimiter (about dsp data bits + 1 - sp nominal) is often past
    # the record's end: estimate it, shrunk as much as the BRS pulses are.
    tn, td = 1 / nominal, 1 / timing[1]
    sp, dsp = timing[2], timing[3]
    shrink = sp * tn + (1 - dsp) * td - np.median(brs)
    crc_del = crc_delimiter(nominal, timing[1], sp, dsp) - shrink
    print(
        f"CRC delimiter, estimated from sp {sp:.0%} dsp {dsp:.0%} and the BRS "
        f"shrinking {shrink * NS_PER_S:.0f} ns: {crc_del * NS_PER_S:.0f} ns"
    )
    below = np.append(below, crc_del)
    gap = b_lo - below.max()
    print(
        f"longest shorter pulse {below.max() * NS_PER_S:.1f} ns, "
        f"{gap * NS_PER_S:.1f} ns below the shortest BRS"
    )
    ok &= gap >= 2 * m
    if len(above):
        gap = above.min() - b_hi
        print(
            f"shortest longer pulse {above.min() * NS_PER_S:.1f} ns (nominal bits, "
            f"2-bit data runs, ...), {gap * NS_PER_S:.1f} ns above the longest BRS"
        )
        ok &= gap >= 2 * m
    # The window as printed, in whole ns outward, which is what the eye
    # test is given.
    lo_ns, hi_ns = math.floor(lo * NS_PER_S), math.ceil(hi * NS_PER_S)
    print(
        f"BRS {b_lo * NS_PER_S:.1f}-{b_hi * NS_PER_S:.1f} ns, "
        f"margin {args.margin:g} ns: window {lo_ns}-{hi_ns} ns"
    )
    # What canfd_eye_test refuses whatever was captured: a window from 0
    # or below, or one that can hold another recessive pulse of a bus at
    # these rates and sample points.
    if lo_ns <= 0:
        print("canfd_eye_test refuses it: the window does not start above 0 ns")
        ok = False
    elif conflict := window_conflict(
        nominal, timing[1], sp, sp, dsp, (lo_ns / NS_PER_S, hi_ns / NS_PER_S)
    ):
        print(f"canfd_eye_test refuses it: {conflict}")
        ok = False
    if not ok:
        print(f"no safe window at this level (needs {2 * args.margin:g} ns gaps)")
        return 1
    opt = f"--window {lo_ns}-{hi_ns}"
    if args.level:
        opt += f" --level {args.level:g}"
    print(opt)
    return 0


def _capture(
    scope: KeysightMSO,
    args: argparse.Namespace,
    sign: int,
    trigger: GlitchTrigger | CanFdBus,
) -> tuple[FloatArray, FloatArray, FloatArray] | None:
    """Set up, acquire and fetch the segments: (times, volts per segment,
    time tags), or None if they did not all trigger in time.

    However it ends, Ctrl-C (taken between queries) and exceptions too, the
    acquisition is ended and the scope leaves segmented memory
    (KeysightMSO.set_real_time).  Not after a TimeoutError: the scope left
    a query unanswered, and nothing more is sent to it.
    """
    answering = True
    with interrupt_flag() as interrupted:
        try:
            _setup_capture(scope, args, sign, trigger)
            n = acquire(
                scope, args.segments, timeout_s=args.timeout, cancelled=interrupted
            )
            if interrupted():
                raise KeyboardInterrupt
            if not n:
                return None
            return fetch(scope, args.channel, n, interrupted)
        except TimeoutError:
            answering = False
            print(
                "the scope left a query unanswered: nothing more sent; it is "
                "left as it is, in segmented memory",
                file=sys.stderr,
            )
            raise
        finally:
            if answering:
                scope.set_real_time()


def segments(args: argparse.Namespace) -> int:
    resource = cli.resource(args.resource, args, section=CONFIG_SECTION)
    sign = dominant_sign(args.polarity)
    window = args.window or brs_window(
        args.nominal,
        args.data,
        args.sp_min / 100,
        args.sp_max / 100,
        args.dsp / 100,
    )
    try:
        # Before the scope is opened: nothing is sent for a setup it would
        # not take.
        trigger = _trigger_setup(args, sign, window)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    with KeysightMSO.at(resource) as scope:
        if scope.mask_test_on():
            print(
                "mask test is on: turn it off on the front panel "
                "(Analyze > Features: Mask) and run again",
                file=sys.stderr,
            )
            return 1
        captured = _capture(scope, args, sign, trigger)
        if captured is None:
            print(
                f"no capture in {args.timeout:g} s: fewer than {args.segments} "
                "segments triggered"
            )
            return 2
        t, segs, tags = captured
    stamp = time.strftime("%y%m%d-%H%M%S")
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / f"trig-{args.trigger}-{stamp}.npz"
    meta = {
        "trigger": args.trigger,
        "sign": sign,
        "window": window,
        "level": args.level,
        "nominal": args.nominal,
        "data": args.data,
        "sp": args.sp,
        "dsp": args.dsp,
        "resource": resource,
        "channel": args.channel,
        "note": args.note,
    }
    _save_capture(path, t, segs, tags, meta)
    print(path)
    return _analyze(path)


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        epilog=SI_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    sg = sub.add_parser("segments", help="capture and classify segments")
    sg.add_argument("nominal", type=parse_rate)
    sg.add_argument("data", type=parse_rate)
    sg.add_argument("--trigger", choices=["glitch", "sof"], default="glitch")
    sg.add_argument("--sp-min", type=float, default=70.0)
    sg.add_argument("--sp-max", type=float, default=80.0)
    sg.add_argument("--dsp", type=float, default=75.0)
    sg.add_argument("--sp", type=float, default=75.0, help="decoder nominal sp, %%")
    sg.add_argument(
        "--window",
        type=parse_window,
        metavar="LO-HI",
        help="glitch trigger BRS window, ns (default: from --sp-min/--sp-max/--dsp)",
    )
    sg.add_argument(
        "--level",
        type=si_number,
        default=GLITCH_LEVEL,
        metavar="V",
        help="trigger/decode level magnitude, V; sign follows --polarity "
        f"(default {GLITCH_LEVEL:g})",
    )
    sg.add_argument("--polarity", choices=POLARITIES, default=POLARITIES[0])
    add_input_arguments(sg)
    sg.add_argument(
        "--no-reset",
        dest="reset",
        action="store_false",
        help="skip the Default Setup (*RST) done first; it turns the wavegen"
        " off, so give this for the wavegen's frame.  The scope must then be"
        " on its main timebase, not zoomed",
    )
    sg.add_argument("--segments", type=int, default=500)
    sg.add_argument(
        "--timeout",
        type=si_number,
        default=20.0,
        metavar="S",
        help="capture timeout, s",
    )
    cli.add_config_argument(sg)
    cli.add_resource_argument(
        sg, "--resource", section=CONFIG_SECTION, whose="the scope"
    )
    sg.add_argument("--note", default="", help="saved with the data")
    sg.add_argument("-o", "--outdir", default=".")
    an = sub.add_parser("analyze", help="classify a saved capture")
    an.add_argument("npz")
    su = sub.add_parser(
        "suggest", help="propose a BRS trigger window from SOF captures"
    )
    su.add_argument("npz", nargs="+", help="--trigger sof captures")
    su.add_argument(
        "--margin",
        type=float,
        default=20.0,
        help="ns kept between the window and the pulses on either side (default 20)",
    )
    su.add_argument(
        "--level",
        type=si_number,
        metavar="V",
        help="re-measure pulse widths at this level magnitude, V (default: the "
        "capture's)",
    )
    su.add_argument(
        "--auto",
        action="store_true",
        help="try levels from 0.7 V up and use the lowest with a safe window",
    )
    args = ap.parse_args(arguments())
    if getattr(args, "level", None) is not None and args.level <= 0:
        ap.error("--level must be positive (its sign follows the polarity)")
    if args.cmd == "segments":
        try:
            _check_rates(args.nominal, args.data)
        except ValueError as error:
            ap.error(str(error))
    if args.cmd == "analyze":
        return _analyze(args.npz)
    if args.cmd == "suggest":
        return suggest(args)
    return segments(args)


if __name__ == "__main__":
    sys.exit(cli.run(main))
