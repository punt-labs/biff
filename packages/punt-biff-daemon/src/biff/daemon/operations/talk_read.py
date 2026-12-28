"""A talk read: what the held talk state surfaced, as text and as wire data."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Self, final

import biff.daemon.operations.talk as talk_commands
from biff.wire.command_result import CommandResult
from biff.wire.formatting import (
    address_label,
    format_talk_end,
    header_line,
    visible_text,
)
from biff.wire.line_notes import LineNotes
from biff.wire.line_report import LineReport
from biff.wire.log_hint import LOG_HINT
from biff.wire.sender_text import SenderText
from biff.wire.talk_reading import Phase, TalkReading, TalkStanding
from biff.wire.talk_types import TalkPhase
from biff.wire.talk_wire import WireInvite, WireMessage

if TYPE_CHECKING:
    from biff.daemon.operations.talk import TalkContext
    from biff.daemon.operations.talk_state import TalkState
    from biff.wire.talk_types import AgentDrain, PendingInvite, TalkNotification

__all__ = ["TalkReadout"]

logger = logging.getLogger(__name__)


@final
@dataclass(frozen=True)
class TalkReadout:
    """One drain of the talk state: pending invites, lines and a hangup.

    ``accept_published`` is ``False`` only when a mutual-invite auto-accept
    could not be sent, in which case the text says so: the reader cannot see the
    log, and must not believe a conversation is open that the partner never
    joined.  ``broken`` is ``True`` when a fault in biff, not the relay, stopped
    the read's sends; the text says so and names the log.
    """

    drain: AgentDrain
    accept_published: bool = True
    standing: TalkStanding = field(
        default_factory=lambda: TalkStanding(phase="idle", peer="")
    )
    reports: tuple[LineReport, ...] = ()
    waiting: tuple[str, ...] = ()
    dropped: int = 0
    ready: bool = False
    broken: bool = False

    @classmethod
    async def take(cls, ctx: TalkContext) -> Self:
        """Drain *ctx*'s talk state, send the waiting lines, and take the reports.

        The reports are taken after the last send, so the caller replies with
        no wait between taking them and returning.  A drain another call is
        running sends the lines itself; this read names them as waiting.  A
        read cut off during a send puts the frames it drained back for the next
        read: it reported none of them.  A read that took the partner's hangup
        sends nothing: the reset left nothing owed, and a requeued end would be
        dropped by the next read, which is no longer connected, so this read
        must report it.
        """
        talk = ctx.talk
        drain = talk.drain_for_agent()
        published = drain.hung_up  # a talk that ended owes no accept
        broken = False
        try:
            if not drain.hung_up:
                published = await cls.publish_owed_accept(ctx)  # before the line
                await talk.send_queued_if_free()
        except Exception:
            # A bug, not an unreachable relay: the drain already took the
            # partner's lines from the queue, so this read must still show them,
            # and say that it stopped short.  The outbox settled the line the
            # bug cut off by whether it reached the connection.
            logger.exception("talk read could not finish its sends")
            broken = True
        except BaseException:
            talk.inbox.requeue(drain.messages)
            raise
        return cls(
            drain,
            accept_published=published,
            reports=talk.lines.reports.take(),
            waiting=cls.waiting_of(talk),
            standing=cls.standing_of(talk),
            dropped=talk.inbox.take_dropped(),
            ready=talk.subscription.live,
            broken=broken,
        )

    @staticmethod
    def waiting_of(talk: TalkState) -> tuple[str, ...]:
        """Return the live talk's lines not yet gone, the one in flight first.

        While inviting, the lines wait for the accept: they are not owed yet.
        """
        if talk.phase is not TalkPhase.CONNECTED:
            return ()
        outbox = talk.lines.outbox
        flying = () if outbox.in_flight is None else (outbox.in_flight,)
        return tuple(entry.line for entry in (*flying, *outbox.waiting))

    @staticmethod
    def standing_of(talk: TalkState) -> TalkStanding:
        """Return where *talk*'s conversation stands now."""
        if talk.phase is TalkPhase.IDLE:
            return TalkStanding(phase="idle", peer="")
        phase: Phase = "inviting" if talk.phase is TalkPhase.INVITING else "connected"
        return TalkStanding(phase=phase, peer=talk.peer.display)

    @staticmethod
    async def publish_owed_accept(ctx: TalkContext) -> bool:
        """Publish the accept a higher-key mutual-glare auto-accept owes.

        ``drain_for_agent`` connects the higher-key side on a mutual glare but
        cannot publish, because it is pure state; it records the accept as
        owed.  The lower-key partner connects only on receiving the accept
        (talk.tex ``MutualAutoAccept``), so an accept that did not go out stays
        owed and every read tries it again until one does.

        Returns ``True`` when nothing was owed, or the accept went out;
        ``False`` when both attempts failed and it is still owed.
        """
        talk = ctx.talk
        owed = talk.inbox.owed_accept
        if owed is None:
            return True
        if not await talk_commands.publish_auto_accept(ctx, to_key=owed.nfrom_key):
            return False
        talk.inbox.accept_sent(owed)
        return True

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
            header_line(
                f"{SenderText.quoted(invite.user)} wants to talk — "
                + (
                    f"{invite.accept_command} to accept"
                    if invite.accept_command
                    else "its address is not one `talk` accepts: run who"
                )
            )
            for _user, invite in sorted(self.drain.pending.items())
        ]
        for notif in self.drain.messages:
            label = address_label(notif.nfrom, notif.nfrom_tty)
            if notif.is_end:
                lines.append(format_talk_end(label))
            elif notif.nbody:
                lines.append(header_line(f"{label}: {visible_text(notif.nbody)}"))
        return "\n".join(lines)

    def text(self) -> str:
        """Return :meth:`rendered` and the notes, or the no-activity notice.

        An agent reads only this text, so the fate of its lines and who it is
        talking to are told here: the JSON fields reach only a client that draws
        them itself.  Without the standing line a quiet read would look the same
        whether a talk is open, an invite waits, or nothing is going on.
        """
        shown = self.rendered()
        return "\n".join(
            [
                shown or LineNotes.NO_ACTIVITY,
                *self._notes(self._reading(shown)),
                *self._standing_line(),
            ]
        )

    def _standing_line(self) -> list[str]:
        peer = visible_text(self.standing.peer)
        match self.standing.phase:
            case "connected":
                return [f"In a talk with {peer}."]
            case "inviting":
                return [f"Invited {peer}; waiting for them to accept."]
            case "idle":
                return []

    def _notes(self, reading: TalkReading) -> list[str]:
        unjoined = [] if reading.accept_published else [self._unjoined_warning()]
        broken = (
            [f"⚠ A fault in biff stopped this read sending your lines; {LOG_HINT}."]
            if self.broken
            else []
        )
        return [*LineNotes.for_agent().for_reading(reading), *unjoined, *broken]

    def _unjoined_warning(self) -> str:
        notif = self.drain.auto_accept
        if notif is not None:
            who = address_label(notif.nfrom, notif.nfrom_tty)
        else:  # an accept an earlier read owed: name the partner it is owed to
            who = self.standing.peer or "the partner"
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
        reading = self._reading(self.rendered())
        return CommandResult(
            text=self.text(), json_data=reading.model_dump(mode="json", by_alias=True)
        )

    def _reading(self, shown: str) -> TalkReading:
        """Return the read as the wire record, its text lines being *shown*."""
        return TalkReading(
            lines=tuple(shown.split("\n")) if shown else (),
            messages=tuple(self._message(n) for n in self.drain.messages),
            invites=tuple(
                self._invite(invite)
                for _user, invite in sorted(self.drain.pending.items())
            ),
            ended=any(n.is_end for n in self.drain.messages),
            accept_published=self.accept_published,
            reports=self.reports,
            waiting=self.waiting,
            dropped=self.dropped,
            ready=self.ready,
            phase=self.standing.phase,
            peer=self.standing.peer,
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
