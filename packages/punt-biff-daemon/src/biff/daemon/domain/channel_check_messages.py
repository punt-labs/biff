"""What a channel check puts on the relay: the request and the reply (DES-087).

``biff doctor`` publishes a request naming a one-time reply subject to a
session's check subject and waits on the reply subject.  The session's server
publishes ``{session_key, token}`` there once its model acknowledges the check.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Self, cast


def _json_object(data: bytes, what: str) -> dict[str, object]:
    """Parse *data* as a JSON object; raise ``ValueError`` naming *what* if not."""
    try:
        raw: object = json.loads(data)
    except json.JSONDecodeError as exc:
        msg = f"channel check {what} is not JSON"
        raise ValueError(msg) from exc
    if not isinstance(raw, dict):
        msg = f"channel check {what} is not an object"
        raise ValueError(msg)
    return cast("dict[str, object]", raw)  # a JSON object's keys are always str


@dataclass(frozen=True, slots=True)
class CheckRequest:
    """A doctor's request: the one-time subject the acknowledgement goes to."""

    reply: str

    def to_payload(self) -> bytes:
        """Return the wire form."""
        return json.dumps({"reply": self.reply}).encode()

    @classmethod
    def from_payload(cls, data: bytes) -> Self:
        """Parse a request; raise ``ValueError`` when it is not one."""
        reply = _json_object(data, "request").get("reply")
        if not isinstance(reply, str):
            msg = "channel check request names no reply subject"
            raise ValueError(msg)
        return cls(reply)


@dataclass(frozen=True, slots=True)
class CheckAck:
    """A session's acknowledgement: who answered and with which token."""

    session_key: str
    token: str

    def to_payload(self) -> bytes:
        """Return the wire form."""
        return json.dumps(
            {"session_key": self.session_key, "token": self.token}
        ).encode()

    @classmethod
    def from_payload(cls, data: bytes) -> Self:
        """Parse an acknowledgement; raise ``ValueError`` when it is not one."""
        fields = _json_object(data, "acknowledgement")
        key, token = fields.get("session_key"), fields.get("token")
        if not isinstance(key, str) or not isinstance(token, str):
            msg = "channel check acknowledgement lacks session_key or token"
            raise ValueError(msg)
        return cls(key, token)
