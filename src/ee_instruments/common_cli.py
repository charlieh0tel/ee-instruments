"""The verbs every instrument's command has whatever its class, defined
once, here.

    COMMAND ... identify
    COMMAND ... errors

`add_verbs()` adds them to a command's verbs.  `identify` prints the
instrument's identity; `errors` prints the errors read, and so cleared,
when the connection opened, then those queued since.  Every command has
`status` too, but what it prints is the model's, or its class's builder's.
"""

import argparse
from collections.abc import Callable
from typing import Any

from ee_instruments.cli import print_errors, print_identity

# The verbs, as add_verbs() adds them.
VERBS = ("identify", "errors")
IDENTIFY_HELP = "print the *IDN? answer"
ERRORS_HELP = "print and empty the error queue"


def add_verbs(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    *,
    run: Callable[[argparse.Namespace], None] | None = None,
    identify: Callable[[Any, argparse.Namespace], None] = print_identity,
    identify_help: str = IDENTIFY_HELP,
    errors_help: str = ERRORS_HELP,
) -> None:
    """The verbs, each with its `act` default, called with the instrument
    and the arguments.  `run` is their `run` default, for a command whose
    verbs open the instrument themselves; `identify` is what the identify
    verb does.  The helps are for a model that has no *IDN? or error
    queue."""
    for name, act, summary in zip(
        VERBS, (identify, print_errors), (identify_help, errors_help), strict=True
    ):
        verb = verbs.add_parser(name, help=summary)
        verb.set_defaults(act=act)
        if run is not None:
            verb.set_defaults(run=run)
