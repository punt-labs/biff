"""``biff tty`` — name the current CLI session."""

from __future__ import annotations

from biff.cli_context import CliContext
from biff.commands._result import CommandResult
from biff.commands._session import update_current_session
from biff.tty import rename_tty, validate_tty_name


async def tty(ctx: CliContext, name: str) -> CommandResult:
    """Name the current session on the relay.

    A CLI session's stored record is renamed by its client after this returns
    (``DaemonCli.tty``), which undoes the relay rename if the store refuses.
    """
    name = name.strip()

    if name:
        error = validate_tty_name(name)
        if error:
            return CommandResult(
                text=f"Error: {error}", json_data={"error": error}, error=True
            )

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
        return CommandResult(text=msg, json_data={"error": msg}, error=True)
    except RuntimeError:
        msg = "Error: failed to claim TTY name after retries."
        return CommandResult(text=msg, json_data={"error": msg}, error=True)

    # Update the frozen CliContext so subsequent calls (REPL) see the CURRENT
    # name, not the stale original.
    object.__setattr__(ctx, "tty_name", claimed)
    # Keep the talk state's outgoing from_tty in sync with the new name.
    ctx.talk.set_tty_name(claimed)

    await update_current_session(ctx, tty_name=claimed)
    # Keep the resume-reclaim hint current so the next resume reclaims the
    # RENAMED alias, not the stale one. The routing token is ctx.tty (the
    # session_id under identity routing).
    await ctx.relay.set_session_tty_hint(ctx.user, ctx.tty, claimed)
    return CommandResult(
        text=f"TTY: {claimed}",
        json_data={"tty": claimed},
    )
