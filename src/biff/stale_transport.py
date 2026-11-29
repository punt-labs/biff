"""The settings that once chose an MCP transport and now do nothing."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from functools import cache
from typing import Self, final

__all__ = ["StaleTransport"]

logger = logging.getLogger(__name__)

_ENV = "BIFF_MCP_TRANSPORT"


@final
class StaleTransport:
    """The transport settings a checkout or shell still carries.

    ``biff mcp`` always goes through biffd, so ``mcp.transport`` and
    ``BIFF_MCP_TRANSPORT`` are ignored.  Only their names are kept: the values
    came from a file or the environment and are never repeated.  A config file
    that could not be read is kept by name too, because a stale setting in it
    would not show.
    """

    __slots__ = ("_names", "_unreadable")

    _names: tuple[str, ...]
    _unreadable: tuple[str, ...]

    def __new__(cls, names: tuple[str, ...], unreadable: tuple[str, ...] = ()) -> Self:
        """Hold the *names* of the stale settings and of the *unreadable* files."""
        self = super().__new__(cls)
        self._names = names
        self._unreadable = unreadable
        return self

    @classmethod
    def from_settings(
        cls,
        merged: Mapping[str, object],
        environ: Mapping[str, str],
        unreadable: tuple[str, ...] = (),
    ) -> Self:
        """Find the stale settings in the merged config mapping and *environ*."""
        section = merged.get("mcp")
        has_key = isinstance(section, Mapping) and "transport" in section
        names = ("mcp.transport",) if has_key else ()
        if environ.get(_ENV):
            names = (*names, _ENV)
        return cls(names, unreadable)

    @property
    def found(self) -> bool:
        """Whether there is anything to tell: a stale setting or an unreadable file."""
        return bool(self._names or self._unreadable)

    def describe(self) -> str:
        """Say what is stale or unreadable and what to do, for doctor and the model."""
        parts: list[str] = []
        if self._names:
            parts.append(
                f"{', '.join(self._names)} set but ignored: biff mcp always uses "
                "biffd; remove it"
            )
        if self._unreadable:
            parts.append(
                f"{', '.join(self._unreadable)} cannot be read, so a transport "
                "setting in it would not be reported"
            )
        return "; ".join(parts)

    def log_once(self) -> None:
        """Log each stale setting once per process, however often config loads."""
        for name in self._names:
            self._log(name)

    @staticmethod
    @cache
    def _log(name: str) -> None:
        logger.warning("%s is gone; biff mcp always uses biffd (ignored)", name)
