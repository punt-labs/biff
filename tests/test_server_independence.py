"""The daemon-held server and the CLI import nothing from the in-process server.

The in-process MCP server (``biff.server.app`` and the tools it registers) is
being deleted.  What survives it is the daemon-held server (``biff.server.daemon_*``
and ``biff.server.mcp_assembly``) and the command layer (``biff.commands``), so none
of them may depend on a module that goes.  The import graph is read with ``ast``:
a runtime import and a ``TYPE_CHECKING`` import both count, because both break when
the module is deleted.

``FORBIDDEN`` is the list of modules still on their way out.  It shrinks as the
in-process server is deleted, and is empty when nothing is left to guard against.
``KNOWN_EDGES`` is every import that still crosses, each with the reason it has not
been moved; the test fails on a new crossing and on an entry that is no longer
needed.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Final

import pytest

SRC: Final = Path(__file__).resolve().parents[1] / "src"

# Modules the daemon-held server and the CLI must not depend on.
FORBIDDEN: Final = frozenset(
    {
        "biff.server.app",
        "biff.server.tools._activity",
        "biff.server.tools._descriptions",
        "biff.server.tools._session",
        "biff.server.tools._write_target",
        "biff.server.tools.channel_ack",
        "biff.server.tools.wall",
    }
)

# Importers that must stay free of FORBIDDEN: the package prefix of each.
GUARDED: Final = ("biff.server.daemon_", "biff.server.mcp_assembly", "biff.commands")

_IN_PROCESS_SERVER: Final = "create_server builds the in-process server it wraps"
_STATUS_DISPLAY: Final = (
    "StatusDisplay writes the status file and speaks through vox, imports the layer "
    "baseline records under this module's name and cannot add under another"
)
_ACTIVITY: Final = "track_activity and DISABLED_NOTICE are shared with the tool bodies"
_RESOLVE: Final = "resolve_* helpers are shared with the in-process tool bodies"
_WRITE_TARGET: Final = "WriteRouter is shared with the in-process write tool"

# (importer, imported) -> why the import is still there.
KNOWN_EDGES: Final[dict[tuple[str, str], str]] = {
    ("biff.server.mcp_assembly", "biff.server.app"): _IN_PROCESS_SERVER,
    ("biff.server.daemon_descriptions", "biff.server.tools._descriptions"): (
        _STATUS_DISPLAY
    ),
    ("biff.server.daemon_channel_tools", "biff.server.tools._activity"): _ACTIVITY,
    ("biff.server.daemon_talk_tools", "biff.server.tools._activity"): _ACTIVITY,
    ("biff.server.daemon_tools", "biff.server.tools._activity"): _ACTIVITY,
    ("biff.server.daemon_write_tools", "biff.server.tools._activity"): _ACTIVITY,
    ("biff.commands._talk_relay", "biff.server.tools._session"): _RESOLVE,
    ("biff.commands.finger", "biff.server.tools._session"): _RESOLVE,
    ("biff.commands.write", "biff.server.tools._write_target"): _WRITE_TARGET,
}


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(SRC).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _modules() -> dict[str, Path]:
    return {_module_name(p): p for p in SRC.rglob("*.py")}


def _imported(path: Path, known: frozenset[str]) -> frozenset[str]:
    """Return the biff modules *path* imports, however the import is spelled."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return frozenset(found & known)


def _crossings() -> frozenset[tuple[str, str]]:
    modules = _modules()
    known = frozenset(modules)
    return frozenset(
        (importer, target)
        for importer, path in modules.items()
        if importer.startswith(GUARDED)
        for target in _imported(path, known) & FORBIDDEN
    )


def _described(edges: frozenset[tuple[str, str]]) -> str:
    return "\n".join(f"  {importer} -> {target}" for importer, target in sorted(edges))


def test_the_guarded_modules_import_nothing_that_is_being_deleted() -> None:
    new = _crossings() - KNOWN_EDGES.keys()

    assert not new, f"imports of the in-process server:\n{_described(new)}"


def test_every_known_edge_is_still_there() -> None:
    gone = KNOWN_EDGES.keys() - _crossings()

    assert not gone, f"remove from KNOWN_EDGES:\n{_described(frozenset(gone))}"


@pytest.mark.parametrize("module", sorted(FORBIDDEN))
def test_every_forbidden_module_exists(module: str) -> None:
    assert module in _modules(), f"{module} is gone: drop it from FORBIDDEN"


def test_the_guard_sees_the_modules_it_guards() -> None:
    guarded = {m for m in _modules() if m.startswith(GUARDED)}

    assert {"biff.server.daemon_descriptions", "biff.commands.wall"} <= guarded
