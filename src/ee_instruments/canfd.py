"""What the CAN FD tools share: bit rates and their labels, the BRS
trigger window and what it must not hold (`window_conflict()`), probing
polarity and its options, Ctrl-C between queries,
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

# Longest run of equal bits the stuff rule allows.
MAX_RUN_BITS = 5
# Most recessive data-phase bits that run into the CRC delimiter: the last
# CRC bit and the fixed stuff bit before it, which is the complement of the
# bit before that.
MAX_CRC_TAIL_BITS = 2
# Two pulse widths this close are the same, s: a pulse on the window's edge
# is in it.
WIDTH_TOLERANCE_S = 1e-12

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


def crc_delimiter(nominal: float, data: float, sp: float, dsp: float) -> float:
    """The recessive CRC delimiter, s, at a nominal sample point (the rate
    switches back at its sample point): longest at the lowest."""
    return dsp / data + (1 - sp) / nominal


def _ns(*seconds: float) -> str:
    """A width, or a range of widths, in whole nanoseconds."""
    return "-".join(f"{s * NS_PER_S:.0f}" for s in seconds) + " ns"


def window_conflict(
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
        shortest = crc_delimiter(nominal, data, sp_max, dsp) + bits / data
        longest = crc_delimiter(nominal, data, sp_min, dsp) + bits / data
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
