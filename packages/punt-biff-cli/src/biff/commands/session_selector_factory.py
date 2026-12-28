"""Wire the stored-session adapters into the selector that chooses a session."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from biff.wire.config import load_cli_config
from biff.wire.session_pointer import CurrentPointer
from biff.wire.session_select import SessionSelector
from biff.wire.session_store import CliSessionStore
from biff.wire.tty import get_hostname

if TYPE_CHECKING:
    from pathlib import Path

    from biff.wire.config import ResolvedConfig
    from biff.wire.session_pointer_port import SessionPointer
    from biff.wire.session_store_port import SessionStore

__all__ = ["SessionSelectorFactory"]


@final
class SessionSelectorFactory:
    """Builds a ``SessionSelector`` over a session store and a repo pointer."""

    __slots__ = ("_pointer", "_store")

    _store: SessionStore
    _pointer: SessionPointer

    def __new__(cls, store: SessionStore, pointer: SessionPointer) -> Self:
        """Build selectors that read *store* and follow *pointer*."""
        self = super().__new__(cls)
        self._store = store
        self._pointer = pointer
        return self

    @classmethod
    def default(cls) -> Self:
        """Return the factory over the stores this host keeps on disk."""
        return cls(CliSessionStore.default(), CurrentPointer.default())

    @classmethod
    def cli_selector(
        cls, user_override: str | None, start: Path | None
    ) -> SessionSelector:
        """Load the CLI's configuration from *start* and build its selector."""
        resolved = load_cli_config(user_override=user_override, start=start)
        return cls.default().selector(resolved)

    def selector(self, resolved: ResolvedConfig) -> SessionSelector:
        """Build the selector for the identity and repo *resolved* names."""
        return SessionSelector(
            store=self._store,
            pointer=self._pointer,
            user=resolved.config.user,
            kind=resolved.config.kind,
            repo=resolved.config.repo_name,
            # Common root, so a linked worktree and the main checkout share one
            # default session.
            repo_root=resolved.repo_common_root,
            hostname=get_hostname(),
        )
