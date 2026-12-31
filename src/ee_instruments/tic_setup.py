"""Set a time-interval counter up for 1 PPS from what the scope sees of each edge.

    tic_setup --scope RESOURCE --counter RESOURCE [--model 53230A|53132A]
        [--scope-channels 1,2] [--fraction 0.5] --impedance Z1,Z2
        [--reference internal|external] [--readings 3]
    tic_setup --levels V1,V2 --counter RESOURCE [--model ...] --impedance Z1,Z2
        [--reference internal|external]
    tic_setup --channel 1|2 --scope RESOURCE --counter RESOURCE
        [--scope-channels 1,2] [--fraction 0.5] --impedance Z1,Z2
    tic_setup --channel 1|2 --levels V1,V2 --counter RESOURCE --impedance Z1,Z2

--scope and --counter take a VISA resource, or the instrument's name in the
settings (--config; ee_instruments.config).
An option with a value per counter channel takes channel 1's, then 2's.

A scope channel that is off is an error.  A running scope is stopped while it
measures, so that every value is of one acquisition, then run again; its
measurement thresholds are set to the standard 10, 50 and 90%, and nothing
else is changed.  An edge it cannot measure is an error that says
which part, and what volts the screen shows.

Reads each counter channel's top, base and 10-90% rise time from the Keysight
InfiniiVision scope channel showing the same line (--scope-channels), and
reports them, the scope channel's input impedance (it cannot see an inline
terminator) and the level a fraction of the way up
each edge: its midpoint by default (ITU-T G.703, section 19).  A fixed
threshold is crossed early on a slow edge and late on a fast one, so a time
interval between a fast and a slow edge depends on it; the report shows by how
much at one fixed threshold.  The scope gives edge shapes only: its leads to
the counters are not matched, so it says nothing of the offsets between them.

Then configures the counter for a time interval from
channel 1 to channel 2 at those levels, rising edges, DC coupling and each
channel's input impedance, then reads each channel's settings back, prints
them, and takes a few readings.  A setting the counter refuses is an error;
one it has otherwise than asked (a level by more than its rounding) is a
warning on stderr.  An error (a level from the scope beyond the counter's
range, a refused setting, another model, no valid external reference, a
timebase that reads back otherwise, no answer) is a line on stderr and an
exit status of 1; a level beyond the range is found before the counter is
opened.  The impedances have no default: each depends on how the
line is cabled and terminated, so every run states them.  The scope
measures each line loaded as the counter's input is before the run: an
input whose impedance the run changes is a warning on stderr, since its
level is of the edge at the old load, and a second run measures it at the
new one.
The timebase is printed as read back.  --reference sets it too, and checks
an external reference; without it the counter's timebase is left as it is
(on a 53132A, whose reset turns automatic selection on, a source selected
with it off is set again and, if external, checked).
--levels gives the levels instead, for lines the scope does not see.

--channel C measures and sets counter channel C alone: its settings only, no
abort or reset, so the other channel stays as it is.  A running measurement
does not: opening the counter sends a device clear, which aborts it on a
53230A (53220A-53230A programmer's reference, p. 15) and ends a query
waiting for one on a 53132A (53131-90044, p. 4-31).  It prints that channel
as read back, warns likewise, and takes no readings.  It sets no timebase:
--reference or --readings with it is refused.
"""

import argparse
import logging
import sys
from collections.abc import Callable
from typing import TypeVar

from ee_instruments import cli
from ee_instruments.hp_53132a import HP53132A
from ee_instruments.keysight_53230a import Keysight53230A
from ee_instruments.keysight_mso import Edge, Impedance, KeysightMSO
from ee_instruments.scpi import InstrumentError
from ee_instruments.tic import (
    CHANNELS,
    IMPEDANCES_OHM,
    LEVEL_DECIMALS,
    LEVEL_TOLERANCE_V,
    MAX_LEVEL_V,
    Channel,
    ChannelState,
    Coupling,
    Function,
    Measurement,
    Reference,
    Slope,
    TimeIntervalCounter,
    describe,
)
from ee_instruments.units import NS_PER_S, SI_EPILOG, arguments, si_number

logger = logging.getLogger(__name__)

# The 10-90% rise time covers this much of the swing.
RISE_FRACTION = 0.8
# The single level for both channels that the report compares against.
FIXED_THRESHOLD_V = 1.0
MIDPOINT = 0.5
DEFAULT_READINGS = 3
# The float error allowed, as a fraction, in a level the counter has rounded
# by exactly half its step.
ROUNDING_SLACK = 1e-9
# The scope's analog channels.
SCOPE_CHANNELS = range(1, 5)
# The fields a channel as read back must have as asked; its level may differ
# by the counter's rounding.
COMPARED = (
    "slope",
    "coupling",
    "impedance_ohm",
    "attenuation",
    "low_pass",
    "noise_rejection",
)
# --reference -> timebase.
REFERENCES = cli.choices(Reference)
# A per-channel option's value type.
T = TypeVar("T")
# How the report shows a scope channel's input impedance.
SCOPE_IMPEDANCES = {Impedance.FIFTY: "50", Impedance.ONE_MEG: "1M"}
# --model -> driver.
COUNTERS: dict[str, type[TimeIntervalCounter]] = {
    cls.MODEL: cls for cls in (Keysight53230A, HP53132A)
}


def _lead_s(edge: Edge, threshold: float, fraction: float) -> float:
    """How long before its `fraction` point the edge crosses `threshold`,
    taken as a straight line through its 10% and 90% points; negative when
    it crosses after."""
    full_swing_s = edge.rise_s / RISE_FRACTION
    return (edge.level(fraction) - threshold) / (edge.top - edge.base) * full_swing_s


def _ti_error_s(edges: dict[int, Edge], threshold: float, fraction: float) -> float:
    """A channel 1 to channel 2 time interval at one `threshold` less the
    interval between the edges' `fraction` points: each edge is caught its
    lead early."""
    return _lead_s(edges[1], threshold, fraction) - _lead_s(
        edges[2], threshold, fraction
    )


def measure(
    scope: KeysightMSO, scope_channels: dict[int, int]
) -> tuple[dict[int, Edge], dict[int, Impedance]]:
    """Each counter channel's edge, all of one acquisition, and the input
    impedance of its scope channel.  Raises ValueError for a scope channel
    that is off or an edge the scope cannot measure."""
    impedances = {}
    for c, s in scope_channels.items():
        state = scope.channel(channel=s)
        if not state.display:
            raise ValueError(f"CHAN{s}: off on the scope: turn it on")
        impedances[c] = state.impedance
    with scope.held():
        return {c: scope.edge(s) for c, s in scope_channels.items()}, impedances


def report(
    edges: dict[int, Edge],
    scope_channels: dict[int, int],
    impedances: dict[int, Impedance],
    fraction: float,
) -> list[str]:
    """Each counter channel's edge as its scope channel shows it, that
    channel's input impedance, the edge's level at `fraction`, and the fixed
    threshold's error."""
    fixed = FIXED_THRESHOLD_V
    header = (
        f"counter  scope  ohm  base V  top V  rise ns  level V ({fraction:.0%})"
        f"  {fixed} V crossed"
    )
    lines = [header]
    for c, e in edges.items():
        lead_ns = _lead_s(e, fixed, fraction) * NS_PER_S
        lines.append(
            f"CH{c}      CH{scope_channels[c]}"
            f"    {SCOPE_IMPEDANCES[impedances[c]]}   {e.base:+.2f}   {e.top:+.2f}"
            f"   {e.rise_s * NS_PER_S:5.1f}    {e.level(fraction):.3f}"
            f"            {lead_ns:+.2f} ns early"
        )
    if edges.keys() != set(CHANNELS):
        return lines
    error_ns = _ti_error_s(edges, fixed, fraction) * NS_PER_S
    lines.append(
        f"at {fixed} V on both, the time interval reads {error_ns:+.2f} ns"
        f" against the {fraction:.0%} points"
    )
    return lines


def _per_channel(
    what: str, convert: Callable[[str], T]
) -> Callable[[str], dict[int, T]]:
    """An argparse type for `X1,X2`: a value for each counter channel."""

    def parse(text: str) -> dict[int, T]:
        try:
            values = [convert(v) for v in text.split(",")]
        except ValueError as error:
            raise argparse.ArgumentTypeError(f"{what} {text!r}: {error}") from error
        if len(values) != len(CHANNELS):
            raise argparse.ArgumentTypeError(f"{what} {text!r}: one per channel")
        return dict(zip(CHANNELS, values, strict=True))

    return parse


def _scope_channel(text: str) -> int:
    """A scope channel number, 1-4."""
    if (number := int(text)) not in SCOPE_CHANNELS:
        raise ValueError(f"no scope channel {number}")
    return number


def level(text: str) -> float:
    """A level in volts, within the counters' range at x1 attenuation."""
    if abs(volts := si_number(text)) > MAX_LEVEL_V:
        raise ValueError(f"beyond +/-{MAX_LEVEL_V} V")
    return volts


def impedance(text: str) -> float:
    """An input impedance in ohms that both counters have."""
    if (ohms := si_number(text)) not in IMPEDANCES_OHM:
        raise ValueError(f"not one of {', '.join(f'{z:g}' for z in IMPEDANCES_OHM)}")
    return ohms


parse_levels = _per_channel("levels", level)
parse_impedances = _per_channel("impedances", impedance)
parse_scope_channels = _per_channel("scope channels", _scope_channel)


def _parse_fraction(text: str) -> float:
    try:
        fraction = float(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"fraction {text!r}: {error}") from error
    if not 0 < fraction < 1:
        raise argparse.ArgumentTypeError(f"fraction {text!r}: need 0 < F < 1")
    return fraction


def channel(level_v: float, impedance_ohm: float) -> Channel:
    return Channel(level_v, Slope.POSITIVE, Coupling.DC, impedance_ohm)


def differences(wanted: Channel, actual: ChannelState) -> list[str]:
    """Where a channel as the counter has it is not as wanted."""
    found = []
    if actual.auto_level:
        found.append("auto level on")
    # From the level as sent, to the millivolt, which is what the counter
    # rounded.
    sent_v = round(wanted.level_v, LEVEL_DECIMALS)
    tolerance_v = LEVEL_TOLERANCE_V * wanted.attenuation * (1 + ROUNDING_SLACK)
    if abs(actual.level_v - sent_v) > tolerance_v:
        found.append(f"level_v {actual.level_v}, not {wanted.level_v}")
    found.extend(
        f"{name} {has}, not {want}"
        for name in COMPARED
        if (has := getattr(actual, name)) != (want := getattr(wanted, name))
    )
    return found


def _report_channel(counter: TimeIntervalCounter, c: int, wanted: Channel) -> None:
    """Print counter channel `c` as read back, and warn of each difference
    from `wanted`."""
    actual = counter.channel_state(c)
    print(f"{counter.MODEL} has {describe(c, actual)}")
    for difference in differences(wanted, actual):
        logger.warning("%s CH%d: %s", counter.MODEL, c, difference)


def _report_reference(counter: TimeIntervalCounter) -> None:
    """Print the timebase as read back."""
    print(f"{counter.MODEL} has timebase {counter.reference().name.lower()}")


def _warn_of_loads(
    counter: TimeIntervalCounter, args: argparse.Namespace, loads: dict[int, float]
) -> None:
    """Warn of each channel whose impedance, `loads`, was not --impedance's
    when the scope measured its line."""
    for c, ohms in loads.items():
        if ohms != args.impedance[c]:
            logger.warning(
                "%s CH%d: its level is of an edge the scope measured with the"
                " input at %g ohm, set to %g ohm since; run again for the level"
                " at this load",
                counter.MODEL,
                c,
                ohms,
                args.impedance[c],
            )


def _set_up(
    counter: TimeIntervalCounter, args: argparse.Namespace, levels: dict[int, float]
) -> None:
    """Set the counter, or with --channel one input of it, to `levels`, and
    print what it has; the whole counter then takes the readings.  Levels
    from the scope are of lines loaded as the inputs were: each input's
    impedance is read before anything is set, and one that changes is
    warned of."""
    # Counter channel -> its impedance when the scope measured.
    loads = {c: counter.impedance_ohm(c) for c in levels} if args.levels is None else {}
    if args.channel is not None:
        c = args.channel
        wanted = channel(levels[c], args.impedance[c])
        counter.set_channel(c, wanted)
        _report_channel(counter, c, wanted)
        _warn_of_loads(counter, args, loads)
        return
    start, stop = (channel(levels[c], args.impedance[c]) for c in CHANNELS)
    reference = None if args.reference is None else REFERENCES[args.reference]
    measurement = Measurement(start, stop, reference)
    counter.configure(measurement)
    if not (function := counter.function()).startswith(Function.TIME_INTERVAL):
        logger.warning("%s: function %s", counter.MODEL, function)
    _report_reference(counter)
    for c, wanted in measurement.channels().items():
        _report_channel(counter, c, wanted)
    _warn_of_loads(counter, args, loads)
    for _ in range(args.readings):
        ti = counter.read_ti()
        print("no measurement" if ti is None else f"TI {ti:.12e} s")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__,
        epilog=SI_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_config_argument(p)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--scope",
        help="VISA resource of the scope seeing both lines, or its name in --config",
    )
    source.add_argument(
        "--levels", type=parse_levels, help="channel 1's and 2's levels, V1,V2"
    )
    p.add_argument(
        "--scope-channels",
        type=parse_scope_channels,
        default=dict(zip(CHANNELS, CHANNELS, strict=True)),
        help="the scope channels showing counter channels 1 and 2, S1,S2",
    )
    p.add_argument(
        "--counter",
        required=True,
        help="VISA resource of the counter, or its name in --config",
    )
    p.add_argument("--model", choices=sorted(COUNTERS), default=Keysight53230A.MODEL)
    p.add_argument(
        "--fraction",
        type=_parse_fraction,
        default=MIDPOINT,
        help="where on each edge to trigger, 0-1",
    )
    p.add_argument(
        "--impedance",
        type=parse_impedances,
        required=True,
        help="counter input impedances, ohms, Z1,Z2: as the lines are terminated",
    )
    p.add_argument(
        "--reference",
        choices=sorted(REFERENCES),
        help="set the counter's timebase; left as it is without this",
    )
    p.add_argument(
        "--channel",
        type=int,
        choices=CHANNELS,
        help="set this counter channel alone: no reset or readings",
    )
    p.add_argument(
        "--readings",
        type=int,
        help=f"how many readings to take after (default {DEFAULT_READINGS})",
    )
    args = p.parse_args(arguments(argv))
    if args.channel is not None:
        for option in ("reference", "readings"):
            if getattr(args, option) is not None:
                p.error(f"--channel sets one input alone: it takes no --{option}")
    elif args.readings is None:
        args.readings = DEFAULT_READINGS
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    # Both looked up before either is opened.
    args.counter = cli.named_resource(args.counter, args)
    if args.scope:
        args.scope = cli.named_resource(args.scope, args)
    selected = CHANNELS if args.channel is None else (args.channel,)
    levels = args.levels
    if levels is None:
        with KeysightMSO.at(args.scope) as scope:
            edges, impedances = measure(
                scope, {c: args.scope_channels[c] for c in selected}
            )
        lines = report(edges, args.scope_channels, impedances, args.fraction)
        print("\n".join(lines))
        levels = {c: e.level(args.fraction) for c, e in edges.items()}
    for c, volts in levels.items():
        if abs(volts) > MAX_LEVEL_V:
            logger.error(
                "CH%d: level %.3f V is beyond the counter's +/-%s V",
                c,
                volts,
                MAX_LEVEL_V,
            )
            return 1
    try:
        with COUNTERS[args.model].at(args.counter) as counter:
            _set_up(counter, args, levels)
    except (InstrumentError, TimeoutError) as error:
        logger.error("%s", error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
