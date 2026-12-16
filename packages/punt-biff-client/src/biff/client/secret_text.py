"""Find and mask relay secrets in a piece of text, however the text quotes them."""

from __future__ import annotations

import json
import re
from functools import cache
from typing import TYPE_CHECKING, Final, Self, final
from urllib.parse import quote

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ["SecretText"]

REDACTED: Final = "[redacted]"
_CUT_FROM: Final = 8
_UPPER_HEX: Final = re.compile(r"%[0-9A-F]{2}")
_ESCAPE: Final = (
    r"(?:%[0-9A-Fa-f]{2}|\\u[0-9A-Fa-f]{4}|\\x[0-9A-Fa-f]{2}|\\[A-Za-z0-9\"'\\/])"
)
_ESCAPE_BEFORE: Final = re.compile(_ESCAPE + "$")
_ESCAPE_AT: Final = re.compile(_ESCAPE)


@final
class SecretText:
    """A piece of text asked where relay secrets are in it."""

    __slots__ = ("_text",)

    _text: str

    def __new__(cls, text: str) -> Self:
        """Look at *text*."""
        self = super().__new__(cls)
        self._text = text
        return self

    def shows_as_word(self, secret: str) -> bool:
        r"""Whether a form of *secret* stands as a word, not inside a longer one.

        Letters and digits on either side make it part of a longer word, unless
        they are an escape (``%2F``, ``\\n``, ``\\u0041``), which delimits.
        """
        text = self._text
        for form in self._forms(secret):
            at = text.find(form)
            while at != -1:
                if self._open_before(at) and self._open_after(at + len(form)):
                    return True
                at = text.find(form, at + 1)
        return False

    def ends_in_start_of(
        self, secret: str, shortest: int, longest: int | None = None
    ) -> bool:
        """Whether the text ends, after a delimiter, partway through *secret*.

        Only prefixes of *shortest* to *longest* characters count (any length from
        *shortest* up when *longest* is ``None``).
        """
        text = self._text
        return any(
            text.endswith(form[:kept]) and self._open_before(len(text) - kept)
            for form in self._forms(secret)
            for kept in range(
                min(len(form) - 1, len(text), longest or len(form)), shortest - 1, -1
            )
        )

    def masked(self, secrets: Iterable[str]) -> str:
        """Return the text with each of *secrets* masked, in every quoting.

        Masking is over the original text, so overlapping secrets leave no tail.
        A secret cut off at the end of the text is masked from eight characters,
        whatever precedes it: a shorter tail cannot be told from other text.
        """
        text = self._text
        found: list[tuple[int, int]] = []
        for secret in secrets:
            found += [m.span() for m in self._charwise(secret).finditer(text)]
            found += self._cut_tail(secret)
            for form in self._forms(secret):
                at = text.find(form)
                while at != -1:
                    found.append((at, at + len(form)))
                    at = text.find(form, at + 1)
                found += self._cut_form(form)
        pieces: list[str] = []
        at = 0
        for begin, stop in self._merged(found):
            pieces += [text[at:begin], REDACTED]
            at = stop
        return "".join([*pieces, text[at:]])

    def _cut_form(self, form: str) -> list[tuple[int, int]]:
        """Return the tail of the text that is the start of a quoted *form*."""
        text = self._text
        for kept in range(min(len(form) - 1, len(text)), _CUT_FROM - 1, -1):
            if text.endswith(form[:kept]):
                return [(len(text) - kept, len(text))]
        return []

    def _cut_tail(self, secret: str) -> list[tuple[int, int]]:
        """Return the tail of the text that begins *secret* (raw or encoded).

        Each character may be raw or percent-encoded, in either case of hex.
        """
        for kept in range(len(secret) - 1, _CUT_FROM - 1, -1):
            tail = self._tail(secret[:kept]).search(self._text)
            if tail:
                return [tail.span()]
        return []

    @staticmethod
    @cache
    def _tail(prefix: str) -> re.Pattern[str]:
        """Return a pattern for *prefix* at the very end of a text."""
        return re.compile(SecretText._charwise(prefix).pattern + r"\Z")

    @staticmethod
    def _forms(secret: str) -> set[str]:
        """Return the ways *secret* appears in text.

        Raw; percent-encoded with urllib's default and with nothing kept, in
        either case of hex digit; as ``repr`` and as JSON show it; and each of
        those escaped once more, as a message that quotes a message does.
        """
        once = {
            secret,
            quote(secret),
            quote(secret, safe=""),
            repr(secret)[1:-1],
            json.dumps(secret)[1:-1],
        }
        lowered = {_UPPER_HEX.sub(lambda m: m.group().lower(), form) for form in once}
        again = {json.dumps(form)[1:-1] for form in once} | {
            repr(form)[1:-1] for form in once
        }
        return once | lowered | again

    @staticmethod
    def _charwise(secret: str) -> re.Pattern[str]:
        """Return a pattern for *secret* with each character raw or percent-encoded.

        Covers an encoding of only some characters, and either case of the hex.
        """
        parts: list[str] = []
        for char in secret:
            raw = re.escape(char)
            if char.isalnum():
                parts.append(raw)
                continue
            encoded = "".join(f"%{byte:02X}" for byte in char.encode())
            parts.append(f"(?:{raw}|(?i:{encoded}))")
        return re.compile("".join(parts))

    @staticmethod
    def _merged(found: list[tuple[int, int]]) -> list[tuple[int, int]]:
        merged: list[tuple[int, int]] = []
        for begin, stop in sorted(found):
            if merged and begin <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], stop))
            else:
                merged.append((begin, stop))
        return merged

    def _open_before(self, start: int) -> bool:
        text = self._text
        return (
            start == 0
            or not text[start - 1].isalnum()
            or _ESCAPE_BEFORE.search(text, 0, start) is not None
        )

    def _open_after(self, end: int) -> bool:
        text = self._text
        return (
            end >= len(text)
            or not text[end].isalnum()
            or _ESCAPE_AT.match(text, end) is not None
        )
