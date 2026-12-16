"""Integration tests for talk tools on LocalRelay (error path).

Talk requires NATS. These tests verify the error messages are
returned cleanly when using the LocalRelay (filesystem) backend.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from biff.daemon.domain.relay_port import Relay
from biff.server.state import ServerState
from biff.testing import RecordingClient
from tests._state import session_key_of


class TestTalkRequiresNats:
    """Talk tools return clear errors on LocalRelay."""

    async def test_talk_requires_nats(self, recorder: RecordingClient) -> None:
        result = await recorder.call("talk", to="@eric", message="hello")
        assert "NATS relay" in result

    async def test_talk_listen_requires_nats(self, recorder: RecordingClient) -> None:
        result = await recorder.call("talk_listen", timeout=1)
        assert "NATS relay" in result

    async def test_talk_end_no_session(self, recorder: RecordingClient) -> None:
        result = await recorder.call("talk_end")
        assert "No active talk session" in result

    async def test_talk_read_requires_nats(self, recorder: RecordingClient) -> None:
        result = await recorder.call("talk_read")
        assert "NATS relay" in result


class TestTalkEndRefreshesActivity:
    """talk_end must count as activity, like every other track_activity tool.

    Ending a talk must reset the idle time shown in ``/who``/``/finger``:
    it is genuine user activity.
    """

    async def test_talk_end_advances_last_tool_at(
        self, recorder: RecordingClient, state: ServerState, relay: Relay
    ) -> None:
        await recorder.call("plan", message="baseline")  # real activity baseline
        session = await relay.get_session(session_key_of(state))
        assert session is not None
        backdated = datetime.now(UTC) - timedelta(minutes=10)
        await relay.update_session(
            session.model_copy(
                update={"last_active": backdated, "last_tool_at": backdated}
            )
        )

        # Asserting only ``> backdated`` would pass even if talk_end stamped
        # nothing, because the baseline call already moved ``last_tool_at``.
        # Capture ``before`` immediately before the call under test and require
        # ``last_tool_at`` to have advanced past THAT point.
        before = datetime.now(UTC)
        await recorder.call("talk_end")

        session = await relay.get_session(session_key_of(state))
        assert session is not None
        assert session.last_tool_at >= before
