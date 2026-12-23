"""Check that each advisory the CI audit ignores still has to be.

The audit command in .github/workflows/ci.yml names them, as
`--ignore-vuln ID`.  This runs pip-audit over the environment without them
and fails for an ID that pip-audit no longer reports, or reports with a
fixed version: uv.lock is then to be updated and the ID taken out of
ci.yml.  Run from the repository's root: `uv run --with pip-audit python
.github/audit_ignores.py`.
"""

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

WORKFLOW = Path(".github/workflows/ci.yml")
IGNORE_PATTERN = re.compile(r"--ignore-vuln[ =](\S+)")


def ignored(workflow: str) -> list[str]:
    """The advisory IDs a workflow's text ignores, in order, each once."""
    return list(dict.fromkeys(IGNORE_PATTERN.findall(workflow)))


def stale(ids: list[str], report: dict[str, Any]) -> list[str]:
    """What is wrong with each of `ids` given pip-audit's JSON `report`, a
    line each; none if every one is still reported with no fixed version."""
    # ID or alias -> (package, version, fixed versions)
    found: dict[str, tuple[str, str, list[str]]] = {}
    for dependency in report["dependencies"]:
        for vuln in dependency.get("vulns", []):
            for name in (vuln["id"], *vuln.get("aliases", [])):
                found[name] = (
                    dependency["name"],
                    dependency["version"],
                    vuln["fix_versions"],
                )
    problems = []
    for name in ids:
        if name not in found:
            problems.append(f"{name}: no longer reported; take it out of {WORKFLOW}")
            continue
        package, version, fixes = found[name]
        if fixes:
            problems.append(
                f"{name}: {package} {version} is fixed in {', '.join(fixes)};"
                f" update uv.lock and take it out of {WORKFLOW}"
            )
    return problems


def main() -> int:
    ids = ignored(WORKFLOW.read_text(encoding="ascii"))
    # pip-audit exits 1 when it finds anything; the report says what.
    done = subprocess.run(
        ["pip-audit", "--format", "json"],
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    )
    try:
        report = json.loads(done.stdout)
    except json.JSONDecodeError:
        print(f"pip-audit gave no report (exit {done.returncode})", file=sys.stderr)
        return 2
    problems = stale(ids, report)
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print(f"still needed: {', '.join(ids) or 'nothing ignored'}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
