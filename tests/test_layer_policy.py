"""Pin the component x ring layer policy so a relabel or a widened import is reviewed.

The gate (``make check-layers``) only sees imports.  Moving a module to
another layer, or widening a layer's ``imports``, changes which imports are
violations without touching any code, so both are asserted here.  The rules
are stated once, in :func:`derive_imports`; the pyproject table must equal
what they produce, and ``docs/design/grid-map.csv`` must agree with the table.
"""

from __future__ import annotations

import ast
import csv
import json
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import cast

import pytest
from oo_ratchet.core.domain.declared_layers import DeclaredLayers

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
EXPECTED_MAP = Path(__file__).with_name("layer_map.json")
CLIENT_REACH = Path(__file__).with_name("client_reach.json")
GRID_MAP = ROOT / "docs/design/grid-map.csv"
RINGS_TOML = ROOT / ".punt-labs/oo-ratchet/rings.toml"

COMPONENTS = ("core", "client", "daemon", "tools")
RINGS = ("domain", "application", "adapters", "entry")
TESTING = "testing"
ADAPTER_PREFIX = "tools_adapters_"


def _cell(layer: str) -> tuple[str, str]:
    """Return the ``(component, ring)`` a layer name stands for."""
    component, _, rest = layer.partition("_")
    return component, rest.split("_")[0]


def _is_cell(layer: str) -> bool:
    """Whether ``layer`` is ``testing`` or a ``<component>_<ring>`` grid cell."""
    component, ring = _cell(layer)
    extra = layer.count("_") > 1
    return layer == TESTING or (
        component in COMPONENTS
        and ring in RINGS
        and (not extra or layer.startswith(ADAPTER_PREFIX))
    )


def derive_imports(layers: Iterable[str]) -> dict[str, frozenset[str]]:
    """Return each layer's allowed imports under the grid rules.

    A layer ``(C, R)`` imports every layer ``(C', R')`` with ``C'`` in
    ``{C, core}`` and ``R'`` at or inside ``R``.  ``tools_entry`` also imports
    every client and daemon layer, because the CLI is what wires ``biff mcp``
    and ``biffd``.  No production layer imports ``testing``; ``testing``
    imports every production layer.  Adapters depend on biff and never the
    reverse: only ``tools_entry`` (and ``testing``) import a
    ``tools_adapters_<tool>`` layer, so one adapter cannot import another.
    """
    names = sorted(n for n in layers if _is_cell(n))
    derived: dict[str, frozenset[str]] = {}
    for name in names:
        if name == TESTING:
            derived[name] = frozenset(n for n in names if n != name)
            continue
        component, ring = _cell(name)
        allowed: set[str] = set()
        for other in names:
            if other in (name, TESTING):
                continue
            other_component, other_ring = _cell(other)
            inside = RINGS.index(other_ring) <= RINGS.index(ring)
            if inside and other_component in (component, "core"):
                allowed.add(other)
            if name == "tools_entry" and other_component in ("client", "daemon"):
                allowed.add(other)
        if name != "tools_entry":
            allowed -= {n for n in names if n.startswith(ADAPTER_PREFIX)}
        derived[name] = frozenset(allowed)
    return derived


def _layer_table() -> dict[str, object]:
    """Return the raw ``[tool.oo-ratchet.layers]`` table."""
    config = tomllib.loads((ROOT / "pyproject.toml").read_text())
    return cast("dict[str, object]", config["tool"]["oo-ratchet"]["layers"])


def _specs() -> dict[str, dict[str, list[str]]]:
    """Return ``{layer: {"prefixes": [...], "imports": [...]}}``."""
    return cast("dict[str, dict[str, list[str]]]", _layer_table())


def _modules() -> list[str]:
    """Return every dotted module under ``src/biff`` except the root."""
    names: list[str] = []
    for path in sorted((SRC / "biff").rglob("*.py")):
        parts = list(path.relative_to(SRC).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        if len(parts) > 1:
            names.append(".".join(parts))
    return names


def _grid_rows() -> list[dict[str, str]]:
    with GRID_MAP.open(newline="") as handle:
        return list(csv.DictReader(handle))


def _adapter_tool(module: str) -> str:
    """Return the tool whose adapter package holds ``module``, or ``""``.

    An adapter is a package under ``biff/plugins/``; a plain module there,
    such as ``plugins/contract.py``, is shared plugin code, not an adapter.
    """
    parts = module.split(".")
    if parts[:2] != ["biff", "plugins"] or len(parts) < 3:
        return ""
    return parts[2] if (SRC / "biff" / "plugins" / parts[2]).is_dir() else ""


def _grid_layer(row: dict[str, str]) -> str:
    """Return the layer name a grid-map row stands for."""
    if row["component"] == TESTING:
        return TESTING
    if tool := _adapter_tool(row["module"]):
        return f"{ADAPTER_PREFIX}{tool}"
    return f"{row['component']}_{row['ring']}"


def test_every_module_keeps_its_layer() -> None:
    declared = DeclaredLayers(_layer_table())
    actual = {module: declared.layer(module) for module in _modules()}
    expected = json.loads(EXPECTED_MAP.read_text())
    assert actual == expected, (
        "a module changed layer; review the relabel, then regenerate "
        "tests/layer_map.json"
    )


def test_layer_imports_match_the_grid_rules() -> None:
    specs = _specs()
    actual = {name: frozenset(spec["imports"]) for name, spec in specs.items()}
    assert actual == derive_imports(specs)


def test_layer_names_are_grid_cells() -> None:
    assert [name for name in _specs() if not _is_cell(name)] == []


def test_every_grid_map_row_matches_the_pyproject_layer() -> None:
    declared = DeclaredLayers(_layer_table())
    wrong = {
        row["module"]: (_grid_layer(row), declared.layer(row["module"]))
        for row in _grid_rows()
        if declared.layer(row["module"]) != _grid_layer(row)
    }
    assert wrong == {}


def test_plugin_adapter_rows_are_tools_adapters() -> None:
    """A plugin module's layer comes from its path, so its row must say so."""
    wrong = {
        row["module"]: (row["component"], row["ring"])
        for row in _grid_rows()
        if _adapter_tool(row["module"])
        and (row["component"], row["ring"]) != ("tools", "adapters")
    }
    assert wrong == {}


def test_grid_map_covers_every_module_once() -> None:
    listed = [row["module"] for row in _grid_rows()]
    assert sorted(listed) == _modules()


def test_every_judgement_row_gives_a_reason() -> None:
    rows = _grid_rows()
    assert {row["judgement"] for row in rows} == {"yes", "no"}
    missing = [r["module"] for r in rows if r["judgement"] == "yes" and not r["reason"]]
    assert missing == []


def _misplaced_adapters(
    declared: DeclaredLayers, adapters: list[str], modules: list[str]
) -> dict[str, str]:
    """Adapter modules whose layer is not the adapter's own.

    Covers each adapter's root and every module under it, so a submodule a
    sibling's longer prefix claims is caught even when the root is right.
    """
    names = [
        *(f"biff.plugins.{a}" for a in adapters),
        *(m for m in modules if m.startswith("biff.plugins.") and m.count(".") > 2),
    ]
    found = {
        (name, name.split(".")[2]): declared.layer(name)
        for name in names
        if name.split(".")[2] in adapters
    }
    return {
        name: str(layer)
        for (name, tool), layer in found.items()
        if layer != f"{ADAPTER_PREFIX}{tool}"
    }


def test_every_plugin_adapter_has_its_own_layer() -> None:
    """Each ``plugins/<tool>/`` is a layer named for the tool, shared with no one.

    Falling into the contract layer would let the application ring import it
    directly; sharing a sibling's layer would let the two adapters import each
    other.
    """
    adapters = [
        path.name
        for path in (SRC / "biff/plugins").iterdir()
        if (path / "__init__.py").is_file()
    ]
    assert adapters
    declared = DeclaredLayers(_layer_table())
    assert _misplaced_adapters(declared, adapters, _modules()) == {}


def test_adapters_sharing_or_missing_a_layer_are_caught() -> None:
    table: dict[str, object] = {
        "tools_domain": {"prefixes": ["plugins"], "imports": []},
        "tools_adapters_claude_code": {
            "prefixes": [
                "plugins.claude_code",
                "plugins.codex",
                "plugins.codex.sender",
            ],
            "imports": [],
        },
        "tools_adapters_codex": {"prefixes": ["plugins.codex.reader"], "imports": []},
    }
    misplaced = _misplaced_adapters(
        DeclaredLayers(table),
        ["claude_code", "codex", "devin"],
        ["biff.plugins.codex.sender", "biff.plugins.codex.reader"],
    )
    assert misplaced == {
        "biff.plugins.codex": "tools_adapters_claude_code",
        "biff.plugins.devin": "tools_domain",
        "biff.plugins.codex.sender": "tools_adapters_claude_code",
    }


def test_a_submodule_claimed_by_a_siblings_prefix_is_caught() -> None:
    """The adapter root is right; one submodule is claimed by another layer."""
    table: dict[str, object] = {
        "tools_domain": {"prefixes": ["plugins"], "imports": []},
        "tools_adapters_claude_code": {
            "prefixes": ["plugins.claude_code", "plugins.codex.sender"],
            "imports": [],
        },
        "tools_adapters_codex": {"prefixes": ["plugins.codex"], "imports": []},
    }
    misplaced = _misplaced_adapters(
        DeclaredLayers(table),
        ["claude_code", "codex"],
        ["biff.plugins.codex.sender"],
    )
    assert misplaced == {"biff.plugins.codex.sender": "tools_adapters_claude_code"}


def test_only_entry_and_testing_import_a_plugin_adapter() -> None:
    """Adapters depend on biff and never the reverse: only `tools_entry` wires them."""
    derived = derive_imports(
        [
            "tools_domain",
            "tools_application",
            "tools_adapters",
            "tools_adapters_claude_code",
            "tools_entry",
            "testing",
        ]
    )
    importers = {
        name
        for name, allowed in derived.items()
        if "tools_adapters_claude_code" in allowed
    }
    assert importers == {"tools_entry", "testing"}


def test_sibling_plugin_adapters_cannot_import_each_other() -> None:
    derived = derive_imports(
        ["tools_adapters", "tools_adapters_claude_code", "tools_adapters_codex"]
    )
    assert derived["tools_adapters_claude_code"] == frozenset({"tools_adapters"})


def test_no_layer_may_import_the_test_helpers() -> None:
    importers = [name for name, spec in _specs().items() if TESTING in spec["imports"]]
    assert importers == []


def test_prefixes_are_exact_module_names() -> None:
    """A glob would hand every future module that layer's import rights."""
    globs = [
        prefix
        for spec in _specs().values()
        for prefix in spec["prefixes"]
        if prefix.endswith("*")
    ]
    assert globs == []


def test_every_prefix_names_a_module_or_package() -> None:
    """A dead or misspelled prefix claims nothing, so nothing else would notice."""
    relative = [m.removeprefix("biff.") for m in _modules()]
    dead = [
        f"{layer}: {prefix}"
        for layer, spec in _specs().items()
        for prefix in spec["prefixes"]
        if not any(m == prefix or m.startswith(f"{prefix}.") for m in relative)
    ]
    assert dead == []


@pytest.mark.parametrize("module", ["biff.plugins.contract", "biff.plugins"])
def test_plugin_contract_modules_are_in_the_contract_layer(module: str) -> None:
    assert DeclaredLayers(_layer_table()).layer(module) == "tools_domain"


def test_client_and_daemon_layers_do_not_import_each_other() -> None:
    derived = derive_imports(_specs())
    crossing = [
        name
        for name, allowed in derived.items()
        if name.startswith(("client_", "daemon_"))
        and any(
            other.startswith(("client_", "daemon_"))
            and other.split("_")[0] != name.split("_")[0]
            for other in allowed
        )
    ]
    assert crossing == []


def _biff_imports(
    source: str, module: str, *, is_package: bool
) -> set[tuple[str, str]]:
    """Every ``biff.*`` import in a source file, relative imports resolved.

    Each import is ``(module, member)``: ``from P import n`` gives ``(P, n)``
    and ``import P`` gives ``(P, "")``.  ``module`` is the importing module's
    dotted name; a package's own ``__init__`` resolves relative imports
    against itself.
    """
    package = module if is_package else module.rpartition(".")[0]
    found: set[tuple[str, str]] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                anchor = package.rsplit(".", node.level - 1)[0]
                base = f"{anchor}.{base}" if base else anchor
            found.update((base, alias.name) for alias in node.names)
        elif isinstance(node, ast.Import):
            found.update((alias.name, "") for alias in node.names)
    return {pair for pair in found if pair[0].split(".")[0] == "biff"}


def _resolve(imported: tuple[str, str], modules: set[str]) -> str:
    """Return the biff module an import reaches.

    ``(P, n)`` reaches ``P.n`` when that is a module, otherwise ``P`` itself,
    since ``n`` is then a name defined in ``P``.  ``P`` must be a module:
    ``from biff import Name`` (a re-export from the package root) and ``from
    biff.client.nosuch import X`` both raise ``LookupError`` rather than
    being credited to some enclosing package.
    """
    base, member = imported
    if member and f"{base}.{member}" in modules:
        return f"{base}.{member}"
    if base not in modules:
        msg = f"{base} resolves to no biff module; import the module it comes from"
        raise LookupError(msg)
    return base


def _client_reach() -> set[str]:
    """Return ``"<client module> -> <layer>"`` for each import a client module
    makes outside the client and core components."""
    declared = DeclaredLayers(_layer_table())
    modules = set(_modules())
    reached: set[str] = set()
    for module in sorted(modules):
        if not str(declared.layer(module)).startswith("client_"):
            continue
        path = SRC / (module.replace(".", "/") + ".py")
        is_package = not path.exists()
        if is_package:
            path = SRC / module.replace(".", "/") / "__init__.py"
        for imported in _biff_imports(path.read_text(), module, is_package=is_package):
            layer = str(declared.layer(_resolve(imported, modules)))
            if layer.split("_")[0] not in ("client", "core"):
                reached.add(f"{module} -> {layer}")
    return reached


def test_relative_imports_resolve_against_the_importing_package() -> None:
    source = "from ..daemon import sessions\nfrom . import host\nimport biff.run_dir\n"
    assert _biff_imports(source, "biff.client.connection", is_package=False) == {
        ("biff.daemon", "sessions"),
        ("biff.client", "host"),
        ("biff.run_dir", ""),
    }
    assert _biff_imports("from . import x\n", "biff.client", is_package=True) == {
        ("biff.client", "x"),
    }


def test_an_imported_name_resolves_to_its_module() -> None:
    modules = {"biff.client", "biff.client.host"}
    assert _resolve(("biff.client", "host"), modules) == "biff.client.host"
    assert _resolve(("biff.client", "Host"), modules) == "biff.client"


def test_an_import_from_a_missing_submodule_is_an_error() -> None:
    names = _biff_imports(
        "from biff.client.nosuch import X\n", "biff.client.x", is_package=False
    )
    with pytest.raises(LookupError, match=r"resolves to no biff module"):
        for name in names:
            _resolve(name, {"biff.client", "biff.client.x"})


def test_an_import_from_the_package_root_is_an_error() -> None:
    names = _biff_imports("from biff import Name\n", "biff.client.x", is_package=False)
    with pytest.raises(LookupError, match=r"resolves to no biff module"):
        for name in names:
            _resolve(name, {"biff.client", "biff.client.x"})


def test_client_modules_reach_only_the_client_and_core() -> None:
    """The per-session ``biff mcp`` process should import client and core only.

    Today some client modules still import daemon-side code (the in-process
    MCP tool logic), so ``tests/client_reach.json`` records the exact current
    set of ``module -> layer`` imports that leave client and core.  The
    assertion is equality: an import can be added only by editing the record
    in review, and removing one fails until its entry is deleted, so the set
    only shrinks.
    """
    recorded = set(json.loads(CLIENT_REACH.read_text()))
    assert _client_reach() == recorded


def test_rings_toml_agrees_with_the_grid() -> None:
    """The advisory four-ring check lists exactly each ring's grid modules."""
    config = tomllib.loads(RINGS_TOML.read_text())
    table = cast("dict[str, list[str]]", config["tool"]["oo-ratchet"]["layers"])
    expected: dict[str, list[str]] = {ring: [] for ring in RINGS}
    for row in _grid_rows():
        if row["component"] != TESTING:
            expected[row["ring"]].append(row["module"])
    assert {k: sorted(v) for k, v in table.items()} == {
        k: sorted(v) for k, v in expected.items()
    }
