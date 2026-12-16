"""ReplInbox: what the REPL shows of mail, walls and talk as they arrive."""

from __future__ import annotations

from unittest.mock import MagicMock

from biff.cli.repl_inbox import CLEAR_LINE, ReplInbox
from biff.commands.repl_display import ReplDisplay


def _inbox(console: MagicMock) -> ReplInbox:
    console.prompt = "kai:tty1 ▶ "
    return ReplInbox(MagicMock(), console, ReplDisplay())


async def test_talk_without_a_target_says_how_to_use_it() -> None:
    console = MagicMock()
    await _inbox(console).talk([])
    console.say.assert_called_once_with("Usage: talk user:ttyN [message]")


def test_a_baseline_with_no_wall_and_no_count_starts_at_zero() -> None:
    inbox = _inbox(MagicMock())
    inbox.baseline({})
    assert inbox._unread == 0  # pyright: ignore[reportPrivateUsage]
    assert inbox._wall is None  # pyright: ignore[reportPrivateUsage]


def test_the_clear_line_returns_to_the_line_start_and_erases() -> None:
    assert CLEAR_LINE == "\r\033[K"
