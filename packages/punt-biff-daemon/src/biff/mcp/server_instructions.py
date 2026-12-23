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
    "HOW YOU RECEIVE (passive polling). Without a push channel or scheduler, "
    "NOTHING wakes you between turns. With permission, check for invites and "
    "talk lines with `talk_read` and unread mail with `read_messages`. "
    "Reply in a conversation with `talk` and to mail with `write`.\n\n"
    "Where the Biff commands are available, `/biff:read` checks now. "
    "`/biff:read 5m` or `/biff:read 1m` schedules checks only with a host "
    "scheduler. Saving an interval alone does not start a turn. "
    "`/biff:read n` stops scheduled checks and "
    "`/biff:read status` reports the configuration."
)
