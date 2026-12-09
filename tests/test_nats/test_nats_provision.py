"""Provisioning the shared relay infrastructure costs round trips, not a chain."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest
from nats.js.errors import BadRequestError

from biff.nats_relay import NatsRelay


class SlowJetStream:
    """A JetStream whose every request takes a round trip and records overlap.

    Every shared bucket and stream "already exists with another config", which
    is the case that costs a second request per resource: a create that is
    refused, then a lookup.
    """

    def __init__(self) -> None:
        self.in_flight = 0
        self.peak = 0

    async def _request(self) -> MagicMock:
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        await asyncio.sleep(0.02)
        self.in_flight -= 1
        return MagicMock()

    async def create_key_value(self, **_: object) -> MagicMock:
        await self._request()
        raise BadRequestError

    async def key_value(self, _bucket: str) -> MagicMock:
        return await self._request()

    async def add_stream(self, **_: object) -> MagicMock:
        await self._request()
        raise BadRequestError

    async def stream_info(self, _name: str) -> MagicMock:
        return await self._request()


@pytest.mark.anyio()
async def test_the_shared_infrastructure_is_provisioned_concurrently() -> None:
    """Each request waits out a round trip, so a chain of them is seconds.

    On a link with a 700ms round trip the sequential chain took 5s per relay
    connection, and every repository a daemon serves opens one.
    """
    relay = NatsRelay(url="nats://relay.example.com:4222", repo_name="test")
    js = SlowJetStream()
    nc = MagicMock()
    nc.jetstream.return_value = js

    await relay._provision(nc)  # pyright: ignore[reportPrivateUsage]

    assert js.peak >= 4  # the four independent resources overlap
