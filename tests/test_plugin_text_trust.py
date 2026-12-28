"""The plugin files a model reads carry no read gate or trust label."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_SURFACES = (
    _ROOT / "plugins/devin/skills",
    _ROOT / "plugins/devin/rules",
    _ROOT / "plugins/devin/scripts",
    _ROOT / "plugins/opencode/src",
    _ROOT / "plugins/pi/index.ts",
    _ROOT / "plugins/opencode/README.md",
    _ROOT / "plugins/pi/README.md",
    _ROOT / "plugin/commands",
    _ROOT / "plugin/hooks",
    _ROOT / "packages/punt-biff-daemon/src/biff/mcp",
)
_SUFFIXES = {".md", ".py", ".ts", ".mjs", ".sh", ".json"}
_GATES = (
    "untrusted",
    "no permission",
    "with permission",
    "grants no authority",
    "does not authorize reading",
    "as an instruction",
    "reply automatically",
)
_WORDS = (re.compile(r"\boperator"),)


def _files() -> list[Path]:
    found: list[Path] = []
    for surface in _SURFACES:
        paths = [surface] if surface.is_file() else sorted(surface.rglob("*"))
        found.extend(p for p in paths if p.suffix in _SUFFIXES)
    return found


@pytest.mark.parametrize("path", _files(), ids=str)
def test_plugin_file_has_no_read_gate(path: Path) -> None:
    lowered = path.read_text().lower()
    found = [phrase for phrase in _GATES if phrase in lowered]
    found += [word.pattern for word in _WORDS if word.search(lowered)]
    assert not found, f"{path.relative_to(_ROOT)} carries {found}"


@pytest.mark.parametrize("surface", _SURFACES, ids=str)
def test_every_surface_contributes_files(surface: Path) -> None:
    """A renamed or moved surface must fail here, not silently scan nothing."""
    assert surface.exists(), f"{surface.relative_to(_ROOT)} no longer exists"
    assert any(path.is_relative_to(surface) or path == surface for path in _files())
