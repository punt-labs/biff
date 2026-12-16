"""Write a wall to one or every visible repository, for the CLI and the MCP tool."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from biff.wire.unloggable import UnloggableError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from biff.daemon.domain.relay_port import Relay
    from biff.wire.models import WallPost

__all__ = ["broadcast_wall_to_repos"]

_log = logging.getLogger(__name__)


@runtime_checkable
class _RepoWallRelay(Protocol):
    """A relay that writes the wall of one named repo: only the NATS relay can."""

    async def set_wall_for_repo(self, repo: str, wall: WallPost | None) -> None: ...


async def broadcast_wall_to_repos(
    relay: Relay,
    visible_repos: frozenset[str],
    *,
    wall: WallPost | None,
    target_repo: str | None,
) -> dict[str, BaseException]:
    """Shared wall broadcast logic for MCP tool and CLI paths.

    Uses ``return_exceptions=True`` so a failure on one repo does not
    cancel writes to other repos.  Failures are logged and returned by
    repo, so a caller that must not report a lost write as delivered can
    say so; an empty result means every write landed.
    """
    if target_repo is not None:
        await _write_one(relay, target_repo, wall)
        return {}
    if isinstance(relay, _RepoWallRelay):
        # skip empty (LocalRelay compat)
        return await _broadcast_to_each(relay, [r for r in visible_repos if r], wall)
    await relay.set_wall(wall)
    return {}


async def _write_one(relay: Relay, repo: str, wall: WallPost | None) -> None:
    """Write *wall* to *repo* alone; a failure propagates."""
    if isinstance(relay, _RepoWallRelay):
        await relay.set_wall_for_repo(repo, wall)
    else:
        await relay.set_wall(wall)


async def _broadcast_to_each(
    relay: _RepoWallRelay, repos: list[str], wall: WallPost | None
) -> dict[str, BaseException]:
    """Write *wall* to every repo in *repos*; return the writes that failed."""
    tasks = [relay.set_wall_for_repo(r, wall) for r in repos]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    _raise_cancellation(results)
    failed = {
        repo: result
        for repo, result in zip(repos, results, strict=True)
        if isinstance(result, BaseException)
    }
    for repo, error in failed.items():
        _log.warning(
            "Wall broadcast failed for repo %s: %s",
            repo,
            UnloggableError.loggable(error),
            exc_info=UnloggableError.traceable(error),
        )
    return failed


def _raise_cancellation(results: Sequence[object]) -> None:
    """Re-raise a ``CancelledError`` in *results*: the broadcast itself is ending.

    A cancelled write is not a repo that failed, so it is never logged or
    returned as one.
    """
    for result in results:
        if isinstance(result, asyncio.CancelledError):
            raise result
