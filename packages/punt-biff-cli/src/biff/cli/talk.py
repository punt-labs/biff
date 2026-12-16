"""One talk as a person types it: invite, wait, converse, hang up."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from biff.cli.link import DaemonLink
from biff.client.errors import ConnectionLostError, DaemonError, RequestTimeoutError
from biff.commands.cli_console import PromptedConsole, Tick
from biff.commands.cli_talk_view import TalkView
from biff.commands.repl_display import ReplDisplay
from biff.commands.safe_lines import SafeLines
from biff.wire._formatting import terminal_safe
from biff.wire.invite_expiry import PENDING_INVITE_TTL
from biff.wire.unloggable import UnloggableError
from biff.wire.unreadable_reply import UnreadableReplyError

if TYPE_CHECKING:
    from collections.abc import Callable

    from biff.cli.daemon import DaemonCommand
    from biff.commands.cli_console import Console
    from biff.wire.talk_reading import TalkReading
    from biff.wire.talk_wire import WireMessage

__all__ = ["TalkConversation"]

logger = logging.getLogger(__name__)

INVITE_WAIT_SECONDS = PENDING_INVITE_TTL
"""How long an invite is waited for: as long as the invitee holds it."""

_CLEAR_LINE = "\r\033[K"
_LEAVE_WORDS = frozenset({"end", "exit", "quit"})


@final
class TalkConversation:
    """Drives one talk through biffd: the invite, the wait, the lines, the hangup.

    biffd holds the conversation; this is its front-end.  A notice wakes the
    loop, and the loop pulls the text with ``talk_read``, so a line costs one
    round trip after it arrives.  The REPL runs it from inside its own loop and
    ``biff talk`` runs it alone; both hand it the console they read from.
    """

    __slots__ = (
        "_carried",
        "_console",
        "_hung_up",
        "_link",
        "_lost",
        "_prompt",
        "_timed_out",
        "_told",
        "_view",
    )

    _link: DaemonLink
    _console: Console
    _view: TalkView
    _prompt: str
    _carried: tuple[WireMessage, ...]
    _lost: bool
    _timed_out: bool
    _hung_up: bool
    _told: str

    def __new__(
        cls, *, link: DaemonLink, console: Console, view: TalkView, prompt: str
    ) -> Self:
        """Create a conversation that reads *console*, prompting *prompt* in talk."""
        self = super().__new__(cls)
        self._link = link
        self._console = console
        self._view = view
        self._prompt = prompt
        self._carried = ()
        self._lost = False
        self._timed_out = False
        self._hung_up = False
        self._told = ""
        return self

    @classmethod
    async def alone(
        cls,
        command: DaemonCommand,
        to: str,
        opening: str,
        read: Callable[[str], str] = input,
    ) -> bool:
        """Run ``biff talk``: open a link, converse with *to*, close the link.

        *read* reads one line for a prompt (``input``).  Returns ``False`` when
        biffd refused the talk, for instance because the relay carries none.

        Raises:
            ValueError: A named session cannot be used.
            ConnectionError: biffd is absent, cannot start, or lost the connection.
            DaemonError: biffd refused the connection or a request.
        """
        link = await DaemonLink.open(command)
        console = PromptedConsole("you> ", read)
        view = TalkView(ReplDisplay())
        talk = cls(link=link, console=console, view=view, prompt="you> ")
        console.start()
        try:
            return await talk.run(to, opening)
        finally:
            await console.stop()
            await link.close()

    async def run(self, to: str, opening: str) -> bool:
        """Talk to *to*, starting with *opening* when it is not empty.

        An address that names someone with an invite to us accepts it; one that
        names the peer of a live talk sends *opening* as a line; any other
        invites.  Returns when the conversation is over: ``False`` if biffd
        refused it, nobody answered the invite, or the connection to biffd was
        lost; ``True`` however else it ended.
        """
        try:
            return await self._talk(to, opening)
        except ConnectionLostError as exc:
            # The daemon went away inside a request, not while the loop waited on
            # the event pump: it ends the talk the same way, in one place.
            self._console.complain(f"biffd connection lost: {SafeLines(str(exc))}")
            self._lost = True
            return False

    async def _talk(self, to: str, opening: str) -> bool:
        """Run the talk; a connection lost in a request propagates to :meth:`run`."""
        say = self._console.say
        try:
            outcome = await self._link.talk(to, opening)
        except UnreadableReplyError as exc:
            # biffd may have invited or accepted: its text, shown here, says.
            # Ending it here could end another terminal's talk on this session;
            # biffd ends it when this, its last client, goes.
            began = terminal_safe(
                f"biffd may have invited {to} or accepted their invite; it ends "
                "that talk when this biff talk exits, unless another biff "
                "command on this session is still running."
            )
            self._console.complain(f"{self._view.unreadable(exc)}\n{began}")
            return False
        # A reply carries the session's standing, which may be another
        # terminal's talk, or none: only a reply that joined the addressed talk
        # goes on, whether or not it is an error.
        if not outcome.joined:
            say(str(SafeLines(outcome.text)))
            return not outcome.error
        # biffd's reply names lines an earlier talk or this accept left: show
        # each, since the conversation below prints its own words, not the reply.
        # A talk joined despite an error (the accept went, its line did not)
        # shows the whole reply, which holds its notes, and goes on.
        for text in (outcome.text,) if outcome.error else outcome.notes:
            say(str(SafeLines(text)))
        # The peer's name came off the network: the daemon cleans it, and so
        # does every place it is shown or published.
        peer = terminal_safe(outcome.peer)
        await self._link.set_plan(f"talking to {peer}")
        try:
            if outcome.phase == "inviting" and not await self._await_accept(peer):
                return not (self._lost or self._timed_out)
            await self._converse(peer)
        finally:
            await self._link.set_plan("")
        return not (self._lost or self._timed_out)

    async def _await_accept(self, peer: str) -> bool:
        """Wait for *peer* to accept; return whether the talk connected.

        Typing ``end`` cancels and withdraws the invite.  A Ctrl-C withdraws it
        too and is re-raised, so the process still exits: the invitee's
        ``[TALK]`` marker clears at once rather than when the invite expires.
        """
        say, wake = self._console.say, self._link.pump.wake
        say(_CLEAR_LINE, end="")
        say(f"Waiting for {peer} to respond... (type 'end' to cancel)")
        self._console.release()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + INVITE_WAIT_SECONDS
        try:
            while True:
                got = await self._console.next(wake)
                if loop.time() >= deadline:
                    return await self._at_deadline(peer)
                if self._link.pump.lost:
                    self._console.complain(
                        f"biffd connection lost: {SafeLines(self._link.pump.lost)}"
                    )
                    self._lost = True
                    return False
                if got is Tick.IDLE:
                    wake.clear()
                    if await self._accepted(peer):
                        return True
                    if self._hung_up:  # they accepted and hung up: nothing to wait for
                        return False
                elif not isinstance(got, str) or got.strip().lower() in _LEAVE_WORDS:
                    say(f"Talk with {peer} cancelled.")
                    await self._withdraw()
                    return False
                else:  # no talk is open yet: the line goes nowhere, so say so
                    say(
                        f"{peer} has not answered yet, so this line was not sent: "
                        f"{terminal_safe(got)}"
                    )
                    self._console.release()
        except (asyncio.CancelledError, KeyboardInterrupt):
            await self._withdraw()
            raise

    async def _at_deadline(self, peer: str) -> bool:
        """End the wait at the invite's deadline; return whether *peer* accepted.

        An acceptance biffd already holds wins over the deadline, and a hangup
        read with it is no timeout: only an unanswered invite is withdrawn.
        """
        if await self._accepted(peer):
            return True
        if not self._hung_up:
            # After a reading this biff could not read, an answer may have come.
            why = (
                f"whether {peer} answered could not be read"
                if self._told
                else "no one answered"
            )
            self._console.complain(f"Talk with {peer} timed out: {why}.")
            self._timed_out = True
            await self._withdraw()
        return False

    async def _accepted(self, peer: str) -> bool:
        """Read what arrived while waiting; return whether *peer* accepted.

        A read that drained their accept and their hangup together returns
        ``False`` and marks the conversation hung up, so the wait stops there.
        """
        say = self._console.say
        reading = await self._read()
        if reading is None:  # nothing readable came: keep waiting
            return False
        for banner in [*self._view.dropped(reading), *self._view.invites(reading)]:
            say(f"{_CLEAR_LINE}{banner}")
        # The accepter's opening line renders once Connected prints.
        self._carried = (*self._carried, *reading.messages)
        # The read took the line reports out of biffd: show them now, or no
        # later read can.
        for line in self._view.line_notes(reading):
            say(f"{_CLEAR_LINE}{line}")
        if reading.ended:
            # The accept and the hangup were drained together: nothing is left to
            # wait for, and nothing to withdraw.
            say(f"{_CLEAR_LINE}Talk with {peer} ended.")
            self._hung_up = True
            return False
        if reading.phase != "connected":
            return False
        if not reading.accept_published:
            say(
                f"Warning: couldn't confirm {peer} joined — they may not have "
                "connected. Send a message or type 'end' and retry."
            )
        return True

    async def _converse(self, peer: str) -> None:
        """Show what the peer says and send what is typed, until either hangs up."""
        console, wake = self._console, self._link.pump.wake
        resting = console.prompt
        console.set_prompt(self._prompt)
        console.say(f"Connected to {peer}. Type 'end' to return to REPL.\n")
        console.release()
        # The accepter's opening line is already held: wake the first tick so it
        # renders through the same path as every later line.
        wake.set()
        over = False
        try:
            while not over:
                got = await console.next(wake)
                if self._link.pump.lost:
                    lost = SafeLines(self._link.pump.lost)
                    console.complain(f"biffd connection lost: {lost}")
                    self._lost = True
                    over = True
                elif got is Tick.IDLE:
                    wake.clear()
                    over = await self._show_arrivals()
                elif not isinstance(got, str) or got.strip().lower() == "end":
                    break
                else:
                    over = await self._send(peer, got.strip())
                    console.release()
        finally:
            console.set_prompt(resting)
            if not over:
                await self._withdraw()
        console.say(f"{_CLEAR_LINE}Talk with {peer} ended.")

    async def _show_arrivals(self) -> bool:
        """Print what the peer sent, above a fresh prompt; return whether it ended."""
        reading = await self._read()
        if reading is None:  # nothing readable came: the talk goes on
            return False
        # biffd sends the first line as the accept arrives; a send still under
        # way when Connected printed is reported by a later read.
        shown = [
            *self._view.dropped(reading),
            *self._view.line_notes(reading),
            *self._view.conversation((*self._carried, *reading.messages)),
        ]
        self._carried = ()
        if shown:
            say = self._console.say
            say(_CLEAR_LINE, end="")
            for line in shown:
                say(line)
            if not reading.ended:
                say(self._console.prompt, end="")
        return reading.ended

    async def _read(self) -> TalkReading | None:  # None: nothing readable came
        """Pull the talk from biffd; a reply this biff cannot read is shown.

        The partner may still be there, so an unreadable reading never ends the
        talk.  It fails the same way at each tick: the reason shows once, and
        what biffd took off the session each time shows every time, since that
        reading is the only place it remains.
        """
        self._link.pump.discard_talk()
        try:
            reading = await self._link.talk_read()
        except UnreadableReplyError as exc:
            shown = exc.reason == self._told
            self._told = exc.reason
            complaint = self._view.unreadable(exc, reason_shown=shown)
            if complaint:
                say = self._console.say
                say(_CLEAR_LINE, end="")
                self._console.complain(complaint)
                say(self._console.prompt, end="")
            return None
        self._told = ""
        return reading

    async def _send(self, peer: str, line: str) -> bool:
        """Send *line* to *peer*; return whether biffd says the talk is over.

        An empty line sends nothing.  biffd sends a line only into the live
        talk with *peer*, and refuses it once that talk is over.
        """
        if not line:
            return False
        try:
            sent = await self._link.talk_line(peer, line)
        except RequestTimeoutError:
            # biffd may still send it, or may not: say so, and keep talking.
            self._console.complain(
                terminal_safe(
                    f"biffd did not answer in time; this line may not have "
                    f"been sent: {line}"
                )
            )
            return False
        except UnreadableReplyError as exc:
            # The reply went unread, not the talk: biffd's text says what it did.
            unsent = terminal_safe(f"This line may or may not have been sent: {line}")
            self._console.complain(f"{self._view.unreadable(exc)}\n{unsent}")
            return False
        if sent.error:
            self._console.say(f"{_CLEAR_LINE}{SafeLines(sent.text)}")
        return not sent.joined

    async def _withdraw(self) -> None:
        """End the talk, or withdraw the invite; never raise out of a hangup.

        biffd resets its side whatever the relay does, so a failure here only
        means the peer may not have been told: biffd's text says which, and is
        shown.  Otherwise each note the end carries is shown: a first line that
        went, or may not have.  A connection that is already gone is logged.
        """
        try:
            ended = await self._link.talk_end()
        except UnreadableReplyError as exc:
            # The end ran, and its reply names the first lines it settled.
            self._console.complain(
                f"biffd could not confirm the talk ended:\n{self._view.unreadable(exc)}"
            )
            return
        except (OSError, TimeoutError, DaemonError) as exc:
            # The end may have run without its reply reaching us, or not at all:
            # either way the first lines it names are not shown here.
            logger.warning(
                "could not tell biffd the talk ended: %s",
                UnloggableError.loggable(exc),
                exc_info=UnloggableError.traceable(exc),
            )
            self._console.complain(
                f"biffd could not confirm the talk ended: {SafeLines(str(exc))}\n"
                "Its report of the lines you typed may be lost, or may come at "
                "the next biff talk or the biff prompt."
            )
            return
        shown = (ended.text,) if ended.error else ended.notes
        for text in shown:
            self._console.say(f"{_CLEAR_LINE}{SafeLines(text)}")
