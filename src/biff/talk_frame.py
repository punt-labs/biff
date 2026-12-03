"""One outgoing talk frame and how it goes out over the relay."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, final, runtime_checkable

from biff.talk_types import MAX_BODY_LEN

if TYPE_CHECKING:
    from nats.aio.client import Client as NatsClient

    from biff.relay import Relay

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

    async def publish(self, relay: Relay) -> None:
        """Publish this frame on *relay*; a relay that cannot publish talk ignores it.

        Routes on ``(myOrg, to_key)`` = ``subjectOf(peer)`` (talk.tex): the
        organization is the relay's own, and the peer's globally unique
        identity is ``to_key``; no repository is consulted.
        """
        if not isinstance(relay, _TalkPublisher):
            return
        nc = await relay.get_nc()
        await nc.publish(relay.talk_notify_subject(self.to_key), self.payload())
