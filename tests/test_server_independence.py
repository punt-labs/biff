"""The daemon-held server and the CLI import nothing from the in-process server.

The in-process MCP server (``biff.server.app`` and the tools it registers) is
being deleted.  What survives it is the daemon-held server (``biff.server.daemon_*``
and ``biff.server.mcp_assembly``) and the command layer (``biff.commands``), so none
of them may depend on a module that goes.

The import graph is read with ``ast``.  A runtime import and a ``TYPE_CHECKING``
import both count, because both break when the module is deleted.  Importing
``a.b.c`` also runs ``a/__init__.py`` and ``a/b/__init__.py``, so every parent
package of an imported name is an edge too, and a package's own ``__init__`` is a
module like any other.

``FORBIDDEN`` is the list of modules still on their way out.  It shrinks as the
in-process server is deleted, and is empty when nothing is left to guard against.
``KNOWN_EDGES`` is every direct import that still crosses, each with the reason it
has not been moved and the unit that removes it; the test fails on a new crossing
and on an entry that is no longer needed.  ``EXPECTED_REACH`` is the same for what
a module loads at import time, however far down: the forbidden modules each root
still reaches.
"""

from __future__ import annotations

import ast
from functools import cache
from pathlib import Path
from typing import Final

import pytest

SRC: Final = Path(__file__).resolve().parents[1] / "src"

# Modules the daemon-held server and the CLI must not depend on.
FORBIDDEN: Final = frozenset(
    {
        "biff.server.app",
        "biff.server.tools._descriptions",
        "biff.server.tools._session",
        "biff.server.tools._tasks",
        "biff.server.tools.channel_ack",
        "biff.server.tools.finger",
        "biff.server.tools.last",
        "biff.server.tools.mesg",
        "biff.server.tools.messaging",
        "biff.server.tools.plan",
        "biff.server.tools.talk",
        "biff.server.tools.tty",
        "biff.server.tools.wall",
        "biff.server.tools.who",
    }
)

# Importers that must stay free of FORBIDDEN: the package prefix of each ...
GUARDED: Final = ("biff.server.daemon_", "biff.server.mcp_assembly", "biff.commands")
# ... and the package ``__init__`` files a guarded module loads, by exact name.
GUARDED_PACKAGES: Final = frozenset({"biff.server", "biff.server.tools"})

_IN_PROCESS_SERVER: Final = (
    "create_server builds the in-process server it wraps; removed by U9"
)
_SERVER_PACKAGE: Final = (
    "the package imports create_server, so any import below biff.server loads the "
    "in-process server; removed by U9"
)
_TOOLS_PACKAGE: Final = (
    "the package registers every in-process tool, so any import below "
    "biff.server.tools loads them; removed by U9"
)

# (importer, imported) -> why the import is still there.
KNOWN_EDGES: Final[dict[tuple[str, str], str]] = {
    ("biff.server.mcp_assembly", "biff.server.app"): _IN_PROCESS_SERVER,
    ("biff.server", "biff.server.app"): _SERVER_PACKAGE,
    **{
        ("biff.server.tools", f"biff.server.tools.{tool}"): _TOOLS_PACKAGE
        for tool in (
            "channel_ack",
            "finger",
            "last",
            "mesg",
            "messaging",
            "plan",
            "talk",
            "tty",
            "wall",
            "who",
        )
    },
}

# Roots whose import closure is checked, and the FORBIDDEN modules each still loads.
# The command layer loads none of them: it is a client of the relay, not of the
# in-process server.  The daemon-held server loads them all through the
# ``biff.server`` package, until the in-process server is deleted.
_EVERYTHING: Final = FORBIDDEN
EXPECTED_REACH: Final[dict[str, frozenset[str]]] = {
    "biff.server.daemon_tools": _EVERYTHING,
    "biff.server.mcp_assembly": _EVERYTHING,
    "biff.commands.wall_broadcast": frozenset(),
    "biff.commands.write": frozenset(),
    "biff.commands.finger": frozenset(),
    "biff.commands._talk_relay": frozenset(),
}


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(SRC).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


@cache
def _modules() -> dict[str, Path]:
    return {_module_name(p): p for p in SRC.rglob("*.py")}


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


def _guarded(module: str) -> bool:
    return module.startswith(GUARDED) or module in GUARDED_PACKAGES


def _crossings() -> frozenset[tuple[str, str]]:
    return frozenset(
        (importer, target)
        for importer, targets in _edges().items()
        if _guarded(importer)
        for target in targets & FORBIDDEN
    )


def _reach(root: str) -> frozenset[str]:
    """Return every module loaded by importing *root*, parent packages included."""
    edges = _edges()
    seen: set[str] = set()
    pending = [root, *_parents(root)]
    while pending:
        module = pending.pop()
        if module in seen or module not in edges:
            continue
        seen.add(module)
        pending.extend(edges[module])
        pending.extend(_parents(module))
    return frozenset(seen)


def _described(edges: frozenset[tuple[str, str]]) -> str:
    return "\n".join(f"  {importer} -> {target}" for importer, target in sorted(edges))


def test_the_guarded_modules_import_nothing_that_is_being_deleted() -> None:
    new = _crossings() - KNOWN_EDGES.keys()

    assert not new, f"imports of the in-process server:\n{_described(new)}"


def _outside_the_server(module: str) -> bool:
    return module != "biff.server" and not module.startswith("biff.server.")


def _server_internals(module: str) -> bool:
    return module == "biff.server.launch" or (
        module == "biff.server.tools" or module.startswith("biff.server.tools.")
    )


def test_nothing_outside_the_server_imports_its_launch_or_its_tools() -> None:
    crossings = frozenset(
        (importer, target)
        for importer, targets in _edges().items()
        if _outside_the_server(importer)
        for target in targets
        if _server_internals(target)
    )

    assert not crossings, f"imports of the server's internals:\n{_described(crossings)}"


def test_every_known_edge_is_still_there() -> None:
    gone = KNOWN_EDGES.keys() - _crossings()

    assert not gone, f"remove from KNOWN_EDGES:\n{_described(frozenset(gone))}"


@pytest.mark.parametrize("root", sorted(EXPECTED_REACH))
def test_a_root_loads_only_the_forbidden_modules_expected_of_it(root: str) -> None:
    reached = _reach(root) & FORBIDDEN

    assert reached == EXPECTED_REACH[root], (
        f"{root} loads {sorted(reached)}, expected {sorted(EXPECTED_REACH[root])}"
    )


@pytest.mark.parametrize("module", sorted(FORBIDDEN))
def test_every_forbidden_module_exists(module: str) -> None:
    assert module in _modules(), f"{module} is gone: drop it from FORBIDDEN"


@pytest.mark.parametrize("root", sorted(EXPECTED_REACH))
def test_every_root_exists(root: str) -> None:
    assert root in _modules(), f"{root} is gone: drop it from EXPECTED_REACH"


def test_the_guard_sees_the_modules_it_guards() -> None:
    guarded = {m for m in _modules() if _guarded(m)}

    assert {
        "biff.server.daemon_descriptions",
        "biff.commands.wall",
        "biff.server",
        "biff.server.tools",
    } <= guarded
