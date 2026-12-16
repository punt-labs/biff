"""How the ``talk`` tool describes itself, from the held talk state."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, final

from biff.wire.sender_text import SenderText
from biff.wire.talk_types import TalkPhase
from biff.wire.tty import format_address, is_talk_address

if TYPE_CHECKING:
    from collections.abc import Mapping

    from biff.server.arrivals_snapshot import ArrivalsSnapshot
    from biff.wire.talk_types import PendingInvite

__all__ = ["TALK_BASE_DESCRIPTION", "TalkDescription"]

TALK_BASE_DESCRIPTION = (
    "Start a real-time conversation with a teammate or agent. "
    "Incoming messages appear on the status bar automatically. "
    "Use /write to reply. Use talk_end to close."
)


class _InboxReading(Protocol):
    """What a description reads of the frames and invites a session holds."""

    @property
    def pending_invites(self) -> Mapping[str, PendingInvite]:
        """The invites awaiting a response, by sender."""
        ...

    @property
    def queued(self) -> int:
        """How many undrained lines are waiting."""
        ...

    @property
    def queued_invite_users(self) -> tuple[str, ...]:
        """The senders of undrained invites."""
        ...


class _PeerReading(Protocol):
    """What a description reads of the other end of a talk."""

    @property
    def user(self) -> str:
        """The partner user, or this session's own user when idle."""
        ...

    @property
    def tty(self) -> str:
        """The partner's tty, or this session's own tty when idle."""
        ...


class _TalkReading(Protocol):
    """What a description reads of a session's held talk state."""

    @property
    def phase(self) -> TalkPhase:
        """The conversation's phase."""
        ...

    @property
    def peer(self) -> _PeerReading:
        """The partner, or this session itself when idle."""
        ...

    @property
    def inbox(self) -> _InboxReading:
        """The frames and invites the session holds."""
        ...


@final
class TalkDescription:
    """The ``talk`` description the held state calls for, and when it changes."""

    __slots__ = ()

    @staticmethod
    def of(talk: _TalkReading) -> str:
        """Build the ``talk`` tool description from the held ephemeral state.

        Prompts the model to call ``talk_read`` when there is undrained
        activity (an invite the human sent, or queued messages), and reflects
        a connected conversation otherwise.  Reads only — never drains.

        An invite is rendered as "wants to talk" whether it has already drained
        into ``pendingInvites`` or is still queued and undrained — an unsolicited
        invite is shown with the command that accepts it, never as a chat message.
        """
        invites = talk.inbox.pending_invites
        if invites:
            ordered = sorted(invites.values(), key=lambda inv: inv.user)
            who = ", ".join(SenderText.quoted(inv.user) for inv in ordered)
            first = ordered[0]
            command = first.accept_command  # built from validated parts, or ""
            accept = f", then {command} to accept" if command else ""
            # Direct talk_read/accept, not talk_end: there is no active session to
            # close, and talk_end returns "No active talk session" and clears
            # nothing when idle with only pending invites.
            return f"[TALK] {who} wants to talk — call talk_read to see it{accept}."
        connected = talk.phase is TalkPhase.CONNECTED
        return TalkDescription._standing(
            talk.inbox.queued_invite_users,
            talk.inbox.queued,
            talk.peer.user if connected else "",
            talk.peer.tty,
        )

    @staticmethod
    def of_snapshot(snapshot: ArrivalsSnapshot) -> str:
        """Build the ``talk`` description from biffd's snapshot of the session."""
        connected = snapshot.phase == "connected"
        return TalkDescription._standing(
            tuple(sorted({user for user, _ in snapshot.invites})),
            snapshot.talk_lines,
            snapshot.partner if connected else "",
            snapshot.partner_tty,
        )

    @staticmethod
    def _standing(inviters: tuple[str, ...], lines: int, partner: str, tty: str) -> str:
        """Describe undrained invites, undrained lines, or the partner of a talk."""
        if inviters:
            who = ", ".join(SenderText.quoted(user) for user in inviters)
            # An undrained invite: talk_read moves it into pendingInvites and prints
            # the runnable accept hint, so direct the agent there rather than
            # mislabelling it as a new message.
            return (
                f"[TALK] {who} wants to talk — call talk_read to see it "
                "and the command that accepts it."
            )
        if lines:
            # Reached only when no invite is queued, so every queued frame is a chat
            # message.  Direct talk_read, not talk_end: queued messages are drained
            # by talk_read; talk_end is a no-op with nothing to close here.
            noun = "message" if lines == 1 else "messages"
            return f"[TALK] {lines} new {noun} — call talk_read to see them."
        if partner and is_talk_address(partner, tty):
            address = format_address(partner, tty or None)
            return (
                f"[TALK] connected to {partner} — talk {address} <message> "
                "to reply, talk_end to close."
            )
        if partner:  # a name that is no address: shown quoted, with nothing to run
            return (
                f"[TALK] a talk partner is connected, {SenderText.quoted(partner)}, "
                "talk_end to close."
            )
        return TALK_BASE_DESCRIPTION

    @staticmethod
    def signal(talk: _TalkReading) -> tuple[tuple[str, ...], int, str]:
        """Return a change key for the held talk state (pending, queued, phase).

        The pending element is each invite's session key, not a bare count, so a
        same-count churn — one inviter's session superseded by another's within a
        single poll window — still changes the key and forces a description
        refresh, never leaving a stale accept-hint teaser.
        """
        pending = tuple(
            sorted(inv.session_key for inv in talk.inbox.pending_invites.values())
        )
        return (pending, talk.inbox.queued, talk.phase.name)
