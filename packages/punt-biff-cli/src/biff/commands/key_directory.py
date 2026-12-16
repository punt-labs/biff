"""Where `biff key` publishes and reads public keys."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["KeyDirectory"]


class KeyDirectory(Protocol):
    """Publishes a handle's public fields and reads them back."""

    def publish(self, handle: str, fields: Mapping[str, str]) -> None:
        """Merge *fields* into *handle*'s published namespace.

        Raises ``OSError`` when the namespace was not written.
        """
        ...

    def fields(self, handle: str) -> dict[str, str]:
        """Return *handle*'s published fields; empty when it has none."""
        ...

    def npub(self, handle: str) -> str | None:
        """Return *handle*'s npub; ``None`` is a handle with no published key."""
        ...

    def is_handle(self, text: str) -> bool:
        """Return whether *text* is a well-formed handle."""
        ...
