"""What a client carries from its own environment into its hello."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, final
from urllib.parse import unquote, urlsplit

from biff.client.secret_text import SecretText
from biff.wire.relay_seed import (
    MIN_SECRET_LENGTH,
    RELAY_VARIABLES,
    UNPROTECTED_BELOW,
    RelaySeed,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["ClientEnvironment"]

_WITHHELD: Final = (
    "details withheld: {setting} is shorter than {floor} characters, so text "
    "that shows it cannot be masked; lengthen {setting}"
)
_WITHHELD_START: Final = (
    "details withheld: part of a relay secret would be shown; "
    "the message was withheld, see the biffd log"
)
_UNPARSEABLE_URL: Final = (
    "details withheld: BIFF_RELAY_URL cannot be parsed, so text that might show "
    "its password cannot be masked; fix BIFF_RELAY_URL"
)
_SECRET_VARIABLES: Final = (
    "BIFF_RELAY_TOKEN",
    "BIFF_RELAY_NKEYS_SEED",
    "BIFF_RELAY_USER_CREDENTIALS",
)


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
        r"""Return *text* with the relay secrets *environ* sets protected.

        The secrets are the token, the credential values, and the user and
        password of a ``BIFF_RELAY_URL``.  A message that comes back from biffd,
        or a close reason, may quote what a parser or a relay client read; this
        is the last place to keep it from the log and the model.

        By length: a secret of eight or more is masked wherever the text shows it,
        in every quoting and over the original text; one cut off at the end is
        masked from eight characters.  A secret of four to seven is not masked,
        since that would show where it was and how long it is; text that shows it
        as a word (an escape such as ``%2F`` or ``\n`` delimits; a letter does
        not), or ends partway through it, is withheld whole, naming the setting and
        the fix.  A secret under four cannot be told from ordinary text, so it is
        left alone.  A ``BIFF_RELAY_URL`` that cannot be parsed has a password
        nothing can find, so every text is withheld.
        """
        secrets, parseable = ClientEnvironment._secrets(environ)
        if not parseable:
            return _UNPARSEABLE_URL
        view = SecretText(text)
        for secret, setting in secrets.items():
            if ClientEnvironment._shows_short(view, secret):
                return _WITHHELD.format(setting=setting, floor=MIN_SECRET_LENGTH)
        long = [s for s in secrets if len(s) >= MIN_SECRET_LENGTH]
        if any(ClientEnvironment._ends_in_unmaskable_start(view, s) for s in long):
            return _WITHHELD_START
        return view.masked(long)

    @staticmethod
    def _shows_short(view: SecretText, secret: str) -> bool:
        """Return whether *view* shows a secret too short to mask, as a word or cut."""
        return UNPROTECTED_BELOW <= len(secret) < MIN_SECRET_LENGTH and (
            view.shows_as_word(secret) or view.ends_in_start_of(secret, 3)
        )

    @staticmethod
    def _ends_in_unmaskable_start(view: SecretText, secret: str) -> bool:
        """Return whether *view* ends in four to seven characters of a long secret.

        Those cannot be masked without showing them; eight or more are masked, so
        only a shorter tail withholds.
        """
        return view.ends_in_start_of(
            secret, UNPROTECTED_BELOW, MIN_SECRET_LENGTH - 1
        ) and not view.ends_in_start_of(secret, MIN_SECRET_LENGTH)

    @staticmethod
    def _secrets(environ: Mapping[str, str]) -> tuple[dict[str, str], bool]:
        """Return the secrets *environ* sets, with settings, and URL validity."""
        found = {environ.get(name, ""): name for name in _SECRET_VARIABLES}
        try:
            url = urlsplit(environ.get("BIFF_RELAY_URL", ""))
            # With a password the user name is only a name; alone it is the token.
            secret = url.password or url.username or ""
            found |= {secret: "BIFF_RELAY_URL", unquote(secret): "BIFF_RELAY_URL"}
        except ValueError:
            return {k: v for k, v in found.items() if k}, False
        found.pop("", None)
        return found, True

    @staticmethod
    def carries_relay_settings(environ: Mapping[str, str]) -> bool:
        """Return whether *environ* sets a ``BIFF_RELAY_*`` override.

        A process that does is a runner handed its relay and credentials
        explicitly, such as a CI job posting to the wall.
        """
        return any(name in environ for name in RELAY_VARIABLES)
