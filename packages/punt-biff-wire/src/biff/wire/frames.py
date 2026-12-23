"""The biffd frames: JSON objects a client and the daemon exchange.

Every frame carries a protocol ``version``.  Frames are plain data and cross
the connection as JSON; rendering is the client's job, so a reply holds
``wire`` data and never display text.
"""

from __future__ import annotations

import json
from typing import Annotated, Literal, cast, final

from pydantic import (
    Field,
    JsonValue,
    TypeAdapter,
    ValidationError,
)

from biff.wire.frame_ack import Ack
from biff.wire.frame_base import FrameBase
from biff.wire.frame_client import Hello, Request, Subscribe
from biff.wire.frame_proof import Challenge, Proof
from biff.wire.frame_reply import Reply

__all__ = ["AnyFrame", "Event", "EventKind", "Frame", "FrameError", "Frames"]

type EventKind = Literal[
    "unread",
    "mail",
    "wall",
    "degraded",
    "recovered",
    "talk_invite",
    "talk_accept",
    "talk_line",
    "talk_end",
    "channel_check_request",
]


class FrameError(ValueError):
    """A frame is not valid JSON, not an object, or not a known frame."""


class Event(FrameBase):
    """One arrival summary; ``seq`` orders events across the daemon."""

    type: Literal["event"] = "event"
    seq: int = Field(ge=1)
    kind: EventKind
    data: JsonValue = None


type AnyFrame = Challenge | Proof | Hello | Request | Reply | Subscribe | Ack | Event

type Frame = Annotated[AnyFrame, Field(discriminator="type")]

_ADAPTER: TypeAdapter[Frame] = TypeAdapter(Frame)
_TYPES = frozenset(
    {"challenge", "proof", "hello", "request", "reply", "subscribe", "ack", "event"}
)


@final
class Frames:
    """Encodes and decodes frames."""

    @staticmethod
    def encode(frame: AnyFrame) -> str:
        """Return *frame* as a JSON object."""
        # Older peers reject unknown hello fields. Only guarded calls opt in.
        return frame.model_dump_json(exclude_none=isinstance(frame, Hello))

    @staticmethod
    def version_of(text: str) -> int | None:
        """Return the protocol version *text* declares, or ``None``.

        It reads the version without validating the frame, so a peer of another
        version, whose frames may have a different shape, can still be named.
        """
        try:
            raw: object = json.loads(text)
        except ValueError:
            return None
        if not isinstance(raw, dict):
            return None
        version = cast("dict[str, object]", raw).get("version")
        return (
            version
            if isinstance(version, int) and not isinstance(version, bool)
            else None
        )

    @staticmethod
    def decode(text: str) -> AnyFrame:
        """Return the frame *text* holds.

        Raises:
            FrameError: *text* is not JSON, not an object, lacks a ``version``,
                names no known frame type, or does not fit that frame.
        """
        try:
            raw: object = json.loads(text)
        except ValueError as exc:
            msg = "frame is not valid JSON"
            raise FrameError(msg) from exc
        if not isinstance(raw, dict):
            msg = "frame must be a JSON object"
            raise FrameError(msg)
        fields = cast("dict[str, object]", raw)
        if "version" not in fields:
            msg = "frame has no version"
            raise FrameError(msg)
        if fields.get("type") not in _TYPES:
            msg = f"unknown frame type {fields.get('type')!r}"
            raise FrameError(msg)
        try:
            return _ADAPTER.validate_python(fields)
        except ValidationError as exc:
            detail = "; ".join(
                f"{'.'.join(str(p) for p in e['loc'][1:])}: {e['type']}"
                for e in exc.errors()
            )
            msg = f"invalid {fields['type']} frame: {detail}"
            raise FrameError(msg) from exc
