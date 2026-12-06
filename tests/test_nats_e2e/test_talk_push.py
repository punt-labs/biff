"""NATS E2E tests for talk push notifications (ephemeral model).

Exercises the always-on chain biffd holds for a session:
  talk subscription → the session's TalkState → arrivals snapshot →
  the MCP server's talk description → tool_list_changed → talk_read

kai's MCP server is fed by biffd's arrivals subscription, as ``biff mcp`` is.  An
external NATS client publishes talk frames on kai's session subject to simulate the
CLI → MCP push path.  Tests verify that an unsolicited frame is held for kai, the
talk tool description updates to prompt ``talk_read``, ``tool_list_changed`` fires,
``talk_read`` returns the content, a frame from kai's own session is dropped, and the
subscription survives biffd's relay dialling a new client.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import nats as nats_lib
import pytest
from mcp.types import TextContent

from biff.testing import NotificationTracker

if TYPE_CHECKING:
    from fastmcp import Client

    from biff.models import BiffConfig
    from tests._daemon_relays import DaemonRelays
    from tests._daemon_rig import DaemonCaller, DaemonRig

pytestmark = pytest.mark.nats_local

# Long enough for biffd's talk feed to subscribe once the session attaches.
_SUBSCRIBED = 3.0


async def _publish_talk_frame(
    nc: Any,
    *,
    ntype: str = "message",
    from_user: str,
    body: str,
    from_key: str,
    to_key: str,
) -> None:
    """Publish a talk frame on the recipient's identity core subject."""
    subject = f"biff.talk.notify.{to_key}"
    payload = json.dumps(
        {
            "type": ntype,
            "from": from_user,
            "body": body,
            "from_key": from_key,
            "to_key": to_key,
        }
    )
    await nc.publish(subject, payload.encode())  # pyright: ignore[reportUnknownMemberType]
    await nc.flush()  # pyright: ignore[reportUnknownMemberType]


async def _wait_for_talk_description(
    client: Client[Any], pattern: str, *, timeout: float = 6.0
) -> str:
    """Poll ``list_tools()`` until the talk description contains *pattern*."""
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        tools = await client.list_tools()
        for tool in tools:
            if tool.name == "talk" and pattern in (tool.description or ""):
                return tool.description or ""
        await asyncio.sleep(0.2)
    msg = f"Talk description never contained {pattern!r} within {timeout}s"
    raise TimeoutError(msg)


async def _get_talk_description(client: Client[Any]) -> str:
    """Return the current talk tool description."""
    tools = await client.list_tools()
    for tool in tools:
        if tool.name == "talk":
            return tool.description or ""
    msg = "talk tool not found"
    raise AssertionError(msg)


async def _talk_read(client: Client[Any]) -> str:
    """Call talk_read and return its text output."""
    result = await client.call_tool("talk_read", {})
    return "\n".join(b.text for b in result.content if isinstance(b, TextContent))


class TestTalkPushNotification:
    """An external NATS talk frame updates held state and prompts talk_read."""

    async def _attach(
        self,
        rig: DaemonRig,
        config: BiffConfig,
        tracker: NotificationTracker | None = None,
    ) -> DaemonCaller:
        """Attach kai, fed by biffd, and eric, and let biffd's talk feed subscribe."""
        kai = await rig.attach(config, feed=True, tracker=tracker)
        eric = await rig.attach(config.model_copy(update={"user": "eric"}))
        await eric.call("plan", message="available")
        await kai.call("plan", message="working")
        await asyncio.sleep(_SUBSCRIBED)
        return kai

    async def test_frame_updates_talk_description(
        self, push_rig: DaemonRig, config: BiffConfig, nats_server: str
    ) -> None:
        """An external message frame flips the description to prompt talk_read."""
        kai = await self._attach(push_rig, config)

        nc = await nats_lib.connect(nats_server)  # pyright: ignore[reportUnknownMemberType]
        try:
            await _publish_talk_frame(
                nc,
                from_user="eric",
                body="PR looks good",
                from_key="eric:eeee0002",
                to_key=kai.state.session_key,
            )
            desc = await _wait_for_talk_description(kai.client, "[TALK]")
            assert "new message" in desc
            # The body is surfaced by talk_read, not the description.
            read = await _talk_read(kai.client)
            assert "PR looks good" in read
        finally:
            await nc.close()

    async def test_frame_fires_tool_list_changed(
        self, push_rig: DaemonRig, config: BiffConfig, nats_server: str
    ) -> None:
        """An external frame makes kai's server send tool_list_changed."""
        tracker = NotificationTracker()
        kai = await self._attach(push_rig, config, tracker)

        before = tracker.tool_list_changed_count
        nc = await nats_lib.connect(nats_server)  # pyright: ignore[reportUnknownMemberType]
        try:
            await _publish_talk_frame(
                nc,
                from_user="eric",
                body="notification test",
                from_key="eric:eeee0002",
                to_key=kai.state.session_key,
            )
            await _wait_for_talk_description(kai.client, "[TALK]")
            # The notification is delivered asynchronously — poll for it.
            deadline = asyncio.get_event_loop().time() + 3.0
            while (
                tracker.tool_list_changed_count <= before
                and asyncio.get_event_loop().time() < deadline
            ):
                await kai.client.list_tools()
                await asyncio.sleep(0.2)
            assert tracker.tool_list_changed_count > before
        finally:
            await nc.close()

    async def test_read_returns_all_rapid_messages(
        self, push_rig: DaemonRig, config: BiffConfig, nats_server: str
    ) -> None:
        """Rapid messages are all held and surfaced by a single talk_read."""
        kai = await self._attach(push_rig, config)

        nc = await nats_lib.connect(nats_server)  # pyright: ignore[reportUnknownMemberType]
        try:
            for i in range(3):
                await _publish_talk_frame(
                    nc,
                    from_user="eric",
                    body=f"rapid message {i}",
                    from_key="eric:eeee0002",
                    to_key=kai.state.session_key,
                )
            await _wait_for_talk_description(kai.client, "[TALK]")
            read = await _talk_read(kai.client)
            assert "rapid message 0" in read
            assert "rapid message 2" in read
        finally:
            await nc.close()

    async def test_self_echo_rejected(
        self, push_rig: DaemonRig, config: BiffConfig, nats_server: str
    ) -> None:
        """A frame from kai's own session key is not held (talk.tex ReceiveSelfEcho)."""
        kai = await self._attach(push_rig, config)

        desc_before = await _get_talk_description(kai.client)
        nc = await nats_lib.connect(nats_server)  # pyright: ignore[reportUnknownMemberType]
        try:
            await _publish_talk_frame(
                nc,
                from_user="eric",
                body="should be ignored",
                from_key=kai.state.session_key,
                to_key=kai.state.session_key,
            )
            await asyncio.sleep(1.0)
            desc_after = await _get_talk_description(kai.client)
            assert desc_before == desc_after
            # Nothing was held: the read that drains biffd's talk state is empty.
            assert "should be ignored" not in await _talk_read(kai.client)
        finally:
            await nc.close()

    async def test_other_session_accepted(
        self, push_rig: DaemonRig, config: BiffConfig, nats_server: str
    ) -> None:
        """A frame from another session is held, attributed by its bare identity.

        The ``@`` is an input-only address prefix (``talk @eric:tty2``); presence
        and inbox render the sender without it, so the held line names ``eric``
        and ``eric:tty2``, never ``@eric``.
        """
        kai = await self._attach(push_rig, config)

        nc = await nats_lib.connect(nats_server)  # pyright: ignore[reportUnknownMemberType]
        try:
            await _publish_talk_frame(
                nc,
                from_user="eric",
                body="hello from eric",
                from_key="eric:tty2",
                to_key=kai.state.session_key,
            )
            await _wait_for_talk_description(kai.client, "[TALK]")
            read = await _talk_read(kai.client)
            assert "hello from eric" in read
            assert "eric" in read
            assert "@eric" not in read
        finally:
            await nc.close()

    async def test_resubscribes_after_client_replacement(
        self,
        push_rig: DaemonRig,
        config: BiffConfig,
        nats_server: str,
        daemon_relays: DaemonRelays,
    ) -> None:
        """A forced client replacement re-establishes biffd's orphaned talk SUB.

        Closing biffd's NATS client and redialing is the proactive
        force-reconnect signature: the always-on talk SUB is orphaned on the
        closed client, and the fresh client carries none.  biffd's talk feed must
        detect the generation bump and re-subscribe, or an unsolicited invite is
        silently lost — the destructive orphaned-SUB x silent-drop interaction.
        Since the old client is closed, a frame can only reach kai's talk state
        through a SUB re-established on the new client (``nats-relay.tex``
        ``talkSubGen``).
        """
        kai = await self._attach(push_rig, config)

        relay = daemon_relays.nats(config.repo_name)
        bound_generation = relay.connection_generation

        # Force the client replacement: close the live client, then redial.
        # The next dial bumps the generation past the SUB's binding.
        nc1 = await relay.get_nc()
        await nc1.close()
        await relay.get_nc()  # dial the fresh client (nc#2)
        assert relay.connection_generation > bound_generation

        nc = await nats_lib.connect(nats_server)  # pyright: ignore[reportUnknownMemberType]
        try:
            # The feed re-subscribes on its next check after the generation
            # bump; retry the publish until the fresh SUB catches a frame. A
            # frame published before the re-subscribe lands is dropped (core
            # NATS has no listener), so a single publish would race the check.
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 12.0
            desc = ""
            while loop.time() < deadline:
                await _publish_talk_frame(
                    nc,
                    from_user="eric",
                    body="after reconnect",
                    from_key="eric:eeee0002",
                    to_key=kai.state.session_key,
                )
                await asyncio.sleep(1.0)
                desc = await _get_talk_description(kai.client)
                if "[TALK]" in desc:
                    break
            assert "[TALK]" in desc
            assert "new message" in desc
            read = await _talk_read(kai.client)
            assert "after reconnect" in read
        finally:
            await nc.close()
