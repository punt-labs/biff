"""One CLI session record: its fields, its states and its JSON form."""

from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal, Self, cast, get_args

SessionState = Literal["live", "dormant", "ended"]

CLI_ID_PREFIX = "cli-"
"""Reserved prefix: harness session ids never carry it, so a CLI id cannot
collide with a Claude Code id in the shared sessions directory."""
CLI_ID_HEX_CHARS = 16
CLI_ID_RE = re.compile(rf"{CLI_ID_PREFIX}[0-9a-f]{{{CLI_ID_HEX_CHARS}}}")
"""The shape of a generated CLI session id: the one definition, read by the id
generator, the store's validation and the refusal of a name of that shape."""

_SCHEMA_VERSION = 1


class CliSessionEndedError(ValueError):
    """The session has ended; an ended session is never revived."""


@dataclass(frozen=True, slots=True)
class SessionOwner:
    """Who a session belongs to and where it was started."""

    user: str
    repo: str
    repo_root: str
    hostname: str


@dataclass(frozen=True, slots=True)
class CliSessionRecord:
    """One CLI session.

    ``(session_id, tty, user, repo, created_at)`` is fixed at creation; only
    ``state``, ``last_attached_at`` and ``ended_at`` change afterwards.
    """

    version: int
    session_id: str
    tty: str
    user: str
    repo: str
    repo_root: str
    hostname: str
    created_at: datetime
    state: SessionState
    last_attached_at: datetime
    ended_at: datetime | None  # absent until the session ends
    allocation_digest: str = ""  # retained locally, never part of presence

    @classmethod
    def new(
        cls,
        *,
        tty: str,
        owner: SessionOwner,
        now: datetime,
    ) -> Self:
        """Return a fresh live record with a newly minted session_id."""
        cls._require_aware(now)
        return cls(
            version=_SCHEMA_VERSION,
            session_id=f"{CLI_ID_PREFIX}{secrets.token_hex(CLI_ID_HEX_CHARS // 2)}",
            tty=tty,
            user=owner.user,
            repo=owner.repo,
            repo_root=owner.repo_root,
            hostname=owner.hostname,
            created_at=now.astimezone(UTC),
            state="live",
            last_attached_at=now.astimezone(UTC),
            ended_at=None,
        )

    @classmethod
    def from_json(cls, text: str) -> Self:
        """Parse a stored record; any malformed or missing field raises ValueError."""
        try:
            return cls._from_raw(json.loads(text))
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            msg = f"malformed session record: {exc!r}"
            raise ValueError(msg) from exc

    @classmethod
    def _from_raw(cls, raw: dict[str, object]) -> Self:
        state = raw["state"]
        if state not in get_args(SessionState):
            msg = f"unknown session state: {state!r}"
            raise ValueError(msg)
        if raw["version"] != _SCHEMA_VERSION or isinstance(raw["version"], bool):
            msg = f"unsupported schema version: {raw['version']!r}"
            raise ValueError(msg)
        ended = raw["ended_at"]
        return cls(
            version=_SCHEMA_VERSION,
            session_id=cls._require_str(raw, "session_id"),
            allocation_digest=cls._require_str(raw, "allocation_digest")
            if "allocation_digest" in raw
            else "",
            tty=cls._require_str(raw, "tty"),
            user=cls._require_str(raw, "user"),
            repo=cls._require_str(raw, "repo"),
            repo_root=cls._require_str(raw, "repo_root"),
            hostname=cls._require_str(raw, "hostname"),
            created_at=cls._parse_time(cls._require_str(raw, "created_at")),
            state=cast("SessionState", state),
            last_attached_at=cls._parse_time(cls._require_str(raw, "last_attached_at")),
            ended_at=None if ended is None else cls._parse_time(ended),
        )

    def to_json(self) -> str:
        """Serialize to the on-disk JSON form."""
        return json.dumps(
            {
                "version": self.version,
                "session_id": self.session_id,
                "allocation_digest": self.allocation_digest,
                "tty": self.tty,
                "user": self.user,
                "repo": self.repo,
                "repo_root": self.repo_root,
                "hostname": self.hostname,
                "created_at": self.created_at.isoformat(),
                "state": self.state,
                "last_attached_at": self.last_attached_at.isoformat(),
                "ended_at": None
                if self.ended_at is None
                else self.ended_at.isoformat(),
            },
            indent=2,
        )

    def attached(self, now: datetime) -> Self:
        """Return the record after an attach: live, lease renewed."""
        if self.state == "ended":
            raise self.ended_error()
        self._require_aware(now)
        return replace(self, state="live", last_attached_at=now.astimezone(UTC))

    def lapsed(self) -> Self:
        """Return the record after its lease lapsed: dormant."""
        if self.state == "ended":
            raise self.ended_error()
        return replace(self, state="dormant")

    def ended(self, now: datetime) -> Self:
        """Return the record after ``end``; an already-ended record is unchanged."""
        if self.state == "ended":
            return self
        self._require_aware(now)
        return replace(self, state="ended", ended_at=now.astimezone(UTC))

    @staticmethod
    def require_unaliased(name: str) -> None:
        """Refuse a display name shaped like a generated session id.

        Such a name would alias that session's id, so a name and an id lookup
        could reach different sessions.  This binds stored CLI sessions only; an
        MCP session may hold any alias it saved.

        Raises:
            ValueError: *name* is shaped like a generated session id.
        """
        if CLI_ID_RE.fullmatch(name):
            msg = f"tty name {name!r} looks like a session id; choose another name."
            raise ValueError(msg)

    def renamed(self, tty: str) -> Self:
        """Return the record under a new display name; an ended record refuses."""
        if self.state == "ended":
            raise self.ended_error()
        self.require_unaliased(tty)
        return replace(self, tty=tty)

    def ended_error(self) -> CliSessionEndedError:
        """Return the error naming when this session ended and how to recover."""
        msg = (
            f"session {self.tty} ended at {self.ended_at}; "
            f"run biff session new --tty {self.tty}"
        )
        return CliSessionEndedError(msg)

    @staticmethod
    def _require_str(raw: dict[str, object], key: str) -> str:
        value = raw[key]
        if not isinstance(value, str):
            msg = f"field {key!r} must be a string, got {value!r}"
            raise ValueError(msg)
        return value

    @staticmethod
    def _parse_time(value: object) -> datetime:
        parsed = datetime.fromisoformat(str(value))
        CliSessionRecord._require_aware(parsed)
        return parsed.astimezone(UTC)

    @staticmethod
    def _require_aware(moment: datetime) -> None:
        if moment.tzinfo is None:
            msg = f"datetime must carry a timezone, got {moment!r}"
            raise ValueError(msg)
