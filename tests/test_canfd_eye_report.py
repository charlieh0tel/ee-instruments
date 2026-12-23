"""Tests for the canfd-eye-report skill's build_report.py."""

import importlib.util
from pathlib import Path
from types import ModuleType

from ee_instruments.canfd import save_run

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / ".claude" / "skills" / "canfd-eye-report"
# A run's CSV header, as canfd_eye_test saves it.
HEADER = ["wall_s", "test_s", "tested", "failed", "failure_rate"]


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "build_report", SKILL / "build_report.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_load_rows_reads_a_run_as_save_run_writes_it(tmp_path: Path) -> None:
    stem = tmp_path / "run"
    rows = [("1.0", "0.9", 100, 0, "0.000000"), ("2.0", "1.9", 200, 1, "0.005000")]
    save_run(stem, HEADER, rows, lambda: b"png")
    assert (tmp_path / "run.csv").read_text().startswith("# revision: ")
    assert load().load_rows(str(tmp_path / "run.csv")) == [
        {"wall_s": 1.0, "test_s": 0.9, "tested": 100, "failed": 0, "rate": 0.0},
        {"wall_s": 2.0, "test_s": 1.9, "tested": 200, "failed": 1, "rate": 0.005},
    ]
