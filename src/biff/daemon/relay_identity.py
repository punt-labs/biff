"""Tell one relay account from another by a keyed digest, never by text."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import io
import json
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol, Self, cast, final
from urllib.parse import urlsplit

from biff.wire.scrub import Scrub

if TYPE_CHECKING:
    from biff.wire.models import BiffConfig, RelayAuth

__all__ = ["NO_IDENTITY", "RELAY_PREFIX", "RelayIdentity"]


class _KeyPair(Protocol):
    """The part of an NKey pair that the identity reads."""

    @property
    def public_key(self) -> bytes:
        """Return the public key, encoded."""
        ...


class _Nkeys(Protocol):
    """The part of the ``nkeys`` library (no stubs) that the identity uses."""

    NkeysError: type[Exception]

    def from_seed(self, seed: bytes) -> _KeyPair:
        """Return the key pair a seed names, or raise ``NkeysError``."""
        ...


RELAY_PREFIX: Final = "v2:"
"""What every identity of a relay that can be told apart starts with."""

NO_IDENTITY: Final = "no-scheme"
"""The identity of a relay that cannot be identified; a constant, nothing of it."""

_LOCAL: Final = "local"
_DEFAULT_PORT: Final = 4222
_PARTS: Final = ("relay servers", "credentials account", "repository")
_MARKER: Final = b"BEGIN NATS USER JWT"
_JWT_BYTES: Final = frozenset(
    b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.="
)
_READ_LIMIT: Final = 16 * 1024
"""A creds file is under 2 KB; what is read of any file is bounded, so a hostile one
cannot hold the parse."""


@final
class RelayIdentity:
    """Keys the identity of the relay a session files its mail with.

    The identity is three keyed hashes joined by colons: the canonical server
    list (order, case, a default port and a trailing slash are not identity; user
    and password are), the credential's account, and the repository.  A creds file
    is identified by the user and account public keys its JWT names, so a renewed
    JWT, a moved file or a new inode keeps the identity and creds of another
    account change it.  What is written to the spill file and the log holds no
    text of the URL or of a credential.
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
        credential = self._credential(config.relay_auth)
        if servers is None or credential is None:
            return NO_IDENTITY
        texts = (servers, credential, config.repo_name)
        return RELAY_PREFIX + ":".join(
            self._hash(self._key, label, text)
            for label, text in zip(_PARTS, texts, strict=True)
        )

    @staticmethod
    def changed(recorded: str, now: str) -> str:
        """Say what differs between two identities, as a class, never a value."""
        if not recorded.startswith(RELAY_PREFIX) or not now.startswith(RELAY_PREFIX):
            return "a relay that was not identified (an older spill file, or the key)"
        before = recorded.removeprefix(RELAY_PREFIX).split(":")
        after = now.removeprefix(RELAY_PREFIX).split(":")
        names = [n for n, a, b in zip(_PARTS, before, after, strict=False) if a != b]
        if len(names) == len(_PARTS):
            return "everything, as if the key that identifies relays was regenerated"
        return ", ".join(names) or "nothing"

    @staticmethod
    def _hash(key: bytes, label: str, text: str) -> str:
        return hmac.new(key, f"{label}\0{text}".encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def _servers(url: str) -> str | None:
        """Return the canonical server list, or ``None`` if no relay can match it."""
        servers = [raw.strip() for raw in url.split(",")]
        if any(
            "://" not in s or Scrub.relay_url(s) == "<unknown host>" for s in servers
        ):
            return None
        return "\0".join(sorted({RelayIdentity._canonical(s) for s in servers}))

    @staticmethod
    def _canonical(server: str) -> str:
        """Return *server* with scheme and host lower-cased and a default port gone.

        User and password stay as written: they are case-sensitive.
        """
        parts = urlsplit(server)
        scheme = parts.scheme.lower()
        host = parts.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        userinfo = parts.netloc.rpartition("@")[0]
        port = parts.port
        if port == _DEFAULT_PORT and scheme in ("nats", "tls"):
            port = None
        at = f"{userinfo}@" if userinfo else ""
        return f"{scheme}://{at}{host}" + (f":{port}" if port is not None else "")

    @staticmethod
    def _credential(auth: RelayAuth | None) -> str | None:
        """Return the account *auth* belongs to, or ``None`` if it cannot be read.

        Never the bytes of a file, never its inode: both change while the account
        does not.
        """
        if auth is None:
            return "none"
        if auth.token:
            return f"token:{auth.token}"
        if auth.user_credentials:
            return RelayIdentity._account_of_creds(auth.user_credentials)
        if auth.nkeys_seed:
            return RelayIdentity._account_of_seed(auth.nkeys_seed)
        return "none"

    @staticmethod
    def head(path: str) -> bytes:
        """Return the first 16 KB of the file at *path*, and one byte more if any.

        The extra byte tells :meth:`user_jwt` that the file went on past the cap.
        """
        with Path(path).open("rb") as handle:
            return handle.read(_READ_LIMIT + 1)

    @staticmethod
    def user_jwt(raw: bytes) -> str | None:
        """Return the user JWT of a creds file as nats-py sends it, or ``None``.

        nats-py takes the line after the first one that contains
        ``BEGIN NATS USER JWT``, less its last byte.  A file with two such lines
        (a comment that mentions the marker, a second block) is ambiguous: it is
        refused, so biff never identifies a different JWT than the one signed in
        with.
        """
        cut = len(raw) > _READ_LIMIT
        lines = io.BytesIO(raw[:_READ_LIMIT]).readlines()
        marked = [n for n, line in enumerate(lines) if _MARKER in line]
        if len(marked) != 1 or marked[0] + 1 >= len(lines):
            return None
        if cut and marked[0] + 2 >= len(lines):
            return None  # the JWT line runs past the cap: a part of it is not it
        jwt = lines[marked[0] + 1][:-1]
        if not jwt or any(b not in _JWT_BYTES for b in jwt):
            return None
        return jwt.decode("ascii")

    @staticmethod
    def _account_of_creds(path: str) -> str | None:
        """Return the user and account public keys of a ``.creds`` file's JWT."""
        try:
            jwt = RelayIdentity.user_jwt(RelayIdentity.head(path))
            if jwt is None:
                return None
            payload = jwt.split(".")[1]
            claims = json.loads(
                base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
            )
        except (OSError, ValueError, IndexError, binascii.Error):
            return None
        return RelayIdentity._account_of_claims(claims)

    @staticmethod
    def _account_of_claims(claims: object) -> str | None:
        """Return the user and account named by JWT *claims*, every one a string."""
        if not isinstance(claims, dict):
            return None
        found = cast("dict[str, object]", claims)
        nats = found.get("nats", {})
        if not isinstance(nats, dict):
            return None
        user = found.get("sub")
        issuer = cast("dict[str, object]", nats).get("issuer_account", found.get("iss"))
        if not (isinstance(user, str) and isinstance(issuer, str) and user and issuer):
            return None
        return f"creds:{user}:{issuer}"

    @staticmethod
    def _account_of_seed(path: str) -> str | None:
        """Return the public key an NKey seed file derives."""
        nkeys = cast("_Nkeys", import_module("nkeys"))
        try:
            seed = RelayIdentity.head(path).strip()
            return f"seed:{nkeys.from_seed(seed).public_key.decode()}"
        except (OSError, ValueError, nkeys.NkeysError):
            return None
