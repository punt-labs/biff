"""A relay URL as configured, which may carry userinfo and odd characters."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, final

__all__ = ["RelayUrl"]

_HOST: Final = re.compile(r"[a-z0-9.\-:\[\]]+")
_SCHEME: Final = re.compile(r"[a-z][a-z0-9+.\-]*")


@final
@dataclass(frozen=True, slots=True)
class RelayUrl:
    """The raw ``BIFF_RELAY_URL`` text, shown and compared without its userinfo."""

    text: str

    def __repr__(self) -> str:
        """Show the display form, so formatting the object never prints userinfo."""
        return f"RelayUrl({self.display()!r})"

    def display(self) -> str:
        """Return the URL as shown: ``scheme://host[:port]``, or ``unparseable``.

        Built from the text after the last ``@`` only, so userinfo cannot reach it.
        A ``/``, ``?`` or ``#`` before that ``@`` makes the split ambiguous, and a
        host or scheme with any character outside the plain set is not shown, so a
        control character cannot reach a log or a terminal.  Empty for no URL.
        """
        url = self.text
        scheme, sep, rest = url.strip().partition("://")
        if not sep:
            return "unparseable" if url.strip() else ""
        head, at, tail = rest.rpartition("@")
        host = re.split("[/?#]", tail, maxsplit=1)[0].casefold()
        if (at and re.search("[/?#]", head)) or not _HOST.fullmatch(host):
            return "unparseable"
        if not _SCHEME.fullmatch(scheme.casefold()):
            return "unparseable"
        return f"{scheme.casefold()}://{host}"

    def normalised(self) -> str:
        """Return the URL with its scheme and host case folded and no final ``/``."""
        url = self.text
        scheme, sep, rest = url.strip().partition("://")
        if not sep:
            return url.strip()
        userinfo, at, tail = rest.rpartition("@")
        cut = re.search("[/?#]", tail)
        host, after = (tail[: cut.start()], tail[cut.start() :]) if cut else (tail, "")
        folded = f"{scheme.casefold()}://{userinfo}{at}{host.casefold()}{after}"
        return folded.rstrip("/")
