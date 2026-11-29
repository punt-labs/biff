"""Guard: a `biff mcp` launch with a relay flag names its transport.

``biff mcp`` defaults to the daemon transport, which refuses ``--data-dir`` and
``--relay-url``.  A test or script that starts the process with either flag only
works when it pins the in-process transport, and a pin made in pytest does not
reach a child started through a client library that builds its own environment.
The file that launches must say ``BIFF_MCP_TRANSPORT`` where it launches.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_THIS = Path(__file__).resolve()
_RELAY_FLAGS = frozenset({"--data-dir", "--relay-url"})
_SHELL_LAUNCH = re.compile(r"\bbiff mcp\b.*--(?:data-dir|relay-url)")


def _strings(node: ast.List | ast.Tuple) -> set[str]:
    return {
        e.value
        for e in node.elts
        if isinstance(e, ast.Constant) and isinstance(e.value, str)
    }


def _launches_with_relay_flag(path: Path) -> bool:
    """Whether *path* builds the argv of a ``biff mcp`` process with a relay flag.

    A Python argv is a list naming ``biff``, ``mcp`` and a flag; the in-process
    CLI runner's list starts at ``mcp``, so it is not a launch.
    """
    text = path.read_text(encoding="utf-8")
    if path.suffix != ".py":
        return bool(_SHELL_LAUNCH.search(text))
    return any(
        {"biff", "mcp"} <= (words := _strings(node)) and words & _RELAY_FLAGS
        for node in ast.walk(ast.parse(text))
        if isinstance(node, ast.List | ast.Tuple)
    )


def _launchers() -> list[Path]:
    roots = (_ROOT / "tests", _ROOT / "scripts", _ROOT / ".github" / "workflows")
    suffixes = {".py", ".sh", ".yml"}
    return sorted(
        p
        for root in roots
        for p in root.rglob("*")
        if p.is_file() and p.suffix in suffixes and p.resolve() != _THIS
        if _launches_with_relay_flag(p)
    )


@pytest.mark.parametrize("path", _launchers(), ids=lambda p: str(p.relative_to(_ROOT)))
def test_a_launch_with_a_relay_flag_names_its_transport(path: Path) -> None:
    assert "BIFF_MCP_TRANSPORT" in path.read_text(encoding="utf-8"), (
        f"{path.relative_to(_ROOT)} starts `biff mcp` with --data-dir or "
        "--relay-url but never sets BIFF_MCP_TRANSPORT: the daemon transport is "
        "the default and refuses both flags.  Set BIFF_MCP_TRANSPORT=inprocess in "
        "the launched process's environment, or start a real biffd and drop the flag"
    )


def test_the_guard_finds_the_launches_it_guards() -> None:
    names = {p.name for p in _launchers()}

    assert {"test_poc.py", "_client.py", "test_default_transport.py"} <= names
