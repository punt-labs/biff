"""``biff write`` — send a message to a teammate."""

from __future__ import annotations

from biff.daemon.domain.chunking import chunk_message
from biff.daemon.operations._messaging import Courier
from biff.daemon.operations.cli_context import CliContext
from biff.daemon.operations.write_routing import WriteRouter
from biff.wire.command_result import CommandResult
from biff.wire.tty import parse_address


def _failed(to: str, error: str) -> CommandResult:
    """Return the failed result that reports *error* for the address *to*."""
    return CommandResult(
        text=error,
        json_data={"status": "error", "to": to, "error": error},
        error=True,
    )


async def write(ctx: CliContext, to: str, message: str) -> CommandResult:
    """Send a message to a teammate's inbox."""
    try:
        bare_user, tty = parse_address(to)
    except ValueError as exc:
        return _failed(to, str(exc))
    try:
        target = await WriteRouter(
            local_repo=ctx.config.repo_name, visible_repos=ctx.visible_repos
        ).find(ctx.relay, bare_user, tty)
    except ValueError as exc:
        return _failed(to, str(exc))

    chunks = chunk_message(message)
    try:
        delivery = await Courier(
            ctx.relay,
            from_user=ctx.user,
            from_tty=ctx.tty_name,
            session_key=ctx.session_key,
        ).deliver(
            to_user=target.relay_key,
            target_repo=target.target_repo,
            chunks=chunks,
            display=target.display,
        )
    except ValueError as exc:
        # A deterministic validation failure (Courier.deliver does not
        # retry these) — same reporting shape as the recipient-resolution
        # errors above.
        return _failed(to, str(exc))
    if not delivery.ok:
        return _failed(to, delivery.text)
    return CommandResult(
        text=target.report(delivery),
        json_data={
            "status": "forwarded" if target.forwarded else "sent",
            "to": target.display,
            "parts": len(chunks),
        },
    )
