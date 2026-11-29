"""The status files a harness session leaves in ``~/.punt-labs/biff/unread``."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final, Self, final

from biff._stdlib import biff_data_dir

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["UnreadFiles"]

logger = logging.getLogger(__name__)

_SUFFIXES: Final = (".json", ".nudged", ".active", ".polling")
"""The status JSON, the nudge hook's count, the activity stamp, the polling flag."""


@final
class UnreadFiles:
    """Removes the status files of one session once biffd has ended it.

    The session's hook removes them at SessionEnd, but a killed process, a crash
    or a closed terminal runs no hook, and nothing else would.  biffd ends every
    session sooner or later, so it owns the cleanup that covers those.  The
    session id has passed the id charset, so it cannot name a path outside the
    directory.
    """

    __slots__ = ("_stem",)

    _stem: Path

    def __new__(cls, session_id: str) -> Self:
        """Name the files of *session_id*."""
        self = super().__new__(cls)
        self._stem = biff_data_dir() / "unread" / session_id
        return self

    def remove(self) -> None:
        """Delete the files; one that is already gone is not an error.

        A file that cannot be removed (permissions, a directory or a file in its
        place) is logged and left: the session is ended whether or not its litter
        goes, and a failure here must never keep it from being forgotten.
        """
        for suffix in _SUFFIXES:
            path = self._stem.with_name(self._stem.name + suffix)
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("could not remove %s: %s", path, exc)
