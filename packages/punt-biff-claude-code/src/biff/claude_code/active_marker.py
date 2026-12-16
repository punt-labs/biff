"""The file that marks a session active, so its SessionEnd hook can find it."""

from __future__ import annotations

import logging
from typing import Self, final

from biff.wire._stdlib import active_dir
from biff.wire.unloggable import UnloggableError

__all__ = ["ActiveMarker"]

logger = logging.getLogger(__name__)


@final
class ActiveMarker:
    """The ``~/.punt-labs/biff/active/<safe_key>`` file of one session.

    It holds the session key, repo name and worktree root, one per line.  The
    SessionEnd hook reads these files to find the sessions of the checkout it
    is closing; readers accept a file without the third line.
    """

    __slots__ = ("_repo_name", "_session_key", "_worktree_root")

    _repo_name: str
    _session_key: str
    _worktree_root: str

    def __new__(cls, repo_name: str, session_key: str, worktree_root: str = "") -> Self:
        """Describe the marker of *session_key* in *repo_name*."""
        self = super().__new__(cls)
        self._repo_name = repo_name
        self._session_key = session_key
        self._worktree_root = worktree_root
        return self

    def write(self) -> None:
        """Write the marker, creating the active directory when it is missing."""
        directory = active_dir()
        directory.mkdir(parents=True, exist_ok=True)
        safe = self._session_key.replace(":", "-")
        (directory / safe).write_text(
            f"{self._session_key}\n{self._repo_name}\n{self._worktree_root}\n"
        )

    def write_logged(self) -> None:
        """Write the marker, logging an ``OSError`` rather than swallowing it.

        A missing marker breaks SessionEnd hook cleanup, so a failure must be
        visible in the logs.
        """
        try:
            self.write()
        except OSError as exc:
            logger.warning(
                "Failed to write active marker for %s: %s",
                self._repo_name,
                type(exc).__name__,
                exc_info=UnloggableError.traceable(exc),
            )
