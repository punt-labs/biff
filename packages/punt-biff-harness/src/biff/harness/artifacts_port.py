"""The port for the guide, markers and ignore rules ``enable`` writes."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["ActivationGuide", "CheckoutArtifactStore"]


class ActivationGuide(Protocol):
    """The agent guide one scope deposits into a checkout."""

    @property
    def paths(self) -> tuple[Path, Path]:
        """Return the guide file and its inventory file."""
        ...

    def validate(self, *, refresh: bool) -> None:
        """Refuse a guide or inventory that is occupied by something foreign.

        Raises:
            ValueError: an occupied path cannot be replaced.
        """
        ...

    def deposit(self, *, refresh: bool) -> bool:
        """Write the guide.  Returns ``True`` when a file changed."""
        ...


class CheckoutArtifactStore(Protocol):
    """The flags, markers and ignore rules of one scope in one checkout."""

    @property
    def directory(self) -> Path:
        """Return the scope's tool-owned directory."""
        ...

    @property
    def disabled(self) -> Path:
        """Return the flag that turns this scope off."""
        ...

    @property
    def guide(self) -> ActivationGuide:
        """Return the guide owned by this scope."""
        ...

    def present(self, flag: Path) -> bool:
        """Return whether *flag* exists, raising when its directory is unreadable."""
        ...

    def holds_file(self, path: Path) -> bool:
        """Return whether *path* is a regular file, raising when it cannot be told."""
        ...

    def put_flag(self, name: str) -> bool:
        """Create a regular flag.  Returns ``True`` when one was written."""
        ...

    def write_marker(self) -> bool:
        """Write the policy marker.  Returns ``True`` when it changed."""
        ...

    def remove_marker(self) -> bool:
        """Remove the policy marker.  Returns ``True`` when it was present."""
        ...

    def ignore_stray_locks(self) -> str:
        """Keep a lock file a failed run left out of ``git status``.

        Returns the note to attach to a failure, or an empty string.
        """
        ...

    def ignore_locks(self) -> bool:
        """Ignore the lock files.  Returns ``True`` when a rule was added."""
        ...

    def report(self, operation: str, changes: dict[str, bool]) -> None:
        """Log which fixed labels changed, never artifact contents or paths."""
        ...
