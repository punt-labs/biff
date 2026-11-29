"""The in-process talk subscription drops a frame from its own session.

These two cases read ``state.talk``, which the in-process poller's ``subscribe_talk``
fills.  The daemon holds talk state in its own session host, so they test behaviour
that goes with the in-process server.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

import pytest
from fastmcp.client.transports import FastMCPTransport

from biff.models import BiffConfig
from biff.nats_relay import NatsRelay
from biff.server.app import create_server
from biff.testing import RecordingClient, Transcript
from biff.testing.caller import StampedClient
from tests._session_reset import reset_session
from tests._state import create_state

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.nats_local


class TestTalkSelfEchoFilter:
    """Self-echo rejection in the always-on talk subscription.

    The ``subscribe_talk`` callback feeds every frame into
    ``state.talk.receive``, which compares ``from_key`` against
    ``state.session_key`` and drops self-originated frames (talk.tex
    ReceiveSelfEcho).
    """

    async def test_self_echo_rejected(
        self,
        nats_server: str,
        shared_data_dir: Path,
        transcript: Transcript,
    ) -> None:
        """A frame with from_key == session_key must NOT enter the held state."""
        reset_session()
        repo = f"_test-selfecho-{id(self)}"
        cfg = BiffConfig(user="kai", repo_name=repo, relay_url=nats_server)
        state = create_state(
            cfg, shared_data_dir / "kai", tty="aa11bb22", hostname="test", pwd="/test"
        )
        mcp = create_server(state)

        async with StampedClient(FastMCPTransport(mcp)) as kai_raw:
            kai = RecordingClient(client=kai_raw, transcript=transcript, user="kai")
            await kai.call("who")

            # Publish a talk frame FROM this session (self-echo).
            relay = state.relay
            assert isinstance(relay, NatsRelay)
            nc = await relay.get_nc()
            subject = relay.talk_notify_subject(state.session_key)
            payload = json.dumps(
                {
                    "type": "message",
                    "from": "kai",
                    "body": "self-echo should be ignored",
                    "from_key": state.session_key,
                    "to_key": state.session_key,
                }
            ).encode()
            await nc.publish(subject, payload)
            await asyncio.sleep(0.2)

            assert state.talk.queued == 0, "Self-echo was not rejected"

        reset_session()

    async def test_other_session_accepted(
        self,
        nats_server: str,
        shared_data_dir: Path,
        transcript: Transcript,
    ) -> None:
        """A frame targeted at this session enters the held state."""
        reset_session()
        repo = f"_test-selfecho-accept-{id(self)}"
        cfg = BiffConfig(user="kai", repo_name=repo, relay_url=nats_server)
        state = create_state(
            cfg, shared_data_dir / "kai", tty="cc33dd44", hostname="test", pwd="/test"
        )
        mcp = create_server(state)

        async with StampedClient(FastMCPTransport(mcp)) as kai_raw:
            kai = RecordingClient(client=kai_raw, transcript=transcript, user="kai")
            await kai.call("who")

            # Publish a talk frame FROM eric's session (different key) to us.
            relay = state.relay
            assert isinstance(relay, NatsRelay)
            nc = await relay.get_nc()
            subject = relay.talk_notify_subject(state.session_key)
            payload = json.dumps(
                {
                    "type": "message",
                    "from": "eric",
                    "body": "hello from eric",
                    "from_key": "eric:tty2",
                    "to_key": state.session_key,
                }
            ).encode()
            await nc.publish(subject, payload)
            await asyncio.sleep(0.2)

            drain = state.talk.drain_for_agent()
            messages = drain.messages
            assert [m.nbody for m in messages] == ["hello from eric"], messages
            # Sender is attributed by bare identity — no leading "@".  The "@"
            # is an input-only address prefix (``talk @eric:tty2``); presence
            # and inbox render the sender without it (``who`` shows
            # ``eric:tty2``, ``read`` shows ``eric``), so the accepted frame
            # carries ``eric`` / ``eric:tty2``, not ``@eric``.
            assert [m.nfrom for m in messages] == ["eric"], messages
            assert [m.nfrom_key for m in messages] == ["eric:tty2"], messages

        reset_session()
