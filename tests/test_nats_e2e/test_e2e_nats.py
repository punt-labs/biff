"""End-to-end tests with two MCP servers sharing a NATS relay.

Mirrors test_subprocess/test_e2e_subprocess.py but with NatsRelay as the
backend instead of LocalRelay. Exercises the full tool stack:
FastMCPTransport -> FastMCP -> tool -> NatsRelay -> NATS <- other server.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import nats
import pytest
from nats.js.errors import NotFoundError

from biff.models import Message
from biff.nats_relay import NatsRelay
from tests._state import session_key_of

if TYPE_CHECKING:
    from tests._daemon_relays import DaemonRelays
    from tests._daemon_rig import DaemonCaller

pytestmark = pytest.mark.nats_local

_TEST_REPO = "_test-nats-e2e"


class TestCrossUserVisibility:
    """User A's presence changes are visible to User B across NATS."""

    @pytest.mark.transcript
    async def test_plan_visible_via_who(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """kai sets a plan; eric sees it via /who."""
        kai.transcript.title = "NATS E2E: plan visible via /who"
        kai.transcript.description = "Two MCP servers share presence through NATS KV."

        await kai.call("plan", message="refactoring the auth layer")
        result = await eric.call("who")

        # /who renders a plan FLAG in the P column (second from the right,
        # after S and before HOST), not the plan text — the full text is
        # shown by /finger (see test_plan_visible_via_finger).  eric sees
        # kai present with the plan flag set.
        assert "kai" in result
        kai_row = next(line for line in result.splitlines() if "kai:" in line)
        assert kai_row.split()[-2] == "+", f"kai should show a plan flag: {kai_row!r}"

    @pytest.mark.transcript
    async def test_plan_visible_via_finger(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """kai sets a plan; eric checks via /finger."""
        kai.transcript.title = "NATS E2E: plan visible via /finger"
        kai.transcript.description = "Cross-server finger lookup over NATS KV."

        await kai.call("plan", message="debugging flaky test")
        result = await eric.call("finger", user="@kai")

        assert "Login: kai" in result
        assert "debugging flaky test" in result
        assert "Messages: on" in result

    @pytest.mark.transcript
    async def test_biff_off_visible_to_other(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """kai goes heads-down; eric sees 'messages off'."""
        kai.transcript.title = "NATS E2E: focus mode visible"
        kai.transcript.description = (
            "kai disables messages; eric sees the change across NATS."
        )

        await kai.call("plan", message="deep work on storage layer")
        await kai.call("mesg", enabled=False)
        result = await eric.call("finger", user="@kai")

        assert "Messages: off" in result
        assert "deep work on storage layer" in result


class TestMultiUserPresence:
    """Both NATS-backed servers active simultaneously."""

    @pytest.mark.transcript
    async def test_both_visible_in_who(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """Both users set plans; /who shows both."""
        kai.transcript.title = "NATS E2E: both visible in /who"
        kai.transcript.description = (
            "Two MCP servers set plans and verify mutual visibility over NATS."
        )

        await kai.call("plan", message="refactoring auth")
        await eric.call("plan", message="reviewing PRs")

        kai_sees = await kai.call("who")
        eric_sees = await eric.call("who")

        # Both users are present and both rows carry the plan FLAG (P
        # column, second from the right).  /who shows the flag, not the
        # plan text — the text is via /finger.
        for result in (kai_sees, eric_sees):
            assert "kai" in result
            assert "eric" in result
            for name in ("kai:", "eric:"):
                row = next(line for line in result.splitlines() if name in line)
                assert row.split()[-2] == "+", f"{name} needs a plan flag: {row!r}"

    @pytest.mark.transcript
    async def test_finger_each_other(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """Each user can /finger the other across NATS."""
        kai.transcript.title = "NATS E2E: finger each other"
        kai.transcript.description = (
            "Two MCP servers check each other's status via NATS."
        )

        await kai.call("plan", message="writing tests")
        await eric.call("plan", message="reviewing kai's PR")

        kai_checks = await kai.call("finger", user="@eric")
        eric_checks = await eric.call("finger", user="@kai")

        assert "reviewing kai's PR" in kai_checks
        assert "writing tests" in eric_checks


class TestPresenceLifecycle:
    """Full lifecycle over NATS: join, work, go dark, come back."""

    @pytest.mark.transcript
    async def test_full_presence_lifecycle(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """A full day of two teammates coordinating via NATS presence."""
        kai.transcript.title = "NATS E2E: presence lifecycle"
        kai.transcript.description = (
            "Full lifecycle over two MCP servers sharing NATS relay."
        )

        # Morning: both come online
        await kai.call("plan", message="starting on auth refactor")
        await eric.call("plan", message="triaging bug reports")

        # eric checks who's around
        who_result = await eric.call("who")
        assert "kai" in who_result
        assert "eric" in who_result

        # kai goes heads-down
        await kai.call("mesg", enabled=False)
        finger_result = await eric.call("finger", user="@kai")
        assert "Messages: off" in finger_result

        # kai finishes deep work, comes back
        await kai.call("mesg", enabled=True)
        await kai.call("plan", message="auth refactor done, reviewing PRs")

        # eric checks kai's new status
        finger_result = await eric.call("finger", user="@kai")
        assert "Messages: on" in finger_result
        assert "auth refactor done" in finger_result


class TestCrossRelayMessaging:
    """Message delivery across two MCP servers via NATS JetStream."""

    @pytest.mark.transcript
    async def test_send_and_check(self, kai: DaemonCaller, eric: DaemonCaller) -> None:
        """kai sends a message; eric receives it across NATS."""
        kai.transcript.title = "NATS E2E: send and check messages"
        kai.transcript.description = (
            "Cross-server messaging via NATS JetStream POP semantics."
        )

        result = await kai.call("write", to="@eric", message="PR is ready")
        assert "eric" in result

        result = await eric.call("read_messages")
        assert "kai" in result
        assert "PR is ready" in result

    @pytest.mark.transcript
    async def test_bidirectional_messaging(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """Both users exchange messages across NATS."""
        kai.transcript.title = "NATS E2E: bidirectional messaging"
        kai.transcript.description = (
            "Two MCP servers exchange messages through NATS JetStream."
        )

        await kai.call("write", to="eric", message="review my PR?")
        await eric.call("write", to="kai", message="sure, on it")

        kai_inbox = await kai.call("read_messages")
        eric_inbox = await eric.call("read_messages")

        assert "sure, on it" in kai_inbox
        assert "review my PR?" in eric_inbox

    @pytest.mark.transcript
    async def test_write_reaches_a_recipient_whose_messages_are_off(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """mesg off silences notifications; the mail still lands in the inbox."""
        kai.transcript.title = "NATS E2E: write reaches a recipient with mesg off"
        kai.transcript.description = (
            "A recipient with messages off still finds the write in the inbox."
        )

        await eric.call("mesg", enabled=False)
        await kai.call("write", to="@eric", message="urgent message")

        result = await eric.call("read_messages")
        assert "urgent message" in result

    @pytest.mark.transcript
    async def test_messages_consumed_on_read(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """Messages are consumed (POP semantics) — second read is empty."""
        kai.transcript.title = "NATS E2E: POP message semantics"
        kai.transcript.description = (
            "Messages are deleted on read — NATS WORK_QUEUE retention."
        )

        await kai.call("write", to="eric", message="auth module ready")

        # First read consumes the message
        result = await eric.call("read_messages")
        assert "auth module ready" in result

        # Second read is empty
        result = await eric.call("read_messages")
        assert "No new messages" in result


class TestTtyNameAutoAssign:
    """Registration auto-assigns tty_name to KV — verifiable via /who."""

    async def test_who_shows_friendly_name_not_hex(
        self, kai: DaemonCaller, eric: DaemonCaller
    ) -> None:
        """Lifespan auto-assigns ttyN; /who shows it instead of hex."""
        result = await kai.call("who")
        assert "kai:tty1" in result, f"Expected 'kai:tty1' in /who: {result}"
        assert "eric:tty1" in result, f"Expected 'eric:tty1' in /who: {result}"
        for routing_id in (kai.state.tty, eric.state.tty):
            assert routing_id[:8] not in result, (
                f"Hex ID {routing_id!r} should not appear in /who: {result}"
            )

    async def test_tty_name_survives_disconnect_reconnect(
        self, kai: DaemonCaller, daemon_relays: DaemonRelays
    ) -> None:
        """tty_name persists when biffd's relay drops its client and redials.

        Closing the live NATS client and dialling a fresh one is the nap cycle
        biffd's relay goes through (a forced reconnect); the relay is the one
        every tool call goes through.
        """
        relay = daemon_relays.nats(_TEST_REPO)
        session = await relay.get_session(session_key_of(kai.state))
        assert session is not None
        assert session.tty_name != "", f"Pre-disconnect: {session}"

        await daemon_relays.replace_client(_TEST_REPO)

        result = await kai.call("plan", message="back from nap")
        assert "back from nap" in result

        session = await relay.get_session(session_key_of(kai.state))
        assert session is not None
        assert session.tty_name != "", (
            f"Post-reconnect: tty_name lost! Session: {session}"
        )

    async def test_tty_name_survives_heartbeat(
        self, kai: DaemonCaller, daemon_relays: DaemonRelays
    ) -> None:
        """tty_name persists after heartbeat updates last_active."""
        relay = daemon_relays.nats(_TEST_REPO)
        await kai.call("plan", message="testing")

        # Simulate heartbeat
        await relay.heartbeat(session_key_of(kai.state))

        session = await relay.get_session(session_key_of(kai.state))
        assert session is not None
        assert session.tty_name != "", (
            f"Post-heartbeat: tty_name lost! Session: {session}"
        )

    async def test_tty_name_survives_disconnect_then_heartbeat(
        self, kai: DaemonCaller, daemon_relays: DaemonRelays
    ) -> None:
        """tty_name persists after the client is replaced and a heartbeat follows."""
        relay = daemon_relays.nats(_TEST_REPO)
        await kai.call("plan", message="testing")

        await daemon_relays.replace_client(_TEST_REPO)

        # POP cycle: the heartbeat is the first write on the fresh client
        await relay.heartbeat(session_key_of(kai.state))

        session = await relay.get_session(session_key_of(kai.state))
        assert session is not None
        assert session.tty_name != "", f"Post-POP: tty_name lost! Session: {session}"

    async def test_kv_session_has_tty_name(
        self, kai: DaemonCaller, daemon_relays: DaemonRelays
    ) -> None:
        """Direct KV read confirms tty_name is persisted."""

        relay = daemon_relays.nats(_TEST_REPO)
        # Call any tool to ensure session is active
        await kai.call("plan", message="testing")

        # Read session directly from KV via biffd's relay
        session = await relay.get_session(session_key_of(kai.state))
        assert session is not None, "Session not found in KV"
        assert session.tty_name != "", f"tty_name is empty in KV! Session: {session}"
        assert session.tty_name.startswith("tty"), (
            f"tty_name should be auto-assigned ttyN, got: {session.tty_name!r}"
        )


class TestConsumerCleanup:
    """Durable consumers are deleted when sessions exit."""

    async def test_delete_session_removes_consumer(self, nats_server: str) -> None:
        """delete_session() deletes the per-session inbox consumer."""
        repo = "_test-consumer-cleanup"
        relay = NatsRelay(url=nats_server, repo_name=repo)
        session_key = "kai:tty1"
        consumer_name = relay._durable_name(session_key)

        try:
            # Deliver a message so the stream has data, then create
            # the durable consumer via pull_subscribe (not fetch(),
            # which deletes the consumer in its finally block).
            msg = Message(from_user="eric", to_user=session_key, body="hello")
            await relay.deliver(msg)

            js_relay, _ = await relay._ensure_connected()
            subject = relay._subject_for_key(session_key)
            sub = await js_relay.pull_subscribe(
                subject, durable=consumer_name, stream=relay._stores.inbox_stream
            )
            await sub.unsubscribe()

            # Verify consumer exists on the shared stream.
            nc = await nats.connect(nats_server)  # pyright: ignore[reportUnknownMemberType]
            js = nc.jetstream()  # pyright: ignore[reportUnknownMemberType]
            info = await js.consumer_info(relay._stores.inbox_stream, consumer_name)
            assert info.name == consumer_name

            # delete_session should remove both the KV entry and the consumer.
            await relay.delete_session(session_key)

            with pytest.raises(NotFoundError):
                await js.consumer_info(relay._stores.inbox_stream, consumer_name)

            await nc.close()
        finally:
            await relay.purge_data()
            await relay.close()
