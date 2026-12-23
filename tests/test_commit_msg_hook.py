"""Tests for .githooks/commit-msg, by its `--messages` and `--identities`."""

import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parent.parent / ".githooks" / "commit-msg"
# The hook's exit statuses.
PASSED = 0
REFUSED = 1


def run(option: str, text: str, tmp_path: Path) -> int:
    """The hook's exit status for a file of `text`."""
    file = tmp_path / "checked"
    file.write_text(text)
    return subprocess.run(
        ["sh", str(HOOK), option, str(file)], capture_output=True, check=False
    ).returncode


@pytest.mark.parametrize(
    ("message", "status"),
    [
        ("scpi: a fix\n", PASSED),
        ("hook: refuses a Co-Authored-By trailer\n", PASSED),
        ("# Co-Authored-By: A Bot <bot@example.com>\nscpi: a fix\n", PASSED),
        ("scpi: a fix\n\nCo-Authored-By: A Bot <bot@example.com>\n", REFUSED),
        ("scpi: a fix\n\n  claude-session: 0123\n", REFUSED),
        ("scpi: a fix\n\nGenerated with [Claude Code]\n", REFUSED),
        ("scpi: a fix, see claude.ai/code\n", REFUSED),
        ("scpi: a fix by bot@anthropic.com\n", REFUSED),
    ],
)
def test_messages(message: str, status: int, tmp_path: Path) -> None:
    assert run("--messages", message, tmp_path) == status


@pytest.mark.parametrize(
    ("identities", "status"),
    [
        ("A Person <person@example.com> 0 +0000\n", PASSED),
        ("Claude Shannon <shannon@example.com> 0 +0000\n", PASSED),
        ("Claude <claude@example.com> 0 +0000\n", REFUSED),
        ("Claude Code <code@example.com> 0 +0000\n", REFUSED),
        ("claude[bot] <bot@users.noreply.example.com> 0 +0000\n", REFUSED),
        ("A Person <person@mail.anthropic.com> 0 +0000\n", REFUSED),
        ("Anthropic Bot <bot@example.com> 0 +0000\n", REFUSED),
        (
            "A Person <person@example.com> 0 +0000\nClaude <bot@example.com> 0 +0000\n",
            REFUSED,
        ),
    ],
)
def test_identities(identities: str, status: int, tmp_path: Path) -> None:
    assert run("--identities", identities, tmp_path) == status
