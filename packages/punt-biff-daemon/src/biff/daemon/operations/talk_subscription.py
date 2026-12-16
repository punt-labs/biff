"""Whether the server holds this session's talk subscription."""

from __future__ import annotations

from typing import Self, final

__all__ = ["TalkSubscription"]


@final
class TalkSubscription:
    """Whether the talk subscription is confirmed, as talk reads report it.

    The feed that keeps the subscription alive records it here; a talk read
    tells the agent whether frames can reach it yet.
    """

    __slots__ = ("_live",)

    _live: bool

    def __new__(cls) -> Self:
        """Create a subscription that is not yet confirmed."""
        self = super().__new__(cls)
        self._live = False
        return self

    @property
    def live(self) -> bool:
        """Whether the server holds the subscription."""
        return self._live

    def confirm(self) -> None:
        """Record that the server holds the subscription."""
        self._live = True

    def lose(self) -> None:
        """Record that the subscription is gone or not yet confirmed."""
        self._live = False
