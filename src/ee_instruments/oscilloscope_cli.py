"""The oscilloscopes' command line: the core verb every member's command
has, defined once, here (issue #301).

    COMMAND ... acquire [FILE] [--channel N]... [--samples N] ...

`add_acquire()` adds it to a command's verbs and returns its parser, to
which the command adds its model's own options (a rate or a timebase, a
trigger).  `--channel` is repeated for each channel recorded, by default
the first; `--samples` is the record's length.

`output()` makes FILE, which must not exist, before the record is taken,
or gives standard output, and `write_csv()` writes the records there as
CSV: after the revision comment (csv_comments), a row a sample, its time
in seconds and each channel's volts.  A record that is not taken leaves no
FILE.
"""

import argparse
import csv
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

from ee_instruments import csv_comments
from ee_instruments.sampled import Waveform

# The core verb, as add_acquire() adds it.
VERB = "acquire"


def add_acquire(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    *,
    channels: Sequence[int],
    samples_help: str,
    samples_required: bool = True,
    epilog: str | None = None,
) -> argparse.ArgumentParser:
    """The acquire verb, with FILE, `--channel` of `channels` and
    `--samples`; its parser, for the model's options and its `run`."""
    verb = verbs.add_parser(
        VERB, help="one record of the scope's channels, as CSV", epilog=epilog
    )
    verb.add_argument("file", nargs="?", type=Path, help="default: standard output")
    verb.add_argument(
        "--channel",
        type=int,
        action="append",
        choices=channels,
        help=f"repeated for each; default {channels[0]}",
    )
    verb.add_argument(
        "--samples",
        type=int,
        required=samples_required,
        metavar="N",
        help=samples_help,
    )
    verb.set_defaults(first_channel=channels[0])
    return verb


def selected_channels(args: argparse.Namespace) -> list[int]:
    """The channels `--channel` names, or the first."""
    channels: list[int] = args.channel or [args.first_channel]
    return channels


def write_csv(out: TextIO, records: Mapping[int, Waveform]) -> None:
    """The records as CSV: the revision comment, then a row a sample, its
    time, s, and each channel's volts."""
    out.write(csv_comments.revision())
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["time_s", *(f"channel{channel}_v" for channel in records)])
    first = next(iter(records.values()))
    columns = [record.volts for record in records.values()]
    for at, moment in enumerate(first.times):
        writer.writerow([repr(float(moment)), *(repr(float(c[at])) for c in columns)])


@contextmanager
def output(args: argparse.Namespace) -> Iterator[TextIO]:
    """Where the records are written: FILE, made now, which must not
    exist, or standard output.  For the record to be taken within, so that
    a FILE that cannot be made is found before it.  A FILE made is removed
    if anything is raised within: it holds no record."""
    file: Path | None = args.file
    if file is None:
        yield sys.stdout
        return
    out = file.open("x", newline="")
    try:
        with out:
            yield out
    except BaseException:
        file.unlink()
        raise
