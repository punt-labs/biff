"""Find the stale transport settings a checkout and its environment carry."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Final, final

from biff._stdlib import yaml_config_dir
from biff.config import load_yaml_config, load_yaml_local, merge_config
from biff.stale_transport import StaleTransport

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

__all__ = ["CheckoutTransport"]

_FILES: Final = ("config.yaml", "config.local.yaml")


@final
class CheckoutTransport:
    """Reads ``mcp.transport`` from a checkout's config files and the environment."""

    __slots__ = ()

    @staticmethod
    def stale(root: Path | None, environ: Mapping[str, str]) -> StaleTransport:
        """Return the stale settings of *root* (``None``: no checkout) and *environ*.

        A config file that exists but cannot be read is named in the result: the
        loader treats it as empty, so a stale setting in it would go unreported.

        Raises:
            SystemExit: Shared YAML is malformed.
        """
        if root is None:
            return StaleTransport.from_settings({}, environ)
        merged = merge_config(load_yaml_config(root), load_yaml_local(root))
        unreadable = tuple(
            name
            for name in _FILES
            if (path := yaml_config_dir(root) / name).exists()
            and not os.access(path, os.R_OK)
        )
        return StaleTransport.from_settings(merged, environ, unreadable)
