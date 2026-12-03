"""Import every module in the repository.

The dependency list in pyproject.toml is derived from what the code imports,
so importing everything is what verifies it; in particular the two modules
under rf_sensors/runs are the only consumers of matplotlib, pandas and
pyarrow. Every module here is __main__-guarded, so importing them performs
no I/O.
"""

import importlib
import pathlib
import pkgutil

import pytest

import ee_instruments

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Scripts outside the package, which import as top-level modules: the plotting
# scripts in rf_sensors/runs and the bench scripts. [tool.pytest.ini_options]
# pythonpath puts both on sys.path.
SEARCH_DIRS = (ROOT / "rf_sensors" / "runs", ROOT / "bench")

# Module names: every module of the package, then one per .py file in
# SEARCH_DIRS.
MODULES = [
    f"{ee_instruments.__name__}.{module.name}"
    for module in pkgutil.iter_modules(ee_instruments.__path__)
] + [path.stem for d in SEARCH_DIRS for path in sorted(d.glob("*.py"))]


@pytest.mark.parametrize("module", MODULES)
def test_import(module: str) -> None:
    importlib.import_module(module)
