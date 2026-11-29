"""The settings that once chose an MCP transport and now do nothing."""

from __future__ import annotations

import logging
from functools import cache
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["StaleTransport"]

logger = logging.getLogger(__name__)

_ENV = "BIFF_MCP_TRANSPORT"


@final
class StaleTransport:
    """The transport settings a checkout or shell still carries.

    ``biff mcp`` always goes through biffd, so ``mcp.transport`` and
    ``BIFF_MCP_TRANSPORT`` are ignored.  Only their names are kept: the values
    came from a file or the environment and are never repeated.
    """

    __slots__ = ("_names",)

    _names: tuple[str, ...]

    def __new__(cls, names: tuple[str, ...]) -> Self:
        """Hold the *names* of the stale settings."""
        self = super().__new__(cls)
        self._names = names
        return self

    @classmethod
    def from_settings(
        cls, merged: Mapping[str, object], environ: Mapping[str, str]
    ) -> Self:
        """Find the stale settings in the merged config mapping and *environ*."""
        names = ("mcp.transport",) if "mcp" in merged else ()
        if environ.get(_ENV):
            names = (*names, _ENV)
        return cls(names)

    @property
    def found(self) -> bool:
        """Whether any stale setting is present."""
        return bool(self._names)

    def describe(self) -> str:
        """Name the stale settings and say what to do, for ``biff doctor``."""
        return (
            f"{', '.join(self._names)} set but ignored: biff mcp always uses "
            "biffd; remove it"
        )

    def log_once(self) -> None:
        """Log each stale setting once per process, however often config loads."""
        self._log(self._names)

    @staticmethod
    @cache
    def _log(names: tuple[str, ...]) -> None:
        for name in names:
            logger.info("%s is gone; biff mcp always uses biffd (ignored)", name)
