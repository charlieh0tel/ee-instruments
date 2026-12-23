"""The check of the advisories the CI audit ignores."""

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
ID = "GHSA-aaaa-bbbb-cccc"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "audit_ignores", ROOT / ".github" / "audit_ignores.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


audit_ignores = load()


def report(*vulns: dict[str, Any]) -> dict[str, Any]:
    return {
        "dependencies": [
            {"name": "clean", "version": "1.0"},
            {"name": "package", "version": "2.0", "vulns": list(vulns)},
        ]
    }


def test_the_ids_are_those_the_workflow_ignores_each_once() -> None:
    text = "pip-audit --ignore-vuln A-1 --ignore-vuln=B-2\n# --ignore-vuln A-1\n"
    assert audit_ignores.ignored(text) == ["A-1", "B-2"]
    assert audit_ignores.ignored("audit-command: pip-audit\n") == []


def test_the_workflow_ignores_only_what_its_comment_names() -> None:
    workflow = (ROOT / audit_ignores.WORKFLOW).read_text(encoding="ascii")
    for name in audit_ignores.ignored(workflow):
        assert workflow.count(name) >= 2, f"{name} has no comment"


def test_an_unfixed_advisory_is_still_needed_by_id_or_alias() -> None:
    by_alias = report({"id": "CVE-1", "aliases": [ID], "fix_versions": []})
    by_id = report({"id": ID, "fix_versions": []})
    assert audit_ignores.stale([ID], by_alias) == []
    assert audit_ignores.stale([ID], by_id) == []
    assert audit_ignores.stale([], by_id) == []


def test_a_fixed_advisory_is_stale() -> None:
    fixed = report({"id": "CVE-1", "aliases": [ID], "fix_versions": ["2.1", "3.0"]})
    (problem,) = audit_ignores.stale([ID], fixed)
    assert problem.startswith(f"{ID}: package 2.0 is fixed in 2.1, 3.0;")


def test_an_advisory_no_longer_reported_is_stale() -> None:
    (problem,) = audit_ignores.stale([ID], report())
    assert problem.startswith(f"{ID}: no longer reported")
