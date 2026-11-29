"""``biff wall`` — post, read, or clear a team broadcast."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from biff.cli_context import CliContext
from biff.commands._result import CommandResult
from biff.commands.wall_broadcast import broadcast_wall_to_repos
from biff.formatting import (
    format_wall,
    format_wall_confirmation,
    parse_duration,
    sanitize_wall_message,
)
from biff.models import WallPost

if TYPE_CHECKING:
    from collections.abc import Mapping


def _undelivered(failed: Mapping[str, BaseException]) -> CommandResult:
    """Return the error naming each repository the relay refused, and why."""
    text = "wall not delivered: " + "; ".join(
        f"{repo}: {error}" for repo, error in sorted(failed.items())
    )
    return CommandResult(text=text, json_data={"error": text}, error=True)


async def _show(ctx: CliContext) -> CommandResult:
    """Return the active wall, or say there is none."""
    current = await ctx.relay.get_wall()
    if current is None:
        return CommandResult(
            text="No active wall.", json_data={"status": "inactive", "wall": None}
        )
    return CommandResult(
        text=format_wall(current), json_data=current.model_dump(mode="json")
    )


async def wall(
    ctx: CliContext, message: str, duration: str, *, clear: bool, repo: str = ""
) -> CommandResult:
    """Post, read, or clear a team broadcast, to every visible repo or to *repo*."""
    if repo and repo not in ctx.visible_repos:
        text = f"Repo {repo!r} is not in your visible repos."
        return CommandResult(text=text, json_data={"error": text}, error=True)
    target = repo or None
    if clear:
        failed = await broadcast_wall_to_repos(
            ctx.relay, ctx.visible_repos, wall=None, target_repo=target
        )
        if failed:
            return _undelivered(failed)
        return CommandResult(text="Wall cleared.", json_data={"status": "cleared"})

    message = sanitize_wall_message(message)
    if not message:
        return await _show(ctx)

    try:
        if os.environ.get("GITHUB_ACTIONS") and not ctx.config.relay_url:
            # A CI runner is another machine: the local relay reaches no one.
            raise ValueError(
                "CI has no relay to post to: set the repository variable "
                "BIFF_RELAY_URL (vars.BIFF_RELAY_URL; a relay committed in "
                "config.yaml also needs relay.allow_env_override: true)"
            )
        post = WallPost(
            text=message[:512],
            from_user=ctx.user,
            from_tty=ctx.tty_name or "cli",
            posted_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + parse_duration(duration),
        )
    except ValueError as exc:  # includes pydantic's ValidationError
        return CommandResult(text=str(exc), json_data={"error": str(exc)}, error=True)

    failed = await broadcast_wall_to_repos(
        ctx.relay, ctx.visible_repos, wall=post, target_repo=target
    )
    if failed:
        return _undelivered(failed)
    return CommandResult(
        text=format_wall_confirmation(post),
        json_data=post.model_dump(mode="json"),
    )
