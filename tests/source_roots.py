"""The directories that hold the ``biff`` namespace's source.

``biff`` is a namespace shared by several distributions: the main one under
``src`` and one under ``packages/<name>/src`` for each split-out distribution.
A test that reads the source reads every portion, so a module that moved to
another distribution is still found.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOTS: tuple[Path, ...] = (ROOT / "src", *sorted(ROOT.glob("packages/*/src")))


def biff_modules() -> list[str]:
    """Return every dotted module of the namespace, with the package files."""
    found: list[tuple[str, str]] = []
    for root in SOURCE_ROOTS:
        for path in (root / "biff").rglob("*.py"):
            relative = path.relative_to(root)
            parts = list(relative.with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            if len(parts) > 1:
                found.append((str(relative), ".".join(parts)))
    return [name for _, name in sorted(found)]


def relative_to_namespace(path: Path) -> str:
    """Return ``path`` relative to the ``biff`` directory of its source root."""
    for root in SOURCE_ROOTS:
        if path.is_relative_to(root / "biff"):
            return path.relative_to(root / "biff").as_posix()
    raise ValueError(path)


def biff_files() -> list[Path]:
    """Return every ``.py`` file of the namespace."""
    return [
        path for root in SOURCE_ROOTS for path in sorted((root / "biff").rglob("*.py"))
    ]
