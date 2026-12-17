"""A tinyPFA log's analysis: phase, frequency, ADEV, MDEV, TDEV and steps.

Samples are spaced by the log's tau, read from its header, not by host time,
whose USB and scheduling jitter would read as noise at short tau.  Host UTC
only places events.  Lines a gap row says are missing are filled by straight
lines between the phases either side, and their count reported: the device
kept unwrapping through a host-side gap.

Each channel tag in the log is analyzed alone.  Deviations go out to a tenth
of the run, at octave spacing from tau.  A phase step is a first difference
more than STEP_SIGMAS robust standard deviations from the median; a frequency
step is a change in mean frequency between the windows either side of a
point by as many of its own robust standard deviations, the largest within a
window kept, after the phase steps are taken out.  Outputs go beside the log,
named from its stem.
"""

import csv
import dataclasses
import datetime
import logging
import zoneinfo
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import allantools
import matplotlib

from ee_instruments import csv_comments, plots
from ee_instruments.units import NS_PER_S, PS_PER_S, S_PER_DAY

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import numpy.typing as npt  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

logger = logging.getLogger(__name__)

# How many robust standard deviations make a step.
STEP_SIGMAS = 6.0
# A median absolute deviation times this is a normal distribution's standard
# deviation.
MAD_TO_SIGMA = 1.4826
# The deviations go out to the run's length over this.
RUN_FRACTION = 10
# The header line that gives tau.
TAU_KEY = "tau"
# The reference palette's first two categorical hues.
SERIES_COLORS = ("#257de0", "#f47230")
FIGURE_SIZE = (10, 4)
DPI = 120

Floats = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Channel:
    """One channel's samples, every tau: the UTC of each (None for a filled
    one), its phase in seconds, and the number filled."""

    tag: str
    utc: list[datetime.datetime | None]
    phase_s: Floats
    filled: int


@dataclass(frozen=True)
class Step:
    """A step: its kind (phase or frequency), the sample it is at, its UTC,
    and its size: seconds of phase, or fractional frequency."""

    kind: str
    index: int
    utc: datetime.datetime | None
    size: float


def read_log(path: Path) -> tuple[dict[str, str], list[Channel]]:
    """A log's header, as name to value, and its channels."""
    header: dict[str, str] = {}
    body: list[str] = []
    with path.open(newline="") as f:
        for line in f:
            if line.startswith(csv_comments.COMMENT):
                name, _, value = line[1:].strip().partition(": ")
                header.setdefault(name, value)
            else:
                body.append(line)
    # Per tag: UTCs, phases, and gaps as (position, count).
    times: dict[str, list[datetime.datetime | None]] = {}
    phases: dict[str, list[float]] = {}
    pending_missing = 0
    for row in csv.DictReader(body):
        if row["missing"]:
            pending_missing += int(row["missing"])
            continue
        tag = row["channel"]
        utc = datetime.datetime.fromisoformat(row["utc"])
        phase = float(row["phase_s"])
        tag_times = times.setdefault(tag, [])
        tag_phases = phases.setdefault(tag, [])
        if pending_missing and tag_phases:
            start = tag_phases[-1]
            steps = np.linspace(start, phase, pending_missing + 2)[1:-1]
            tag_phases.extend(steps.tolist())
            tag_times.extend([None] * pending_missing)
        pending_missing = 0
        tag_times.append(utc)
        tag_phases.append(phase)
    channels = [
        Channel(
            tag=tag,
            utc=times[tag],
            phase_s=np.array(phases[tag]),
            filled=sum(t is None for t in times[tag]),
        )
        for tag in sorted(times)
    ]
    return header, channels


def tau_of(header: dict[str, str]) -> float:
    if TAU_KEY not in header:
        raise ValueError("the log's header gives no tau")
    return float(header[TAU_KEY])


def robust_sigma(values: Floats) -> float:
    return float(MAD_TO_SIGMA * np.median(np.abs(values - np.median(values))))


def phase_steps(channel: Channel) -> list[Step]:
    """First differences of phase far from the median."""
    differences = np.diff(channel.phase_s)
    median = float(np.median(differences))
    sigma = robust_sigma(differences)
    if sigma == 0:
        return []
    return [
        Step("phase", int(i) + 1, channel.utc[i + 1], float(differences[i] - median))
        for i in np.flatnonzero(np.abs(differences - median) > STEP_SIGMAS * sigma)
    ]


def without_jumps(channel: Channel, jumps: Sequence[Step]) -> Channel:
    """channel with each phase step taken out of the phase after it, so a
    jump does not read as a change of frequency either side of it."""
    phase = channel.phase_s.copy()
    for jump in jumps:
        phase[jump.index :] -= jump.size
    return dataclasses.replace(channel, phase_s=phase)


def frequency_steps(channel: Channel, *, tau_s: float, window_s: float) -> list[Step]:
    """Changes in mean frequency between the windows either side of each
    point, the largest within a window."""
    window = max(round(window_s / tau_s), 1)
    phase = channel.phase_s
    if len(phase) < 2 * window + 1:
        return []
    # Mean frequency over [i - window, i] against [i, i + window], from phase
    # alone.
    centers = np.arange(window, len(phase) - window)
    before = (phase[centers] - phase[centers - window]) / (window * tau_s)
    after = (phase[centers + window] - phase[centers]) / (window * tau_s)
    change = after - before
    sigma = robust_sigma(change)
    if sigma == 0:
        return []
    candidates = np.flatnonzero(np.abs(change) > STEP_SIGMAS * sigma)
    steps: list[Step] = []
    for i in candidates[np.argsort(-np.abs(change[candidates]))]:
        if all(abs(int(i) - (s.index - window)) > window for s in steps):
            index = int(centers[i])
            steps.append(Step("frequency", index, channel.utc[index], float(change[i])))
    return sorted(steps, key=lambda s: s.index)


def deviation_taus(count: int, tau_s: float) -> Floats:
    """Octave taus from tau_s to a tenth of the run."""
    longest = count * tau_s / RUN_FRACTION
    octaves = int(np.floor(np.log2(longest / tau_s))) if longest >= tau_s else 0
    return np.array([tau_s * 2.0**k for k in range(octaves + 1)])


def deviations(
    phase_s: Floats, tau_s: float
) -> dict[str, tuple[Floats, Floats, Floats, Floats]]:
    """ADEV (overlapping), MDEV and TDEV: each its taus, deviations, errors
    and sample counts."""
    taus = deviation_taus(len(phase_s), tau_s)
    rate = 1.0 / tau_s
    return {
        name: function(phase_s, rate=rate, data_type="phase", taus=taus)
        for name, function in (
            ("adev", allantools.oadev),
            ("mdev", allantools.mdev),
            ("tdev", allantools.tdev),
        )
    }


def _local(utc: datetime.datetime | None, timezone: str | None) -> str:
    if utc is None or timezone is None:
        return ""
    return utc.astimezone(zoneinfo.ZoneInfo(timezone)).isoformat()


def write_steps(
    path: Path, tag: str, steps: Sequence[Step], *, tau_s: float, timezone: str | None
) -> None:
    columns = ["channel", "kind", "utc", "seconds", "size", "unit", "ns_per_day"]
    if timezone is not None:
        columns.insert(3, "local")
    with path.open("a", newline="") as f:
        writer = csv.DictWriter(f, columns)
        if f.tell() == 0:
            f.write(csv_comments.revision())
            writer.writeheader()
        for step in steps:
            phase = step.kind == "phase"
            row = {
                "channel": tag,
                "kind": step.kind,
                "utc": step.utc.isoformat() if step.utc else "",
                "seconds": f"{step.index * tau_s:.1f}",
                "size": f"{step.size * NS_PER_S:.6f}" if phase else f"{step.size:.3e}",
                "unit": "ns" if phase else "fractional",
                "ns_per_day": ""
                if phase
                else f"{step.size * S_PER_DAY * NS_PER_S:.3f}",
            }
            if timezone is not None:
                row["local"] = _local(step.utc, timezone)
            writer.writerow(row)


def write_deviations(
    path: Path, tag: str, results: dict[str, tuple[Floats, Floats, Floats, Floats]]
) -> None:
    names = list(results)
    with path.open("a", newline="") as f:
        writer = csv.writer(f)
        if f.tell() == 0:
            f.write(csv_comments.revision())
            writer.writerow(
                ["channel", "tau_s", "n"]
                + [c for n in names for c in (n, f"{n}_error")]
            )
        taus, _, _, counts = results[names[0]]
        for i, tau in enumerate(taus):
            row = [tag, f"{tau:g}", str(int(counts[i]))]
            for name in names:
                _, devs, errors, _ = results[name]
                row += [f"{devs[i]:.4e}", f"{errors[i]:.4e}"]
            writer.writerow(row)


def _save(fig: Figure, path: Path) -> None:
    fig.tight_layout()
    plots.save(fig, path, dpi=DPI)
    plt.close(fig)
    logger.info("wrote %s", path)


def plot(
    stem: Path,
    channel: Channel,
    steps: Sequence[Step],
    results: dict[str, tuple[Floats, Floats, Floats, Floats]],
    *,
    tau_s: float,
) -> None:
    """Phase less its straight-line fit, frequency, ADEV with MDEV, and TDEV,
    each a PNG."""
    seconds = np.arange(len(channel.phase_s)) * tau_s
    slope, intercept = np.polyfit(seconds, channel.phase_s, 1)
    residual_ns = (channel.phase_s - (slope * seconds + intercept)) * NS_PER_S
    base = f"{stem}_{channel.tag}"

    fig, ax = plt.subplots(figsize=FIGURE_SIZE)
    ax.plot(seconds, residual_ns, color=SERIES_COLORS[0], linewidth=1)
    for step in steps:
        ax.axvline(step.index * tau_s, color="0.6", linewidth=0.8, linestyle=":")
    ax.set(
        xlabel="Time (s)",
        ylabel="Phase less fit (ns)",
        title=f"{channel.tag} phase, fit slope {slope:.3e}",
    )
    ax.grid(alpha=0.3)
    _save(fig, Path(f"{base}_phase.png"))

    fig, ax = plt.subplots(figsize=FIGURE_SIZE)
    frequency = np.diff(channel.phase_s) / tau_s
    ax.plot(seconds[1:], frequency, color=SERIES_COLORS[0], linewidth=0.5)
    ax.set(
        xlabel="Time (s)",
        ylabel="Fractional frequency",
        title=f"{channel.tag} first difference of phase over tau",
    )
    ax.grid(alpha=0.3)
    _save(fig, Path(f"{base}_frequency.png"))

    fig, ax = plt.subplots(figsize=FIGURE_SIZE)
    for color, name in zip(SERIES_COLORS, ("adev", "mdev"), strict=True):
        taus, devs, errors, _ = results[name]
        ax.errorbar(
            taus,
            devs,
            yerr=errors,
            color=color,
            marker="o",
            markersize=4,
            linewidth=2,
            label=name.upper(),
        )
    ax.set(
        xscale="log",
        yscale="log",
        xlabel="Tau (s)",
        ylabel="Deviation",
        title=f"{channel.tag} ADEV and MDEV",
    )
    ax.grid(alpha=0.3, which="both")
    ax.legend()
    _save(fig, Path(f"{base}_adev.png"))

    fig, ax = plt.subplots(figsize=FIGURE_SIZE)
    taus, devs, errors, _ = results["tdev"]
    ax.errorbar(
        taus,
        devs * PS_PER_S,
        yerr=errors * PS_PER_S,
        color=SERIES_COLORS[0],
        marker="o",
        markersize=4,
        linewidth=2,
    )
    ax.set(
        xscale="log",
        yscale="log",
        xlabel="Tau (s)",
        ylabel="TDEV (ps)",
        title=f"{channel.tag} TDEV",
    )
    ax.grid(alpha=0.3, which="both")
    _save(fig, Path(f"{base}_tdev.png"))


def analyze(path: Path, *, step_window_s: float, timezone: str | None) -> None:
    """Write the steps and deviations as CSV, and the plots, beside path."""
    header, channels = read_log(path)
    tau_s = tau_of(header)
    if not channels:
        raise ValueError(f"{path}: no readings")
    stem = path.with_suffix("")
    steps_path = Path(f"{stem}_steps.csv")
    deviations_path = Path(f"{stem}_deviations.csv")
    for output in (steps_path, deviations_path):
        output.unlink(missing_ok=True)
    for channel in channels:
        if channel.filled:
            logger.warning("%s: %d missing samples filled", channel.tag, channel.filled)
        jumps = phase_steps(channel)
        steps = jumps + frequency_steps(
            without_jumps(channel, jumps), tau_s=tau_s, window_s=step_window_s
        )
        results = deviations(channel.phase_s, tau_s)
        write_steps(steps_path, channel.tag, steps, tau_s=tau_s, timezone=timezone)
        write_deviations(deviations_path, channel.tag, results)
        plot(stem, channel, steps, results, tau_s=tau_s)
    logger.info("wrote %s and %s", steps_path, deviations_path)
