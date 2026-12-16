"""Wall posts and the durations they last, rendered for a terminal."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from biff.wire._formatting import (
    ROW_PREFIX,
    TABLE_WIDTH,
    terminal_safe,
    visible_width,
    wrap_cells,
)
from biff.wire.formatting import visible_text
from biff.wire.models import WallPost
from biff.wire.sender_text import SenderText

__all__ = [
    "format_remaining",
    "format_wall",
    "format_wall_confirmation",
    "format_wall_status_line",
    "parse_duration",
    "sanitize_wall_message",
]
# Wrap budget for the wall body under the standard ROW_PREFIX indent.
_WALL_TEXT_WIDTH = TABLE_WIDTH - len(ROW_PREFIX)

# ---------------------------------------------------------------------------
# Duration parsing (shared by wall CLI + MCP tool)
# ---------------------------------------------------------------------------

_DURATION_UNITS: dict[str, int] = {"m": 60, "h": 3600, "d": 86400}
_MAX_DURATION = timedelta(days=3)  # Capped by sessions KV bucket TTL
_DEFAULT_DURATION = timedelta(hours=1)


def parse_duration(s: str) -> timedelta:
    """Parse a human duration string like ``30m``, ``2h``, ``1d``.

    Returns :data:`_DEFAULT_DURATION` (1 hour) when *s* is empty.
    """
    s = s.strip().lower()
    if not s:
        return _DEFAULT_DURATION
    if len(s) < 2 or s[-1] not in _DURATION_UNITS:
        msg = f"Unrecognized duration {s!r}. Use 30m, 2h, 1d, 3d."
        raise ValueError(msg)
    try:
        n = int(s[:-1])
    except ValueError:
        msg = f"Unrecognized duration {s!r}. Use 30m, 2h, 1d, 3d."
        raise ValueError(msg) from None
    if n <= 0:
        msg = "Duration must be positive."
        raise ValueError(msg)
    try:
        td = timedelta(seconds=n * _DURATION_UNITS[s[-1]])
    except OverflowError:
        msg = f"Duration {s!r} exceeds maximum of 3 days."
        raise ValueError(msg) from None
    if td > _MAX_DURATION:
        msg = f"Duration {s!r} exceeds maximum of 3 days."
        raise ValueError(msg)
    return td


def format_remaining(expires_at: datetime) -> str:
    """Human-readable time remaining until *expires_at*."""
    remaining = expires_at - datetime.now(UTC)
    total_seconds = int(remaining.total_seconds())
    if total_seconds <= 0:
        return "expired"
    hours, remainder = divmod(total_seconds, 3600)
    minutes = remainder // 60
    if hours > 0:
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"
    return f"{minutes}m" if minutes else "<1m"


# ---------------------------------------------------------------------------
# /wall — team broadcast
# ---------------------------------------------------------------------------


def sanitize_wall_message(message: str) -> str:
    """Normalize a wall message for posting.

    Strips all non-printable characters via :func:`terminal_safe` (control,
    ESC/OSC introducers, and other C0/C1 chars) and collapses runs of
    whitespace to single spaces.  This is input-side hygiene; render sites
    sanitize again at the output boundary.
    """
    return " ".join(terminal_safe(message).split())


def format_wall(wall: WallPost) -> str:
    """Format a wall post for display, wrapped to the table width.

    Wall text can run up to 512 characters — a CJK- or
    emoji-heavy post would otherwise overflow the 80-column terminal on a
    single unwrapped line, the same defect class fixed for who/read/talk.

    ``WallPost.text`` requires at least one character on the wire, but a
    body made entirely of control/escape characters renders to nothing once
    :func:`terminal_safe` strips them — falling through would show teammates
    a bare, empty-looking ``▶  WALL`` banner with no hint the poster's
    message was silently dropped.  See :func:`visible_text` for how a
    control-only body is distinguished from a whitespace-only one.

    Neither ``WallPost.from_user`` nor ``WallPost.from_tty`` has a
    ``max_length``, so the composed sender is capped via
    :func:`sanitized_sender` the same way :func:`format_talk_line` caps its
    label — otherwise a forged sender renders one unbounded header line.
    """
    remaining = format_remaining(wall.expires_at)
    sender = SenderText.sender(wall.from_user, wall.from_tty)
    text = visible_text(wall.text)
    chunks = wrap_cells(text, _WALL_TEXT_WIDTH, preserve_whitespace=True) or [""]
    body = "\n".join(ROW_PREFIX + chunk for chunk in chunks)
    return f"▶  WALL from {sender} ({remaining} remaining)\n{body}"


def format_wall_confirmation(post: WallPost) -> str:
    """Format the post-confirmation shown to the poster, wrapped to table width.

    Echoes the same up-to-512-char, potentially CJK/emoji-heavy text
    :func:`format_wall` renders on read-back, so the confirmation shown at
    post time must wrap the same way instead of embedding raw text on one
    unbounded line. A control-only body — see :func:`format_wall`
    — renders the same explicit fallback rather than a confirmation that
    looks successful but silently ate the poster's entire message.
    """
    remaining = format_remaining(post.expires_at)
    text = visible_text(post.text)
    chunks = wrap_cells(text, _WALL_TEXT_WIDTH, preserve_whitespace=True) or [""]
    body = "\n".join(ROW_PREFIX + chunk for chunk in chunks)
    return f"Wall posted ({remaining}):\n{body}"


def format_wall_status_line(post: WallPost) -> str:
    """Format the ``wall: sender: text (remaining)`` line shown by ``biff status``.

    Wraps the same way as :func:`format_wall` and :func:`format_wall_confirmation`
    — the body can run up to 512 chars and is potentially CJK/emoji-heavy —
    with continuation lines aligned under the sender label instead of
    embedding raw text on one unbounded line. Falls back the same
    way on a control-only body.

    ``WallPost.from_user`` has no ``max_length``, so the sender is capped via
    :func:`sanitized_sender` the same way :func:`format_talk_line` caps its
    label — otherwise a forged sender collapses ``width`` toward 1 and
    explodes the wrap into one hard-broken line per glyph, each carrying a
    sender-sized indent (the same O(label x body) amplification
    :func:`format_talk_line` already guards against).

    The ``(remaining)`` suffix is reserved out of the wrap budget up front
    rather than appended to the last chunk after :func:`wrap_cells` has
    already chosen line breaks. An unbroken glyph run with no space to break
    at can fill the wrap budget exactly — appending the suffix afterward
    would then push that line past :data:`TABLE_WIDTH`, the exact overflow
    this function exists to prevent.
    """
    remaining = format_remaining(post.expires_at)
    sender = SenderText.sender(post.from_user)
    text = visible_text(post.text)
    prefix = f"wall: {sender}: "
    suffix = f" ({remaining})"
    width = max(TABLE_WIDTH - visible_width(prefix) - visible_width(suffix), 1)
    chunks = wrap_cells(text, width, preserve_whitespace=True) or [""]
    indent = " " * visible_width(prefix)
    rendered = [
        (prefix if i == 0 else indent) + chunk for i, chunk in enumerate(chunks)
    ]
    rendered[-1] += suffix
    return "\n".join(rendered)
