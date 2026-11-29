"""Text another session chose, as a model-readable text may show it."""

from __future__ import annotations

from typing import final

__all__ = ["SenderText"]

_SENDER_WIDTH = 40
_BODY_WIDTH = 200


@final
class SenderText:
    """What a text a model reads may say of words another session wrote.

    A description or a tool result is read by the model as instructions.  A name,
    a plan or a wall that a sender chose therefore appears only inside quotes, on
    one line and bounded, where it cannot continue the sentence around it.  An
    address to run is a different matter: it is built by
    :func:`biff.tty.is_talk_address`, whose grammar has no room for free text.
    """

    __slots__ = ()

    @staticmethod
    def escaped(text: str) -> str:
        """Return *text* with every non-printable character written out visibly.

        ``terminal_safe`` deletes them, which glues the words around a line break
        together and makes ``kai`` and ``kai`` plus a zero-width mark look alike.
        This shows them as escapes, so two names that differ differ on screen too.
        """
        return "".join(
            ch if ch.isprintable() else ch.encode("unicode_escape").decode()
            for ch in text
        )

    @staticmethod
    def quoted(raw: str, width: int = _SENDER_WIDTH) -> str:
        """Return *raw* as a quoted, single-line, bounded value.

        Line breaks of every kind and every other run of white space become one
        space, so words never glue; non-printable characters are shown escaped; a
        quote inside becomes an apostrophe, so the value cannot close its own quotes;
        and what is longer than *width* is cut with an ellipsis.
        """
        one_line = SenderText.escaped(" ".join(raw[: width * 4].split()))
        one_line = one_line.replace('"', "'")
        clipped = one_line if len(one_line) <= width else one_line[: width - 1] + "…"
        return f'"{clipped}"'

    @staticmethod
    def body(raw: str) -> str:
        """Return a wall's text, quoted and bounded for a description."""
        return SenderText.quoted(raw, _BODY_WIDTH)
