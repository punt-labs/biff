"""A proxy may lose any queued channel notice before the model reads it."""

from __future__ import annotations

import asyncio
from time import sleep
from typing import TYPE_CHECKING

import pytest

from biff.client.errors import DaemonError
from biff.daemon.mcp.connection import LocalConnection
from biff.mcp import channel_receipts
from biff.mcp.channel_content import EventKind
from biff.mcp.channel_rate import RateLimit
from biff.mcp.channel_receipts import ChannelReceipts
from biff.wire.frame_client import Hello
from tests._daemon_rig import DaemonRig, rig
from tests.test_server.test_hosted_mcp import _HEADERS, _INIT, _WHO, client

if TYPE_CHECKING:
    from starlette.testclient import TestClient, WebSocketTestSession

__all__ = ["client", "rig"]


def _start(ws: WebSocketTestSession) -> None:
    ws.send_json(_INIT)
    assert "result" in ws.receive_json()
    ws.send_json({"jsonrpc": "2.0", "method": "notifications/initialized"})


def _mail(http: TestClient) -> None:
    params = {"name": "write", "arguments": {"to": "kai", "message": "private"}}
    headers = {**_HEADERS, "X-Biff-Session": "sender"}
    sent = http.post("/mcp", headers=headers, json={**_WHO, "params": params})
    assert not sent.json()["result"].get("isError")


class ReceiptClock:
    """Advance only the notice budget, leaving transport deadlines on real time."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> ReceiptClock:
    timer = ReceiptClock()
    monkeypatch.setattr(channel_receipts, "time", timer)
    monkeypatch.setattr(ChannelReceipts, "limit", RateLimit(per_kind=0.5))
    return timer


@pytest.mark.timeout(10)
def test_reconnect_replays_until_matching_read(
    client: TestClient, clock: ReceiptClock
) -> None:
    with client.websocket_connect("/mcp", headers=_HEADERS) as ws:
        _start(ws)
        _mail(client)
        first = ws.receive_json()
        assert first["params"]["meta"] == {"kind": "mail", "seq": "1"}
        assert "private" not in str(first)
    client.post("/mcp", headers=_HEADERS, json=_WHO)
    clock.now = 0.5
    with client.websocket_connect("/mcp", headers=_HEADERS) as ws:
        _start(ws)
        assert ws.receive_json() == first
        read = {**_WHO, "params": {"name": "read_messages"}}
        result = client.post("/mcp", headers=_HEADERS, json=read)
        assert "private" in result.json()["result"]["content"][0]["text"]
        # HTTP defers confirmation until the same run's next tool call.
        assert client.post("/mcp", headers=_HEADERS, json=_WHO).status_code == 200
        clock.now = 1.0
        _mail(client)
        assert ws.receive_json()["params"]["meta"] == {"kind": "mail", "seq": "2"}


def test_only_the_pending_read_can_acknowledge() -> None:
    receipts = ChannelReceipts()
    assert receipts.match("read") is None
    assert receipts.attempt(EventKind.MAIL, 3) == 1
    assert receipts.match("wall") is None
    assert receipts.match("channel_ack") is None
    assert receipts.match("read") == 1
    assert receipts.wait > 0
    assert not receipts.confirm(2)
    assert receipts.confirm(1)
    assert receipts.attempt(EventKind.WALL, 4) == 2
    assert not receipts.confirm(1)
    assert receipts.match("wall") == 2


async def test_only_current_run_can_confirm_a_held_read(rig: DaemonRig) -> None:
    core = rig.daemon._core
    hello = Hello(
        client="mcp", mac="0" * 64, session_id="local", cwd="/test", main_agent_id="1"
    )
    resolved = await core.resolver.resolve(hello)
    attachment = await core.sessions.open(hello, resolved, core.pool)
    local = LocalConnection(core, attachment, asyncio.Event())
    try:
        receipts = local.receipts
        assert receipts.attempt(EventKind.WALL, 1) == 1
        await local.request("wall", clear=True)
        held = await local.request_held("wall")
        assert receipts.match("wall") == 1
        new = attachment.session.attach("2")
        try:
            other = LocalConnection(core, new, asyncio.Event())
            assert other.receipts.attempt(EventKind.MAIL, 2) == 1
            await held.confirm()
            assert receipts.match("wall") == 1
            assert other.receipts.match("read") == 1
            with pytest.raises(DaemonError):
                await local.subscribe()
            with pytest.raises(DaemonError):
                await local.request("read")
            pending = await other.request_held("read")
            assert other.receipts.match("read") == 1
            await pending.confirm()
            assert other.receipts.pending is None
        finally:
            core.sessions.release(new)
    finally:
        core.sessions.release(attachment)


async def test_other_runs_cannot_evict_a_pending_receipt(rig: DaemonRig) -> None:
    core = rig.daemon._core
    hello = Hello(client="mcp", mac="0" * 64, session_id="local", cwd="/test")
    resolved = await core.resolver.resolve(hello)
    first = await core.sessions.open(hello, resolved, core.pool)
    second = await core.sessions.open(
        hello.model_copy(update={"session_id": "other"}), resolved, core.pool
    )
    try:
        local = LocalConnection(core, first, asyncio.Event())
        assert local.receipts.attempt(EventKind.MAIL, 1) == 1
        for run in range(1025):
            new = second.session.attach(str(run))
            try:
                other = LocalConnection(core, new, asyncio.Event())
                assert other.receipts.pending is None
            finally:
                core.sessions.release(new)
        assert local.receipts.match("read") == 1
    finally:
        core.sessions.release(second)
        core.sessions.release(first)


def _mesg(http: TestClient, *, enabled: bool) -> None:
    params = {"name": "mesg", "arguments": {"enabled": enabled}}
    result = http.post("/mcp", headers=_HEADERS, json={**_WHO, "params": params})
    assert not result.json()["result"].get("isError")


@pytest.mark.timeout(10)
def test_live_retry_obeys_mesg_and_rate(
    client: TestClient, clock: ReceiptClock
) -> None:
    with client.websocket_connect("/mcp", headers=_HEADERS) as ws:
        _start(ws)
        _mail(client)
        first = ws.receive_json()
        # Let the real retry loop run with the budget just short of opening.
        clock.now = 0.49
        sleep(0.55)
        ws.send_json(_WHO)
        assert ws.receive_json()["id"] == _WHO["id"]
        clock.now = 0.5
        assert ws.receive_json() == first
        _mesg(client, enabled=False)
        clock.now = 1.0
        sleep(0.55)
        ws.send_json(_WHO)
        assert ws.receive_json()["id"] == _WHO["id"]
        _mesg(client, enabled=True)
        assert ws.receive_json() == first
