"""Exercise the bound client against a scripted loopback daemon."""

from __future__ import annotations

import asyncio
import socket
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING
from uuid import UUID

import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute

from biff.client.connection import DaemonClient
from biff.client.errors import ConnectionLostError, DaemonError, RequestTimeoutError
from biff.client.identity import ClientIdentity
from biff.wire.frame_base import MAX_FRAME_BYTES, PROTOCOL_VERSION
from biff.wire.frame_client import Hello, Request, Subscribe
from biff.wire.frame_proof import Challenge, Handshake, Proof
from biff.wire.frame_reply import ErrorCode, Reply, ReplyError
from biff.wire.frames import Event, Frames
from biff.wire.run_dir import RunDir

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
    from pathlib import Path

    from starlette.requests import Request as HttpRequest
    from starlette.websockets import WebSocket


class Script:
    """Record HTTP traffic and accept only subscriptions after hello."""

    def __init__(self, run_dir: RunDir) -> None:
        self.token = run_dir.ensure_token()
        self.calls: list[HttpRequest] = []
        self.responses: list[Response] = []
        self.ack_delay = 0.0
        self.handler: Callable[[Request], Awaitable[Reply]] | None = None
        self.watchers: list[str] = []
        self.port = 0

    async def events(self, ws: WebSocket) -> None:
        assert ws.headers["authorization"] == "Session secret"
        self.watchers.append(ws.headers["x-biff-client-id"])
        await ws.accept()
        await ws.receive()

    async def session(self, ws: WebSocket) -> None:
        await ws.accept()
        challenge = Frames.decode(await ws.receive_text())
        assert isinstance(challenge, Challenge)
        nonce = Handshake.fresh_nonce()
        mac = Handshake.daemon_mac(self.token, challenge.client_nonce, nonce)
        await ws.send_text(Frames.encode(Proof(daemon_nonce=nonce, mac=mac)))
        assert isinstance(Frames.decode(await ws.receive_text()), Hello)
        hello = Reply(id=0, result={"binding": "secret", "relay_seed": "seed"})
        await ws.send_text(Frames.encode(hello))
        async for raw in ws.iter_text():
            frame = Frames.decode(raw)
            assert isinstance(frame, Subscribe)
            await ws.send_text(Frames.encode(Reply(id=frame.id)))
            await ws.send_text(Frames.encode(Event(seq=1, kind="mail")))

    async def http(self, request: HttpRequest) -> Response:
        await request.body()
        self.calls.append(request)
        if self.handler is not None:
            frame = Frames.decode((await request.body()).decode())
            assert isinstance(frame, Request)
            return Response(Frames.encode(await self.handler(frame)))
        if request.url.path.startswith("/acks/"):
            await asyncio.sleep(self.ack_delay)
        return self.responses.pop(0) if self.responses else Response(status_code=500)


@asynccontextmanager
async def scripted_client(
    run_dir: RunDir, timeout: float = 1.0
) -> AsyncGenerator[tuple[DaemonClient, Script]]:
    script = Script(run_dir)
    app = Starlette(
        routes=[
            WebSocketRoute("/session", script.session),
            WebSocketRoute("/events", script.events),
            Route("/{path:path}", script.http, methods=["GET", "POST"]),
        ]
    )
    config = uvicorn.Config(
        app, ws="websockets-sansio", log_config=None, lifespan="off"
    )
    server = uvicorn.Server(config)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        script.port = sock.getsockname()[1]
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(3):
                while not server.started:
                    await asyncio.sleep(0.01)
            client = await DaemonClient.connect(
                run_dir=run_dir,
                identity=ClientIdentity(client="cli", session_id="s-kai", cwd="/repo"),
                port=script.port,
                request_timeout=timeout,
            )
            try:
                yield client, script
            finally:
                await client.close()
        finally:
            server.should_exit = True
            await task


@pytest.fixture
async def bound(tmp_path: Path) -> AsyncIterator[tuple[DaemonClient, Script]]:
    async with scripted_client(RunDir(tmp_path / "run")) as pair:
        yield pair


async def test_commands_jobs_and_held_ack(bound: tuple[DaemonClient, Script]) -> None:
    client, script = bound
    assert client.relay_seed == "seed"
    await client.subscribe()
    assert (await client.next_event()).kind == "mail"
    error = ReplyError(code=ErrorCode.INVALID_PARAMS, message="bad recipient")
    script.responses = [
        JSONResponse({"job_id": "job-1", "request_id": 7}, 202),
        JSONResponse({"job_id": "job-1", "request_id": 7}, 202),
        Response(Frames.encode(Reply(id=7, result="mail", needs_ack=True))),
        Response(status_code=204),
        Response(Frames.encode(Reply(id=3, error=error))),
    ]
    held = await client.request_held("read", count=2, idempotency_key="replay")
    assert held.result == "mail"
    assert len(script.calls) == 3
    await held.confirm()
    with pytest.raises(DaemonError, match="bad recipient"):
        await client.request("write")
    assert [(c.method, c.url.path) for c in script.calls] == [
        ("POST", "/commands/read"),
        ("GET", "/jobs/job-1"),
        ("GET", "/jobs/job-1"),
        ("POST", "/acks/2"),
        ("POST", "/commands/write"),
    ]
    for call in script.calls:
        assert call.headers["authorization"] == "Bearer secret"
    first, _, _, ack, last = script.calls
    assert await ack.body() == b""
    assert first.headers["content-type"] == "application/json"
    assert Frames.decode((await first.body()).decode()) == Request(
        id=2, method="read", params={"count": 2}
    )
    assert first.headers["idempotency-key"] == "replay"
    assert UUID(last.headers["idempotency-key"]).version == 4


async def test_default_keys_are_unique(bound: tuple[DaemonClient, Script]) -> None:
    client, script = bound
    script.responses = [Response(Frames.encode(Reply(id=i))) for i in (1, 2)]
    for _ in range(2):
        await client.request("who")
    keys = {UUID(c.headers["idempotency-key"]) for c in script.calls}
    assert len(keys) == 2 and all(key.version == 4 for key in keys)


async def test_watch_instance(bound: tuple[DaemonClient, Script]) -> None:
    client, script = bound
    for _ in range(2):
        await (await client.watch()).close()
    await (await client.watch(client_id="terminal-1")).close()
    assert script.watchers == [script.watchers[0]] * 2 + ["terminal-1"]
    for invalid in ("", "a" * 65, "a\r\nb", "../events"):
        with pytest.raises(ValueError):
            await client.watch(client_id=invalid)


async def test_retry_pending_job_after_reconnect(tmp_path: Path) -> None:
    run_dir = RunDir(tmp_path / "run")
    receipt = JSONResponse({"job_id": "original", "request_id": 1}, 202)
    async with scripted_client(run_dir) as (first, script):
        script.responses = [receipt] * 100
        await (await first.watch(client_id="terminal")).close()
        with pytest.raises(RequestTimeoutError):
            await first.request_within(0.15, "write", idempotency_key="retry")
        await first.close()
        assert script.calls[-1].url.path == "/jobs/original"
        fresh = await DaemonClient.connect(
            run_dir=run_dir,
            identity=ClientIdentity(client="cli", session_id="s-kai", cwd="/repo"),
            port=script.port,
        )
        try:
            await (await fresh.watch(client_id="terminal")).close()
            await fresh.subscribe()  # the retry will have transport ID 2
            script.responses = [
                receipt,
                Response(Frames.encode(Reply(id=1, result=42))),
            ]
            assert await fresh.request("write", idempotency_key="retry") == 42
            posts = [c for c in script.calls if c.method == "POST"]
            assert [c.headers["idempotency-key"] for c in posts] == ["retry", "retry"]
            assert [(await c.json())["id"] for c in posts] == [1, 2]
            assert script.watchers == ["terminal", "terminal"]
        finally:
            await fresh.close()


@pytest.mark.parametrize("status", [401, 410])
async def test_lost_binding_on_ack(
    bound: tuple[DaemonClient, Script], status: int
) -> None:
    client, script = bound
    script.responses = [
        Response(Frames.encode(Reply(id=1, needs_ack=True))),
        Response(status_code=status),
    ]
    with pytest.raises(ConnectionLostError, match=str(status)):
        await client.request("read")
    with pytest.raises(ConnectionLostError):
        await client.request("who")
    assert len(script.calls) == 2


@pytest.mark.parametrize(
    "response",
    [
        Response(status_code=307, headers={"location": "/elsewhere"}),
        JSONResponse({"job_id": "../acks/1", "request_id": 1}, 202),
        JSONResponse({"job_id": "http://example.org", "request_id": 1}, 202),
        JSONResponse({"job_id": "job"}, 202),
        JSONResponse({"job_id": "job", "request_id": True}, 202),
        JSONResponse({"job_id": "job", "request_id": 0}, 202),
        JSONResponse({"job_id": "job", "request_id": "1"}, 202),
        Response(status_code=302, headers={"location": "http://[invalid"}),
        Response(Frames.encode(Reply(id=2))),
        JSONResponse({"version": PROTOCOL_VERSION, "type": "reply", "id": True}),
        Response(" " * MAX_FRAME_BYTES + Frames.encode(Reply(id=1))),
    ],
)
async def test_invalid_response(
    bound: tuple[DaemonClient, Script], response: Response
) -> None:
    client, script = bound
    script.responses = [response]
    with pytest.raises(ConnectionLostError):
        await client.request("who")
    assert len(script.calls) == 1


@pytest.mark.parametrize(
    "second",
    [
        JSONResponse({"job_id": "other", "request_id": 9}, 202),
        JSONResponse({"job_id": "same", "request_id": 1}, 202),
        Response(Frames.encode(Reply(id=1))),
    ],
)
async def test_job_must_stay_bound_to_original_request(
    bound: tuple[DaemonClient, Script], second: Response
) -> None:
    client, script = bound
    script.responses = [JSONResponse({"job_id": "same", "request_id": 9}, 202), second]
    with pytest.raises(ConnectionLostError):
        await client.request("write", idempotency_key="same-attempt")
    assert len(script.calls) == 2


async def test_invalid_request(bound: tuple[DaemonClient, Script]) -> None:
    client, script = bound
    with pytest.raises(ValueError):
        await client.request("../acks/1")
    with pytest.raises(ValueError):
        await client.request("write", body="é" * (MAX_FRAME_BYTES // 2))
    for key in ("", " ", "a\r\nb", "x" * 129):
        with pytest.raises(ValueError):
            await client.request("write", idempotency_key=key)
    with pytest.raises(ValueError):
        await client.request("write", idempotency_key=123)
    assert not script.calls


async def test_short_deadline_includes_connection_setup(
    bound: tuple[DaemonClient, Script],
) -> None:
    """A short deadline can expire before the first loopback request arrives."""
    client, script = bound
    script.responses = [JSONResponse({"job_id": "wait", "request_id": 1}, 202)] * 100
    with pytest.raises(RequestTimeoutError):
        await client.request_within(0.15, "wait")


async def test_job_deadline(
    bound: tuple[DaemonClient, Script], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Advance the deadline clock only once the daemon observes the first poll."""
    client, script = bound
    script.responses = [JSONResponse({"job_id": "wait", "request_id": 1}, 202)] * 100
    loop = asyncio.get_running_loop()
    now = loop.time
    deadline = 3.0

    def clock() -> float:
        return now() + (deadline if len(script.calls) >= 2 else 0.0)

    with monkeypatch.context() as patch:
        patch.setattr(loop, "time", clock)
        with pytest.raises(RequestTimeoutError):
            await client.request_within(deadline, "wait")
    assert len(script.calls) >= 2
    assert script.calls[0].url.path == "/commands/wait"
    assert script.calls[1].url.path == "/jobs/wait"


async def test_ack_deadline(bound: tuple[DaemonClient, Script]) -> None:
    client, script = bound
    script.responses = [
        Response(Frames.encode(Reply(id=1, needs_ack=True))),
        Response(status_code=204),
    ]
    script.ack_delay = 0.3
    with pytest.raises(RequestTimeoutError):
        await client.request_within(0.15, "read")
    assert len(script.calls) == 2
