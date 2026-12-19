"""The YAML files under a repo's ``.punt-labs/biff`` directory."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from biff.wire.atomic_file import AtomicFile
from biff.wire.config import (
    ensure_gitignore_yaml,
    load_yaml_config,
    load_yaml_local,
    relay_layers_error,
    relay_section_to_write,
)
from biff.wire.git_repo import yaml_config_dir
from biff.wire.typed_yaml import PYYAML

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["YamlConfigFiles"]


@final
class YamlConfigFiles:
    """Reads and writes the repo's config files through ``biff.wire.config``."""

    __slots__ = ()

    def shared(self, repo_root: Path) -> dict[str, object]:
        """Return the committed ``config.yaml`` mapping, empty when absent."""
        return load_yaml_config(repo_root)

    def personal(self, repo_root: Path) -> dict[str, object]:
        """Return the gitignored ``config.local.yaml`` mapping, empty when absent."""
        return load_yaml_local(repo_root)

    def save(self, repo_root: Path, data: dict[str, object], *, local: bool) -> None:
        """Write *data* to ``config.local.yaml`` when *local*, else ``config.yaml``.

        ``config.local.yaml`` is per-user, so it is kept out of git once
        ``.punt-labs/biff/`` exists.
        """
        filename = ("config.yaml", "config.local.yaml")[local]
        content = PYYAML.safe_dump(data, default_flow_style=False, sort_keys=False)
        AtomicFile(yaml_config_dir(repo_root) / filename).write(content)
        ensure_gitignore_yaml(repo_root)

    def relay_section(
        self, url: str, auth: str, relay_type: str
    ) -> dict[str, object] | str:
        """Return the ``relay`` mapping to write, or the error text that refuses it."""
        return relay_section_to_write(url, auth, relay_type)

    def layers_error(
        self, shared: dict[str, object], personal: dict[str, object]
    ) -> str | None:
        """Return why these two files would not resolve to a relay, or ``None``."""
        return relay_layers_error(shared, personal)
