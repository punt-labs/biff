"""What one server process remembers of its session between tool calls.

The tty name the ``tty`` tool last claimed outlives any single tool call and
belongs to the process, not to a ``ServerState``.  The unread file reads it.
"""

from __future__ import annotations

from typing import Self, final

__all__ = ["PROCESS_SESSION", "ProcessSession"]


@final
class ProcessSession:
    """The tty name of this process."""

    __slots__ = ("_tty_name",)

    _tty_name: str

    def __new__(cls) -> Self:
        """Start with no claimed name."""
        self = super().__new__(cls)
        self._tty_name = ""
        return self

    @property
    def tty_name(self) -> str:
        """The name the ``tty`` tool last claimed, for the unread file."""
        return self._tty_name

    def set_tty_name(self, name: str) -> None:
        """Record the name the ``tty`` tool claimed."""
        self._tty_name = name

    def reset(self) -> None:
        """Forget the tty name, for test isolation."""
        self._tty_name = ""


PROCESS_SESSION = ProcessSession()
