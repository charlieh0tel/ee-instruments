"""The counters' command line: the core verb every member's command has,
defined once, here (issue #301).

    COMMAND ... read [--channel N] [--count N] [--timeout S] ...

`add_read()` adds it to a command's verbs and returns its parser, to which
the command adds its model's own options and its action.  `--channel` is
there where the counter has more than one, by default the first;
`--count` is how many readings, by default 1; `--timeout` bounds the wait,
for each reading or for all, as the model's help says, by default the
model's.  `print_reading()` prints a reading on a line, `none` for no
reading.

`read` is the one core verb: how a counter is configured (its functions,
inputs, gate and arming) and what its `status` reads differ by model, so
each command has its own; and so does how a reading is taken (the next of
a counter that measures on, or one restarted for it).
"""

import argparse
from collections.abc import Sequence

from ee_instruments.units import SI_EPILOG, si_number

# The core verb, as add_read() adds it.
VERB = "read"
# What print_reading() prints for no reading.
NO_READING = "none"


def add_channel(verb: argparse.ArgumentParser, channels: Sequence[int]) -> None:
    """`--channel`, one of `channels`, by default the first."""
    verb.add_argument(
        "--channel",
        type=int,
        choices=channels,
        default=channels[0],
        help=f"the channel (default {channels[0]})",
    )


def add_read(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    *,
    summary: str,
    timeout_help: str,
    channels: Sequence[int] = (),
) -> argparse.ArgumentParser:
    """The read verb, `summary` its help, with `--channel` of `channels`
    where there is more than one, `--count` and `--timeout`; its parser,
    for the model's options and its action."""
    verb = verbs.add_parser(VERB, help=summary, epilog=SI_EPILOG)
    if len(channels) > 1:
        add_channel(verb, channels)
    verb.add_argument("--count", type=int, default=1, metavar="N")
    verb.add_argument("--timeout", type=si_number, metavar="S", help=timeout_help)
    return verb


def print_reading(value: float | None) -> None:
    """A reading on a line, as it is, or NO_READING for None; each as it
    comes."""
    print(NO_READING if value is None else repr(value), flush=True)
