"""ReplGuard: a failure of REPL work is a message, not the end of the REPL."""

from __future__ import annotations

from unittest.mock import MagicMock

from biff.cli.repl_guard import ReplGuard
from biff.client.errors import ConnectionLostError


async def test_work_that_succeeds_complains_of_nothing() -> None:
    console = MagicMock()

    async def fine() -> None:
        return None

    await ReplGuard(console).run(fine())
    console.complain.assert_not_called()


async def test_a_lost_connection_is_reported_not_raised() -> None:
    console = MagicMock()

    async def lost() -> None:
        raise ConnectionLostError("pipe closed")

    await ReplGuard(console).run(lost())
    [(message,), _] = console.complain.call_args
    assert message == "biffd connection lost: pipe closed"
