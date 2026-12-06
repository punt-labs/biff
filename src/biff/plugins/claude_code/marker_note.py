"""Tell a session that biff cannot read the markers that say whether it is on."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from biff._stdlib import is_enabled

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["UnreadableMarkerNote"]


@final
class UnreadableMarkerNote:
    """The one line a SessionStart hook adds when an enablement marker is unreadable.

    Every gated hook goes quiet then, and a hook's stderr reaches no one, so the
    session is told through its context, naming the path.
    """

    _root: Path | None  # None outside a git checkout, where no marker exists

    def __new__(cls, root: Path | None) -> Self:
        """Hold the checkout whose markers the note is about."""
        self = super().__new__(cls)
        self._root = root
        return self

    def text(self) -> str:
        """Return the note, or an empty string when the markers can be read."""
        try:
            if self._root is not None:
                is_enabled(self._root)
        except OSError as exc:
            return (
                f"biff is not running here: it cannot read {exc.filename}: "
                f"{exc.strerror}. Fix its permissions, then restart Claude Code."
            )
        return ""
