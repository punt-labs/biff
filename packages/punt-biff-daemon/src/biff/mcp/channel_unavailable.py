"""The failure a channel send reports when no client stream can carry it."""

from __future__ import annotations

__all__ = ["ChannelUnavailableError"]


class ChannelUnavailableError(Exception):
    """No live client stream can carry the event."""
