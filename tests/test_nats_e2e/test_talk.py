"""NATS E2E tests for talk — ephemeral real-time conversation over NATS.

Two MCP servers (kai and eric) backed by NatsRelay.  Talk is ephemeral
(BSD talk): frames ride NATS core pub/sub with no durable inbox.  The
receiving server holds the frame in its shared TalkState (fed by the
always-on subscription); the model surfaces it via ``talk_read``.  These
tests exercise the invite -> read -> accept -> message -> end round-trip.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

import nats as nats_lib
import pytest

from tests._state import session_key_of

if TYPE_CHECKING:
    from biff.wire.models import BiffConfig
    from tests._daemon_rig import DaemonCaller, DaemonRig

pytestmark = pytest.mark.nats_local


class TestTalkInitiation:
    """Starting a talk session sends an ephemeral invite."""

    async def test_talk_sends_invite(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """kai inviting eric returns an invite confirmation."""
        await eric.call("plan", message="available")
        result = await kai.call(
            "talk", to=f"@{session_key_of(eric.state)}", message="hey, review my PR?"
        )
        assert "Invite sent" in result
        assert "eric" in result

    @pytest.mark.usefixtures("eric")
    async def test_talk_offline_user(self, kai: DaemonCaller) -> None:
        """Talk to an offline user returns error."""
        result = await kai.call("talk", to="@nobody")
        assert "not online" in result

    async def test_bare_user_needs_session(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """A bare @user (no tty) is rejected — talk is session-scoped."""
        await eric.call("plan", message="available")
        result = await kai.call("talk", to="@eric")
        assert "specific session" in result

    async def test_self_talk_rejected(self, kai: DaemonCaller) -> None:
        """Talking to your own session is refused."""
        await kai.call("plan", message="available")
        result = await kai.call("talk", to=f"@{session_key_of(kai.state)}")
        assert "your own session" in result


class TestTalkReceive:
    """The invited agent surfaces the invite and messages via talk_read."""

    async def test_read_surfaces_invite(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """After kai invites eric, eric's talk_read shows who wants to talk."""
        await eric.call("plan", message="available")
        await kai.call(
            "talk", to=f"@{session_key_of(eric.state)}", message="are you there?"
        )
        await asyncio.sleep(0.3)  # let eric's subscription receive the frame

        result = await eric.call("talk_read")
        assert "kai" in result
        assert "wants to talk" in result

    @pytest.mark.usefixtures("kai")
    async def test_read_no_activity(self, eric: DaemonCaller) -> None:
        """talk_read with nothing held returns the idle sentinel."""
        await eric.call("plan", message="available")
        result = await eric.call("talk_read")
        assert "No pending talk activity" in result

    async def test_listen_wakes_on_invite(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """talk_listen wakes when an invite frame arrives."""
        await eric.call("plan", message="available")
        await kai.call("plan", message="available")

        listen_task = asyncio.create_task(eric.call("talk_listen", timeout=10))
        await asyncio.sleep(0.3)
        await kai.call(
            "talk", to=f"@{session_key_of(eric.state)}", message="urgent: deploy broken"
        )

        result = await asyncio.wait_for(listen_task, timeout=5.0)
        assert "kai" in result
        assert "wants to talk" in result

    @pytest.mark.usefixtures("kai")
    async def test_listen_timeout(self, eric: DaemonCaller) -> None:
        """talk_listen returns the idle sentinel when nothing arrives."""
        await eric.call("plan", message="available")
        result = await eric.call("talk_listen", timeout=1)
        assert "No pending talk activity" in result


class TestTalkEnd:
    """Ending a talk session."""

    async def test_end_after_invite(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """talk_end withdraws an outstanding invite (inviting phase)."""
        await eric.call("plan", message="available")
        await kai.call("talk", to=f"@{session_key_of(eric.state)}")
        result = await kai.call("talk_end")
        assert result == f"Invite to {session_key_of(eric.state)} withdrawn."

    async def test_end_no_session(self, kai: DaemonCaller) -> None:
        """talk_end with no active session returns error."""
        result = await kai.call("talk_end")
        assert "No active talk session" in result


class TestTalkConversation:
    """Full ephemeral talk conversation flow."""

    @pytest.mark.transcript
    async def test_full_talk_flow(self, kai: DaemonCaller, eric: DaemonCaller) -> None:
        """Complete conversation: invite, accept, exchange, end."""
        kai.transcript.title = "NATS E2E: talk conversation"
        kai.transcript.description = (
            "Ephemeral real-time conversation between two MCP servers via NATS."
        )

        await kai.call("plan", message="implementing talk")
        await eric.call("plan", message="reviewing PRs")

        # kai invites eric.
        result = await kai.call(
            "talk", to=f"@{session_key_of(eric.state)}", message="review PR #42?"
        )
        assert "Invite sent" in result

        # eric sees the invite and accepts by talking back.
        await asyncio.sleep(0.3)
        read = await eric.call("talk_read")
        assert "kai" in read
        result = await eric.call(
            "talk", to=f"@{session_key_of(kai.state)}", message="sure, looking now"
        )
        assert "accepted their invite" in result

        # kai sees the acceptance/opening message and replies.
        await asyncio.sleep(0.3)
        read = await kai.call("talk_read")
        assert "sure, looking now" in read
        result = await kai.call(
            "talk", to=f"@{session_key_of(eric.state)}", message="thanks!"
        )
        assert f"Sent to {session_key_of(eric.state)}" in result

        # eric sees the reply.
        await asyncio.sleep(0.3)
        read = await eric.call("talk_read")
        assert "thanks!" in read

        # kai ends the session.
        result = await kai.call("talk_end")
        assert "ended" in result


class TestTalkTtyNameResolution:
    """Talk resolves a friendly tty_name to the correct session (session-scoped)."""

    async def test_invite_reaches_named_session_only(
        self, rig: DaemonRig, kai: DaemonCaller, config: BiffConfig
    ) -> None:
        """An invite to @eric:dev-laptop reaches tty_a's TalkState, not tty_b's."""
        eric_cfg = config.model_copy(update={"user": "eric"})
        eric_a = await rig.client("eric", config=eric_cfg, session_id="eric-laptop")
        eric_b = await rig.client("eric", config=eric_cfg, session_id="eric-desktop")
        kai_r = kai

        await eric_a.call("plan", message="on laptop")
        await eric_b.call("plan", message="on desktop")

        result = await eric_a.call("tty", name="dev-laptop")
        assert "dev-laptop" in result

        result = await kai_r.call(
            "talk", to="@eric:dev-laptop", message="hey laptop session"
        )
        assert "Invite sent" in result
        assert "eric:dev-laptop" in result

        await asyncio.sleep(0.3)
        result_a = await eric_a.call("talk_read")
        assert "kai" in result_a

        result_b = await eric_b.call("talk_read")
        assert "No pending talk activity" in result_b


class TestTalkInviteFrame:
    """The invite frame carries session-scoped routing metadata."""

    async def test_invite_frame_carries_keys(
        self, nats_server: str, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """talk publishes an invite frame with from_key and to_key (DES-043)."""
        kai_r, eric_r = kai, eric
        nc = await nats_lib.connect(nats_server)  # pyright: ignore[reportUnknownMemberType]
        received: list[bytes] = []

        async def _capture(msg: object) -> None:
            received.append(msg.data)  # type: ignore[attr-defined]

        subject = f"biff.talk.notify.{session_key_of(eric.state)}"
        sub = await nc.subscribe(subject, cb=_capture)  # pyright: ignore[reportUnknownMemberType]

        try:
            await eric_r.call("plan", message="available")
            await kai_r.call(
                "talk", to=f"@{session_key_of(eric.state)}", message="hello"
            )
            await asyncio.sleep(0.3)

            assert len(received) >= 1
            frames = [json.loads(r) for r in received]
            invite = next(f for f in frames if f.get("type") == "invite")
            assert invite["from"] == "kai"
            # An invite carries no text: the opening line waits in the
            # sender's talk state and goes out as a message once the
            # partner accepts (docs/design/biffd.md).
            assert invite["body"] == ""
            assert all("hello" not in r.decode() for r in received)
            assert invite["from_key"] == session_key_of(kai.state)
            assert invite["to_key"] == session_key_of(eric.state)
        finally:
            await sub.unsubscribe()  # pyright: ignore[reportUnknownMemberType]
            await nc.close()
