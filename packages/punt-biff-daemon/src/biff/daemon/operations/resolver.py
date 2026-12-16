"""Turn a hello into the configuration of the session it names."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from biff.daemon.operations.relays import ResolvedSession
    from biff.wire.frame_client import Hello

__all__ = ["ResolveError", "SessionResolver"]


class ResolveError(ValueError):
    """A hello's directory has no usable biff configuration."""


class SessionResolver(Protocol):
    """Maps a hello to the session configuration its client runs under."""

    async def resolve(self, hello: Hello) -> ResolvedSession:
        """Return the configuration for *hello*.

        Raises:
            ResolveError: The configuration cannot be resolved.
        """
        ...
