"""Find the stale transport settings a checkout and its environment carry."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Final, final

from biff._entry import Entry
from biff._stdlib import yaml_config_dir
from biff.config import load_config_file, merge_config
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

        A config file that exists but cannot be read is named in the result and
        read as empty: this reports stale settings, it does not start biff, so a
        stale setting in that file goes unreported rather than stopping the caller.

        Raises:
            ConfigFileError: A readable file holds malformed YAML or no mapping.
        """
        if root is None:
            return StaleTransport.from_settings({}, environ)
        shared, local = (yaml_config_dir(root) / name for name in _FILES)
        unreadable = tuple(
            path.name for path in (shared, local) if CheckoutTransport._unreadable(path)
        )
        merged = merge_config(
            CheckoutTransport._read(shared, unreadable),
            CheckoutTransport._read(local, unreadable),
        )
        return StaleTransport.from_settings(merged, environ, unreadable)

    @staticmethod
    def _read(path: Path, unreadable: tuple[str, ...]) -> dict[str, object]:
        return {} if path.name in unreadable else load_config_file(path)

    @staticmethod
    def _unreadable(path: Path) -> bool:
        """Whether *path* is there but biff may not read it, or search its directory."""
        try:
            return Entry(path).exists and not os.access(path, os.R_OK)
        except OSError:
            return True
