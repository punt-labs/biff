"""What the session verbs ask of the per-repo pointer to a CLI session."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["SessionPointer"]


class SessionPointer(Protocol):
    """Which session each repo is attached to."""

    def read(self, repo_root: Path) -> str | None:
        """Return the pointed session id; ``None`` when none is written."""
        ...

    def write(self, repo_root: Path, session_id: str) -> None:
        """Point *repo_root* at *session_id*, replacing any earlier pointer."""
        ...
