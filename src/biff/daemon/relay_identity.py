"""Tell one relay account from another by a keyed digest, never by text."""

from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, final

from biff.nats_connection import Scrub

if TYPE_CHECKING:
    from biff.models import BiffConfig, RelayAuth

__all__ = ["NO_IDENTITY", "RELAY_PREFIX", "RelayIdentity"]

RELAY_PREFIX: Final = "v2:"
"""What every identity of a relay that can be told apart starts with."""

NO_IDENTITY: Final = "no-scheme"
"""The identity of a URL no relay can match; a constant, nothing of the URL."""

_LOCAL: Final = "local"


@final
class RelayIdentity:
    """Keys the identity of the relay a session files its mail with.

    The identity covers everything that makes one relay a different place to
    deliver to: the whole normalized server list, the credential (a token or the
    file a path names, by device and inode), and the repository.  It is a keyed
    hash, so what is written to the spill file and to the log holds no text of the
    URL or of a credential, and a low-entropy secret cannot be guessed from it.
    """

    __slots__ = ("_key",)

    _key: bytes

    def __new__(cls, key: bytes) -> Self:
        """Key the identity with *key*, the random key biffd keeps in its run dir."""
        self = super().__new__(cls)
        self._key = key
        return self

    def of(self, config: BiffConfig) -> str:
        """Return the identity of the relay *config* names, or ``NO_IDENTITY``."""
        servers = (
            _LOCAL if config.relay_url is None else self._servers(config.relay_url)
        )
        if servers is None:
            return NO_IDENTITY
        parts = (servers, self._credential(config.relay_auth), config.repo_name)
        digest = hmac.new(self._key, "\0".join(parts).encode(), hashlib.sha256)
        return RELAY_PREFIX + digest.hexdigest()

    @staticmethod
    def _servers(url: str) -> str | None:
        """Return the normalized server list, or ``None`` if no relay can match it."""
        servers = [s.strip().rstrip("/").casefold() for s in url.split(",")]
        if any(
            "://" not in s or Scrub.relay_url(s) == "<unknown host>" for s in servers
        ):
            return None
        return ",".join(servers)

    @staticmethod
    def _credential(auth: RelayAuth | None) -> str:
        """Return what makes the credential of *auth* this one, never printed."""
        if auth is None:
            return "none"
        if auth.token:
            return f"token:{auth.token}"
        path = auth.nkeys_seed or auth.user_credentials
        if not path:
            return "none"
        real = os.path.realpath(path)
        try:
            status = Path(real).stat()
        except OSError:
            return f"file:{real}"
        return f"file:{real}:{status.st_dev}:{status.st_ino}"
