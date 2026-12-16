"""Turns a refusal or a lost connection into a message in the REPL."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from biff.cli.daemon import DaemonCommand
from biff.client.errors import ConnectionLostError
from biff.commands.safe_lines import SafeLines
from biff.wire._formatting import terminal_safe

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from biff.commands.cli_console import Console

__all__ = ["ReplGuard"]


@final
class ReplGuard:
    """Runs REPL work so that its failures are shown, not raised."""

    __slots__ = ("_console",)

    _console: Console

    def __new__(cls, console: Console) -> Self:
        """Show the failures of guarded work on *console*."""
        self = super().__new__(cls)
        self._console = console
        return self

    async def run(self, work: Awaitable[None]) -> None:
        """Run *work*; a refusal or an absent biffd is a message, not the end."""
        try:
            await work
        except ConnectionLostError as exc:
            self._console.complain(terminal_safe(f"biffd connection lost: {exc}"))
        except DaemonCommand.FAILURES as exc:
            self._console.complain(str(SafeLines(f"Error: {exc}")))
