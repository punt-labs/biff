"""Text another session chose, as a model-readable description may show it."""

from __future__ import annotations

import re
from typing import final

from biff.formatting import terminal_safe
from biff.tty import validate_routing_id, validate_tty_name

__all__ = ["SenderText"]

_HANDLE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
"""A user handle a runnable address may carry: one token, no spaces or quotes."""

_SENDER_WIDTH = 40
_BODY_WIDTH = 200


@final
class SenderText:
    """What a description may say of words another session wrote.

    A tool description is read by the model as instructions.  A name or a wall that
    a sender chose therefore appears only inside quotes, on one line and bounded,
    where it cannot continue the sentence around it; and an address appears as
    something to run only when it fits the grammar of the address the ``talk`` tool
    accepts, which has no room for free text.
    """

    __slots__ = ()

    @staticmethod
    def quoted(raw: str, width: int = _SENDER_WIDTH) -> str:
        """Return *raw* as a quoted, single-line, bounded value."""
        one_line = " ".join(terminal_safe(raw[: width * 4]).split()).replace('"', "'")
        clipped = one_line if len(one_line) <= width else one_line[: width - 1] + "…"
        return f'"{clipped}"'

    @staticmethod
    def body(raw: str) -> str:
        """Return a wall's text, quoted and bounded for a description."""
        return SenderText.quoted(raw, _BODY_WIDTH)

    @staticmethod
    def is_address(user: str, tty: str = "") -> bool:
        """Return whether ``user[:tty]`` is an address the ``talk`` tool resolves."""
        named = (
            not tty
            or validate_tty_name(tty) is None
            or validate_routing_id(tty) is None
        )
        return bool(_HANDLE.match(user)) and named
