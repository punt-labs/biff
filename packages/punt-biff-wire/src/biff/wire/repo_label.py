"""A repo name as a person reads it, not as the relay stores it."""

from __future__ import annotations

from typing import Self, final

__all__ = ["RepoLabel"]


@final
class RepoLabel:
    """The stored (sanitized) name of a repo, shown as ``owner/repo``.

    The relay stores ``owner/repo`` as ``owner__repo``.  Showing reverses the
    first ``__``, so ``"punt-labs__biff"`` reads as ``"punt-labs/biff"``, and a
    name with no ``__`` reads unchanged.

    The round-trip is lossy: a repo name that legitimately contains ``__`` is
    read as an owner/repo separator.
    """

    __slots__ = ("_stored",)

    _stored: str

    def __new__(cls, stored: str) -> Self:
        """Label the repo the relay stores as *stored*."""
        self = super().__new__(cls)
        self._stored = stored
        return self

    def __str__(self) -> str:
        """Return the name as shown: the first ``__`` read as ``/``."""
        return self._stored.replace("__", "/", 1) if self._stored else self._stored

    def __repr__(self) -> str:
        """Return the constructor call that rebuilds this label."""
        return f"RepoLabel({self._stored!r})"
