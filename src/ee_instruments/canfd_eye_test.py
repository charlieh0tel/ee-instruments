"""Run a CAN FD eye-diagram mask test on a Keysight InfiniiVision 3000T/4000X.

Generates the mask for any bit rates and, with --scope, loads it and runs the
test.

Reproduces the structure of Keysight's published CAN-FD(L-H|H-L) 500k-xMbps.msk
files (app note 5992-0437EN, "CAN FD Eye-Diagram Mask Testing",
https://www.keysight.com/us/en/assets/7018-04704/application-notes/5992-0437.pdf)
for arbitrary nominal / data-phase bit rates.

Only three things in those files depend on bit rate:
  :MTES:SCAL:XDEL        horizontal span of the mask = 10 data-phase bits
  :MTES:TSEQ:CAN:FD      data-phase rate for the scope's CAN FD test sequencer
  :TRIGger:GLITch:RANGe  pulse-width window catching the recessive BRS bit.
                         The rate switches at BRS's sample point, so it lasts
                         sp * t_nominal + (1 - dsp) * t_data. Keysight's
                         1.50-1.75 us at 500k = 75-87.5 % sp, ignoring the
                         data-phase tail (25 ns at 10M, but 125 ns at 2M).

A window, computed or given with --window, that can contain another
recessive pulse is refused (window_conflict): a lone nominal bit, a run of 1
to 5 data-phase bits, or the CRC delimiter alone or after 1 or 2 recessive
data-phase bits, over --sp-min to --sp-max.
The default 70 to 80 % has a window at 1M/2M; Keysight's 75 to 87.5 % does
not.

Mask geometry (30-80 % of each bit, 0.5-0.9 V thresholds) is rate independent
and copied unchanged.

Keysight only publishes masks for 500k / 4-10M, but firmware 07.60 on an
MSO-X 4054A accepts other sequencer rates (2M ok; nonsense values get -222).

--scope also loads the mask onto a scope over VISA: mask test off (exiting any
running eye test), Default Setup (`*RST`; --no-reset to skip), every channel
but --channel off, then the mask. The TSEQ line is held back and sent on its
own, only with --start: sent inside the mask upload it wedged the scope until a
power cycle.

Examples:
  canfd_eye_test.py 1M 2M
  canfd_eye_test.py 500k 5M --polarity L-H -o masks/
  canfd_eye_test.py 1M 2M --polarity L-H \\
      --scope TCPIP::a-mx4054a-10545.local::5025::SOCKET --start
  canfd_eye_test.py 1M 2M --polarity H-L \\
      --scope TCPIP::a-mx4054a-10545.local::5025::SOCKET --collect   # ^C ends
  canfd_eye_test.py --verify .      # regenerate Keysight's files and compare
"""

import argparse
import csv
import math
import re
import signal
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime
from pathlib import Path
from types import FrameType
from typing import TypedDict, TypeVar

from ee_instruments.keysight_mso import Input, KeysightMSO
from ee_instruments.scpi import resource_manager
from ee_instruments.units import NS_PER_S, SI_EPILOG, US_PER_S, arguments, si_number

GLITCH_LEVEL = 0.7  # default glitch trigger level magnitude, V (Keysight's)
NUM_BITS = 10  # sequencer tests the first 10 data-phase bits
# Longest run of equal bits the stuff rule allows.
MAX_RUN_BITS = 5
# Most recessive data-phase bits that run into the CRC delimiter: the last
# CRC bit and the fixed stuff bit before it, which is the complement of the
# bit before that.
MAX_CRC_TAIL_BITS = 2
# Two pulse widths this close are the same, s: a pulse on the window's edge
# is in it.
WIDTH_TOLERANCE_S = 1e-12
# --impedance choices -> the scope's inputs, DC coupled.
IMPEDANCES = {"50": Input.DC_FIFTY, "1M": Input.DC_ONE_MEG}

# (shortest, longest) recessive BRS pulse the glitch trigger accepts, s.
Window = tuple[float, float]
# A row poll() collects, whatever sample() returns.
Row = TypeVar("Row")


class PolaritySetup(TypedDict):
    """Mask scaling, channel offset and glitch trigger for one polarity."""

    y1: str
    y2: str
    offset: str
    glitch_pol: str
    # Sign of the glitch trigger level.
    glitch_sign: int


# Polarity-dependent setup values, copied from Keysight's files.
POLARITY: dict[str, PolaritySetup] = {
    # dominant-bit low: + lead on CAN_L
    "L-H": {
        "y1": "-9.0E-01",
        "y2": "-5.0E-01",
        "offset": "-1.6E-0",
        "glitch_pol": "POSitive",
        "glitch_sign": -1,
    },
    # dominant-bit high: + lead on CAN_H
    "H-L": {
        "y1": "5.0E-01",
        "y2": "9.0E-01",
        "offset": "600E-03",
        "glitch_pol": "NEGative",
        "glitch_sign": 1,
    },
}

# An unsigned decimal number, as one group: '5', '2.5', '5.', '.5'.
NUMBER = r"([0-9]+(?:\.[0-9]*)?|\.[0-9]+)"


def parse_rate(text: str) -> int:
    """'500k', '1M', '2.5M', '2000000' -> bits/s."""
    m = re.fullmatch(rf"\s*{NUMBER}\s*([kKmM]?)(?:bps)?\s*", text)
    if not m:
        raise argparse.ArgumentTypeError(f"bad bit rate: {text!r}")
    mult = {"": 1, "k": 1e3, "m": 1e6}[m.group(2).lower()]
    return round(float(m.group(1)) * mult)


def parse_window(text: str) -> Window:
    """'820-900' (ns) -> (820e-9, 900e-9) seconds."""
    m = re.fullmatch(rf"\s*{NUMBER}\s*-\s*{NUMBER}\s*(?:ns)?\s*", text)
    if not m:
        raise argparse.ArgumentTypeError(f"bad window, want LO-HI in ns: {text!r}")
    lo, hi = float(m.group(1)) / NS_PER_S, float(m.group(2)) / NS_PER_S
    if not 0 < lo < hi:
        raise argparse.ArgumentTypeError(f"need 0 < LO < HI: {text!r}")
    return lo, hi


def rate_label(bps: float) -> str:
    """2000000 -> '2M', 500000 -> '500k', 2500000 -> '2.5M'."""
    if bps >= 1_000_000:
        return f"{bps / 1e6:g}M"
    return f"{bps / 1e3:g}k"


def _region_lines(pair: int) -> list[str]:
    """One region covers two consecutive bits: two hexagons joined by a strip."""
    a = pair * 0.2  # start of first bit (normalized, 0.1 per bit)
    b = a + 0.1  # start of second bit
    pts = [
        (a + 0.030, ".500"),
        (a + 0.035, "1.000"),
        (a + 0.075, "1.000"),
        (a + 0.080, ".500"),
        (a + 0.080, "MIN"),
        (b + 0.030, "MIN"),
        (b + 0.030, ".500"),
        (b + 0.035, "1.000"),
        (b + 0.075, "1.000"),
        (b + 0.080, ".500"),
        (b + 0.075, "0.000"),
        (b + 0.035, "0.000"),
        (b + 0.030, ".500"),
        (a + 0.080, ".500"),
        (a + 0.075, "0.000"),
        (a + 0.035, "0.000"),
    ]
    lines = [
        f"/* Bit{2 * pair + 1},{2 * pair + 2} */",
        f"/* Region Number         */  {pair + 1}",
        f"/* Number of vertices    */  {len(pts)}",
    ]
    for x, y in pts:
        y = "0" + y if y.startswith(".") else y
        lines.append(f"                {x:.4f},       {y}")
    lines.append("")
    return lines


def us(seconds: float) -> str:
    """Seconds -> 'x.xx[x]E-06' in microseconds, at least two decimals."""
    s = f"{seconds * US_PER_S:.4f}".rstrip("0")
    whole, frac = s.split(".")
    return f"{whole}.{frac.ljust(2, '0')}E-06"


def brs_window(
    nominal: float, data: float, sp_min: float, sp_max: float, dsp: float
) -> Window:
    """(shortest, longest) recessive BRS pulse, in seconds."""
    tail = (1 - dsp) / data
    return sp_min / nominal + tail, sp_max / nominal + tail


def _crc_delimiter(nominal: float, data: float, sp: float, dsp: float) -> float:
    """The recessive CRC delimiter, s, at a nominal sample point (the rate
    switches back at its sample point): longest at the lowest."""
    return dsp / data + (1 - sp) / nominal


def _ns(*seconds: float) -> str:
    """A width, or a range of widths, in whole nanoseconds."""
    return "-".join(f"{s * NS_PER_S:.0f}" for s in seconds) + " ns"


def _window_conflict(
    nominal: float,
    data: float,
    sp_min: float,
    sp_max: float,
    dsp: float,
    window: Window,
) -> str | None:
    """What is wrong with a BRS trigger window, (shortest, longest) pulse in
    s: the first recessive pulse other than BRS that it can contain, on a
    bus whose nominal sample points are sp_min to sp_max.  None for a window
    clear of them all:

    - a lone recessive nominal bit;
    - a run of 1 to MAX_RUN_BITS recessive data-phase bits;
    - the CRC delimiter, alone or run into by up to MAX_CRC_TAIL_BITS
      recessive data-phase bits.
    """
    low, high = window
    low, high = low - WIDTH_TOLERANCE_S, high + WIDTH_TOLERANCE_S
    span = f"BRS window {_ns(*window)}"
    if high >= 1 / nominal:
        return (
            f"{span} reaches a whole nominal bit, {_ns(1 / nominal)}: it would "
            "trigger on any lone recessive bit"
        )
    for bits in range(1, MAX_RUN_BITS + 1):
        if low <= (width := bits / data) <= high:
            return (
                f"{span} holds a run of {bits} recessive data-phase bits, "
                f"{_ns(width)}: it would trigger inside the data phase"
            )
    for bits in range(MAX_CRC_TAIL_BITS + 1):
        shortest = _crc_delimiter(nominal, data, sp_max, dsp) + bits / data
        longest = _crc_delimiter(nominal, data, sp_min, dsp) + bits / data
        # The bare delimiter is the shortest of these pulses: the window
        # starts above it.
        if (bits == 0 and low <= longest) or (shortest <= high and low <= longest):
            after = f" after {bits} recessive data-phase bits" if bits else ""
            return (
                f"{span} holds the CRC delimiter{after}, "
                f"{_ns(shortest, longest)}: it would trigger at the "
                "end of a frame"
            )
    return None


def _build_mask(
    nominal: int,
    data: int,
    polarity: str,
    sp_min: float,
    sp_max: float,
    dsp: float,
    window: Window | None = None,
    level: float = GLITCH_LEVEL,
) -> tuple[str, str]:
    """window: (shortest, longest) BRS pulse in s, overriding brs_window().
    level: glitch trigger level magnitude, V; the sign follows polarity."""
    p = POLARITY[polarity]
    brs_min, brs_max = window or brs_window(nominal, data, sp_min, sp_max, dsp)
    xdel = NUM_BITS / data
    title = f"CAN-FD({polarity}) {rate_label(nominal)}-{rate_label(data)}bps"

    lines = ["MASK_FILE_548XX", "", f'"{title}"', ""]
    for pair in range(NUM_BITS // 2):
        lines += _region_lines(pair)
    lines += [
        "setup",
        ":MTES:ENAB 1",
        ":MTES:LOCK 1",
        ":MTES:SCAL:BIND OFF",
        ":MTES:SCAL:X1 0.0E-0",
        f":MTES:SCAL:XDEL {xdel * US_PER_S:.4g}E-6",
        f":MTES:SCAL:Y1 {p['y1']}",
        f":MTES:SCAL:Y2 {p['y2']}",
        ":MTES:RMOD Forever",
        ":MTES:RMOD:FACT:STOP OFF",
        ":CHAN%d:SCAL 600E-03",
        f":CHAN%d:OFFS {p['offset']}",
        ":CHAN%d:BWL OFF",
        ":TIMebase:MODE MAIN",
        ":TIMebase:REFerence CENT",
        ":TRIGger:Sweep NORMal",
        ":TRIGger:MODE GLITch",
        ":TRIGger:GLITch:QUALifier RANGe",
        f":TRIGger:GLITch:RANGe {us(brs_max)},{us(brs_min)}",
        ":TRIGger:GLITch:SOURce CHAN%d",
        f":TRIGger:GLITch:POLarity {p['glitch_pol']}",
        f":TRIGger:GLITch:LEVel {p['glitch_sign'] * level:g},CHAN%d",
        ":TRIGger:NREJect ON",
        ":DISP:INT:WAV 75",
        ":ACQ:MODE RTIM",
        ":ACQ:TYPE NORM",
        ":SYSTem:MENU MASK",
        ":RUN",
        f":MTES:TSEQ:CAN:FD {data}",
        "end_setup",
        "",
    ]
    filename = f"CAN-FD({polarity}) {rate_label(nominal)}-{rate_label(data)}bps.msk"
    return filename, "\r\n".join(lines)  # scope files use CRLF


def _tokens(text: str) -> list[float | str]:
    """Comparable token list: comments and title dropped, numbers as floats."""
    text = re.sub(r"/\*.*?\*/", " ", text)
    text = re.sub(r'"[^"]*"', " ", text)
    out: list[float | str] = []
    for tok in re.split(r"[\s,]+", text):
        if not tok:
            continue
        try:
            out.append(float(tok))
        except ValueError:
            out.append(tok)
    return out


def same(a: Sequence[float | str], b: Sequence[float | str]) -> bool:
    if len(a) != len(b):
        return False
    for x, y in zip(a, b, strict=True):
        if isinstance(x, float) and isinstance(y, float):
            if not math.isclose(x, y, rel_tol=1e-3, abs_tol=1e-9):
                return False
        elif x != y:
            return False
    return True


def verify(directory: str) -> int:
    """Regenerate every Keysight 500k-xMbps file found and compare numerically."""
    files = sorted(Path(directory).glob("CAN-FD(*) 500k-*Mbps.msk"))
    if not files:
        print(f"no Keysight mask files found in {directory}", file=sys.stderr)
        return 1
    failed = 0
    for f in files:
        m = re.fullmatch(r"CAN-FD\((L-H|H-L)\) 500k-(\d+)Mbps\.msk", f.name)
        if not m:
            continue
        # Keysight's windows leave out BRS's data-phase tail, i.e. dsp = 100 %.
        _, text = _build_mask(
            500_000, int(m.group(2)) * 1_000_000, m.group(1), 0.75, 0.875, 1.0
        )
        ok = same(_tokens(f.read_text()), _tokens(text))
        failed += not ok
        print(f"{'OK  ' if ok else 'DIFF'}  {f.name}")
    return 1 if failed else 0


def poll(
    seconds: float, interval: float, sample: Callable[[float], tuple[Row, str]]
) -> list[Row]:
    """Call sample(wall_s) -> (csv_row, status_line) every interval for seconds
    (math.inf: until Ctrl-C), showing the line; returns the rows."""
    stop = False

    def on_sigint(signum: int, frame: FrameType | None) -> None:
        nonlocal stop
        stop = True

    tty = sys.stdout.isatty()
    rows: list[Row] = []
    previous = signal.signal(signal.SIGINT, on_sigint)
    try:
        start = time.monotonic()
        while not stop:
            remaining = seconds - (time.monotonic() - start)
            if remaining <= 0:
                break
            time.sleep(min(interval, remaining))
            row, line = sample(time.monotonic() - start)
            rows.append(row)
            print("\r" + line if tty else line, end="" if tty else "\n", flush=True)
    finally:
        signal.signal(signal.SIGINT, previous)
    if tty:
        print()
    return rows


def run_stem(outdir: Path, base: str) -> Path:
    """`outdir/<base>-YYMMDD-HHMMSS`. Not checked for existence (that would
    race); save_run() creates files exclusively instead."""
    return outdir / f"{base}-{datetime.now().astimezone():%y%m%d-%H%M%S}"


def save_run(
    stem: Path,
    header: Sequence[str],
    rows: Iterable[Sequence[object]],
    screenshot: Callable[[], bytes],
) -> None:
    """Create `<stem>.csv`, then `<stem>.png` from screenshot(), failing rather
    than overwriting an existing file: the rows are saved before the scope
    is asked for its screen, which it may not answer. Not with_suffix():
    rate labels like 2.5Mbps contain dots."""
    csv_path = stem.parent / f"{stem.name}.csv"
    with open(csv_path, "x", newline="") as f:
        out = csv.writer(f)
        out.writerow(header)
        out.writerows(rows)
    print(csv_path)
    png_path = stem.parent / f"{stem.name}.png"
    png = screenshot()
    with open(png_path, "xb") as f:
        f.write(png)
    print(png_path)


def collect(scope: KeysightMSO, seconds: float, stem: Path, interval: float) -> None:
    """Print eye-test stats for seconds (math.inf: until Ctrl-C), then save the
    stats history as `<stem>.csv` and a screenshot as `<stem>.png`.

    The scope's own test time runs slower than the wall clock (it seems to
    count only time spent testing), so both are recorded.
    """

    def sample(wall_s: float) -> tuple[tuple[str, str, int, int, str], str]:
        tested, failed, test_s = scope.mask_counts()
        rate = failed / tested if tested else 0.0
        row = (f"{wall_s:.1f}", f"{test_s:.1f}", tested, failed, f"{rate:.6f}")
        line = f"{wall_s:7.1f} s  {tested:10d} tested  {failed:8d} failed  "
        return row, line + f"{100 * rate:8.4f} %"

    scope.reset_mask_counts()
    rows = poll(seconds, interval, sample)
    header = ["wall_s", "test_s", "tested", "failed", "failure_rate"]
    save_run(stem, header, rows, scope.get_png)
    if rows and rows[-1][2] == 0:
        print(
            "nothing tested: no BRS triggers (traffic, level, --sp-*/--dsp?)",
            file=sys.stderr,
        )


def upload(
    resource: str,
    text: str,
    channel: int,
    impedance: str,
    attenuation: float,
    data: int,
    start: bool,
    reset: bool,
    collect_s: float | None,
    stem: Path,
    interval: float,
) -> None:
    """Load the mask on the scope; start the eye test only if asked."""
    tseq = re.compile(r"^:MTES:TSEQ\S*\s.*\n?", re.MULTILINE)
    body = tseq.sub("", text.replace("\r\n", "\n"))
    with KeysightMSO(resource_manager(resource), resource) as scope:
        probe = scope.prepare_channel(
            channel,
            reset=reset,
            input=IMPEDANCES[impedance],
            attenuation=attenuation,
        )
        scope.load_mask(body, channel=channel)
        print(f"loaded mask on {resource} CHAN{channel}")
        print("probe {}, {:g}:1, {}".format(*probe))
        scope.check_probe(channel, before=probe)
        if start:
            scope.start_canfd_eye(data)
            print(f"started CAN FD eye test at {rate_label(data)}bps")
            if collect_s is not None:
                collect(scope, collect_s, stem, interval)
                print("eye test left running")
        else:
            print("eye test not started (pass --start once traffic is present)")


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        epilog=SI_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "nominal",
        nargs="?",
        type=parse_rate,
        help="nominal (arbitration) bit rate, e.g. 500k, 1M",
    )
    ap.add_argument(
        "data", nargs="?", type=parse_rate, help="data-phase bit rate, e.g. 2M, 5M"
    )
    ap.add_argument(
        "--polarity",
        choices=["L-H", "H-L", "both"],
        help="L-H = dominant low, H-L = dominant high (default: L-H with "
        "--scope, else both)",
    )
    ap.add_argument(
        "--sp-min",
        type=float,
        default=70.0,
        help="lowest nominal-phase sample point, %% (default 70)",
    )
    ap.add_argument(
        "--sp-max",
        type=float,
        default=80.0,
        help="highest nominal-phase sample point, %% (default 80)",
    )
    ap.add_argument(
        "--dsp",
        type=float,
        default=75.0,
        help="data-phase sample point, %% (default 75)",
    )
    ap.add_argument(
        "--window",
        type=parse_window,
        metavar="LO-HI",
        help="BRS trigger window in ns, e.g. 790-880, instead of the one "
        "computed from the sample points: for a bus whose measured recessive "
        "pulses are shorter (canfd_trigger_check.py suggest)",
    )
    ap.add_argument(
        "--level",
        type=si_number,
        default=GLITCH_LEVEL,
        metavar="V",
        help=f"glitch trigger level magnitude, V; the sign follows the polarity "
        f"(default {GLITCH_LEVEL:g})",
    )
    ap.add_argument("-o", "--outdir", default=".", help="output directory")
    ap.add_argument(
        "--scope",
        metavar="RESOURCE",
        help="also load the mask onto a scope (VISA resource)",
    )
    ap.add_argument(
        "--channel", type=int, default=1, help="scope input with the probe (default 1)"
    )
    ap.add_argument(
        "--impedance",
        choices=IMPEDANCES,
        default="50",
        help="scope input impedance: 50 for the differential probe, 1M for the "
        "wavegen self-test (default 50)",
    )
    ap.add_argument(
        "--probe",
        type=float,
        default=10.0,
        metavar="RATIO",
        help="probe attenuation, N for N:1, for a probe the scope doesn't "
        "identify (default 10); 1 for the wavegen self-test",
    )
    ap.add_argument(
        "--no-reset",
        dest="reset",
        action="store_false",
        help="with --scope, skip the Default Setup (*RST) done before loading",
    )
    ap.add_argument(
        "--start",
        action="store_true",
        help="with --scope, also start the eye test; needs CAN FD traffic present",
    )
    ap.add_argument(
        "--collect",
        nargs="?",
        type=si_number,
        const=math.inf,
        metavar="SECONDS",
        help="with --scope: start the eye test, print stats for SECONDS (no "
        "value: until Ctrl-C), then save stats CSV and screenshot PNG",
    )
    ap.add_argument(
        "--interval",
        type=si_number,
        default=1.0,
        help="seconds between --collect stats readings (default 1)",
    )
    ap.add_argument(
        "--verify",
        metavar="DIR",
        help="check generator against Keysight's 500k files in DIR",
    )
    args = ap.parse_args(arguments())

    if args.verify:
        return verify(args.verify)
    if args.nominal is None or args.data is None:
        ap.error("nominal and data bit rates are required")
    if not 0 < args.sp_min < args.sp_max < 100:
        ap.error("need 0 < --sp-min < --sp-max < 100")
    if not 0 < args.dsp < 100:
        ap.error("need 0 < --dsp < 100")
    if args.data <= args.nominal:
        ap.error("data-phase rate must be higher than nominal rate")
    sp_min, sp_max, dsp = args.sp_min / 100, args.sp_max / 100, args.dsp / 100
    if args.level <= 0:
        ap.error("--level must be positive (its sign follows --polarity)")
    window = args.window
    brs_min, brs_max = window or brs_window(
        args.nominal, args.data, sp_min, sp_max, dsp
    )
    conflict = _window_conflict(
        args.nominal, args.data, sp_min, sp_max, dsp, (brs_min, brs_max)
    )
    if conflict:
        ap.error(
            f"{conflict}. "
            + (
                "Give another --window."
                if window
                else "Change --sp-min, --sp-max or --dsp, or the rates."
            )
        )
    if args.polarity is None:
        args.polarity = "L-H" if args.scope else "both"
    if args.scope and args.polarity == "both":
        ap.error("--scope needs --polarity L-H or H-L")
    if args.collect is not None:
        if not args.scope:
            ap.error("--collect needs --scope")
        if args.collect <= 0 or args.interval <= 0:
            ap.error("--collect and --interval must be positive")
        args.start = True
    if args.start and not args.scope:
        ap.error("--start needs --scope")
    if args.probe <= 0:
        ap.error("--probe must be positive")
    if not 1 <= args.channel <= 4:
        ap.error("--channel must be 1-4")

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    pols = ["L-H", "H-L"] if args.polarity == "both" else [args.polarity]
    for pol in pols:
        name, text = _build_mask(
            args.nominal, args.data, pol, sp_min, sp_max, dsp, window, args.level
        )
        (outdir / name).write_bytes(text.encode("ascii"))
        print(outdir / name)
    print(
        f"BRS trigger window {brs_min * NS_PER_S:.1f}-{brs_max * NS_PER_S:.1f} ns"
        + (" (--window)" if window else "")
        + ("" if args.level == GLITCH_LEVEL else f", level {args.level:g} V")
    )
    if args.scope:
        upload(
            args.scope,
            text,
            args.channel,
            args.impedance,
            args.probe,
            args.data,
            args.start,
            args.reset,
            args.collect,
            run_stem(outdir, Path(name).stem),
            args.interval,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
