"""Keep ``docs/design/module-split.csv`` equal to the modules under ``src/biff``.

The file says which distribution and subpackage each module moves to when the
single ``punt-biff`` package is split.  A module added, renamed or deleted
without a row here would leave the list describing code that no longer exists,
so the two are compared on every run.
"""

from __future__ import annotations

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SPLIT = ROOT / "docs/design/module-split.csv"
GRID_MAP = ROOT / "docs/design/grid-map.csv"

DISTRIBUTIONS = frozenset(
    {
        "punt-biff-wire",
        "punt-biff-client",
        "punt-biff-cli",
        "punt-biff-daemon",
        "punt-biff-mcp",
        "punt-biff-hooks",
        "punt-biff-testing",
    }
)
SUBPACKAGES = {
    "punt-biff-wire": {"wire"},
    "punt-biff-client": {"link"},
    "punt-biff-cli": {"cli", "commands"},
    "punt-biff-daemon": {"app", "operations", "stores", "domain"},
    "punt-biff-mcp": {"mcp"},
    "punt-biff-hooks": {"plugins"},
    "punt-biff-testing": {"testing"},
}


def _modules() -> set[str]:
    found: set[str] = set()
    for path in (SRC / "biff").rglob("*.py"):
        parts = list(path.relative_to(SRC).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        found.add(".".join(parts))
    return found


def _rows() -> list[dict[str, str]]:
    with SPLIT.open(newline="") as handle:
        return list(csv.DictReader(handle))


def test_every_module_has_exactly_one_row() -> None:
    names = [row["module"] for row in _rows()]

    assert sorted(names) == sorted(_modules())


def test_every_row_names_a_distribution_and_one_of_its_subpackages() -> None:
    bad = [
        row["module"]
        for row in _rows()
        if row["distribution"] not in DISTRIBUTIONS
        or row["subpackage"] not in SUBPACKAGES[row["distribution"]]
    ]

    assert bad == []


def test_a_judgement_row_gives_its_reason() -> None:
    bare = [
        row["module"]
        for row in _rows()
        if row["judgement"] == "yes" and not row["reason"]
    ]

    assert bare == []


def test_the_component_and_ring_columns_repeat_the_grid_map() -> None:
    with GRID_MAP.open(newline="") as handle:
        grid = {
            row["module"]: (row["component"], row["ring"])
            for row in csv.DictReader(handle)
        }

    differing = [
        row["module"]
        for row in _rows()
        if row["module"] in grid
        and grid[row["module"]] != (row["component"], row["ring"])
    ]

    assert differing == []
