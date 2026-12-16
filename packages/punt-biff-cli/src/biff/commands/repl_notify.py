"""REPL notification state — tracks changes for inline display.

Compares current unread count and wall state with the previous
snapshot. Returns notification lines to print before the prompt.
"""

from __future__ import annotations

from typing import Self, final

from biff.wire._formatting import TABLE_WIDTH, visible_width, wrap_cells
from biff.wire.formatting import sanitized_sender, visible_text
from biff.wire.models import WallPost
from biff.wire.wall_format import format_remaining


@final
class NotifyState:
    """Mutable state for between-command notification checks."""

    __slots__ = ("_last_unread", "_last_wall_key")

    _last_unread: int
    _last_wall_key: str

    def __new__(cls) -> Self:
        """Start with nothing seen, so the first check reports everything."""
        self = super().__new__(cls)
        self._last_unread = 0
        self._last_wall_key = ""
        return self

    def check(self, unread: int, wall: WallPost | None) -> list[str]:
        """Compare current state with previous and return notification lines.

        Each returned string is a complete notification line ready to print.
        Returns an empty list when nothing changed.
        """
        lines = [
            *self._unread_lines(unread, self._last_unread),
            *self._wall_lines(wall, self._last_wall_key),
        ]
        self.sync(unread, wall)
        return lines

    def sync(self, unread: int, wall: WallPost | None) -> None:
        """Update state without generating notifications.

        Call after the user's own command changes state (e.g., posting
        a wall or reading messages) to prevent self-notification on the
        next poll.
        """
        self._last_unread = unread
        self._last_wall_key = self._wall_key(wall)

    @staticmethod
    def _unread_lines(unread: int, last_unread: int) -> list[str]:
        """Announce messages that arrived since the last check.

        Going from unread to caught up (someone read elsewhere) is silent.
        """
        if unread <= last_unread:
            return []
        delta = unread - last_unread
        plural = "s" if delta != 1 else ""
        return [f"  \033[33m📬 {delta} new message{plural}\033[0m"]

    @staticmethod
    def _wall_lines(wall: WallPost | None, last_wall_key: str) -> list[str]:
        """Announce a changed or cleared wall.

        Keyed on (text, posted_at) so re-posts and expiry extensions are
        detected even when text is unchanged.
        """
        if wall is None:
            if last_wall_key:
                return ["  \033[2m📢 Wall cleared\033[0m"]
            return []
        if NotifyState._wall_key(wall) == last_wall_key:
            return []
        # Wall fields are remote-controlled; strip terminal escapes and
        # cap the label length before this line is printed to the REPL
        # between commands. ``WallPost.from_user`` has no
        # ``max_length`` and feeds directly into the wrap-width budget
        # below — an uncapped sender collapses ``width`` toward 1 and
        # explodes into one hard-broken line per glyph.
        from_user = sanitized_sender(wall.from_user)
        # Wall text can run up to 512 chars — a CJK/emoji-heavy
        # post must wrap the same way format_wall/format_wall_status_line
        # already do, and a control-only post must show the same
        # visible_text fallback instead of rendering an empty-looking
        # banner with no hint the message was dropped.
        wall_text = visible_text(wall.text)
        remaining = format_remaining(wall.expires_at)
        return [NotifyState._format_wall_banner(from_user, wall_text, remaining)]

    @staticmethod
    def _format_wall_banner(from_user: str, text: str, remaining: str) -> str:
        r"""Render the between-prompt wall banner, wrapped to table width.

        Shares :func:`biff.wire.wall_format.format_wall_status_line`'s wrap
        treatment — wall text can run up to 512 chars and is potentially
        CJK/emoji-heavy, so it must wrap like every other wall render site
        instead of overflowing 80 columns on one unbounded line. The
        ``\\033[1;31m`` / ``\\033[0m`` color wrapper is applied to the whole
        composed block — opening before the first line, closing after the
        last — rather than embedded per line, so a wrap boundary can never
        land inside the escape.

        The ``(remaining)`` suffix is reserved out of the wrap budget up
        front, the same way :func:`~biff.wire.wall_format.format_wall_status_line`
        does — appending it to the last chunk after :func:`wrap_cells` has
        already chosen line breaks would let an unbroken glyph run fill the
        wrap budget exactly, and the suffix would then push that line past
        :data:`TABLE_WIDTH`.
        """
        prefix = f"  📢 WALL {from_user}: "
        suffix = f" ({remaining})"
        width = max(TABLE_WIDTH - visible_width(prefix) - visible_width(suffix), 1)
        chunks = wrap_cells(text, width, preserve_whitespace=True) or [""]
        indent = " " * visible_width(prefix)
        rendered = [
            (prefix if i == 0 else indent) + chunk for i, chunk in enumerate(chunks)
        ]
        rendered[-1] += suffix
        body = "\n".join(rendered)
        return f"\033[1;31m{body}\033[0m"

    @staticmethod
    def _wall_key(wall: WallPost | None) -> str:
        """Fingerprint a wall post for change detection.

        Includes text and posted_at so re-posts with the same text
        but different timestamps are detected as changes.
        """
        if wall is None:
            return ""
        return f"{wall.text}|{wall.posted_at.isoformat()}"
