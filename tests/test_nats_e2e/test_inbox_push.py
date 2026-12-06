"""Mail a peer delivers reaches an MCP server through biffd's push, against real NATS.

A bare relay delivers the way any peer does, with its wake poke.  kai's MCP server
is fed by biffd's arrivals subscription, as ``biff mcp`` is, and biffd's own poll in
``push_rig`` is far slower than any bound here, so a description that changes in time
was changed by the push: biffd's push feed woke its read of kai's session.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import TYPE_CHECKING, Any

import nats as nats_lib
import pytest

from biff.models import Message
from biff.testing import NotificationTracker

if TYPE_CHECKING:
    from fastmcp import Client

    from biff.models import BiffConfig
    from biff.nats_relay import NatsRelay
    from tests._daemon_relays import DaemonRelays
    from tests._daemon_rig import DaemonRig

pytestmark = pytest.mark.nats_local

# Long enough for biffd's push feed to subscribe once the session attaches.
_SUBSCRIBED = 3.0


async def _wait_for_read_messages_description(
    client: Client[Any], pattern: str, *, timeout: float = 6.0
) -> str:
    """Poll ``list_tools()`` until the read_messages description contains *pattern*."""
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        tools = await client.list_tools()
        for tool in tools:
            if tool.name == "read_messages" and pattern in (tool.description or ""):
                return tool.description or ""
        await asyncio.sleep(0.2)
    msg = f"read_messages description never contained {pattern!r} within {timeout}s"
    raise TimeoutError(msg)


async def _publish_broadcast_without_poke(
    nats_server: str, *, repo: str, to_user: str, from_user: str, body: str
) -> None:
    """Publish directly to the durable inbox without a notification poke.

    Use this to isolate push-driven detection from an explicit read.
    """
    nc = await nats_lib.connect(nats_server)  # pyright: ignore[reportUnknownMemberType]
    try:
        js = nc.jetstream()  # pyright: ignore[reportUnknownMemberType]
        msg = Message(from_user=from_user, to_user=to_user, body=body)
        subject = f"biff.{repo}.inbox.{to_user}"
        await js.publish(  # pyright: ignore[reportUnknownMemberType]
            subject,
            msg.model_dump_json().encode(),
            headers={"Nats-Msg-Id": str(uuid.uuid4())},
        )
    finally:
        await nc.close()  # pyright: ignore[reportUnknownMemberType]


class TestBroadcastPushNotification:
    """A broadcast deliver() pokes biffd into an immediate read of the session."""

    async def test_broadcast_deliver_wakes_and_refreshes_description(
        self, push_rig: DaemonRig, config: BiffConfig, sender: NatsRelay
    ) -> None:
        """deliver()'s broadcast poke refreshes kai's description and list."""
        tracker = NotificationTracker()
        kai = await push_rig.attach(config, feed=True, tracker=tracker)
        await asyncio.sleep(_SUBSCRIBED)

        before = tracker.tool_list_changed_count
        await sender.deliver(
            Message(from_user="eric", to_user="kai", body="standup notes")
        )

        desc = await _wait_for_read_messages_description(
            kai.client, "1 unread", timeout=6.0
        )
        assert "1 unread" in desc

        deadline = asyncio.get_event_loop().time() + 3.0
        while (
            tracker.tool_list_changed_count <= before
            and asyncio.get_event_loop().time() < deadline
        ):
            await kai.client.list_tools()
            await asyncio.sleep(0.2)
        assert tracker.tool_list_changed_count > before

    async def test_resubscribes_after_client_replacement(
        self,
        push_rig: DaemonRig,
        config: BiffConfig,
        sender: NatsRelay,
        daemon_relays: DaemonRelays,
    ) -> None:
        """A forced client replacement re-establishes biffd's orphaned inbox SUB.

        Closing biffd's NATS client and redialing is the proactive
        force-reconnect signature: the inbox-notify SUB is orphaned on the closed
        client (``nats-relay.tex`` ``subGen``), and biffd's push feed must
        subscribe again on the fresh one, or a broadcast waits for biffd's poll.
        """
        kai = await push_rig.attach(config, feed=True)
        await asyncio.sleep(_SUBSCRIBED)

        relay = daemon_relays.nats(config.repo_name)
        bound_generation = relay.connection_generation

        nc1 = await relay.get_nc()
        await nc1.close()
        await relay.get_nc()  # dial the fresh client
        assert relay.connection_generation > bound_generation

        # The feed re-subscribes on its next check after the generation bump;
        # retry the broadcast until the fresh SUB catches the poke.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 12.0
        desc = ""
        while loop.time() < deadline:
            await sender.deliver(
                Message(from_user="eric", to_user="kai", body="after reconnect")
            )
            await asyncio.sleep(1.0)
            tools = await kai.client.list_tools()
            for tool in tools:
                if tool.name == "read_messages":
                    desc = tool.description or ""
            if "unread" in desc:
                break
        assert "unread" in desc


class TestPokeSubjectDoesNotCollideWithInboxStream:
    """The poke subject must never match the durable inbox stream's filter.

    Round-1 evaluation (djb) found the original subject shape,
    ``{stream_prefix}.{repo}.inbox.notify.{user}``, matched the inbox
    stream's wildcard filter ``{stream_prefix}.*.inbox.>`` (``_provision``,
    ``nats_relay.py``): JetStream silently captured every poke into the
    shared WORK_QUEUE stream, with no consumer ever reading it and no
    ``max_age``/``max_msgs`` bound reclaiming it — proven live with a bare
    ``nc.publish()`` moving ``stream_info().state.messages`` 0 -> 1. This
    test makes that probe permanent against the fixed subject shape
    (``{stream_prefix}.{repo}.notify.{user}``, ``inbox`` replaced by
    ``notify``): the *unfiltered* message count on the inbox stream must be
    unchanged by a poke publish.
    """

    async def test_poke_publish_does_not_land_in_the_inbox_stream(
        self, sender: NatsRelay
    ) -> None:
        js, _ = await sender._ensure_connected()

        before = await js.stream_info(sender._stream_name)
        before_count = before.state.messages

        await sender._publish_inbox_notification(sender._repo_name, "kai")
        # A captured message needs a moment to land in the stream's state —
        # stream_info() checked immediately after publish() returns can still
        # report the pre-publish count even when the subject collides (the
        # collision was reproduced directly against a live server: checking
        # too early made the bug invisible here too). Poll briefly rather
        # than assume a fixed settle time.
        deadline = asyncio.get_event_loop().time() + 3.0
        after_count = before_count
        while asyncio.get_event_loop().time() < deadline:
            after = await js.stream_info(sender._stream_name)
            after_count = after.state.messages
            if after_count != before_count:
                break
            await asyncio.sleep(0.2)

        assert after_count == before_count


class TestUnpushedBroadcast:
    """A JetStream-only broadcast (no poke) waits for an explicit read.

    biffd's own poll in ``push_rig`` is a minute away, so within the wait here
    nothing but a push could change the description, and there is none.
    """

    async def test_unpushed_broadcast_waits_for_an_explicit_read(
        self, push_rig: DaemonRig, config: BiffConfig, nats_server: str
    ) -> None:
        kai = await push_rig.attach(config, feed=True)
        await asyncio.sleep(1.0)  # let biffd's first read of the session pass

        await _publish_broadcast_without_poke(
            nats_server,
            repo=config.repo_name,
            to_user="kai",
            from_user="eric",
            body="no poke here",
        )

        await asyncio.sleep(3.0)
        tools = await kai.client.list_tools()
        desc = next(t.description or "" for t in tools if t.name == "read_messages")
        assert "unread" not in desc

        result = await kai.call("read_messages")
        assert "no poke here" in result


class TestTargetedPushNotification:
    """A targeted (``user:tty``) message's wake poke wakes biffd's read too.

    The message rides the talk-notify subject (``_publish_talk_notification``),
    not an inbox-notify publish — proving biffd's push feed classifies a frame
    without a talk type as a wake poke for mail addressed to the session.
    """

    async def test_targeted_write_wakes_and_refreshes_description(
        self, push_rig: DaemonRig, config: BiffConfig, sender: NatsRelay
    ) -> None:
        kai = await push_rig.attach(config, feed=True)
        await asyncio.sleep(_SUBSCRIBED)

        await sender.deliver(
            Message(
                from_user="eric",
                to_user=kai.state.session_key,  # targeted — user:tty
                body="direct ping",
            ),
            sender_key="eric:eeee0002",
        )

        desc = await _wait_for_read_messages_description(
            kai.client, "1 unread", timeout=6.0
        )
        assert "1 unread" in desc


class TestPollerAtDisabledInterval:
    """Push detection runs when the user's polling is off.

    The user's ``poll_interval`` is their own cadence of explicit checks; biffd's
    push feed serves the session whatever it is.
    """

    async def test_disabled_interval_still_detects_a_broadcast_poke(
        self, push_rig: DaemonRig, config: BiffConfig, sender: NatsRelay
    ) -> None:
        off = config.model_copy(update={"poll_interval": 0})
        kai = await push_rig.attach(off, feed=True)
        await asyncio.sleep(1.0)  # let biffd's push feed subscribe

        await sender.deliver(
            Message(from_user="eric", to_user="kai", body="pushed despite n")
        )

        desc = await _wait_for_read_messages_description(
            kai.client, "1 unread", timeout=6.0
        )
        assert "1 unread" in desc
