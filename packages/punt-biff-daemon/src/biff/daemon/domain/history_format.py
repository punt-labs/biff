"""Session history and the inbox, rendered as columnar tables."""

from __future__ import annotations

from datetime import datetime

from biff.wire._formatting import (
    HEADER_PREFIX,
    ROW_PREFIX,
    ColumnSpec,
    format_table,
    terminal_safe,
)
from biff.wire.formatting import address_label
from biff.wire.models import Message, SessionEvent
from biff.wire.repo_label import RepoLabel
from biff.wire.sender_text import SenderText

__all__ = ["LAST_SPECS", "READ_SPECS", "format_last", "format_read", "pair_events"]

# ---------------------------------------------------------------------------
# /last — session history
# ---------------------------------------------------------------------------

LAST_SPECS: list[ColumnSpec] = [
    ColumnSpec("NAME", min_width=10),
    ColumnSpec("REPO", min_width=4),
    ColumnSpec("HOST", min_width=4),
    ColumnSpec("LOGIN", min_width=16),
    ColumnSpec("LOGOUT", min_width=15),
    ColumnSpec("DURATION", min_width=8, fixed=False),
]


def _format_duration(login_ts: datetime, logout_ts: datetime) -> str:
    """Format duration between login and logout as ``H:MM``."""
    total_seconds = max(0, int((logout_ts - login_ts).total_seconds()))
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    return f"{hours}:{minutes:02d}"


def _format_timestamp(dt: datetime) -> str:
    """Format a datetime as ``Mon Feb 22 14:01``."""
    return dt.strftime("%a %b %d %H:%M")


def pair_events(
    events: list[SessionEvent],
) -> list[tuple[SessionEvent, SessionEvent | None]]:
    """Pair login events with their corresponding logout events.

    Returns a list of ``(login, logout | None)`` tuples in the same
    relative order as their login events appear in *events*.  A
    ``None`` logout means the session is still active or no logout
    was recorded — the caller uses ``active_keys`` to distinguish
    between the two.
    """
    logouts: dict[str, list[SessionEvent]] = {}
    logins: list[SessionEvent] = []

    for event in events:
        if event.event == "logout":
            logouts.setdefault(event.session_key, []).append(event)
        else:
            logins.append(event)

    pairs: list[tuple[SessionEvent, SessionEvent | None]] = []
    for login in logins:
        key = login.session_key
        matching_logout: SessionEvent | None = None
        if key in logouts:
            for i, lo in enumerate(logouts[key]):
                if lo.timestamp >= login.timestamp:
                    matching_logout = lo
                    logouts[key].pop(i)
                    break
        pairs.append((login, matching_logout))

    return pairs


def format_last(
    pairs: list[tuple[SessionEvent, SessionEvent | None]],
    active_keys: set[str],
) -> str:
    """Build a columnar table matching Unix ``last(1)`` style.

    ``SessionEvent.user``/``tty_name``/``hostname`` have no ``max_length``
    on the wire, and NAME/HOST are *fixed* :data:`LAST_SPECS` columns —
    bounded the same way :func:`_format_who_name`/:func:`format_who` bound
    the equivalent ``/who`` fields.
    """
    rows: list[list[str]] = []
    for login, logout in pairs:
        tty = login.tty_name or (login.tty[:8] if login.tty else "")
        name = address_label(login.user, tty)
        repo = str(RepoLabel(login.repo)) or "-"
        host = SenderText.token(login.hostname) if login.hostname else "-"
        login_str = _format_timestamp(login.timestamp)
        if logout is not None:
            logout_str = _format_timestamp(logout.timestamp)
            duration = _format_duration(login.timestamp, logout.timestamp)
        elif login.session_key in active_keys:
            logout_str = "still logged in"
            duration = "-"
        else:
            logout_str = "gone"
            duration = "-"
        rows.append([name, repo, host, login_str, logout_str, duration])

    if not rows:
        return "No session history."

    return format_table(LAST_SPECS, rows)


# ---------------------------------------------------------------------------
# /read — message inbox
# ---------------------------------------------------------------------------

READ_SPECS: list[ColumnSpec] = [
    ColumnSpec("FROM", min_width=10),
    ColumnSpec("DATE", min_width=16),
    ColumnSpec("MESSAGE", min_width=10, fixed=False),
]


def _render_message_rows(messages: list[Message]) -> tuple[int, str, str]:
    """Return ``(count, noun, indented_table)`` for a list of messages.

    The count is derived from the exact list it's rendered beside — never
    computed separately, so it cannot disagree with the table.
    """
    rows: list[list[str]] = []
    for m in messages:
        ts = m.timestamp.strftime("%a %b %d %H:%M")
        sender = address_label(m.from_user, m.from_tty)
        rows.append([sender, ts, terminal_safe(m.body)])
    table = format_table(READ_SPECS, rows)
    count = len(messages)
    noun = "message" if count == 1 else "messages"
    # Indent the table under a section/count header: replace the leading
    # HEADER_PREFIX on the column-header line with ROW_PREFIX so it aligns
    # as a sub-table row.
    indented_table = ROW_PREFIX + table[len(HEADER_PREFIX) :]
    return count, noun, indented_table


def format_read(messages: list[Message]) -> str:
    """Format messages in BSD ``from(1)`` style, with a leading count.

    The FROM column renders a copy-pasteable reply address:
    ``user:ttyNN`` when the sender's tty is known, ``user`` otherwise.

    ``Message.from_user``/``from_tty`` have no ``max_length`` on the wire.
    FROM is a *fixed* :data:`READ_SPECS` column (unbounded content widens
    it for every row) and MESSAGE is the table's variable/wrap column
    (unbounded FROM content shrinks the shared wrap budget toward its
    floor for every row) — :func:`sanitized_address` bounds both.

    The count in the leading line is derived from ``len(messages)`` —
    the same list the table below renders — never from a separately
    polled summary. The tool description's "(N unread)" marker is
    computed on an independent timer and can be stale relative to a
    live fetch; a caller reading that marker and this return value as
    two counts of the same fetch will see them disagree. This return
    value is the only count guaranteed synchronized with what it is
    printed next to.
    """
    count, noun, indented_table = _render_message_rows(messages)
    return f"{HEADER_PREFIX}{count} new {noun}\n{indented_table}"
