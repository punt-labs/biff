"""The context a CLI command runs in: relay connection plus session identity."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Self

from biff.daemon.domain.activation_source import ActivationSource
from biff.daemon.domain.key_source import KeySource, KeyTable
from biff.daemon.domain.relay_port import Relay
from biff.daemon.domain.role_source import RoleSource, RoleTable
from biff.daemon.operations.talk_state import TalkState
from biff.wire.models import BiffConfig
from biff.wire.tty import format_address, is_talk_address


@dataclass(frozen=True)
class CliContext:
    """Context for a CLI command: relay connection + identity."""

    relay: Relay
    config: BiffConfig
    session_key: str
    user: str
    tty: str
    tty_name: str = ""
    org_repos: frozenset[str] = frozenset()
    repo_root: Path | None = None
    roles: RoleSource = field(default_factory=RoleTable.empty)
    keys: KeySource = field(default_factory=KeyTable.empty)
    # None for a session in no checkout: there is no marker to describe.
    activation: ActivationSource | None = None
    talk: TalkState = field(init=False)
    # Self + explicit peers + org-discovered repos; derived, so every context
    # built by ``replace`` recomputes it.
    visible_repos: frozenset[str] = field(init=False)

    def __post_init__(self) -> None:
        """Derive the visible repos and compose the shared ephemeral talk state.

        ``TalkState`` is mutable and held by reference inside the frozen
        context — the same seating ``ServerState`` gives its
        ``ActivityTracker``.  Both front-ends feed it every talk
        notification and drain it in their own idiom (talk_state.py).
        """
        object.__setattr__(
            self,
            "visible_repos",
            self.config.visible_repos | self.org_repos,
        )
        object.__setattr__(
            self,
            "talk",
            TalkState(
                relay=self.relay,
                user=self.user,
                tty=self.tty,
                session_key=self.session_key,
                tty_name=self.tty_name,
            ),
        )

    @property
    def mailbox_address(self) -> str | None:
        """Format a safe mailbox address, including the display name if present."""
        if is_talk_address(self.user, self.tty_name):
            return format_address(self.user, self.tty_name)
        return None

    def with_tty_name(self, tty_name: str) -> Self:
        """Return this context under a new display tty name, with the same talk state.

        ``dataclasses.replace`` builds a fresh context, whose ``__post_init__``
        would seat a new, empty ``TalkState`` and lose a conversation in
        progress.  A context that outlives its first change (a daemon session)
        changes through these methods instead.
        """
        self.talk.sender.set_tty_name(tty_name)
        if tty_name == self.tty_name:
            return self
        return self._carrying_talk(replace(self, tty_name=tty_name))

    def with_org_repos(self, org_repos: frozenset[str]) -> Self:
        """Return this context seeing *org_repos*, with the same talk state."""
        if org_repos == self.org_repos:
            return self
        return self._carrying_talk(replace(self, org_repos=org_repos))

    def _carrying_talk(self, evolved: Self) -> Self:
        object.__setattr__(evolved, "talk", self.talk)
        return evolved
