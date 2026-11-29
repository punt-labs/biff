"""The in-process ``read_messages`` retry, which biffd's read does not have.

The in-process tool retries a failing fetch once and says "Could not check" when
the retry fails; biffd's read gives the caller a ``ToolError`` for a read that
times out and loses no mail (tests/test_daemon/test_mail_integrity.py).  These
cases test the in-process closure and go with it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastmcp.tools.function_tool import FunctionTool

from biff.models import Message
from biff.server.app import create_server

if TYPE_CHECKING:
    from biff.server.state import ServerState

_KAI_TTY = "tty1"


async def _get_tool_fn(state: ServerState, tool_name: str):
    """Get the callable for a registered tool by name."""
    tool = await create_server(state).get_tool(tool_name)
    assert isinstance(tool, FunctionTool)
    return tool.fn


class TestCheckMessagesTool:
    async def test_recovers_on_retry_after_one_failure(
        self, state: ServerState
    ) -> None:
        """A single transient fetch failure is recovered by the
        code-level retry-once, matching the observed recovery pattern —
        every session-reported occurrence cleared on the very next attempt.
        """
        real_fetch = state.relay.fetch
        calls = {"n": 0}

        async def _flaky_fetch(*args: object, **kwargs: object) -> list[Message]:
            calls["n"] += 1
            if calls["n"] == 1:
                msg = "nats: timeout"
                raise TimeoutError(msg)
            return await real_fetch(*args, **kwargs)  # type: ignore[arg-type]

        state.relay.fetch = _flaky_fetch  # type: ignore[method-assign]
        fn = await _get_tool_fn(state, "read_messages")
        result = await fn()
        assert "Could not check" not in result
        # >= 2: retry happened. The exact total also includes
        # refresh_read_messages's own get_unread_summary()->fetch() call
        # after a successful retry, which is unrelated to the retry logic
        # under test.
        assert calls["n"] >= 2

    async def test_reports_failure_distinctly_after_two_failures(
        self, state: ServerState
    ) -> None:
        """A persistent transport failure must not render as, or
        be silently treated as, a confirmed-empty inbox. The tool itself
        (not just the /biff:read prompt) must return a distinguishable
        result rather than raising, so a caller cannot swallow an
        unhandled exception into silence.
        """

        async def _always_fails(*_args: object, **_kwargs: object) -> list[Message]:
            msg = "nats: timeout"
            raise TimeoutError(msg)

        state.relay.fetch = _always_fails  # type: ignore[method-assign]
        fn = await _get_tool_fn(state, "read_messages")
        result = await fn()
        assert "No new messages" not in result
        assert "Could not check" in result
        assert "not confirmed empty" in result.lower()

    async def test_successful_inbox_never_refetched_or_lost_on_sibling_failure(
        self, state: ServerState
    ) -> None:
        """Keep successful inbox results when the sibling inbox needs a retry.

        A successful fetch destructively acknowledges its messages, so retrying
        that inbox would discard the first result and silently lose messages.
        """
        from biff.server.tools.messaging import _fetch_unread_with_retry

        real_fetch = state.relay.fetch
        fetch_calls = {"n": 0}

        async def _fetch_once_then_empty(
            *args: object, **kwargs: object
        ) -> list[Message]:
            fetch_calls["n"] += 1
            if fetch_calls["n"] > 1:
                return []  # simulates WORK_QUEUE: nothing left after the ack
            return await real_fetch(*args, **kwargs)  # type: ignore[arg-type]

        async def _user_inbox_always_fails(
            *_args: object, **_kwargs: object
        ) -> list[Message]:
            msg = "nats: timeout"
            raise TimeoutError(msg)

        await state.relay.deliver(
            Message(from_user="kai", to_user=f"kai:{_KAI_TTY}", body="tty message")
        )
        state.relay.fetch = _fetch_once_then_empty  # type: ignore[method-assign]
        state.relay.fetch_user_inbox = _user_inbox_always_fails  # type: ignore[method-assign]

        (tty_unread, user_unread), warning = await _fetch_unread_with_retry(state)

        assert fetch_calls["n"] == 1, "the succeeded fetch must never be retried"
        assert [m.body for m in tty_unread] == ["tty message"], (
            "the already-fetched message must not be lost"
        )
        assert user_unread == []
        assert warning is not None
        assert "your broadcast inbox" in warning
