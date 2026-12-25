"""The import contracts and strict mypy settings in the root pyproject.toml catch a planted bad
module (ADR-0010)."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A copy of the packages and the real contracts, so a bad module never enters the repo."""
    for package in ("analytics", "api", "tools", "workers"):
        ignore = shutil.ignore_patterns("__pycache__")
        shutil.copytree(ROOT / package, tmp_path / package, ignore=ignore)
    shutil.copy(ROOT / "pyproject.toml", tmp_path)
    return tmp_path


def lint_imports(tree: Path) -> tuple[int, str]:
    command = [str(Path(sys.executable).with_name("lint-imports")), "--no-cache", "--no-logo"]
    result = subprocess.run(command, cwd=tree, capture_output=True, text=True)
    return result.returncode, result.stdout + result.stderr


def test_clean_tree_passes(tree: Path) -> None:
    code, output = lint_imports(tree)
    assert code == 0 and "2 kept, 0 broken" in output, output


@pytest.mark.parametrize(
    ("path", "source", "broken"),
    [
        ("analytics/bad.py", "import numpy\n", "analytics.bad -> numpy"),
        (
            "analytics/lots/bad.py",
            "from analytics.numeric import to_float\n",
            "analytics.lots.bad -> analytics.numeric",
        ),
        ("analytics/bad.py", "import quantstats_lumi\n", "analytics.bad -> quantstats_lumi"),
        ("tools/bad.py", "import numpy\n", "tools.bad -> numpy"),
        ("api/bad.py", "def f():\n    import pandas\n", "api.bad -> pandas"),
    ],
)
def test_planted_bad_module_fails(tree: Path, path: str, source: str, broken: str) -> None:
    bad = tree / path
    bad.parent.mkdir(exist_ok=True)
    (bad.parent / "__init__.py").touch()
    bad.write_text(source)
    code, output = lint_imports(tree)
    assert code == 1 and broken in output, output


def test_mypy_is_strict_in_every_money_zone(tmp_path: Path) -> None:
    shutil.copy(ROOT / "pyproject.toml", tmp_path)
    (tmp_path / "conftest.py").touch()
    zones = ("analytics", "api", "tools", "workers")
    for zone in zones:
        (tmp_path / zone).mkdir()
        (tmp_path / zone / "__init__.py").touch()
        (tmp_path / zone / "bad.py").write_text("def f(amount): ...\n")
    command = [sys.executable, "-m", "mypy", "--cache-dir=/dev/null"]
    output = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True).stdout
    assert [zone for zone in zones if f"{zone}/bad.py:1: error" not in output] == [], output


def test_money_allows_only_the_standard_library(tree: Path) -> None:
    with (tree / "analytics" / "money.py").open("a") as file:
        file.write("import pydantic\n")
    code, output = lint_imports(tree)
    assert code == 1 and "analytics.money -> pydantic" in output, output
