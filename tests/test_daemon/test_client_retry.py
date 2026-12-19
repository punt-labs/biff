"""Replay an uncertain write through the public client after reconnecting."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from uuid import uuid4

import httpx2
import pytest

from biff.client.connection import DaemonClient
from biff.client.errors import ConnectionLostError, DaemonUnreachableError
from biff.client.identity import ClientIdentity
from biff.client.rest.session import RestSession
from biff.wire.run_dir import RunDir

if TYPE_CHECKING:
    from pathlib import Path

    from tests.test_daemon.conftest import Harness


async def test_repeated_async_write_uses_original_job(harness: Harness) -> None:
    client = await harness.connect("s-kai", "kai")
    receiver = await harness.connect("s-eric", "eric")
    for _ in range(2):
        await client.request(
            "write", to="eric", message="once", idempotency_key="retry"
        )
    mail = await receiver.request("read")
    assert isinstance(mail, dict)
    assert isinstance(mail["data"], list) and len(mail["data"]) == 1


async def test_lost_plan_reply_does_not_overwrite_newer_plan(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = httpx2.AsyncHTTPTransport.handle_async_request
    ids: list[int] = []
    key = str(uuid4())

    async def lose_first(
        transport: httpx2.AsyncHTTPTransport, request: httpx2.Request
    ) -> httpx2.Response:
        response = await original(transport, request)
        if request.headers.get("idempotency-key") == key:
            ids.append(json.loads(request.content)["id"])
            if len(ids) == 1:
                assert response.status_code == 200
                await response.aclose()
                raise httpx2.ReadError("lost after execution")
        return response

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", lose_first)
    first = await harness.connect("s-kai")
    with pytest.raises(ConnectionLostError):
        await first.request("plan", message="first", idempotency_key=key)
    await first.close()
    fresh = await harness.connect("s-kai")
    await fresh.request("plan", message="newer")
    await fresh.request("plan", message="first", idempotency_key=key)
    assert ids == [1, 2]
    observer = await harness.connect("s-eric", "eric")
    result = await observer.request("who")
    assert isinstance(result, dict) and isinstance(result["data"], list)
    assert any(
        isinstance(row, dict) and row["user"] == "kai" and row["plan"] == "newer"
        for row in result["data"]
    )


async def test_events_keep_explicit_default_http_port() -> None:
    rest = RestSession(80, "ticket")
    try:
        assert rest.events_url == "ws://127.0.0.1:80/events"
    finally:
        await rest.close()


@pytest.mark.parametrize("port", [0, -1, 65536, True, "80@example.org"])
async def test_invalid_port_rejected_before_building_url(
    port: int, tmp_path: Path
) -> None:
    with pytest.raises(ValueError):
        RestSession(port, "ticket")
    run_dir = RunDir(tmp_path / "run")
    run_dir.ensure_token()
    with pytest.raises(DaemonUnreachableError, match="invalid biffd loopback port"):
        await DaemonClient.connect(
            run_dir=run_dir,
            identity=ClientIdentity(client="cli", session_id="s-kai", cwd="/repo"),
            port=port,
        )
