"""One accept of a talk invite: publish it and word the reply.

The accept connects the talk before it publishes, so a reply has to know what
the talk looked like before (was it live already, did our own invite hold a
line) and what it looks like after the publish returns (did the talk end, or a
new one begin, while the publish was in flight).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from biff.commands._result import CommandResult
from biff.commands._talk_relay import publish_failure
from biff.formatting import format_talk_echo, visible_text
from biff.relay_errors import RELAY_ERRORS
from biff.talk_types import MAX_BODY_LEN, TalkPhase

if TYPE_CHECKING:
    from biff.talk_state import TalkState
    from biff.talk_types import PendingInvite

logger = logging.getLogger(__name__)


@final
class Acceptance:
    """An accept made from one talk state, before that state connects."""

    __slots__ = ("_display", "_dropped", "_message", "_talk", "_was_connected")

    _talk: TalkState
    _display: str
    _message: str
    _dropped: str
    _was_connected: bool

    def __new__(cls, talk: TalkState, display: str, message: str) -> Self:
        """Note what the accept replaces; build it before the talk connects.

        When both sides invited each other, the accept carries our invite's
        held line unless the user gave one of their own, which then replaces
        it (the reply names the replaced line).
        """
        self = super().__new__(cls)
        self._talk = talk
        self._display = display
        self._was_connected = talk.phase is TalkPhase.CONNECTED
        held = talk.opening.held if talk.phase is TalkPhase.INVITING else ""
        self._dropped = held if message and held != message else ""
        self._message = message or held
        return self

    async def publish(
        self, relay_key: str, consumed: PendingInvite | None
    ) -> CommandResult:
        """Publish the accept to *relay_key*, once the talk has connected.

        *consumed* is the invite the accept popped, restored on failure so a
        retry re-accepts.  ``None`` means it popped nothing.
        """
        opening = self._talk.opening
        hold = opening.hold_number  # changes if this talk ends
        unsent = self._message or opening.held  # a re-accept keeps a line owed
        try:
            await self._talk.send_accept(to_key=relay_key)
        except RELAY_ERRORS:
            self._talk.restore_pending_invite(consumed)
            return self._not_reached(unsent)
        if opening.hold_number != hold:  # it ended, or a new one began, meanwhile
            text = f"Accepted {self._display}, but the talk has since ended."
            return CommandResult(
                text=text + self.unsent_note(unsent), error=bool(unsent)
            )
        return await self._connected(relay_key)

    def _not_reached(self, unsent: str) -> CommandResult:
        """Reply to an accept whose publish failed.

        A talk that was live before the re-accept stays live, with its line
        still owed.  Otherwise roll back to idle so the session is not stranded
        in a phantom CONNECTED state; the reset ends the talk any first line was
        for, so the reply names that line instead, and one already on its way.
        """
        if self._was_connected:
            return CommandResult(
                text=(
                    f"Could not reach {self._display} — accept not sent; "
                    "you are still connected to them." + self.unsent_note(self._message)
                ),
                error=True,
            )
        on_its_way = self._talk.opening.sending
        self._talk.reset()
        dropped = self._talk.opening.take_failed()  # named here, not by a read
        text = f"Could not reach {self._display} — accept not sent; try again."
        if on_its_way:
            line = visible_text(on_its_way)
            text += f" Your first line may not have reached them: {line}"
        if dropped != unsent:
            text += self.unsent_note(dropped)
        return CommandResult(text=text + self.unsent_note(unsent), error=True)

    async def _connected(self, relay_key: str) -> CommandResult:
        """Reply to an accept that reached the partner, sending its line.

        The line goes as an ordinary message, not through the opening: if the
        partner's accept already took our held line, that send settles and
        reports by itself, and this one must not report it again.
        """
        lines = [f"Connected to {self._display} — accepted their invite."]
        if self._dropped:
            dropped = visible_text(self._dropped)
            lines.append(f"Your invite's first line was not sent: {dropped}")
        error = False
        if self._message:
            try:
                await self._talk.send_message(to_key=relay_key, body=self._message)
                lines.append(format_talk_echo("Sent:", self._message[:MAX_BODY_LEN]))
            except RELAY_ERRORS as exc:
                logger.info("talk accept line not sent: %s", publish_failure(exc))
                error = True
                unsent = visible_text(self._message)
                lines.append(f"⚠ Your line did not reach them; send it again: {unsent}")
        lines.append("Use talk_read to see replies, talk_end to close.")
        return CommandResult(text="\n".join(lines), error=error)

    @staticmethod
    def unsent_note(unsent: str) -> str:
        """Return the sentence naming a first line that never went, or nothing."""
        return (
            f" Your first line was not sent: {visible_text(unsent)}" if unsent else ""
        )
