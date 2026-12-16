"""The channel check's wire over a real NATS server (DES-087)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest

from biff.daemon.domain.channel_check_messages import CheckAck, CheckRequest

if TYPE_CHECKING:
    from biff.nats_relay import NatsRelay

pytestmark = pytest.mark.nats_local

_KEY = "kai:tty1"


class TestWire:
    async def test_a_request_reaches_the_sessions_check_subject(
        self, relay: NatsRelay
    ) -> None:
        nc = await relay.get_nc()
        seen: asyncio.Queue[bytes] = asyncio.Queue()

        async def on_msg(msg: object) -> None:
            await seen.put(getattr(msg, "data", b""))

        await nc.subscribe(relay.channel_check_subject(_KEY), cb=on_msg)  # pyright: ignore[reportUnknownMemberType]
        pending = await relay.request_channel_check(_KEY)
        try:
            request = CheckRequest.from_payload(await asyncio.wait_for(seen.get(), 2))
        finally:
            await pending.close()
        assert request.reply.startswith("_INBOX.")

    async def test_the_sessions_ack_confirms_the_wait(self, relay: NatsRelay) -> None:
        nc = await relay.get_nc()
        seen: asyncio.Queue[bytes] = asyncio.Queue()

        async def on_msg(msg: object) -> None:
            await seen.put(getattr(msg, "data", b""))

        await nc.subscribe(relay.channel_check_subject(_KEY), cb=on_msg)  # pyright: ignore[reportUnknownMemberType]
        pending = await relay.request_channel_check(_KEY)
        reply = CheckRequest.from_payload(await asyncio.wait_for(seen.get(), 2)).reply
        await relay.publish_channel_check_ack(reply, _KEY, "t" * 32)
        try:
            assert await pending.confirmed(2)
        finally:
            await pending.close()

    async def test_another_sessions_ack_does_not_confirm(
        self, relay: NatsRelay
    ) -> None:
        nc = await relay.get_nc()
        seen: asyncio.Queue[bytes] = asyncio.Queue()

        async def on_msg(msg: object) -> None:
            await seen.put(getattr(msg, "data", b""))

        await nc.subscribe(relay.channel_check_subject(_KEY), cb=on_msg)  # pyright: ignore[reportUnknownMemberType]
        pending = await relay.request_channel_check(_KEY)
        reply = CheckRequest.from_payload(await asyncio.wait_for(seen.get(), 2)).reply
        await relay.publish_channel_check_ack(reply, "kai:other", "t" * 32)
        try:
            assert not await pending.confirmed(0.3)
        finally:
            await pending.close()

    async def test_no_listening_session_means_not_confirmed(
        self, relay: NatsRelay
    ) -> None:
        pending = await relay.request_channel_check("kai:nobody")
        try:
            assert not await pending.confirmed(0.3)
        finally:
            await pending.close()

    def test_the_ack_round_trips_its_wire_form(self) -> None:
        ack = CheckAck("kai:tty1", "ab" * 16)
        assert CheckAck.from_payload(ack.to_payload()) == ack

    @pytest.mark.parametrize("data", [b"", b"1", b"[]", b'{"token": "x"}'])
    def test_a_malformed_ack_is_refused(self, data: bytes) -> None:
        with pytest.raises(ValueError, match="channel check"):
            CheckAck.from_payload(data)
