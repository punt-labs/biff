"""What a connection holds besides its session: a subscription and two reactions."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Callable

__all__ = ["ConnectionHold"]


def _ignore() -> None:
    """Do nothing: the default reaction to being replaced or ended."""


@dataclass(frozen=True, slots=True)
class _Reactions:
    replaced: Callable[[], None] = _ignore
    ended: Callable[[], None] = _ignore


@final
class ConnectionHold:
    """A connection's one subscription task and what to do when its run is over."""

    __slots__ = ("_reactions", "_subscription")

    _subscription: asyncio.Task[None] | None
    _reactions: _Reactions

    def __new__(cls) -> Self:
        """Create a hold with no subscription and nothing to do when it ends."""
        self = super().__new__(cls)
        self._subscription = None
        self._reactions = _Reactions()
        return self

    def on_replaced(self, callback: Callable[[], None]) -> None:
        """Call *callback* when a newer run replaces this connection's run."""
        self._reactions = replace(self._reactions, replaced=callback)

    def on_ended(self, callback: Callable[[], None]) -> None:
        """Call *callback* when the session this connection is bound to ends."""
        self._reactions = replace(self._reactions, ended=callback)

    def replace(self) -> None:
        """Release the subscription and tell the owner this run is over."""
        self.release_subscription()
        self._reactions.replaced()

    def end(self) -> None:
        """Release the subscription and tell the owner the session is over."""
        self.release_subscription()
        self._reactions.ended()

    def hold_subscription(self, task: asyncio.Task[None]) -> bool:
        """Keep *task* as this connection's subscription; refuse a second one."""
        if self._subscription is not None:
            return False
        self._subscription = task
        return True

    def release_subscription(self) -> None:
        """Stop this connection's subscription, if it has one."""
        if self._subscription is not None:
            self._subscription.cancel()
            self._subscription = None
