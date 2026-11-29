"""Find the stale transport settings a checkout and its environment carry."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from biff.config import load_yaml_config, load_yaml_local, merge_config
from biff.stale_transport import StaleTransport

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

__all__ = ["CheckoutTransport"]


@final
class CheckoutTransport:
    """Reads ``mcp.transport`` from a checkout's config files and the environment."""

    __slots__ = ()

    @staticmethod
    def stale(root: Path | None, environ: Mapping[str, str]) -> StaleTransport:
        """Return the stale settings of *root* (``None``: no checkout) and *environ*.

        Raises:
            SystemExit: Shared YAML is malformed.
        """
        merged = (
            {}
            if root is None
            else merge_config(load_yaml_config(root), load_yaml_local(root))
        )
        return StaleTransport.from_settings(merged, environ)
