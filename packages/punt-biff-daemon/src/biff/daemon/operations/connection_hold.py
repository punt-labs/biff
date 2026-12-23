"""What a connection holds besides its session: a subscription and two reactions."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.refusal import RefusalError
from biff.daemon.operations.account_auth import AccountAuth
from biff.wire.frame_reply import ErrorCode

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Callable

    from biff.wire.frame_client import Hello

__all__ = ["ConnectionHold"]


def _ignore() -> None:
    """Do nothing: the default reaction to being replaced or ended."""


@dataclass(frozen=True, slots=True)
class _Policy:
    replaced: Callable[[], None] = _ignore
    ended: Callable[[], None] = _ignore
    methods: frozenset[str] | None = None

    def allows(self, method: str) -> bool:
        """Return whether this connection can run the requested operation."""
        return self.methods is None or method in self.methods


@final
class ConnectionHold:
    """A connection's one subscription task and what to do when its run is over."""

    __slots__ = ("_policy", "_subscription")

    _subscription: asyncio.Task[None] | None
    _policy: _Policy

    def __new__(cls) -> Self:
        """Create a hold with no subscription and nothing to do when it ends."""
        self = super().__new__(cls)
        self._subscription = None
        self._policy = _Policy()
        return self

    def restrict_methods(self, hello: Hello) -> None:
        """Limit a signed wire connection to its proved operation."""
        self._policy = replace(self._policy, methods=AccountAuth.methods(hello))

    def require_method(self, method: str) -> None:
        """Reject requests outside the admitted scope."""
        if not self._policy.allows(method):
            msg = "operation not permitted for this connection"
            raise RefusalError.of(ErrorCode.SESSION_CONFLICT, msg)

    def on_replaced(self, callback: Callable[[], None]) -> None:
        """Call *callback* when a newer run replaces this connection's run."""
        self._policy = replace(self._policy, replaced=callback)

    def on_ended(self, callback: Callable[[], None]) -> None:
        """Call *callback* when the session this connection is bound to ends."""
        self._policy = replace(self._policy, ended=callback)

    def replace(self) -> None:
        """Release the subscription and tell the owner this run is over."""
        self.release_subscription()
        self._policy.replaced()

    def end(self) -> None:
        """Release the subscription and tell the owner the session is over."""
        self.release_subscription()
        self._policy.ended()

    def hold_subscription(self, task: asyncio.Task[None]) -> bool:
        """Keep *task* as this connection's subscription; refuse a second one."""
        if not self._policy.allows("subscribe"):
            return False
        return self._reserve(task)

    def _reserve(self, task: asyncio.Task[None]) -> bool:
        if self._subscription is not None:
            return False
        self._subscription = task
        return True

    def release_subscription(self) -> None:
        """Stop this connection's subscription, if it has one."""
        if self._subscription is not None:
            self._subscription.cancel()
            self._subscription = None
