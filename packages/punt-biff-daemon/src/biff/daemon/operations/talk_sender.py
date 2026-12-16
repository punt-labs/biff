"""How one session sends talk frames to a peer."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.talk_handoff import Handoff
from biff.daemon.operations.talk_frame import TalkFrame

if TYPE_CHECKING:
    from biff.daemon.domain.relay_port import Relay
    from biff.daemon.operations.talk_outbox import Outgoing

__all__ = ["TalkSender"]


@final
class TalkSender:
    """Publishes this session's talk frames (talk.tex ``Send*``) over its relay.

    A frame names the session it comes from, so the sender holds that identity
    and the relay; the talk state machine decides when to send, not how.
    """

    __slots__ = ("_key", "_relay", "_tty_name", "_user")

    _relay: Relay
    _user: str
    _tty_name: str
    _key: str

    def __new__(cls, relay: Relay, *, user: str, tty_name: str, key: str) -> Self:
        """Create a sender for the session *key* of *user*, named *tty_name*."""
        self = super().__new__(cls)
        self._relay = relay
        self._user = user
        self._tty_name = tty_name
        self._key = key
        return self

    def set_tty_name(self, tty_name: str) -> None:
        """Update the display tty name used in outgoing frames."""
        self._tty_name = tty_name

    async def send_invite(
        self, *, to_key: str, handoff: Handoff, body: str = ""
    ) -> None:
        """Publish a session-scoped invite frame to the peer identity *to_key*.

        *handoff* is marked once the frame reaches the connection.
        """
        await self._frame("invite", to_key, body).publish(self._relay, handoff)

    async def send_accept(self, *, to_key: str, handoff: Handoff) -> None:
        """Publish a session-scoped accept frame to the peer identity *to_key*.

        *handoff* is marked once the frame reaches the connection.
        """
        await self._frame("accept", to_key).publish(self._relay, handoff)

    async def send_message(self, *, to_key: str, body: str, handoff: Handoff) -> None:
        """Publish a session-scoped message frame (body truncated to the limit).

        *handoff* is marked once the frame reaches the connection.
        """
        await self._frame("message", to_key, body).publish(self._relay, handoff)

    async def send_line(self, entry: Outgoing, handoff: Handoff) -> None:
        """Publish the outgoing *entry* as a message frame to the peer it names."""
        await self.send_message(to_key=entry.key, body=entry.line, handoff=handoff)

    async def send_end(self, *, to_key: str) -> None:
        """Publish a session-scoped end (hangup) frame to the peer *to_key*.

        No caller asks whether it left, so it gets a fresh handoff.
        """
        await self._frame("end", to_key).publish(self._relay, Handoff())

    async def send_withdraw(self, *, to_key: str) -> None:
        """Publish a session-scoped withdraw frame (cancel an invite).

        Sent when the inviter abandons an outstanding invite (talk_end while
        inviting).  The recipient drops the inviter's pending entry on receipt
        (notification.tex WithdrawArrive), so the marker reverts cleanly rather
        than waiting for the time-to-live sweep.  No caller asks whether it
        left, so it gets a fresh handoff.
        """
        await self._frame("withdraw", to_key).publish(self._relay, Handoff())

    def _frame(self, ntype: str, to_key: str, body: str = "") -> TalkFrame:
        """Build a frame of *ntype* from this session to the peer *to_key*."""
        return TalkFrame(
            ntype=ntype,
            from_user=self._user,
            from_tty=self._tty_name,
            from_key=self._key,
            to_key=to_key,
            body=body,
        )
