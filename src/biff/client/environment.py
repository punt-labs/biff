"""What a client carries from its own environment into its hello."""

from __future__ import annotations

import json
import re
from contextlib import suppress
from typing import TYPE_CHECKING, Final, final
from urllib.parse import quote, unquote, urlsplit

from biff.relay_seed import MIN_SECRET_LENGTH, RELAY_VARIABLES, RelaySeed

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["ClientEnvironment"]

_REDACTED: Final = "[redacted]"
_MIN_CUT: Final = 8
_UPPER_HEX: Final = re.compile(r"%[0-9A-F]{2}")
_WITHHELD: Final = "details withheld: a relay secret is too short to mask safely"
_SECRET_VARIABLES: Final = (
    "BIFF_RELAY_TOKEN",
    "BIFF_RELAY_NKEYS_SEED",
    "BIFF_RELAY_USER_CREDENTIALS",
)


def _forms(secret: str) -> set[str]:
    """Return the ways *secret* appears in text.

    Raw; percent-encoded with urllib's default and with nothing kept, in either
    case of hex digit; as ``repr`` and as JSON show it; and each of those escaped
    once more, as a message that quotes a message does.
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


def _spans(text: str, forms: set[str]) -> list[tuple[int, int]]:
    """Return where *forms* are in *text*, merged, a cut one at the end included.

    A close reason is clipped to a length, so the text may end partway through a
    secret; a tail of at least ``_MIN_CUT`` characters that begins one is counted.
    """
    found: list[tuple[int, int]] = []
    for form in forms:
        at = text.find(form)
        while at != -1:
            found.append((at, at + len(form)))
            at = text.find(form, at + 1)
        for kept in range(min(len(form) - 1, len(text)), _MIN_CUT - 1, -1):
            if text.endswith(form[:kept]):
                found.append((len(text) - kept, len(text)))
                break
    merged: list[tuple[int, int]] = []
    for begin, stop in sorted(found):
        if merged and begin <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], stop))
        else:
            merged.append((begin, stop))
    return merged


@final
class ClientEnvironment:
    """Reads the settings a client's environment sets for its session.

    biffd resolves a session in its own process, so it cannot see the client's
    environment.  The user override travels in the hello; the relay settings
    travel as digests, which biffd compares with the ones it was started with.
    """

    @staticmethod
    def user(explicit: str, environ: Mapping[str, str]) -> str:
        """Return *explicit*, else the client's ``BIFF_USER``, else empty."""
        return explicit or environ.get("BIFF_USER", "")

    @staticmethod
    def relay_seed(environ: Mapping[str, str]) -> RelaySeed:
        """Return the digests of the ``BIFF_RELAY_*`` values *environ* sets."""
        return RelaySeed.of(environ)

    @staticmethod
    def without_secrets(text: str, environ: Mapping[str, str]) -> str:
        """Return *text* with the relay secrets *environ* sets masked.

        The secrets are the token, the credential values, and the user and
        password of a ``BIFF_RELAY_URL``.  A message that comes back from biffd,
        or a close reason, may quote what a parser or a relay client read; this
        is the last place to keep it from the log and the model.  Each secret is
        masked in the forms it is quoted in (raw, percent-encoded, as ``repr``
        and as JSON shows it, and those escaped again), over the original text,
        so overlapping secrets leave no tail; a secret cut at the end of the
        string is masked from eight characters.  Text that holds a secret too
        short to mask without showing where it was is withheld whole instead;
        text that does not is left as it is.
        """
        secrets = ClientEnvironment._secrets(environ)
        short = {s for s in secrets if len(s) < MIN_SECRET_LENGTH}
        if any(form in text for secret in short for form in _forms(secret)):
            return _WITHHELD
        forms = {form for secret in secrets - short for form in _forms(secret)}
        masked: list[str] = []
        at = 0
        for begin, stop in _spans(text, forms):
            masked += [text[at:begin], _REDACTED]
            at = stop
        return "".join([*masked, text[at:]])

    @staticmethod
    def _secrets(environ: Mapping[str, str]) -> set[str]:
        """Return the values of *environ* that must never be shown, empty ones out."""
        found = {environ.get(name, "") for name in _SECRET_VARIABLES}
        with suppress(ValueError):  # an unparseable URL has no userinfo to mask
            url = urlsplit(environ.get("BIFF_RELAY_URL", ""))
            # With a password the user name is only a name; alone it is the token.
            secret = url.password or url.username or ""
            found |= {secret, unquote(secret)}
        found.discard("")
        return found

    @staticmethod
    def carries_relay_settings(environ: Mapping[str, str]) -> bool:
        """Return whether *environ* sets a ``BIFF_RELAY_*`` override.

        A process that does is a runner handed its relay and credentials
        explicitly, such as a CI job posting to the wall.
        """
        return any(name in environ for name in RELAY_VARIABLES)
