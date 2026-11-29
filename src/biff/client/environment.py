"""What a client carries from its own environment into its hello."""

from __future__ import annotations

import json
from contextlib import suppress
from typing import TYPE_CHECKING, Final, final
from urllib.parse import quote, unquote, urlsplit

from biff.relay_seed import MIN_SECRET_LENGTH, RELAY_VARIABLES, RelaySeed

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["ClientEnvironment"]

_REDACTED: Final = "[redacted]"
_WITHHELD: Final = "details withheld: a relay secret is too short to mask safely"
_SECRET_VARIABLES: Final = (
    "BIFF_RELAY_TOKEN",
    "BIFF_RELAY_NKEYS_SEED",
    "BIFF_RELAY_USER_CREDENTIALS",
)


def _forms(secret: str) -> set[str]:
    """Return the ways *secret* appears in text: raw, quoted, ``repr``, JSON."""
    return {
        secret,
        quote(secret, safe=""),
        repr(secret)[1:-1],
        json.dumps(secret)[1:-1],
    }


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
        and as JSON shows it), the longest first so one inside another leaves no
        tail.  Text that holds a secret too short to mask without showing where it
        was is withheld whole instead; text that does not is left as it is.
        """
        secrets = ClientEnvironment._secrets(environ)
        short = {s for s in secrets if len(s) < MIN_SECRET_LENGTH}
        if any(form in text for secret in short for form in _forms(secret)):
            return _WITHHELD
        forms = {form for secret in secrets - short for form in _forms(secret)}
        for form in sorted(forms, key=len, reverse=True):
            text = text.replace(form, _REDACTED)
        return text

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
