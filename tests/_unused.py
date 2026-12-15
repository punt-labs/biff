"""Mark the arguments a test double receives but has no reason to read."""

from __future__ import annotations

__all__ = ["unused"]


def unused(*_args: object, **_kwargs: object) -> None:
    """Accept arguments a stand-in must take to keep its interface and ignores."""
