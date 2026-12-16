"""``biff tty`` — name the current CLI session."""

from __future__ import annotations

from biff.daemon.operations._session import update_current_session
from biff.daemon.operations.cli_context import CliContext
from biff.wire.command_result import CommandResult
from biff.wire.tty import rename_tty, validate_tty_name


def _refusal(text: str, error: str) -> CommandResult:
    """Return the failed result that shows *text* and carries *error* as JSON."""
    return CommandResult(text=text, json_data={"error": error}, error=True)


async def _adopt(ctx: CliContext, claimed: str) -> None:
    """Make *claimed* the session's current name everywhere it is kept."""
    # Update the frozen CliContext so subsequent calls (REPL) see the CURRENT
    # name, not the stale original.
    object.__setattr__(ctx, "tty_name", claimed)
    # Keep the talk state's outgoing from_tty in sync with the new name.
    ctx.talk.sender.set_tty_name(claimed)

    await update_current_session(ctx, tty_name=claimed)
    # Keep the resume-reclaim hint current so the next resume reclaims the
    # RENAMED alias, not the stale one. The routing token is ctx.tty (the
    # session_id under identity routing).
    await ctx.relay.set_session_tty_hint(ctx.user, ctx.tty, claimed)


async def tty(ctx: CliContext, name: str) -> CommandResult:
    """Name the current session on the relay.

    A CLI session's stored record is renamed by its client after this returns
    (``DaemonCli.tty``), which undoes the relay rename if the store refuses.
    """
    name = name.strip()

    error = validate_tty_name(name) if name else None
    if error:
        return _refusal(f"Error: {error}", error)

    # Claim new name, then release old on success (DES-035).
    try:
        claimed = await rename_tty(
            ctx.relay,
            ctx.user,
            ctx.session_key,
            ctx.tty_name,
            preferred=name or None,
        )
    except ValueError:
        msg = f"Error: name {name!r} already in use by another session."
        return _refusal(msg, msg)
    except RuntimeError:
        msg = "Error: failed to claim TTY name after retries."
        return _refusal(msg, msg)

    await _adopt(ctx, claimed)
    return CommandResult(
        text=f"TTY: {claimed}",
        json_data={"tty": claimed},
    )
