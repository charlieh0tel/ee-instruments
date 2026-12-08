"""Import every module in the repository.

The dependency list in pyproject.toml is derived from what the code imports,
so importing everything is what verifies it; in particular the two modules
under rf_sensors/runs are the only consumers of pandas and pyarrow, and
with phase_noise.plot(), which imports it when called, of matplotlib. Every
module here is __main__-guarded, so importing them performs no I/O.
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


# The modules that drive one instrument, each with the resource its commands
# and bench scripts open unless told.
DRIVERS = [
    "hp_33120a",
    "hp_34401a",
    "hp_436a",
    "hp_53132a",
    "hp_5334",
    "hp_8560e",
    "hp_8662a",
    "hp_8753a",
    "keithley_2015",
    "keysight_53230a",
    "keysight_mso",
    "rs_smb100a",
]


@pytest.mark.parametrize("driver", DRIVERS)
def test_a_driver_module_has_a_default_resource(driver: str) -> None:
    module = importlib.import_module(f"{ee_instruments.__name__}.{driver}")
    assert module.DEFAULT_RESOURCE.endswith(("::INSTR", "::SOCKET"))


def test_a_bench_script_opens_its_drivers_default_resource() -> None:
    bench = ROOT / "bench"
    assert sorted(path.stem for path in bench.glob("*.py")) == sorted(
        driver for driver in DRIVERS if (bench / f"{driver}.py").exists()
    )
    for path in bench.glob("*.py"):
        text = path.read_text()
        assert "DEFAULT_RESOURCE" in text, path
        assert '"TCPIP::' not in text, path
