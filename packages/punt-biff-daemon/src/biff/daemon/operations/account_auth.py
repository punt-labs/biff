"""Authenticate an account independently of the daemon transport ticket."""

from __future__ import annotations

import hmac
import json
import os
import re
import time
from typing import TYPE_CHECKING, Self, cast, final

from biff.daemon.domain.refusal import RefusalError
from biff.wire.frame_reply import ErrorCode
from biff.wire.session_routing import SessionRouting

if TYPE_CHECKING:
    from biff.wire.frame_client import Hello
    from biff.wire.models import BiffConfig

_LIFETIME = 30
_MAX_PENDING = 4096
_STAMP = re.compile(r"[0-9]{10}\.[0-9a-f]{32}")
_METHODS = {
    "session-start": frozenset({"status"}),
    "session-end": frozenset({"end"}),
    "unread-nudge": frozenset({"status", "arrivals"}),
    "observe": frozenset({"who", "status", "arrivals", "subscribe"}),
}


def _keys(pairs: list[tuple[str, object]]) -> dict[str, bytes]:
    keys: dict[str, bytes] = {}
    for user, key in pairs:
        if (
            not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", user)
            or user in keys
            or not isinstance(key, str)
            or not re.fullmatch("[0-9a-f]{64}", key)
            or bytes.fromhex(key) in keys.values()
        ):
            raise ValueError("invalid or duplicate account credential")
        keys[user] = bytes.fromhex(key)
    return keys


@final
class AccountAuth:
    """Bind a verified host account to one session, run, directory and purpose."""

    __slots__ = ("_keys", "_used")

    _keys: dict[str, bytes]
    _used: dict[str, int]

    def __new__(cls) -> Self:
        """Load owner-provisioned keys once, never from a client or checkout."""
        self = super().__new__(cls)
        self._keys = cls._load_keys()
        self._used = {}
        return self

    @staticmethod
    def _load_keys() -> dict[str, bytes]:
        try:
            keys = json.loads(
                os.environ.pop("BIFFD_ACCOUNT_KEYS", "{}"), object_pairs_hook=_keys
            )
            if not isinstance(keys, dict):
                raise ValueError("expected an account map")
        except (ValueError, RecursionError):
            raise ValueError("invalid BIFFD_ACCOUNT_KEYS configuration") from None
        return cast("dict[str, bytes]", keys)

    @staticmethod
    def agent_config(hello: Hello, config: BiffConfig) -> BiffConfig:
        """Mark admitted agent accounts even when Ethos has no display name."""
        if hello.account_proof and not config.kind:
            return config.model_copy(update={"kind": "agent"})
        return config

    def require(
        self,
        hello: Hello,
        user: str,
        registration: str | None,
        *,
        restoring: bool = False,
    ) -> None:
        """Reject even an unnamed connection to a protected account without proof."""
        if restoring:
            # Internal recovery restores dormant presence, never a wire client.
            return
        key = self._keys.get(user)
        if key is None and hello.account_proof is None and user != "devin":
            return
        if (
            key is None
            or not hello.main_agent_id
            or hello.user != user
            or not self._valid(hello, key, registration)
        ):
            msg = "missing or invalid Biff account proof"
            raise RefusalError.of(ErrorCode.SESSION_CONFLICT, msg)

    @classmethod
    def methods(cls, hello: Hello) -> frozenset[str] | None:
        """Limit a wire attachment to the operation proved in its hello."""
        if hello.account_proof is None:
            return None
        return _METHODS[cls._operation(hello)]

    def _valid(self, hello: Hello, key: bytes, registration: str | None) -> bool:
        proof = hello.account_proof or ""
        if registration:
            # The session table also checks the live reference under this lock.
            return self._matches(key, hello, "mcp", registration, proof)
        event = self._operation(hello)
        stamp, _, mac = proof.rpartition(".")
        if not event or not self._fresh(stamp):
            return False
        if not self._matches(key, hello, event, stamp, mac):
            return False
        if event == "session-start" and not self._can_rollback(hello, key, stamp):
            return False
        return self._consume(stamp)

    def _can_rollback(self, hello: Hello, key: bytes, start: str) -> bool:
        # The compensating end consumes its own proof only if opening fails.
        stamp, _, mac = (hello.rollback_proof or "").rpartition(".")
        return (
            stamp != start
            and self._fresh(stamp)
            and self._matches(key, hello, "session-end", stamp, mac)
        )

    @staticmethod
    def _operation(hello: Hello) -> str:
        if hello.current_run_only and not hello.ends and hello.client == "plugin":
            return "observe"
        if hello.client != "hook" or hello.expected_session_key != SessionRouting(
            hello.session_id
        ).session_key(hello.user):
            return ""
        if hello.current_run_only:
            return "" if hello.ends else "unread-nudge"
        return "session-end" if hello.ends else "session-start"

    def _fresh(self, stamp: str) -> bool:
        if not _STAMP.fullmatch(stamp) or stamp in self._used:
            return False
        return 0 <= int(time.time()) - int(stamp[:10]) < _LIFETIME

    def _consume(self, stamp: str) -> bool:
        now = int(time.time())
        self._used = {k: v for k, v in self._used.items() if v > now}
        if len(self._used) >= _MAX_PENDING:
            return False
        self._used[stamp] = int(stamp[:10]) + _LIFETIME
        return True

    @staticmethod
    def _matches(key: bytes, hello: Hello, event: str, binding: str, mac: str) -> bool:
        fields = [
            "biff-account-v1",
            hello.user,
            event,
            hello.session_id,
            hello.main_agent_id,
            hello.cwd,
            binding,
        ]
        expected = hmac.digest(key, json.dumps(fields).encode(), "sha256").hex()
        return hmac.compare_digest(mac.encode(), expected.encode())
