"""Import every module in the repository.

The dependency list in pyproject.toml is derived from what the code imports,
so importing everything is what verifies it; in particular the two modules
under rf_sensors/runs are the only consumers of pandas and pyarrow, and
with phase_noise.plot(), which imports it when called, of matplotlib. Every
module here is __main__-guarded, so importing them performs no I/O.
"""

import ast
import importlib
import pathlib
import pkgutil
import re

import pytest

import ee_instruments
from ee_instruments.config import Config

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


# The modules that drive one instrument, each with its table in the site's
# settings, which its commands and bench scripts read unless told.
DRIVERS = [
    "hp_33120a",
    "hp_34401a",
    "hp_4263b",
    "hp_436a",
    "hp_53132a",
    "hp_5334",
    "hp_8560e",
    "hp_8662a",
    "hp_8753a",
    "hp_e3631a",
    "hp_e4418b",
    "keithley_2015",
    "keysight_33500b",
    "keysight_53230a",
    "keysight_b2901a",
    "keysight_mso",
    "rs_smb100a",
    "siglent_ssa3000x",
    "tiny_gtc",
]

# A VISA resource name, or a serial port: an address, which is the site's.
ADDRESS = re.compile(r"(TCPIP\d*::|GPIB\d*::|USB\d*::|ASRL)\S|/dev/tty")
# Where the repository's code is, from its root: the package, the scripts
# and the skills' and the workflows' scripts.  The tests are not: their
# fakes have addresses.
CODE_DIRS = ("src", "bench", "rf_sensors/runs", ".claude/skills", ".github")


@pytest.mark.parametrize("driver", DRIVERS)
def test_a_driver_module_has_a_resource_in_the_example_settings(
    driver: str, site_settings: Config
) -> None:
    module = importlib.import_module(f"{ee_instruments.__name__}.{driver}")
    assert driver == module.CONFIG_SECTION
    assert site_settings.resource(driver).endswith(("::INSTR", "::SOCKET"))


def test_a_bench_script_opens_its_drivers_resource_in_the_settings() -> None:
    bench = ROOT / "bench"
    assert sorted(path.stem for path in bench.glob("*.py")) == sorted(
        driver for driver in DRIVERS if (bench / f"{driver}.py").exists()
    )
    for path in bench.glob("*.py"):
        text = path.read_text()
        assert "Config.load().resource(CONFIG_SECTION)" in text, path


def _strings(tree: ast.Module) -> list[str]:
    """The string constants of a module, but for docstrings."""
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(
            node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
        )
        and node.body
        and isinstance(node.body[0], ast.Expr)
    }
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
    ]


def _code_files(root: pathlib.Path) -> list[pathlib.Path]:
    """The Python files under a checkout's `CODE_DIRS`."""
    return sorted(path for d in CODE_DIRS for path in (root / d).rglob("*.py"))


def test_code_files_are_those_under_the_code_directories(
    tmp_path: pathlib.Path,
) -> None:
    kept = [tmp_path / d / "below" / "code.py" for d in CODE_DIRS]
    for path in [*kept, tmp_path / "tests" / "code.py", tmp_path / "code.py"]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    assert _code_files(tmp_path) == sorted(kept)


@pytest.mark.parametrize(
    "path", _code_files(ROOT), ids=lambda p: str(p.relative_to(ROOT))
)
def test_no_code_holds_an_address(path: pathlib.Path) -> None:
    tree = ast.parse(path.read_text())
    assert [text for text in _strings(tree) if ADDRESS.search(text)] == []
