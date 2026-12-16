"""The interactive ``biff`` prompt: commands, arrivals and talk, all through biffd."""

from __future__ import annotations

from importlib.metadata import version as pkg_version
from typing import TYPE_CHECKING, Self, final

from biff.cli.daemon import DaemonCommand
from biff.cli.link import DaemonLink
from biff.cli.repl_guard import ReplGuard
from biff.cli.repl_inbox import CLEAR_LINE, ReplInbox
from biff.commands.cli_console import PromptedConsole, Tick
from biff.commands.dispatch import Call, available_commands, parse
from biff.commands.repl_display import ReplDisplay
from biff.commands.repl_readline import setup as setup_readline
from biff.wire.command_result import CommandResult

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic import JsonValue

    from biff.commands.cli_console import Console

__all__ = ["ReplSession"]


@final
class ReplSession:
    """The REPL: reads command lines, runs them in biffd, shows arrivals.

    biffd holds the relay and the session, so this process holds neither: a
    command line is parsed here and run by name in biffd, and mail, walls and
    talk arrive as events on the standing connection.
    """

    __slots__ = ("_console", "_daemon", "_display", "_guard", "_inbox", "_link")

    _daemon: DaemonCommand
    _link: DaemonLink
    _console: Console
    _display: ReplDisplay
    _guard: ReplGuard
    _inbox: ReplInbox

    def __new__(
        cls, *, command: DaemonCommand, link: DaemonLink, console: Console
    ) -> Self:
        """Create a session that runs commands as *command*, hears biffd on *link*.

        It reads and prompts through *console*.
        """
        self = super().__new__(cls)
        self._daemon = command
        self._link = link
        self._console = console
        self._display = ReplDisplay()
        self._guard = ReplGuard(console)
        self._inbox = ReplInbox(link, console, self._display)
        return self

    @classmethod
    async def interactive(
        cls, command: DaemonCommand, read: Callable[[str], str] = input
    ) -> None:
        """Run the REPL on this terminal as *command*'s session.

        *read* reads one line for a prompt (``input``).

        Raises:
            ValueError: A named session cannot be used.
            ConnectionError: biffd is absent, cannot start, or lost the connection.
            DaemonError: biffd refused the connection or a request.
        """
        commands = available_commands()
        setup_readline(commands)
        link = await DaemonLink.open(command)
        try:
            status = await link.status()
            prompt = f"{status['user']}:{status['tty_name']} ▶ "
            console = PromptedConsole(prompt, read)
            session = cls(command=command, link=link, console=console)
            console.say(
                f"biff {pkg_version('punt-biff')} — {prompt.removesuffix(' ▶ ')}"
            )
            console.say(f"Commands: {', '.join(commands)}, talk, timestamps, exit")
            console.say()
            await session.collect_held_talk()
            console.start()
            try:
                await session.run(status)
            finally:
                await console.stop()
        finally:
            await link.close()

    async def collect_held_talk(self) -> None:
        """Show talk biffd held before this REPL attached."""
        await self._inbox.collect_held_talk()

    async def run(self, status: dict[str, JsonValue]) -> None:
        """Read and run lines until ``exit``, end of input, or a lost connection.

        *status* is the session's ``status`` data, the baseline arrivals are
        measured from.
        """
        self._inbox.baseline(status)
        wake = self._link.pump.wake
        while True:
            got = await self._console.next(wake)
            if self._link.pump.lost:
                lost = self._link.pump.lost
                self._console.say(f"{CLEAR_LINE}biffd connection lost: {lost}")
                return
            if got is Tick.IDLE:
                wake.clear()
                await self._guard.run(self._inbox.arrivals())
                continue
            if got is None:
                self._console.say()
                return
            if not await self._line(got):
                return
            self._console.release()

    async def _line(self, line: str) -> bool:
        """Run one typed line; return ``False`` when the REPL should end."""
        tokens = line.split(None, 2)
        if tokens and tokens[0].lower() == "talk":
            await self._guard.run(self._inbox.talk(tokens[1:]))
            return True
        if tokens and tokens[0].lower() == "timestamps":
            self._timestamps(tokens[1:])
            return True
        parsed = parse(line)
        if parsed is None:
            return False
        if isinstance(parsed, CommandResult):
            if parsed.text:
                self._console.say(parsed.text)
            return True
        await self._guard.run(self._command(parsed))
        return True

    async def _command(self, call: Call) -> None:
        """Run *call* in biffd, show its result, and take it as seen."""
        await self._run(call, lambda result: self._console.say(result.text))
        # The user's own command moved the state: measure arrivals from here, so
        # a wall just posted is not announced back to its author.
        self._inbox.baseline(await self._link.status())

    async def _run(self, call: Call, show: Callable[[CommandResult], None]) -> None:
        """Run *call* as this session, show its result, and confirm it.

        ``plan`` and ``tty`` keep the plan-gate marker and the stored session
        record in step, so they go through their own :class:`DaemonCommand` verbs.
        """
        if call.method == "plan":
            answer = await self._daemon.plan(str(call.params["message"]))
        elif call.method == "tty":
            answer = await self._daemon.tty(str(call.params["name"]))
        else:
            answer = await self._daemon.call(call.method, **call.params)
        await answer.deliver(show)

    def _timestamps(self, args: list[str]) -> None:
        """Handle the REPL-only ``timestamps on|off`` toggle."""
        if len(args) != 1 or args[0].lower() not in ("on", "off"):
            self._console.say("Usage: timestamps on|off")
            return
        on = args[0].lower() == "on"
        self._display.set_timestamps(on=on)
        self._console.say(f"Timestamps {'on' if on else 'off'}.")
