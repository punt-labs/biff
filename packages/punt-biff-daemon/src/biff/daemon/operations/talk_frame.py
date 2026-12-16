"""One outgoing talk frame and how it goes out over the relay."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, final, runtime_checkable

from biff.daemon.domain.talk_handoff import Handoff
from biff.wire.talk_types import MAX_BODY_LEN

if TYPE_CHECKING:
    from nats.aio.client import Client as NatsClient

    from biff.daemon.domain.relay_port import Relay

__all__ = ["TalkFrame"]


@runtime_checkable
class _TalkPublisher(Protocol):
    """A relay that can publish talk frames: only the NATS relay can."""

    def talk_notify_subject(self, session_key: str) -> str: ...
    async def get_nc(self) -> NatsClient: ...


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
