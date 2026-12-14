"""One outgoing talk frame and how it goes out over the relay."""

from __future__ import annotations

import json
from dataclasses import dataclass
from traceback import walk_tb
from typing import TYPE_CHECKING, Protocol, Self, final, runtime_checkable

from biff.talk_types import MAX_BODY_LEN

if TYPE_CHECKING:
    from collections.abc import Callable

    from nats.aio.client import Client as NatsClient

    from biff.relay_port import Relay

__all__ = ["Handoff", "TalkFrame"]


@runtime_checkable
class _TalkPublisher(Protocol):
    """A relay that can publish talk frames: only the NATS relay can."""

    def talk_notify_subject(self, session_key: str) -> str: ...
    async def get_nc(self) -> NatsClient: ...


@final
class Handoff:
    """Whether a frame's publish reached the connection.

    A publish cut off before then never left this process, so the frame can go
    again; one cut off after may already be with the relay.  A frame whose
    reason can lapse while the connection is dialled (an invite whose talk the
    session has left) is asked once more, with the connection in hand, whether
    it is still wanted; one that is not is never handed over.
    """

    __slots__ = ("_marked", "_wanted")

    _marked: bool
    _wanted: Callable[[], bool]

    def __new__(cls, still_wanted: Callable[[], bool] = lambda: True) -> Self:
        """Create a handoff the publish has not reached yet."""
        self = super().__new__(cls)
        self._marked = False
        self._wanted = still_wanted
        return self

    @property
    def marked(self) -> bool:
        """Whether the frame was handed to the connection."""
        return self._marked

    def mark(self) -> None:
        """Record that the frame was handed to the connection."""
        self._marked = True

    def hand_over(self) -> bool:
        """Mark the handoff if the frame is still wanted; say whether it goes."""
        if self._wanted():
            self.mark()
        return self._marked


@final
@dataclass(frozen=True, slots=True)
class TalkFrame:
    """A session-scoped talk frame from this session to the peer *to_key*.

    Talk is ephemeral (talk.tex ``Send*``): the frame rides core NATS with no
    durable inbox, so a frame no one is subscribed for is simply lost.
    """

    ntype: str
    from_user: str
    from_tty: str
    from_key: str
    to_key: str
    body: str = ""

    def payload(self) -> bytes:
        """Return the wire form of this frame.

        Every body is truncated to ``MAX_BODY_LEN`` here, the single bound on a
        frame's size: an invite or accept body carries user input too, so no
        frame type can grow the peer's bounded queue with an unbounded body.
        """
        return json.dumps(
            {
                "type": self.ntype,
                "from": self.from_user,
                "from_tty": self.from_tty,
                "body": self.body[:MAX_BODY_LEN],
                "from_key": self.from_key,
                "to_key": self.to_key,
            }
        ).encode()

    async def publish(self, relay: Relay, handoff: Handoff) -> None:
        """Publish this frame on *relay*; a relay that cannot publish talk ignores it.

        *handoff* is marked once the connection is in hand, just before the
        frame is given to it; a frame no longer wanted by then is dropped
        unsent, its handoff unmarked.  Routes on ``subjectOf(to_key)``
        (talk.tex) alone: the peer's globally unique identity is the whole of
        the route, and no organization or repository is consulted.
        """
        if not isinstance(relay, _TalkPublisher):
            return
        nc = await relay.get_nc()
        # Name the subject first: a peer address the relay rejects must fail
        # while the frame has certainly not left.
        subject, payload = relay.talk_notify_subject(self.to_key), self.payload()
        if handoff.hand_over():
            await nc.publish(subject, payload)

    @staticmethod
    def failure(exc: BaseException) -> str:
        """Describe the failed stage and innermost source, never exception content."""
        step = location = "unknown"
        for frame, line in walk_tb(exc.__traceback__):
            module = frame.f_globals.get("__name__", "unknown")
            function = frame.f_code.co_name
            if frame.f_code is TalkFrame.publish.__code__:
                # publish binds nc only after connection acquisition succeeds.
                step = "publish" if "nc" in frame.f_locals else "connection"
            location = f"{module}/{function}:{line}"
        return f"step={step} error={type(exc).__name__} source={location}"
