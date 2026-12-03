"""A talk read: what the held talk state surfaced, as text and as wire data."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, ClassVar, Self, final

import biff.commands.talk as talk_commands
from biff.commands._result import CommandResult
from biff.commands._talk_accept import Acceptance
from biff.formatting import HEADER_PREFIX, address_label, format_talk_end, visible_text
from biff.sender_text import SenderText
from biff.talk_reading import Phase, TalkReading, TalkStanding
from biff.talk_types import TalkPhase
from biff.talk_wire import WireInvite, WireMessage

if TYPE_CHECKING:
    from biff.commands.talk import TalkContext
    from biff.talk_state import TalkState
    from biff.talk_types import AgentDrain, PendingInvite, TalkNotification

__all__ = ["TalkReadout"]

logger = logging.getLogger(__name__)


@final
@dataclass(frozen=True)
class TalkReadout:
    """One drain of the talk state: pending invites, lines and a hangup.

    ``accept_published`` is ``False`` only when a mutual-invite auto-accept
    could not be sent, in which case the text says so: the reader cannot see the
    log, and must not believe a conversation is open that the partner never
    joined.
    """

    NO_ACTIVITY: ClassVar[str] = "No pending talk activity."
    OPENING_PENDING: ClassVar[str] = (
        "Your first line has not reached them yet; talk_read reports when it does."
    )

    drain: AgentDrain
    accept_published: bool = True
    standing: TalkStanding = field(
        default_factory=lambda: TalkStanding(phase="idle", peer="")
    )
    opening: str = ""
    opening_unsent: bool = False
    opening_sending: bool = False
    opening_failed: tuple[str, ...] = ()
    opening_earlier: tuple[str, ...] = ()
    opening_earlier_sent: tuple[str, ...] = ()
    unsent: tuple[str, ...] = ()
    dropped: int = 0
    ready: bool = False

    @classmethod
    async def take(cls, ctx: TalkContext) -> Self:
        """Drain *ctx*'s talk state, send what is owed, and take the reports."""
        return (await cls.drained(ctx)).reported(ctx.talk)

    @classmethod
    async def drained(cls, ctx: TalkContext) -> Self:
        """Drain *ctx*'s talk state and send the accept and line it owes.

        The reports are left for :meth:`reported`: a caller with more to await
        before it replies takes them after its last wait, so a read cut off
        before it replies leaves them for the next.
        """
        talk = ctx.talk
        drain = talk.drain_for_agent()
        published = False
        try:
            published = await cls.publish_owed_accept(ctx, drain)  # before the line
            await talk_commands.send_opening(ctx)
        except Exception:
            # A bug, not an unreachable relay: the drain already took the
            # partner's lines from the queue, so this read must still show them.
            # A first line a bug cut off is reported as failed.
            logger.exception("talk read could not finish its sends")
        return cls(drain, accept_published=published)

    def reported(self, talk: TalkState) -> Self:
        """Return this read with *talk*'s reports taken, once, and its standing."""
        opening = talk.opening
        return replace(
            self,
            opening=opening.take_sent(),
            opening_failed=opening.take_failed(),
            opening_earlier=opening.take_earlier(),
            opening_earlier_sent=opening.take_earlier_sent(),
            unsent=opening.take_unsent(),
            standing=self.standing_of(talk),
            # While inviting, the held line waits for the accept: it is not owed.
            opening_unsent=talk.phase is TalkPhase.CONNECTED and bool(opening.held),
            opening_sending=bool(opening.sending),
            dropped=talk.take_dropped(),
            ready=talk.subscribed,
        )

    @staticmethod
    def standing_of(talk: TalkState) -> TalkStanding:
        """Return where *talk*'s conversation stands now."""
        if talk.phase is TalkPhase.IDLE:
            return TalkStanding(phase="idle", peer="")
        phase: Phase = "inviting" if talk.phase is TalkPhase.INVITING else "connected"
        return TalkStanding(phase=phase, peer=talk.partner_display)

    @staticmethod
    async def publish_owed_accept(ctx: TalkContext, drain: AgentDrain) -> bool:
        """Publish the accept a higher-key mutual-glare auto-accept owes.

        ``drain_for_agent`` connects the higher-key side on a mutual glare but
        cannot publish, because it is pure state.  The lower-key partner
        connects only on receiving the accept (talk.tex ``MutualAutoAccept``),
        so a dropped accept would strand it and silently drop our messages.

        Returns ``True`` when there was no glare to answer, or the accept went
        out; ``False`` only after both attempts failed.
        """
        notif = drain.auto_accept
        if notif is None:
            return True
        return await talk_commands.publish_auto_accept(ctx, to_key=notif.nfrom_key)

    def rendered(self) -> str:
        """Render the drain for a model's context or a plain terminal.

        Pending invites come first, each with a runnable accept command that
        names the inviter's session, then queued messages and a hangup line.
        The text is single-line on purpose: it is injected into a model's
        context, so it skips the wrapping and hang indent a terminal render
        adds.  A frame with no body (an accept, an invite with no opening line)
        contributes nothing; a frame whose body is invisible after
        neutralisation still names its sender, so the reader sees that
        something arrived.
        """
        lines: list[str] = [
            f"{HEADER_PREFIX}{SenderText.quoted(invite.user)} wants to talk — "
            + (
                f"{invite.accept_command} to accept"
                if invite.accept_command
                else "its address is not one `talk` accepts: run who"
            )
            for _user, invite in sorted(self.drain.pending.items())
        ]
        for notif in self.drain.messages:
            label = address_label(notif.nfrom, notif.nfrom_tty)
            if notif.is_end:
                lines.append(format_talk_end(label))
            elif notif.nbody:
                lines.append(f"{HEADER_PREFIX}{label}: {visible_text(notif.nbody)}")
        return "\n".join(lines)

    def text(self) -> str:
        """Return :meth:`rendered` and the notes, or the no-activity notice.

        An agent reads only this text, so the fate of its opening line is told
        here: the JSON fields reach only a client that draws them itself.
        """
        return "\n".join([self.rendered() or self.NO_ACTIVITY, *self._notes()])

    def _notes(self) -> list[str]:
        went = f"Your first line went to them: {visible_text(self.opening)}"
        notes = [
            note
            for shown, note in (
                (self.opening, went),
                (self.opening_sending or self.opening_unsent, self.OPENING_PENDING),
            )
            if shown
        ]
        notes += [self._failed_note(line) for line in self.opening_failed]
        labelled = (
            (Acceptance.EARLIER, self.opening_earlier),
            (Acceptance.EARLIER_WENT, self.opening_earlier_sent),
            (Acceptance.UNSENT, self.unsent),
        )
        notes += [
            f"{label}: {visible_text(line)}"
            for label, lines in labelled
            for line in lines
        ]
        if not self.accept_published:
            notes.append(self._unjoined_warning())
        return notes

    def _failed_note(self, line: str) -> str:
        """Name a lost first line; advise a resend only while the talk is live."""
        live = self.standing.phase == "connected"
        advice = "; send it again if needed" if live else ""
        lost = f"⚠ Your first line may not have reached them{advice}"
        return f"{lost}: {visible_text(line)}"

    def _unjoined_warning(self) -> str:
        notif = self.drain.auto_accept
        who = address_label(notif.nfrom, notif.nfrom_tty) if notif else "the partner"
        return (
            f"⚠ Couldn't confirm {who} joined the talk — they may not have "
            "connected; send a message or talk_end and retry."
        )

    def result(self) -> CommandResult:
        """Return the read as a command result.

        ``lines`` is :meth:`rendered`, one entry per line; ``messages`` and
        ``invites`` hold the same facts as fields, for a client that draws them
        itself.  ``ended`` is true when the partner hung up during this read;
        ``phase`` and ``peer`` say where the conversation stands afterwards.
        """
        shown = self.rendered()
        reading = TalkReading(
            lines=tuple(shown.split("\n")) if shown else (),
            messages=tuple(self._message(n) for n in self.drain.messages),
            invites=tuple(
                self._invite(invite)
                for _user, invite in sorted(self.drain.pending.items())
            ),
            ended=any(n.is_end for n in self.drain.messages),
            accept_published=self.accept_published,
            opening=self.opening,
            opening_unsent=self.opening_unsent,
            opening_failed=self.opening_failed,
            opening_earlier=self.opening_earlier,
            opening_earlier_sent=self.opening_earlier_sent,
            unsent=self.unsent,
            opening_sending=self.opening_sending,
            dropped=self.dropped,
            ready=self.ready,
            phase=self.standing.phase,
            peer=self.standing.peer,
        )
        return CommandResult(
            text=self.text(), json_data=reading.model_dump(mode="json", by_alias=True)
        )

    def _invite(self, invite: PendingInvite) -> WireInvite:
        return WireInvite.model_validate(
            {
                "from": invite.user,
                "tty": invite.tty,
                "label": self._label(invite),
                "accept": invite.accept_command or None,
                "key": invite.session_key,
            }
        )

    @staticmethod
    def _label(invite: PendingInvite) -> str:
        user, tty = SenderText.escaped(invite.user), SenderText.escaped(invite.tty)
        return f"{user}:{tty}" if tty else user

    @staticmethod
    def _message(notif: TalkNotification) -> WireMessage:
        return WireMessage(
            kind="end" if notif.is_end else "message",
            label=notif.sender_label,
            body=notif.nbody,
        )
