"""An interactive command's standing connection to biffd, and what it asks over it."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from biff.cli.events import EventPump
from biff.cli.pump_task import PumpTask
from biff.client.errors import DaemonError
from biff.commands.cli_daemon_wire import WireResult
from biff.commands.cli_talk_outcome import TalkEnded, TalkOutcome, TalkUnavailableError
from biff.wire.talk_reading import TalkReading
from biff.wire.unloggable import UnloggableError
from biff.wire.unreadable_reply import UnreadableReplyError

if TYPE_CHECKING:
    from pydantic import JsonValue

    from biff.cli.daemon import DaemonCommand
    from biff.client.connection import DaemonClient

__all__ = ["DaemonLink"]

logger = logging.getLogger(__name__)


@final
class DaemonLink:
    """One subscribed connection that a REPL or a talk holds for its whole life.

    Talk requests and the subscription ride this connection, so a notice and the
    request it prompts share a session.  A product command (``who``, ``write``)
    opens its own connection through the :class:`DaemonCommand`, exactly as a
    one-shot ``biff`` command does, so it behaves the same in both.
    """

    __slots__ = ("_client", "_pump")

    _client: DaemonClient
    _pump: PumpTask

    def __new__(cls, client: DaemonClient) -> Self:
        """Wrap *client*, a connection that has subscribed."""
        self = super().__new__(cls)
        self._client = client
        self._pump = PumpTask(EventPump(client))
        return self

    @classmethod
    async def open(cls, command: DaemonCommand) -> Self:
        """Connect as *command*'s session, subscribe, and start reading events.

        Raises:
            ValueError: A named session cannot be used.
            ConnectionError: biffd is absent, cannot start, or lost the connection.
            DaemonError: biffd refused the connection or the subscription.
        """
        client, _ = await command.open()
        try:
            await client.subscribe()
        except BaseException:
            await client.close()
            raise
        link = cls(client)
        link._pump.start()
        return link

    @property
    def pump(self) -> EventPump:
        """The events biffd pushes to this session."""
        return self._pump.events

    async def close(self) -> None:
        """Stop reading and close the connection; the session stays in biffd."""
        await self._pump.stop()
        await self._client.close()

    async def status(self) -> dict[str, JsonValue]:
        """Return the session's ``status`` data: user, tty name, unread, wall.

        Raises:
            UnreadableReplyError: biffd's ``status`` data is not a record.
        """
        data = (await self._ask(self._client, "status")).data
        if not isinstance(data, dict):
            msg = "biffd sent a status this biff cannot read"
            raise UnreadableReplyError(msg)
        return data

    async def talk(self, to: str, message: str) -> TalkOutcome:
        """Invite *to*, accept their invite, or send *message* in a live talk."""
        return TalkOutcome.of(
            await self._ask(self._client, "talk", to=to, message=message)
        )

    async def talk_line(self, to: str, line: str) -> TalkOutcome:
        """Send *line* in the live talk with *to*; never invite or accept.

        biffd refuses the line when that talk is over, so a line typed after
        the partner hung up never becomes a new invite.
        """
        return TalkOutcome.of(
            await self._ask(self._client, "talk", to=to, message=line, line=True)
        )

    async def talk_read(self) -> TalkReading:
        """Drain what the session's talk state holds.

        Raises:
            TalkUnavailableError: The session's relay carries no talk.
            UnreadableReplyError: The reading lacks a field biffd always sends;
                the message carries biffd's text, which holds the lines it took.
        """
        wire = await self._ask(self._client, "talk_read")
        if wire.error:
            raise TalkUnavailableError(wire.text)
        return TalkReading.parse(wire.data, wire.text)

    async def talk_end(self) -> TalkEnded:
        """End the talk, or withdraw the invite.

        Raises:
            UnreadableReplyError: The reply's notes are not text.
        """
        return TalkEnded.of(await self._ask(self._client, "talk_end"))

    async def set_plan(self, text: str) -> None:
        """Set the plan shown in ``who``; a failure is logged, not raised.

        A cosmetic presence line must never end a conversation.
        """
        try:
            await self._ask(self._client, "plan", message=text)
        except (OSError, TimeoutError, ValueError, DaemonError) as exc:
            logger.debug(
                "could not set the talk plan: %s",
                UnloggableError.loggable(exc),
                exc_info=UnloggableError.traceable(exc),
            )

    @staticmethod
    async def _ask(
        client: DaemonClient, method: str, **params: JsonValue
    ) -> WireResult:
        return WireResult.parse(await client.request(method, **params))
