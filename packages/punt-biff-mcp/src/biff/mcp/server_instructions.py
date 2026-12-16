"""What the server tells a client about biff when it connects."""

from __future__ import annotations

__all__ = ["SERVER_INSTRUCTIONS"]

SERVER_INSTRUCTIONS = (
    "Biff is a communication tool for software engineers. "
    "Use these tools to send messages, check presence, "
    "and coordinate with your team.\n\n"
    "All biff tool output is pre-formatted plain text using unicode "
    "characters for alignment. Always emit biff output verbatim — "
    "never reformat, never convert to markdown tables, never wrap "
    "in code fences or boxes.\n\n"
    "HOW YOU RECEIVE (biff is passive/pull). Incoming talk invites, "
    "talk messages, and /write mail are held on the server and surface "
    "by MUTATING TOOL DESCRIPTIONS: the `talk` tool gains a leading "
    "'[TALK] ...' and `read_messages` gains '(N unread)'. Both fire "
    "tools/list_changed. NOTHING wakes you between turns — you only "
    "notice a changed description on your NEXT activity.\n\n"
    "One command, multiple forms: `/biff:read 5m` starts polling every "
    "5m (sets the server cadence and schedules a recurring model check); "
    "`/biff:read n` stops; `/biff:read status` shows config; bare "
    "`/biff:read` checks now. Run `/biff:read 1m` once to stay "
    "responsive. The no-arg check inspects those two descriptions and "
    "pulls ONLY when a marker is present — a description-check, not a "
    "blind call. When `talk` shows '[TALK]', call `talk_read` (pending "
    "invites + real-time messages); when `read_messages` shows "
    "'(N unread)', call `read_messages` (mail). Reply with `talk` or "
    "`write`. Cadence: talk is real-time (~1m); mail is async "
    "(~5-10m)."
)
