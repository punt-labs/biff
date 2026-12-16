"""What arrives while the REPL runs: mail, walls and talk, and the talk itself."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final, Self, final

from biff.cli.daemon import DaemonCommand
from biff.cli.talk import TalkConversation
from biff.commands.cli_talk_outcome import TalkUnavailableError
from biff.commands.cli_talk_view import TalkView
from biff.commands.repl_notify import NotifyState
from biff.wire.models import WallPost
from biff.wire.unreadable_reply import UnreadableReplyError

if TYPE_CHECKING:
    from pydantic import JsonValue

    from biff.cli.link import DaemonLink
    from biff.commands.cli_console import Console
    from biff.commands.repl_display import ReplDisplay
    from biff.wire.frames import Event

__all__ = ["CLEAR_LINE", "ReplInbox"]

# Returns the cursor to the line start and erases it, so a notice replaces the
# prompt that is showing.
CLEAR_LINE: Final = "\r\033[K"

logger = logging.getLogger(__name__)


@final
class ReplInbox:
    """Shows the REPL's arrivals above a fresh prompt, and runs its talks.

    A talk is a modal sub-loop (:class:`TalkConversation`) that borrows the same
    console.
    """

    __slots__ = (
        "_console",
        "_link",
        "_notify",
        "_prompt",
        "_talk_unread",
        "_told_no_talk",
        "_unread",
        "_view",
        "_wall",
    )

    _link: DaemonLink
    _console: Console
    _prompt: str
    _view: TalkView
    _notify: NotifyState
    _unread: int
    _talk_unread: bool
    _told_no_talk: bool
    _wall: WallPost | None

    def __new__(cls, link: DaemonLink, console: Console, display: ReplDisplay) -> Self:
        """Show what *link* hears on *console*, formatted by *display*."""
        self = super().__new__(cls)
        self._link = link
        self._console = console
        self._prompt = console.prompt
        self._view = TalkView(display)
        self._notify = NotifyState()
        self._unread = 0
        self._talk_unread = False
        self._told_no_talk = False
        self._wall = None
        return self

    def baseline(self, status: dict[str, JsonValue]) -> None:
        """Measure arrivals from *status*, the session's ``status`` data."""
        unread, wall = status.get("unread"), status.get("wall")
        self._unread = unread if isinstance(unread, int) else 0
        self._wall = WallPost.model_validate(wall) if isinstance(wall, dict) else None
        self._notify.sync(self._unread, self._wall)

    async def collect_held_talk(self) -> None:
        """Show talk biffd held before this REPL attached; notices are not replayed."""
        try:
            reading = await self._link.talk_read()
        except TalkUnavailableError:
            return  # this relay carries no talk, so nothing can be held
        except UnreadableReplyError as exc:
            self._unreadable(exc)  # the reading failed, not the REPL
            return
        # Held state is read at once; until the server confirms the subscription
        # the tick reads again, so nothing delivered meanwhile is missed.
        self._talk_unread = not reading.ready
        for banner in self._view.banners(reading):
            self._console.say(banner)

    async def talk(self, args: list[str]) -> None:
        """Run the ``talk user:ttyN [message]`` sub-loop."""
        if not args:
            self._console.say("Usage: talk user:ttyN [message]")
            return
        conversation = TalkConversation(
            link=self._link, console=self._console, view=self._view, prompt=self._prompt
        )
        await conversation.run(args[0], " ".join(args[1:]))

    async def arrivals(self) -> None:
        """Print what arrived since the last tick, above a fresh prompt.

        A talk notice is taken off the pump before its text is read, so it is
        remembered until ``talk_read`` succeeds: a failed read is retried on the
        next tick instead of leaving the held talk unread until another frame
        arrives.
        """
        notes: list[str] = []
        for event in self._link.pump.take():
            if event.kind.startswith("talk_"):
                self._talk_unread = True
            else:
                notes.extend(self._note(event))
        if self._talk_unread:
            notes.extend(await self._pull_talk())
        await self._show(notes)

    async def _pull_talk(self) -> list[str]:
        """Return the banners ``talk_read`` yields; keep the debt if it fails."""
        try:
            reading = await self._link.talk_read()
        except TalkUnavailableError:
            self._talk_unread = False
            if self._told_no_talk:
                return []
            self._told_no_talk = True
            return ["Talk is not available on this relay."]
        except UnreadableReplyError as exc:
            self._unreadable(exc)
            return []
        except DaemonCommand.FAILURES as exc:
            logger.warning(
                "could not read talk, will retry: %s", DaemonCommand.words_of(exc)
            )
            return []
        self._talk_unread = not reading.ready
        return self._view.banners(reading)

    def _unreadable(self, exc: UnreadableReplyError) -> None:
        """Show a talk reading this biff cannot read; owe no further read.

        It fails the same way each time, and what biffd took is in its message
        or nowhere: the person sees it now, and nothing is owed.
        """
        self._talk_unread = False
        self._console.complain(self._view.unreadable(exc))

    def _note(self, event: Event) -> list[str]:
        """Return the banners a mail or wall event calls for."""
        if event.kind == "wall" and isinstance(event.data, dict):
            self._wall = WallPost.model_validate(event.data)
        elif event.kind in ("unread", "mail") and isinstance(event.data, dict):
            count = event.data.get("count")
            self._unread = count if isinstance(count, int) else self._unread
        else:
            return []
        return self._notify.check(self._unread, self._wall)

    async def _show(self, notes: list[str]) -> None:
        """Print *notes* over the prompt line, then show the prompt again."""
        if not notes:
            return
        say = self._console.say
        say(CLEAR_LINE, end="")
        for note in notes:
            say(note)
        say(self._console.prompt, end="")
