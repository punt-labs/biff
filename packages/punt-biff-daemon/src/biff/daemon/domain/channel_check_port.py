"""What a channel check promises its caller and how it can fail."""

from __future__ import annotations

from typing import Protocol

__all__ = ["CheckConfirmation", "CheckLostError", "CheckRefusedError"]


class CheckRefusedError(Exception):
    """The session's daemon refused the check; the message is the reason."""


class CheckLostError(ConnectionError):
    """The wait for the acknowledgement ended because the relay link was lost."""


class CheckConfirmation(Protocol):
    """A check in flight: wait for the one session it was sent to, then stop."""

    async def confirmed(self, timeout: float) -> bool:
        """Whether the session acknowledged within *timeout* seconds.

        Raises:
            CheckRefusedError: The session's daemon refused the request.
            CheckLostError: The relay link closed before any answer.
        """
        ...

    async def close(self) -> None:
        """Stop waiting for an answer."""
        ...
