"""Extend the merge base's layer table with the modules a pull request adds.

The design ratchet measures layers against the merge base's table when a reviewed
``layers-policy-change`` label is set, so a relabel does not read as new findings.
A pull request that moves modules gives them new names, and the base table does
not list them, so each would read as an unlayered module.  This adds every prefix
the head table lists and the base table does not, under the layer the head puts it
in, and leaves every prefix the base already lists where the base has it.

Usage: ``base_layers.py BASE_PYPROJECT HEAD_PYPROJECT`` rewrites the first file.
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["extend", "main"]


def _layers(text: str) -> dict[str, list[str]]:
    """Return each layer's prefixes from a ``pyproject.toml`` text."""
    tool = cast("dict[str, object]", tomllib.loads(text).get("tool", {}))
    ratchet = cast("dict[str, object]", tool.get("oo-ratchet", {}))
    layers = cast("dict[str, dict[str, list[str]]]", ratchet.get("layers", {}))
    return {name: list(table.get("prefixes", [])) for name, table in layers.items()}


def extend(base: str, head: str) -> str:
    """Return *base* with the prefixes only *head* lists added to their layers."""
    known = {p for prefixes in _layers(base).values() for p in prefixes}
    lines = base.splitlines(keepends=True)
    for layer, prefixes in _layers(head).items():
        header = f"[tool.oo-ratchet.layers.{layer}]\n"
        if header not in lines:
            continue
        start = lines.index(header)
        opener = next(
            i for i in range(start, len(lines)) if lines[i].startswith("prefixes = [")
        )
        added = [f'    "{p}",\n' for p in prefixes if p not in known]
        lines[opener + 1 : opener + 1] = added
    return "".join(lines)


def main(argv: Sequence[str]) -> int:
    """Rewrite the base table ``argv[1]`` using the head table ``argv[2]``."""
    target = Path(argv[1])
    target.write_text(extend(target.read_text(), Path(argv[2]).read_text()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
