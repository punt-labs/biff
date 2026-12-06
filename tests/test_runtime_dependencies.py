"""Every runtime dependency in pyproject.toml is imported under src/biff."""

from __future__ import annotations

import ast
import re
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _runtime_dependencies() -> list[str]:
    data = tomllib.loads((_ROOT / "pyproject.toml").read_text())
    return [
        _normalize(m.group(0))
        for spec in data["project"]["dependencies"]
        if (m := _NAME.match(spec))
    ]


def _imported_top_levels() -> set[str]:
    tops: set[str] = set()
    for path in (_ROOT / "src" / "biff").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                tops.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                tops.add(node.module.split(".")[0])
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "import_module"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                tops.add(node.args[0].value.split(".")[0])
    return tops


def _import_names(dist: str) -> set[str]:
    # A meta-distribution (fastmcp over fastmcp-slim) owns no files, so
    # packages_distributions omits it; its import name is its own name.
    return {dist.replace("-", "_")} | {
        top
        for top, dists in packages_distributions().items()
        if dist in {_normalize(d) for d in dists}
    }


@pytest.mark.parametrize("dist", _runtime_dependencies())
def test_runtime_dependency_is_imported(dist: str) -> None:
    names = _import_names(dist)
    assert names & _imported_top_levels(), (
        f"{dist} is a runtime dependency but no module under src/biff "
        f"imports any of {sorted(names)}"
    )
