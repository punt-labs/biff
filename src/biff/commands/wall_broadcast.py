"""Write a wall to one or every visible repository, for the CLI and the MCP tool."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from biff.nats_relay import NatsRelay

if TYPE_CHECKING:
    from biff.models import WallPost
    from biff.relay import Relay

__all__ = ["broadcast_wall_to_repos"]

_log = logging.getLogger(__name__)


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
        if isinstance(relay, NatsRelay):
            await relay.set_wall_for_repo(target_repo, wall)
        else:
            await relay.set_wall(wall)
        return {}
    # Broadcast to all visible repos
    if isinstance(relay, NatsRelay):
        repos = [r for r in visible_repos if r]  # skip empty (LocalRelay compat)
        tasks = [relay.set_wall_for_repo(r, wall) for r in repos]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        failed = {
            repo: result
            for repo, result in zip(repos, results, strict=True)
            if isinstance(result, BaseException)
        }
        for repo, error in failed.items():
            _log.warning("Wall broadcast failed for repo %s: %s", repo, error)
        return failed
    await relay.set_wall(wall)
    return {}
