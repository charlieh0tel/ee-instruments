"""The revision of ee-instruments that is running, for what it writes: a
plot or a data file says what code made it.

`revision()` is the git commit, abbreviated to `ABBREVIATED_LENGTH`, with
`DIRTY_SUFFIX` when a tracked file differs from it (untracked files, as for
`git describe --dirty`, do not count), when this module is a tracked file of
a git checkout.  Otherwise, as installed from a wheel or with no git, it is
the installed package's version; with neither, `UNKNOWN`.  Neither of those
fails: stderr says which was taken.
"""

import functools
import subprocess
import sys
from importlib import metadata
from pathlib import Path

# The distribution whose version is taken outside a checkout.
PACKAGE = "ee-instruments"
# The hexadecimal digits of the commit given.
ABBREVIATED_LENGTH = 7
# Appended to the commit when a tracked file differs from it.
DIRTY_SUFFIX = "+dirty"
# The revision with neither a checkout nor an installed package.
UNKNOWN = "unknown"
# What a file calls the revision that wrote it.
NAME = "revision"
# This file, whose checkout is asked.
SOURCE = Path(__file__).resolve()


def _git(source: Path, *arguments: str) -> str:
    """A git command's output, run in `source`'s directory.  Raises
    OSError without git, CalledProcessError for a failure."""
    done = subprocess.run(
        ["git", "-C", str(source.parent), *arguments],
        capture_output=True,
        check=True,
        text=True,
    )
    return done.stdout.strip()


@functools.cache
def revision(source: Path = SOURCE) -> str:
    """The running revision, as the module says, of the checkout `source`
    is a tracked file of."""
    try:
        _git(source, "ls-files", "--error-unmatch", source.name)
        commit = _git(source, "rev-parse", f"--short={ABBREVIATED_LENGTH}", "HEAD")
        changed = _git(source, "status", "--porcelain", "--untracked-files=no")
    except (OSError, subprocess.CalledProcessError) as error:
        print(
            f"provenance: {source} is not of a git checkout ({error})", file=sys.stderr
        )
    else:
        return commit + DIRTY_SUFFIX if changed else commit
    try:
        version = metadata.version(PACKAGE)
    except metadata.PackageNotFoundError:
        print(f"provenance: {PACKAGE} is not installed: {UNKNOWN}", file=sys.stderr)
        return UNKNOWN
    print(f"provenance: the installed {PACKAGE} {version}", file=sys.stderr)
    return version


def labeled() -> str:
    """The running revision, after its name, for a comment line."""
    return f"{NAME}: {revision()}"
