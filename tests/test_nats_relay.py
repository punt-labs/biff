"""Recovery of subscriptions on the client that owns them."""

from __future__ import annotations

import asyncio
import secrets
import shutil
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Protocol
from unittest.mock import AsyncMock, MagicMock

import pytest
from nats.errors import OutboundBufferLimitError

from biff.daemon.stores import nats_connector
from biff.nats_relay import NatsRelay
from biff.wire.models import RelayAuth, RelayConnectError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from nats.aio.subscription import Subscription


class _Subscriber(Protocol):
    async def subscribe(self, subject: str) -> Subscription: ...


async def _subscribe(client: _Subscriber) -> Subscription:
    return await client.subscribe("test.recovery")


async def test_reconnect_wait_doubles_caps_and_resets() -> None:
    relay = NatsRelay(url="nats://127.0.0.1:4222")
    link = relay._link
    nc = MagicMock(
        is_closed=False, is_connected=False, options={"reconnect_time_wait": 2}
    )
    link._nc = nc
    callbacks = link._connection_callbacks(link.generation)
    await callbacks["disconnected_cb"]()
    for delay in (4, 8, 16, 30, 30, 30):
        await callbacks["error_cb"](ConnectionRefusedError())
        assert nc.options["reconnect_time_wait"] == delay
    nc.is_connected = True
    await callbacks["reconnected_cb"]()
    assert nc.options["reconnect_time_wait"] == 2


async def test_requests_do_not_discard_a_reconnecting_subscription_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay = NatsRelay(url="nats://127.0.0.1:4222")
    nc = MagicMock(is_closed=False, is_connected=False, close=AsyncMock())
    relay._link._nc = nc
    provision = AsyncMock(side_effect=TimeoutError())
    monkeypatch.setattr(relay._link, "_provision", provision)
    with pytest.raises(RelayConnectError):
        await relay.get_nc()
    provision.assert_not_awaited()
    nc.close.assert_not_awaited()
    assert relay._link._nc is nc


async def test_poke_does_not_treat_reconnecting_as_live() -> None:
    relay = NatsRelay()
    relay._link._nc = MagicMock(is_closed=False, is_connected=False)
    with pytest.raises(RelayConnectError):
        await relay._link.live_nc_or_reconnect()


async def test_disconnect_during_provision_preserves_subscriptions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay = NatsRelay()
    nc = MagicMock(is_closed=False, is_connected=True, close=AsyncMock())
    relay._link._nc = nc

    async def disconnect(_client: object) -> None:
        nc.is_connected = False
        raise TimeoutError

    monkeypatch.setattr(relay._link, "_provision", disconnect)
    with pytest.raises(TimeoutError):
        await relay.get_nc()
    nc.close.assert_not_awaited()
    assert relay._link._nc is nc


@asynccontextmanager
async def _server(port: int, store: Path, token: str) -> AsyncGenerator[None]:
    exe = shutil.which("nats-server")
    if exe is None:
        pytest.skip("requires local nats-server")
    server = await asyncio.create_subprocess_exec(
        exe,
        "-a",
        "127.0.0.1",
        "-p",
        str(port),
        "-js",
        "-sd",
        str(store),
        "--auth",
        token,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(5):
            while True:
                try:
                    _, writer = await asyncio.open_connection("127.0.0.1", port)
                except ConnectionRefusedError:
                    await asyncio.sleep(0.01)
                else:
                    writer.close()
                    await writer.wait_closed()
                    break
        yield
    finally:
        if server.returncode is None:
            server.terminate()
        await server.wait()


@pytest.mark.nats_local
async def test_restart_restores_subscription_without_buffering_writes(
    unused_tcp_port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(nats_connector, "_RECONNECT_TIME_WAIT", 0.05)
    url = f"nats://127.0.0.1:{unused_tcp_port}"
    token = secrets.token_hex(16)
    relay = NatsRelay(url=url, auth=RelayAuth(token=token))
    try:
        async with _server(unused_tcp_port, tmp_path, token):
            with pytest.raises(RelayConnectError):
                await NatsRelay(url=url).get_nc()
            nc = await relay.get_nc()
            sub = await _subscribe(nc)
            await nc.flush()
        async with asyncio.timeout(3):
            while not nc.is_reconnecting:
                await asyncio.sleep(0.01)
        with pytest.raises(OutboundBufferLimitError):
            await nc.publish("test.recovery", b"offline")
        with pytest.raises(RelayConnectError):
            await relay.get_nc()
        async with _server(unused_tcp_port, tmp_path, token):
            async with asyncio.timeout(5):
                while not relay._link._reconnect_epoch:
                    await asyncio.sleep(0.01)
            assert await relay.get_nc() is nc
            await nc.publish("test.recovery", b"live")
            assert (await sub.next_msg(timeout=2)).data == b"live"
    finally:
        await relay.close()
