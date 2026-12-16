"""``tools/base_layers`` adds a pull request's new modules to the base table."""

from __future__ import annotations

from typing import TYPE_CHECKING

from tools.base_layers import extend, main

if TYPE_CHECKING:
    from pathlib import Path

BASE = """\
[tool.oo-ratchet.layers.core_domain]
prefixes = [
    "models",
]

[tool.oo-ratchet.layers.core_adapters]
prefixes = [
    "relay",
]
"""


def _quote(names: list[str]) -> str:
    return "".join(f'    "{n}",\n' for n in names)


def _head(domain: list[str], adapters: list[str]) -> str:
    return (
        "[tool.oo-ratchet.layers.core_domain]\nprefixes = [\n"
        f"{_quote(domain)}]\n\n"
        "[tool.oo-ratchet.layers.core_adapters]\nprefixes = [\n"
        f"{_quote(adapters)}]\n"
    )


def test_a_moved_module_joins_the_layer_the_head_gives_it() -> None:
    head = _head(["wire.models"], ["relay"])
    assert (
        '    "wire.models",\n'
        in extend(BASE, head).split("[tool.oo-ratchet.layers.core_adapters]")[0]
    )


def test_a_relabelled_module_stays_where_the_base_has_it() -> None:
    result = extend(BASE, _head([], ["models", "relay"]))
    domain = result.split("[tool.oo-ratchet.layers.core_adapters]")[0]
    adapters = result.split("[tool.oo-ratchet.layers.core_adapters]")[1]
    assert '"models"' in domain
    assert '"models"' not in adapters


def test_a_head_layer_the_base_lacks_adds_nothing() -> None:
    head = _head([], ["relay"]) + (
        '\n[tool.oo-ratchet.layers.new_layer]\nprefixes = [\n    "fresh",\n]\n'
    )
    assert "fresh" not in extend(BASE, head)


def test_main_rewrites_the_base_file(tmp_path: Path) -> None:
    base = tmp_path / "base.toml"
    head = tmp_path / "head.toml"
    base.write_text(BASE)
    head.write_text(_head(["models", "wire.models"], ["relay"]))
    assert main(["base_layers.py", str(base), str(head)]) == 0
    assert '"wire.models"' in base.read_text()
