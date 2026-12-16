"""An invite, sent only while it is still the session's talk."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.domain.talk_handoff import Handoff
from biff.daemon.operations._talk_accept import Acceptance
from biff.wire.line_notes import LineNotes
from biff.wire.talk_types import TalkPhase

if TYPE_CHECKING:
    from biff.daemon.operations.talk_outbox import Outbox, Outgoing
    from biff.daemon.operations.talk_state import TalkState
    from biff.wire.command_result import CommandResult

logger = logging.getLogger(__name__)

_NOTES = LineNotes.for_agent()


@final
class Invitation:
    """The invite a session has just begun: its talk, partner and first lines.

    Dialling the relay can take long enough for another call on the session to
    end this talk and begin another, or for the partner's own invite to connect
    it.  The invite goes, and a failure rolls the session back, only while the
    session is still inviting in this talk; otherwise the invite never leaves,
    the talk the session is in now is left alone, and the reply names only this
    invite's own lines.
    """

    __slots__ = ("_display", "_key", "_mine", "_outbox", "_talk")

    _talk: TalkState
    _display: str  # the partner as the reply names them
    _key: str  # the partner's session key
    _outbox: Outbox  # this talk's outbox, captured when the invite began
    _mine: tuple[Outgoing, ...]  # the first lines this invite queued

    def __new__(cls, talk: TalkState, display: str) -> Self:
        """Capture the invite *talk* has just begun to *display*."""
        self = super().__new__(cls)
        self._talk, self._display = talk, display
        self._key = talk.peer.key
        self._outbox = talk.lines.outbox
        self._mine = self._outbox.waiting
        return self

    def _ours(self) -> bool:
        """Whether the session is still inviting, in this invite's talk."""
        talk = self._talk
        return talk.lines.outbox is self._outbox and talk.phase is TalkPhase.INVITING

    async def send(self) -> CommandResult:
        """Publish the invite while it is still the session's; reply with the outcome.

        Cut off before the frame reached the connection, the invite never left,
        so a session still inviting in this talk returns to idle.  After the
        handoff the partner may hold it, so it stays out.
        """
        handoff = Handoff(self._ours)
        try:
            await self._talk.sender.send_invite(to_key=self._key, handoff=handoff)
        except RELAY_ERRORS as exc:
            logger.info("talk invite not sent: %s", Handoff.failure(exc))
            return self._refused()
        except BaseException as exc:
            if not handoff.marked and self._ours():
                logger.info(
                    "talk invite cut off and rolled back: %s", Handoff.failure(exc)
                )
                self._talk.reset()
            raise
        if not self._ours():
            return self._overtaken()
        after = (
            "Your first line goes to them when they accept; talk_read shows replies."
            if self._outbox.waiting
            else "When they accept, talk_read shows replies."
        )
        return Acceptance.reply(
            f"Invite sent to {self._display}. {after}",
            _NOTES.of_all(self._talk.lines.reports.take()),
        )

    def _refused(self) -> CommandResult:
        """Reply to a refused invite, leaving no phantom inviting state behind."""
        reports = self._talk.lines.reports
        if self._ours():
            self._talk.reset()
            taken = reports.take()
        else:
            taken = reports.take_for(self._mine)
        text = f"Could not reach {self._display} — invite not sent; try again."
        return Acceptance.joined_nothing(
            Acceptance.reply(text, _NOTES.of_all(taken), error=True)
        )

    def _overtaken(self) -> CommandResult:
        """Reply to an invite whose talk the session left while it dialled."""
        talk = self._talk
        notes = _NOTES.of_all(talk.lines.reports.take_for(self._mine))
        if talk.phase is TalkPhase.CONNECTED and talk.peer.key == self._key:
            text = (
                f"Connected to {self._display}: they invited you too, so your "
                "invite was not sent."
            )
            return Acceptance.reply(text, notes)
        text = (
            f"Invite to {self._display} not sent — another talk began on this "
            "session while it was on its way."
        )
        return Acceptance.joined_nothing(Acceptance.reply(text, notes, error=True))
