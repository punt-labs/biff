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
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import cast

import pytest
from oo_ratchet.core.domain.declared_layers import DeclaredLayers

from tests.source_roots import SOURCE_ROOTS, biff_modules

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_MAP = Path(__file__).with_name("layer_map.json")
ENTRY_REACH = Path(__file__).with_name("entry_reach.json")
GRID_MAP = ROOT / "docs/design/grid-map.csv"
RINGS_TOML = ROOT / ".punt-labs/oo-ratchet/rings.toml"

RINGS = ("domain", "application", "adapters", "entry")
TESTING = "testing"
PLUGIN = "plugins"
ADAPTER_PREFIX = f"{PLUGIN}_"
# Each harness is one distribution whose package is named for it, directly under
# the namespace.  A harness joins this list when its distribution lands.
HARNESS_TOOLS = ("claude_code",)

# The components each component may import, its own first.  One component per
# program: biffd is `daemon`, `biff mcp` is `mcp`, the `biff` command is `cli`;
# `link` is the client library every front end reaches biffd through, and
# `setup` is enablement, the installer, doctor and key custody.  The rules let
# nothing but `daemon` import `daemon`; the layer baseline records the imports
# that still do.
MAY_IMPORT: dict[str, tuple[str, ...]] = {
    "core": ("core",),
    "link": ("link", "core"),
    "daemon": ("daemon", "core"),
    "mcp": ("mcp", "link", "core"),
    "setup": ("setup", "link", "core"),
    "cli": ("cli", "setup", "link", "core"),
}
COMPONENTS = tuple(MAY_IMPORT)
# A plugin adapts biff to one AI tool; it may use what a front end may use.
PLUGIN_IMPORTS = ("link", "setup", "core")


def _cell(layer: str) -> tuple[str, str]:
    """Return the ``(component, ring)`` a layer name stands for.

    A plugin layer, ``plugins_<tool>``, is one adapters-ring cell of its own.
    """
    if layer.startswith(ADAPTER_PREFIX):
        return PLUGIN, "adapters"
    component, _, ring = layer.partition("_")
    return component, ring


def _is_cell(layer: str) -> bool:
    """Whether ``layer`` is ``testing``, a plugin layer or a grid cell."""
    if layer == TESTING:
        return True
    if layer.startswith(ADAPTER_PREFIX):
        return len(layer) > len(ADAPTER_PREFIX)
    component, ring = _cell(layer)
    return component in COMPONENTS and ring in RINGS


def derive_imports(layers: Iterable[str]) -> dict[str, frozenset[str]]:
    """Return each layer's allowed imports under the grid rules.

    A layer ``(C, R)`` imports every layer ``(C', R')`` with ``C'`` in
    ``MAY_IMPORT[C]`` and ``R'`` at or inside ``R``.  A plugin layer imports
    every ``link``, ``setup`` and ``core`` layer.  ``cli_entry`` also imports
    every plugin layer, since the ``biff`` command fills the plugin registry,
    ``mcp_entry``, since ``biff mcp`` is a ``biff`` subcommand, and
    ``daemon_entry``, since ``biff daemon`` is one too. The daemon entry
    wires the MCP tools and Claude hook handlers. Sibling plugins never
    import each other.  No production layer imports ``testing``; ``testing``
    imports every production layer.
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
            if other in (name, TESTING) or other.startswith(ADAPTER_PREFIX):
                continue
            other_component, other_ring = _cell(other)
            if component == PLUGIN:
                if other_component in PLUGIN_IMPORTS:
                    allowed.add(other)
            elif other_component in MAY_IMPORT[component] and RINGS.index(
                other_ring
            ) <= RINGS.index(ring):
                allowed.add(other)
        if name == "cli_entry":
            allowed |= {
                n
                for n in names
                if n.startswith(ADAPTER_PREFIX) or n in ("mcp_entry", "daemon_entry")
            }
        if name == "daemon_entry":
            allowed |= set(names).intersection(
                {
                    "link_application",
                    "link_domain",
                    "mcp_adapters",
                    "mcp_application",
                    "mcp_domain",
                    "plugins_claude_code",
                    "setup_adapters",
                    "setup_application",
                }
            )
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
    """Return every dotted module of the namespace except the root."""
    return biff_modules()


def _grid_rows() -> list[dict[str, str]]:
    with GRID_MAP.open(newline="") as handle:
        return list(csv.DictReader(handle))


def _adapter_tool(module: str) -> str:
    """Return the tool whose adapter package holds ``module``, or ``""``.

    An adapter is the package of one harness distribution, such as
    ``biff.claude_code``; ``biff.harness`` holds the contract they share and is
    not an adapter.
    """
    parts = module.split(".")
    return parts[1] if len(parts) > 1 and parts[1] in HARNESS_TOOLS else ""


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


def test_plugin_adapter_rows_are_plugin_adapters() -> None:
    """A plugin module's layer comes from its path, so its row must say so."""
    wrong = {
        row["module"]: (row["component"], row["ring"])
        for row in _grid_rows()
        if _adapter_tool(row["module"])
        and (row["component"], row["ring"]) != (PLUGIN, "adapters")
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
        *(f"biff.{a}" for a in adapters),
        *(m for m in modules if m.count(".") > 1),
    ]
    found = {
        (name, name.split(".")[1]): declared.layer(name)
        for name in names
        if name.split(".")[1] in adapters
    }
    return {
        name: str(layer)
        for (name, tool), layer in found.items()
        if layer != f"{ADAPTER_PREFIX}{tool}"
    }


def test_every_plugin_adapter_has_its_own_layer() -> None:
    """Each harness package is a layer named for the tool, shared with no one.

    Falling into the contract layer would let the application ring import it
    directly; sharing a sibling's layer would let the two adapters import each
    other.
    """
    adapters = [
        tool
        for tool in HARNESS_TOOLS
        if any(
            (root / "biff" / tool / "__init__.py").is_file() for root in SOURCE_ROOTS
        )
    ]
    assert adapters == list(HARNESS_TOOLS)
    declared = DeclaredLayers(_layer_table())
    assert _misplaced_adapters(declared, adapters, _modules()) == {}


def test_every_declared_plugin_layer_is_a_listed_harness() -> None:
    """A harness layer added to pyproject.toml must join ``HARNESS_TOOLS``.

    Without this, a new harness package would escape the per-adapter layer
    check above, and only the grid-map check would fail, naming the wrong layer.
    """
    declared = {
        name.removeprefix(ADAPTER_PREFIX)
        for name in _layer_table()
        if name.startswith(ADAPTER_PREFIX)
    }
    assert declared == set(HARNESS_TOOLS)


def test_adapters_sharing_or_missing_a_layer_are_caught() -> None:
    table: dict[str, object] = {
        "setup_domain": {"prefixes": ["harness"], "imports": []},
        "plugins_claude_code": {
            "prefixes": [
                "claude_code",
                "codex",
                "codex.sender",
            ],
            "imports": [],
        },
        "plugins_codex": {"prefixes": ["codex.reader"], "imports": []},
    }
    misplaced = _misplaced_adapters(
        DeclaredLayers(table),
        ["claude_code", "codex", "devin"],
        ["biff.codex.sender", "biff.codex.reader"],
    )
    assert misplaced == {
        "biff.codex": "plugins_claude_code",
        "biff.devin": "None",
        "biff.codex.sender": "plugins_claude_code",
    }


def test_a_submodule_claimed_by_a_siblings_prefix_is_caught() -> None:
    """The adapter root is right; one submodule is claimed by another layer."""
    table: dict[str, object] = {
        "setup_domain": {"prefixes": ["harness"], "imports": []},
        "plugins_claude_code": {
            "prefixes": ["claude_code", "codex.sender"],
            "imports": [],
        },
        "plugins_codex": {"prefixes": ["codex"], "imports": []},
    }
    misplaced = _misplaced_adapters(
        DeclaredLayers(table),
        ["claude_code", "codex"],
        ["biff.codex.sender"],
    )
    assert misplaced == {"biff.codex.sender": "plugins_claude_code"}


def test_only_program_entries_and_testing_import_a_plugin_adapter() -> None:
    """Only program entry points may wire a Claude hook adapter."""
    derived = derive_imports(
        [
            "setup_domain",
            "setup_application",
            "setup_adapters",
            "plugins_claude_code",
            "mcp_entry",
            "daemon_entry",
            "cli_entry",
            "testing",
        ]
    )
    importers = {
        name for name, allowed in derived.items() if "plugins_claude_code" in allowed
    }
    assert importers == {"cli_entry", "daemon_entry", "testing"}


def test_sibling_plugin_adapters_cannot_import_each_other() -> None:
    derived = derive_imports(["setup_adapters", "plugins_claude_code", "plugins_codex"])
    assert derived["plugins_claude_code"] == frozenset({"setup_adapters"})


def test_a_plugin_imports_link_setup_and_core_at_every_ring() -> None:
    derived = derive_imports(
        [
            "core_domain",
            "link_entry",
            "setup_adapters",
            "mcp_domain",
            "daemon_domain",
            "plugins_claude_code",
        ]
    )
    assert derived["plugins_claude_code"] == frozenset(
        {"core_domain", "link_entry", "setup_adapters"}
    )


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


@pytest.mark.parametrize("module", ["biff.harness.contract", "biff.harness"])
def test_plugin_contract_modules_are_in_the_contract_layer(module: str) -> None:
    assert DeclaredLayers(_layer_table()).layer(module) == "setup_domain"


def test_only_the_daemon_imports_the_daemon() -> None:
    """The rules let only daemon layers import a daemon layer.

    The one exception is ``cli_entry``, which may import ``daemon_entry``
    because the ``biff`` binary hosts ``biff daemon``.
    """
    derived = derive_imports(_specs())
    importers = sorted(
        name
        for name, allowed in derived.items()
        if name != TESTING
        and not name.startswith("daemon_")
        and any(
            other.startswith("daemon_")
            and (name, other) != ("cli_entry", "daemon_entry")
            for other in allowed
        )
    )
    assert importers == []


def test_only_the_daemon_entry_point_can_wire_mcp_and_hooks() -> None:
    derived = derive_imports(_specs())
    reached = {
        _cell(other)[0]
        for name, allowed in derived.items()
        if name.startswith("daemon_") and name != "daemon_entry"
        for other in allowed
    }
    assert reached == {"daemon", "core"}
    assert derived["daemon_entry"] == {
        "core_adapters",
        "core_application",
        "core_domain",
        "daemon_adapters",
        "daemon_application",
        "daemon_domain",
        "link_application",
        "link_domain",
        "mcp_adapters",
        "mcp_application",
        "mcp_domain",
        "plugins_claude_code",
        "setup_adapters",
        "setup_application",
    }


def _biff_imports(
    source: str, module: str, *, is_package: bool
) -> set[tuple[str, str]]:
    """Every ``biff.*`` import in a source file, relative imports resolved.

    Each import is ``(module, member)``: ``from P import n`` gives ``(P, n)``
    and ``import P`` gives ``(P, "")``.  ``module`` is the importing module's
    dotted name; a package's own ``__init__`` resolves relative imports
    against itself.  As in the layers gate, an import anywhere counts
    (function bodies and ``TYPE_CHECKING`` blocks included), and so does a call
    to ``import_module`` or ``__import__`` with a literal module name.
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
        elif isinstance(node, ast.Call) and _is_dynamic_import(node.func):
            first = node.args[0] if node.args else None
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                found.add((first.value, ""))
    return {pair for pair in found if pair[0].split(".")[0] == "biff"}


def _is_dynamic_import(func: ast.expr) -> bool:
    """Whether a call's callee is named ``import_module`` or ``__import__``."""
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    return name in ("import_module", "__import__")


# Each program's entry module, and the components it may load.  `biff` wires
# `biff mcp` and the plugins, so it may reach theirs as well.  `biff mcp` is a
# `biff` subcommand, so its process loads what `biff` does; its row records the
# MCP server's own module graph, from its entry module.
ENTRY_POINTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "biff": ("biff.__main__", ("cli", "setup", "link", "core", "mcp", PLUGIN)),
    "biff mcp server": ("biff.mcp.entrypoints", ("mcp", "link", "core")),
    "biff-hook": (
        "biff.claude_code._hook_runtime",
        (PLUGIN, "setup", "link", "core"),
    ),
    "biffd": ("biff.daemon.app.app", ("daemon", "core")),
}


def _source(module: str) -> tuple[str, bool]:
    """Return a module's source and whether it is a package."""
    for root in SOURCE_ROOTS:
        path = root / (module.replace(".", "/") + ".py")
        if path.exists():
            return path.read_text(), False
        package = root / module.replace(".", "/") / "__init__.py"
        if package.exists():
            return package.read_text(), True
        if (root / module.replace(".", "/")).is_dir():
            return "", True  # a namespace directory runs no code when imported
    raise FileNotFoundError(module)


def _is_namespace_directory(name: str) -> bool:
    """Whether *name* is a directory of some source root that holds a module.

    A directory left behind by a move, holding only ``__pycache__``, is not one.
    """
    return any(
        next((root / name.replace(".", "/")).rglob("*.py"), None) is not None
        for root in SOURCE_ROOTS
        if (root / name.replace(".", "/")).is_dir()
    )


def _reach(entry: str, read: Callable[[str], tuple[str, bool]] = _source) -> set[str]:
    """Every biff module the entry module can load, following every import.

    Like the gate, it counts imports anywhere in a module, function bodies and
    ``TYPE_CHECKING`` blocks included, and loading a module loads each
    package above it.  ``from P import n`` reaches ``P.n`` when that is a
    module and ``P`` otherwise, and ``P`` may be a namespace directory.  An
    import of a biff module that does not exist fails here rather than counting
    as its parent package: a misspelled literal ``import_module`` would
    otherwise be recorded as the wrong module.
    ``read`` returns a module's source and whether it is a package.
    """
    modules = {*_modules(), "biff"}
    seen: set[str] = set()
    todo = [entry]
    while todo:
        module = todo.pop()
        if module in seen:
            continue
        seen.add(module)
        parts = module.split(".")
        todo.extend(".".join(parts[:i]) for i in range(1, len(parts)))
        source, is_package = read(module)
        for base, member in _biff_imports(source, module, is_package=is_package):
            if base not in modules:
                if not _is_namespace_directory(base):
                    msg = f"{module} imports {base}, which is not a biff module"
                    raise LookupError(msg)
                if member and f"{base}.{member}" not in modules:
                    msg = f"{module} imports {base}.{member}, which is not a module"
                    raise LookupError(msg)
            todo.append(f"{base}.{member}" if f"{base}.{member}" in modules else base)
    return seen


def _entry_reach() -> dict[str, list[str]]:
    """For each program, the modules it reaches outside the components it may use."""
    declared = DeclaredLayers(_layer_table())
    found: dict[str, list[str]] = {}
    for program, (entry, allowed) in ENTRY_POINTS.items():
        found[program] = sorted(
            module
            for module in _reach(entry)
            if module != "biff" and _cell(str(declared.layer(module)))[0] not in allowed
        )
    return found


def test_relative_imports_resolve_against_the_importing_package() -> None:
    source = (
        "from ..daemon import sessions\nfrom . import host\nimport biff.wire.run_dir\n"
    )
    assert _biff_imports(source, "biff.client.connection", is_package=False) == {
        ("biff.daemon", "sessions"),
        ("biff.client", "host"),
        ("biff.wire.run_dir", ""),
    }
    assert _biff_imports("from . import x\n", "biff.client", is_package=True) == {
        ("biff.client", "x"),
    }


def test_imports_inside_functions_and_dynamic_imports_count() -> None:
    source = (
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from biff.daemon import sessions\n"
        "def run() -> None:\n"
        "    import biff.relay\n"
        "    importlib.import_module('biff.nats_relay')\n"
        "    __import__('biff.daemon.operations.talk_state')\n"
        "    other.import_module(name)\n"
    )
    assert _biff_imports(source, "biff.cli_x", is_package=False) == {
        ("biff.daemon", "sessions"),
        ("biff.relay", ""),
        ("biff.nats_relay", ""),
        ("biff.daemon.operations.talk_state", ""),
    }


def test_each_program_reaches_only_its_own_components() -> None:
    """Each program should load only its own components, ``link`` and ``core``.

    ``tests/entry_reach.json`` records, per program, every module it can
    reach outside the components it may use; the target is an empty list for
    each.  The assertion is equality: reaching a new module fails, and so does
    a recorded module it no longer reaches, so every change to the record is
    an edit of that file, seen in review, and
    every change to it is reviewed.
    """
    recorded = json.loads(ENTRY_REACH.read_text())
    assert _entry_reach() == recorded


def test_reach_loads_every_package_above_a_module() -> None:
    reached = _reach("biff.daemon.app.app")
    assert {"biff.daemon.app.app", "biff.daemon", "biff"} <= reached


def test_reach_follows_a_literal_dynamic_import() -> None:
    """``daemon.foreground`` loads ``daemon.server`` through ``import_module``."""
    assert "biff.daemon.stores.server" in _reach("biff.daemon.app.foreground")


def _reading(module: str, source: str) -> Callable[[str], tuple[str, bool]]:
    """Read ``source`` for ``module`` and every other module from disk."""

    def read(name: str) -> tuple[str, bool]:
        return (source, False) if name == module else _source(name)

    return read


def test_reach_accepts_an_import_through_a_namespace_directory() -> None:
    """``from biff.daemon.operations import commands`` names a directory."""
    source = "from biff.daemon.operations import commands\n"
    read = _reading("biff.daemon.app.foreground", source)
    reached = _reach("biff.daemon.app.foreground", read)
    assert "biff.daemon.operations.commands" in reached


def test_reach_rejects_a_missing_member_of_a_namespace_directory() -> None:
    """A misspelled member of a directory without ``__init__`` fails."""
    read = _reading("biff.daemon.app.foreground", "from biff.commands import nope\n")
    with pytest.raises(LookupError, match=r"biff\.commands\.nope"):
        _reach("biff.daemon.app.foreground", read)


def test_reach_accepts_a_plain_import_of_a_namespace_directory() -> None:
    read = _reading("biff.daemon.app.foreground", "import biff.commands\n")
    assert "biff.commands" in _reach("biff.daemon.app.foreground", read)


def test_reach_rejects_a_directory_that_holds_no_module() -> None:
    """A directory holding only ``__pycache__`` is not a namespace package."""
    assert not _is_namespace_directory("biff.supervision")


def test_reach_rejects_an_import_of_a_missing_module() -> None:
    """A misspelled target fails rather than counting as its parent package."""
    read = _reading(
        "biff.daemon.app.foreground",
        "import importlib\nimportlib.import_module('biff.daemon.servr')\n",
    )
    with pytest.raises(LookupError, match=r"biff\.daemon\.servr"):
        _reach("biff.daemon.app.foreground", read)


def test_reach_takes_a_name_from_a_module_as_that_module() -> None:
    source = "from biff.daemon.app.app import DaemonApps\n"
    read = _reading("biff.daemon.app.foreground", source)
    reached = _reach("biff.daemon.app.foreground", read)
    assert "biff.daemon.app.app" in reached
    assert "biff.daemon.app.app.DaemonApps" not in reached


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
