"""The port the MCP server's configuration tools use to read and write repo config."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["ConfigFiles"]


class ConfigFiles(Protocol):
    """Read and write a repo's ``.punt-labs/biff`` configuration files.

    ``cli`` builds the concrete files, so the MCP server needs no config loader
    of its own.
    """

    def shared(self, repo_root: Path) -> dict[str, object]:
        """Return the committed ``config.yaml`` mapping, empty when absent."""
        ...

    def personal(self, repo_root: Path) -> dict[str, object]:
        """Return the gitignored ``config.local.yaml`` mapping, empty when absent."""
        ...

    def save(self, repo_root: Path, data: dict[str, object], *, local: bool) -> None:
        """Write *data* to ``config.local.yaml`` when *local*, else ``config.yaml``.

        Also keeps ``config.local.yaml`` out of git.
        """
        ...

    def relay_section(
        self, url: str, auth: str, relay_type: str
    ) -> dict[str, object] | str:
        """Return the ``relay`` mapping to write, or the error text that refuses it."""
        ...

    def layers_error(
        self, shared: dict[str, object], personal: dict[str, object]
    ) -> str | None:
        """Return why these two files would not resolve to a relay, or ``None``."""
        ...
