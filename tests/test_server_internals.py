"""Only the server package imports its launch module and its tool modules.

``biff.mcp.launch`` builds the server process and ``biff.mcp.tools`` holds
the tools registered on it.  Code outside ``biff.mcp`` (the command layer, the
CLI, biffd) must reach the server through ``biff.mcp.entrypoints`` instead, so
it never depends on how the server is assembled.

The import graph is read with ``ast``.  A runtime import and a ``TYPE_CHECKING``
import both count.  Importing ``a.b.c`` also runs ``a/__init__.py`` and
``a/b/__init__.py``, so every parent package of an imported name is an edge too.
"""

from __future__ import annotations

import ast
from functools import cache
from pathlib import Path

from tests.source_roots import SOURCE_ROOTS


def _module_name(root: Path, path: Path) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


@cache
def _modules() -> dict[str, Path]:
    return {
        _module_name(root, p): p for root in SOURCE_ROOTS for p in root.rglob("*.py")
    }


def _parents(name: str) -> frozenset[str]:
    """Return the packages that run when *name* is imported, as module names."""
    parts = name.split(".")
    return frozenset(".".join(parts[:n]) for n in range(1, len(parts)))


def _imported(path: Path, known: frozenset[str]) -> frozenset[str]:
    """Return the biff modules *path* imports, with the packages that import runs."""
    named: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            named.add(node.module)
            named.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            named.update(alias.name for alias in node.names)
    found = {n for n in named if n in known}
    for name in tuple(found):
        found |= _parents(name)
    return frozenset(found & known)


@cache
def _edges() -> dict[str, frozenset[str]]:
    modules = _modules()
    known = frozenset(modules)
    return {m: _imported(p, known) - {m} for m, p in modules.items()}


def _outside_the_server(module: str) -> bool:
    return module != "biff.mcp" and not module.startswith("biff.mcp.")


def _server_internals(module: str) -> bool:
    return module == "biff.mcp.launch" or (
        module == "biff.mcp.tools" or module.startswith("biff.mcp.tools.")
    )


def _described(edges: frozenset[tuple[str, str]]) -> str:
    return "\n".join(f"  {importer} -> {target}" for importer, target in sorted(edges))


def test_nothing_outside_the_server_imports_its_launch_or_its_tools() -> None:
    crossings = frozenset(
        (importer, target)
        for importer, targets in _edges().items()
        if _outside_the_server(importer)
        for target in targets
        if _server_internals(target)
    )

    assert not crossings, f"imports of the server's internals:\n{_described(crossings)}"


def test_the_guard_sees_the_modules_it_guards() -> None:
    internals = {m for m in _modules() if _server_internals(m)}

    assert {
        "biff.mcp.launch",
        "biff.mcp.tools",
        "biff.mcp.tools.poll_config",
    } <= internals
