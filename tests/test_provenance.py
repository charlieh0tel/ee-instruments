"""Tests of provenance: the running revision, in a git checkout made for
each test, and outside one."""

import re
import subprocess
from importlib import metadata
from pathlib import Path

import pytest

from ee_instruments import provenance

# The environment variables that point git at a repository other than the
# one its directory is in, as `git rev-parse --local-env-vars` lists them.
# Git sets some for the commands it runs, as `git rebase --exec` does.
GIT_LOCAL_ENVIRONMENT = subprocess.run(
    ["git", "rev-parse", "--local-env-vars"],
    capture_output=True,
    check=True,
    text=True,
).stdout.split()


@pytest.fixture(autouse=True)
def uncached() -> None:
    provenance.revision.cache_clear()


def without_git_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in GIT_LOCAL_ENVIRONMENT:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test's git commands in its own checkout, whatever repository
    the environment names."""
    without_git_environment(monkeypatch)


def git(where: Path, *arguments: str) -> str:
    done = subprocess.run(
        [
            "git",
            "-C",
            str(where),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            *arguments,
        ],
        capture_output=True,
        check=True,
        text=True,
    )
    return done.stdout.strip()


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """A tracked file of a checkout of one commit."""
    git(tmp_path, "init", "-q")
    path = tmp_path / "module.py"
    path.write_text("one\n", encoding="ascii")
    git(tmp_path, "add", "module.py")
    git(tmp_path, "commit", "-q", "-m", "one")
    return path


def test_a_checkout_made_leaves_the_environments_repository_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    git(decoy, "init", "-q")
    monkeypatch.setenv("GIT_DIR", str(decoy / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(decoy))
    without_git_environment(monkeypatch)
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    git(checkout, "init", "-q")
    (checkout / "module.py").write_text("one\n", encoding="ascii")
    git(checkout, "add", "module.py")
    git(checkout, "commit", "-q", "-m", "one")
    assert git(decoy, "rev-list", "--all") == ""
    assert git(checkout, "rev-list", "--all")


def test_a_clean_checkout_is_its_abbreviated_commit(source: Path) -> None:
    commit = git(source.parent, "rev-parse", "HEAD")
    said = provenance.revision(source)
    assert said == commit[: provenance.ABBREVIATED_LENGTH]
    assert re.fullmatch(r"[0-9a-f]{7}", said)


def test_a_changed_tracked_file_is_dirty(source: Path) -> None:
    source.write_text("two\n", encoding="ascii")
    commit = git(source.parent, "rev-parse", "--short=7", "HEAD")
    assert provenance.revision(source) == commit + provenance.DIRTY_SUFFIX


def test_an_untracked_file_is_not_dirty(source: Path) -> None:
    (source.parent / "new.py").write_text("new\n", encoding="ascii")
    assert not provenance.revision(source).endswith(provenance.DIRTY_SUFFIX)


def test_an_untracked_source_is_the_installed_version(
    source: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """As a wheel installed in a checkout's ignored .venv is."""
    stray = source.parent / "stray.py"
    stray.write_text("stray\n", encoding="ascii")
    assert provenance.revision(stray) == metadata.version(provenance.PACKAGE)
    err = capsys.readouterr().err
    assert "is not of a git checkout" in err
    assert f"the installed {provenance.PACKAGE}" in err


def test_without_git_the_installed_version(
    source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "")
    assert provenance.revision(source) == metadata.version(provenance.PACKAGE)


def test_with_neither_unknown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def missing(name: str) -> str:
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(metadata, "version", missing)
    assert provenance.revision(tmp_path / "nowhere.py") == provenance.UNKNOWN
    assert "is not installed" in capsys.readouterr().err


def test_labeled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provenance, "revision", lambda: "abc1234")
    assert provenance.labeled() == "revision: abc1234"


def test_this_checkout(capsys: pytest.CaptureFixture[str]) -> None:
    """The tests' own source: a commit, dirty or not, in a checkout."""
    assert re.fullmatch(r"[0-9a-f]{7}(\+dirty)?", provenance.revision())
    assert not capsys.readouterr().err
