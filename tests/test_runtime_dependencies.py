"""Every runtime dependency in pyproject.toml is imported under src/biff."""

from __future__ import annotations

import ast
import re
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path

import pytest

from tests.source_roots import biff_files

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


def _prefixes(dotted: str) -> set[str]:
    """Return every leading part of a dotted name: ``a``, ``a.b``, ``a.b.c``."""
    parts = dotted.split(".")
    return {".".join(parts[:i]) for i in range(1, len(parts) + 1)}


def _imported_top_levels() -> set[str]:
    tops: set[str] = set()
    for path in biff_files():
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    tops.update(_prefixes(alias.name))
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                tops.update(_prefixes(node.module))
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "import_module"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                tops.update(_prefixes(node.args[0].value))
    return tops


def _workspace_modules(dist: str) -> set[str]:
    """Return the module names a workspace member declares, else nothing."""
    for path in _ROOT.glob("packages/*/pyproject.toml"):
        data = tomllib.loads(path.read_text())
        if _normalize(data["project"]["name"]) == dist:
            return set(data["tool"]["uv"]["build-backend"]["module-name"])
    return set()


def _import_names(dist: str) -> set[str]:
    # A meta-distribution (fastmcp over fastmcp-slim) owns no files, so
    # packages_distributions omits it; its import name is its own name.
    return {dist.replace("-", "_"), *_workspace_modules(dist)} | {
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


def test_daemon_modules_read_the_daemon_distribution_version() -> None:
    """A wheel installed alone has no ``punt-biff`` metadata to read."""
    root = Path("packages/punt-biff-daemon/src")
    offenders = [
        path.as_posix()
        for path in sorted(root.rglob("*.py"))
        if re.search(r"pkg_version\(\s*[\"']punt-biff[\"']", path.read_text())
    ]
    assert offenders == []
