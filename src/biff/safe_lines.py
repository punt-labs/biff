"""Text from another process, made safe for a terminal one line at a time."""

from __future__ import annotations

import sys
from typing import Self, final

from biff.wire._formatting import terminal_safe

__all__ = ["SafeLines"]


@final
class SafeLines:
    """Multi-line text cleaned of escapes, its line breaks kept.

    :func:`terminal_safe` drops every non-printable character, newlines
    included, so text that runs over several lines (an error carrying biffd's
    own text) is cleaned a line at a time or its lines run together.
    """

    __slots__ = ("_text",)

    _text: str

    def __new__(cls, text: str) -> Self:
        """Wrap *text*, which may hold escapes and several lines."""
        self = super().__new__(cls)
        self._text = text
        return self

    @staticmethod
    def failed(exc: BaseException) -> None:
        """Print why a command failed to stderr, each line cleaned for the terminal.

        A failure can carry biffd's own text over several lines.
        """
        sys.stderr.write(f"{SafeLines(f'Error: {exc}')}\n")
        sys.stderr.flush()

    def __str__(self) -> str:
        """Return the text with each line cleaned and the breaks kept."""
        return "\n".join(terminal_safe(line) for line in self._text.split("\n"))

    def __repr__(self) -> str:
        """Return the constructor call that makes this text."""
        return f"SafeLines({self._text!r})"
