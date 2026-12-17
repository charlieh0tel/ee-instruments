"""What the CAN FD tools share: bit rates and their labels, the BRS
trigger window, probing polarity and its options, Ctrl-C between queries,
and a timed run's polling and files.

A polarity is how the differential probe sees the bus: `L-H`, dominant
low (+ lead on CAN_L), or `H-L`, dominant high (+ lead on CAN_H).
"""

import argparse
import contextlib
import csv
import re
import signal
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from datetime import datetime
from pathlib import Path
from types import FrameType
from typing import TypeVar

from ee_instruments import csv_comments
from ee_instruments.keysight_mso import Input
from ee_instruments.units import NS_PER_S

# Default glitch trigger and decode level magnitude, V (Keysight's mask
# files); its sign follows the polarity.
GLITCH_LEVEL = 0.7
# The polarities, the first the default.
POLARITIES = ("L-H", "H-L")
# --impedance choices -> the scope's inputs, DC coupled.
IMPEDANCES = {"50": Input.DC_FIFTY, "1M": Input.DC_ONE_MEG}
# The scope's inputs.
CHANNELS = range(1, 5)

# (shortest, longest) recessive BRS pulse the glitch trigger accepts, s.
Window = tuple[float, float]
# A row poll() collects, whatever sample() returns.
Row = TypeVar("Row")

# An unsigned decimal number, as one group: '5', '2.5', '5.', '.5'.
_NUMBER = r"([0-9]+(?:\.[0-9]*)?|\.[0-9]+)"


def parse_rate(text: str) -> int:
    """'500k', '1M', '2.5M', '2000000' -> bits/s."""
    m = re.fullmatch(rf"\s*{_NUMBER}\s*([kKmM]?)(?:bps)?\s*", text)
    if not m:
        raise argparse.ArgumentTypeError(f"bad bit rate: {text!r}")
    mult = {"": 1, "k": 1e3, "m": 1e6}[m.group(2).lower()]
    return round(float(m.group(1)) * mult)


def parse_window(text: str) -> Window:
    """'820-900' (ns) -> (820e-9, 900e-9) seconds."""
    m = re.fullmatch(rf"\s*{_NUMBER}\s*-\s*{_NUMBER}\s*(?:ns)?\s*", text)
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


def brs_window(
    nominal: float, data: float, sp_min: float, sp_max: float, dsp: float
) -> Window:
    """(shortest, longest) recessive BRS pulse, in seconds."""
    tail = (1 - dsp) / data
    return sp_min / nominal + tail, sp_max / nominal + tail


def dominant_sign(polarity: str) -> int:
    """The sign of a dominant bit's differential voltage: +1 for H-L, -1
    for L-H."""
    return 1 if polarity == "H-L" else -1


def add_input_arguments(parser: argparse.ArgumentParser) -> None:
    """--channel, --impedance and --probe: the scope input the probe is on."""
    parser.add_argument(
        "--channel",
        type=int,
        choices=CHANNELS,
        default=CHANNELS[0],
        help=f"scope input with the probe (default {CHANNELS[0]})",
    )
    parser.add_argument(
        "--impedance",
        choices=IMPEDANCES,
        default="50",
        help="scope input impedance: 50 for the differential probe, 1M for the "
        "wavegen self-test (default 50)",
    )
    parser.add_argument(
        "--probe",
        type=float,
        default=10.0,
        metavar="RATIO",
        help="probe attenuation, N for N:1, for a probe the scope doesn't "
        "identify (default 10); 1 for the wavegen self-test",
    )


@contextlib.contextmanager
def interrupt_flag() -> Iterator[Callable[[], bool]]:
    """Within, Ctrl-C sets a flag, which the function yielded answers,
    instead of raising KeyboardInterrupt: raised inside a query, that would
    leave the answer unread, to be taken for the next query's."""
    interrupted = False

    def on_sigint(signum: int, frame: FrameType | None) -> None:
        nonlocal interrupted
        interrupted = True

    previous = signal.signal(signal.SIGINT, on_sigint)
    try:
        yield lambda: interrupted
    finally:
        signal.signal(signal.SIGINT, previous)


def poll(
    seconds: float, interval: float, sample: Callable[[float], tuple[Row, str]]
) -> list[Row]:
    """Call sample(wall_s) -> (csv_row, status_line) every interval for seconds
    (math.inf: until Ctrl-C), showing the line; returns the rows."""
    tty = sys.stdout.isatty()
    rows: list[Row] = []
    with interrupt_flag() as interrupted:
        start = time.monotonic()
        while not interrupted():
            remaining = seconds - (time.monotonic() - start)
            if remaining <= 0:
                break
            time.sleep(min(interval, remaining))
            row, line = sample(time.monotonic() - start)
            rows.append(row)
            print("\r" + line if tty else line, end="" if tty else "\n", flush=True)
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
        f.write(csv_comments.revision())
        out = csv.writer(f)
        out.writerow(header)
        out.writerows(rows)
    print(csv_path)
    png_path = stem.parent / f"{stem.name}.png"
    png = screenshot()
    with open(png_path, "xb") as f:
        f.write(png)
    print(png_path)
