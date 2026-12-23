"""The real listener binds REST calls to the socket that proved its identity."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import pytest
from httpx2 import AsyncClient
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from biff.daemon.operations import commands
from biff.daemon.operations.handback import Handback
from biff.daemon.operations.read_steps import ReadSteps
from biff.daemon.rest import api, jobs
from biff.wire.frame_ack import Ack
from biff.wire.frame_client import Hello, Request
from biff.wire.frame_proof import Challenge, Handshake, Proof
from biff.wire.frame_reply import Reply
from biff.wire.frames import Frames
from tests.test_daemon.test_cli_daemon import _command, _text
from tests.test_daemon.test_handshake import _open
from tests.test_daemon.test_proxy_auth import _ticket

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from biff.daemon.operations.cli_context import CliContext
    from biff.daemon.operations.inbox import Inbox
    from biff.daemon.operations.sessions import Session
    from biff.wire.command_result import CommandResult
    from biff.wire.models import Message
    from tests.test_daemon.conftest import Harness


@asynccontextmanager
async def _client(
    harness: Harness, user: str, *, run: str = "m1", role: str = "cli"
) -> AsyncGenerator[AsyncClient]:
    address = f"127.0.0.1:{harness.daemon.port}"
    token = harness.run_dir.read_token()
    async with connect(f"ws://{address}/session", proxy=None) as ws:
        challenge = Challenge.fresh()
        await ws.send(Frames.encode(challenge))
        proof = Proof.model_validate_json(await ws.recv())
        assert proof.valid_for(challenge, token)
        hello = Hello(
            client="mcp" if role == "mcp" else "cli",
            user=user,
            session_id=f"s-{user}",
            cwd="/work/repo",
            main_agent_id=run,
            mac=Handshake.client_mac(token, proof.daemon_nonce, challenge.client_nonce),
        )
        await ws.send(Frames.encode(hello))
        result = Reply.model_validate_json(await ws.recv()).result
        assert isinstance(result, dict)
        async with AsyncClient(
            base_url=f"http://{address}",
            trust_env=False,
            headers={"Authorization": f"Bearer {result['binding']}"},
        ) as client:
            yield client


async def test_rest_rejects_an_unbound_caller(harness: Harness) -> None:
    async with AsyncClient(trust_env=False) as client:
        response = await client.post(
            f"http://127.0.0.1:{harness.daemon.port}/commands/who", json={}
        )
    assert response.status_code == 401


async def test_old_request_socket_is_retired(harness: Harness) -> None:
    opened = await _open(harness)
    async with opened.ws as ws:
        await ws.send(Frames.encode(opened.hello(harness.run_dir.read_token())))
        assert Reply.model_validate_json(await ws.recv()).error is None
        await ws.send(Frames.encode(Request(id=1, method="who")))
        with pytest.raises(ConnectionClosed):
            await asyncio.wait_for(ws.recv(), 2)
        assert ws.close_code == 1008


async def test_events_run_on_the_same_listener(harness: Harness) -> None:
    token = harness.run_dir.read_token()
    url = f"http://127.0.0.1:{harness.daemon.port}"
    async with AsyncClient(base_url=url, trust_env=False) as client:
        ticket = await _ticket(client, harness)
    async with connect(
        f"ws://127.0.0.1:{harness.daemon.port}/events",
        proxy=None,
        additional_headers={"Authorization": f"Bearer {ticket}"},
    ) as ws:
        challenge = Challenge.fresh()
        await ws.send(Frames.encode(challenge))
        proof = Proof.model_validate_json(await ws.recv())
        assert proof.valid_for(challenge, token)
        hello = Hello(
            client="cli",
            user="kai",
            session_id="s-kai",
            cwd="/work/repo",
            main_agent_id="m1",
            mac=Handshake.client_mac(token, proof.daemon_nonce, challenge.client_nonce),
        )
        await ws.send(Frames.encode(hello))
        assert Reply.model_validate_json(await ws.recv()).error is None
        assert await asyncio.wait_for(ws.recv(), 2) == '{"type":"snapshot","count":0}'


async def test_closing_a_session_revokes_its_http_binding(harness: Harness) -> None:
    async with _client(harness, "kai") as kai:
        old = kai.headers["authorization"]
    async with _client(harness, "kai") as fresh:
        data = Frames.encode(Request(id=1, method="who"))
        assert (await fresh.post("/commands/who", content=data)).status_code == 200
        stale = await fresh.post(
            "/commands/who", content=data, headers={"Authorization": old}
        )
        assert stale.status_code == 401


async def test_wrong_route_and_malformed_calls_do_not_run(harness: Harness) -> None:
    async with _client(harness, "kai") as kai:
        data = Frames.encode(Request(id=1, method="plan", params={"message": "x"}))
        for path, payload in (("who", data), ("plan", data), ("plan", "{")):
            response = await kai.post(f"/commands/{path}", content=payload)
            assert response.status_code == 400
        assert (await kai.post("/acks/0")).status_code == 400


async def test_retry_key_survives_reconnect_but_rejects_new_intent(
    harness: Harness,
) -> None:
    headers = {"Idempotency-Key": "same-attempt"}
    call = Request(id=1, method="write", params={"to": "eric", "message": "one"})
    async with _client(harness, "kai") as kai:
        first = await kai.post(
            "/commands/write", content=Frames.encode(call), headers=headers
        )
        assert first.status_code == 202
    async with _client(harness, "kai") as fresh:
        retry = await fresh.post(
            "/commands/write", content=Frames.encode(call), headers=headers
        )
        assert first.json() == retry.json()
        other = Request(id=2, method="write", params={"to": "eric", "message": "two"})
        conflict = await fresh.post(
            "/commands/write", content=Frames.encode(other), headers=headers
        )
        assert conflict.status_code == 409


async def test_browser_origin_cannot_issue_daemon_calls(harness: Harness) -> None:
    async with _client(harness, "kai") as kai:
        response = await kai.post(
            "/commands/who",
            content=Frames.encode(Request(id=1, method="who")),
            headers={"Origin": "https://example.com"},
        )
        assert response.status_code == 403


async def test_rest_write_retries_once_and_isolates_jobs(harness: Harness) -> None:
    async with _client(harness, "kai") as kai, _client(harness, "eric") as eric:
        write = Request(id=1, method="write", params={"to": "eric", "message": "one"})
        headers = {"Idempotency-Key": "retry-one"}
        first, retry = await asyncio.gather(
            *(
                kai.post(
                    "/commands/write", content=Frames.encode(write), headers=headers
                )
                for _ in range(2)
            )
        )
        assert first.status_code == retry.status_code == 202
        assert first.json() == retry.json()
        path = f"/jobs/{first.json()['job_id']}"
        assert (await eric.get(path)).status_code == 404
        async with asyncio.timeout(3):
            while (response := await kai.get(path)).status_code == 202:
                await asyncio.sleep(0.01)
        assert response.status_code == 200
        assert Reply.model_validate_json(response.content).error is None
        assert (await eric.get(path)).status_code == 404
        read = Request(id=2, method="read")
        response = await eric.post(
            "/commands/read", content=Frames.encode(read), headers=headers
        )
        reply = Reply.model_validate_json(response.content)
        assert isinstance(reply.result, dict)
        rows = reply.result["data"]
        assert isinstance(rows, list) and len(rows) == 1
        assert reply.needs_ack
        assert (await eric.post("/acks/2")).status_code == 204


async def test_mcp_receipt_failure_is_not_a_protocol_violation(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(session: Session, inbox: Inbox, batch: list[Message]) -> None:
        del session, inbox, batch
        raise OSError("relay unavailable")

    opened = await _open(harness)
    async with opened.ws as ws:
        await ws.send(
            Frames.encode(opened.hello(harness.run_dir.read_token(), client="mcp"))
        )
        assert Reply.model_validate_json(await ws.recv()).error is None
        sender = await harness.connect("s-eric", "eric")
        await sender.request("write", to="kai", message="pending")
        with monkeypatch.context() as patch:
            patch.setattr(ReadSteps, "delivered", staticmethod(fail))
            await ws.send(Frames.encode(Request(id=2, method="read")))
            assert Reply.model_validate_json(await ws.recv()).needs_ack
            await ws.send(Frames.encode(Ack(id=2)))
            with pytest.raises(ConnectionClosed):
                await asyncio.wait_for(ws.recv(), 3)
        assert ws.close_code == 1011
        assert "acknowledgement failed" in (ws.close_reason or "")
    reader = await harness.connect("s-kai", client="mcp")
    assert "pending" in str(await reader.request("read"))


async def test_confirmation_failure_stays_retryable(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _client(harness, "kai") as client:
        sender = await harness.connect("s-eric", "eric")
        await sender.request("write", to="kai", message="pending")
        with monkeypatch.context() as patch:
            original = ReadSteps.delivered
            attempts = 0

            async def once(
                session: Session, inbox: Inbox, batch: list[Message]
            ) -> None:
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    raise OSError("cannot acknowledge")
                await original(session, inbox, batch)

            patch.setattr(ReadSteps, "delivered", staticmethod(once))
            receipt = await client.post(
                "/commands/read", content=Frames.encode(Request(id=2, method="read"))
            )
            assert receipt.json()["needs_ack"]
            assert (await client.post("/acks/2")).status_code == 503
            assert (await client.post("/acks/2")).status_code == 204
            assert attempts == 2


async def test_retry_after_history_expiry_never_dispatches_twice(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 10.0
    monkeypatch.setattr(jobs, "monotonic", lambda: now)
    async with _client(harness, "kai") as client:
        command = Request(id=1, method="plan", params={"message": "first"})

        async def update() -> int:
            reply = await client.post(
                "/commands/plan",
                content=Frames.encode(command),
                headers={"Idempotency-Key": "same"},
            )
            return reply.status_code

        assert await update() == 200
        now += 301
        assert await update() == 410


async def test_shutdown_cancels_unfinished_http_upload(harness: Harness) -> None:
    entered, finished = asyncio.Event(), asyncio.Event()

    async def stalled(_request: object) -> bytes:
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            finished.set()
        return b""

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Handback, "CLOSE_SECONDS", 0.15)
        patch.setattr(api, "body", stalled)
        async with _client(harness, "kai") as client, asyncio.timeout(3):
            request = asyncio.create_task(client.post("/commands/read", json={}))
            try:
                await entered.wait()
                await harness.daemon.stop()
                assert finished.is_set()
            finally:
                request.cancel()
                await asyncio.gather(request, return_exceptions=True)


@pytest.mark.usefixtures("repo")
async def test_library_and_cli_show_the_same_status(harness: Harness) -> None:
    command = _command(harness)
    expected = await _text(command, "status")
    client, _ = await command.open()
    try:
        result = await client.request("status")
        assert isinstance(result, dict) and result["text"] == expected
    finally:
        await client.close()


async def test_replay_scope_is_one_run(harness: Harness) -> None:
    key = {"Idempotency-Key": "stable"}
    async with _client(harness, "kai", role="mcp") as first:
        plan = Request(id=1, method="plan", params={"message": "one"})
        raw = Frames.encode(plan)
        response = await first.post("/commands/plan", content=raw, headers=key)
        assert response.status_code == 200
        replay = await first.post("/commands/plan", content=raw, headers=key)
        assert response.json() == replay.json()
        assert (await first.get("/jobs/absent")).status_code == 404
    async with _client(harness, "kai", run="m2", role="mcp") as second:
        other = Request(id=1, method="plan", params={"message": "two"})
        changed = await second.post(
            "/commands/plan", content=Frames.encode(other), headers=key
        )
        assert changed.status_code == 200 and "two" in changed.text


@pytest.mark.parametrize("succeed", [True, False])
async def test_job_pending_and_terminal_replies_are_repeatable(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, *, succeed: bool
) -> None:
    entered, resume = asyncio.Event(), asyncio.Event()
    send = commands.write

    async def slow(ctx: CliContext, to: str, message: str) -> CommandResult:
        entered.set()
        await resume.wait()
        if not succeed:
            raise ConnectionError("offline")
        return await send(ctx, to, message)

    monkeypatch.setattr(commands, "write", slow)
    async with _client(harness, "kai") as client, asyncio.timeout(5):
        write = Request(id=1, method="write", params={"to": "eric", "message": "one"})
        raw = Frames.encode(write)
        headers = {"Idempotency-Key": "write-one"}
        missing = await client.post("/commands/write", content=raw)
        assert missing.status_code == 400 and not entered.is_set()
        receipt = await client.post("/commands/write", content=raw, headers=headers)
        await entered.wait()
        path = f"/jobs/{receipt.json()['job_id']}"
        assert (await client.get(path)).status_code == 202
        resume.set()
        while (result := await client.get(path)).status_code == 202:
            await asyncio.sleep(0.01)
        assert result.status_code == 200
        assert (result.json()["error"] is None) is succeed
        assert (await client.get(path)).json() == result.json()
        retry = await client.post("/commands/write", content=raw, headers=headers)
        assert retry.status_code == 202 and retry.json() == receipt.json()


async def test_notices_match_rest_without_marking_mail_read(harness: Harness) -> None:
    token = harness.run_dir.read_token()
    async with (
        asyncio.timeout(8),
        _client(harness, "kai") as client,
        connect(
            f"ws://127.0.0.1:{harness.daemon.port}/events",
            proxy=None,
            additional_headers={
                "Authorization": f"Bearer {await _ticket(client, harness)}"
            },
        ) as ws,
    ):
        challenge = Challenge.fresh()
        await ws.send(Frames.encode(challenge))
        proof = Proof.model_validate_json(await ws.recv())
        assert proof.valid_for(challenge, token)
        hello = Hello(
            client="cli",
            user="kai",
            session_id="s-kai",
            cwd="/work/repo",
            main_agent_id="m1",
            mac=Handshake.client_mac(token, proof.daemon_nonce, challenge.client_nonce),
        )
        await ws.send(Frames.encode(hello))
        assert Reply.model_validate_json(await ws.recv()).error is None
        assert json.loads(await ws.recv()) == {"type": "snapshot", "count": 0}
        sender = await harness.connect("s-eric", "eric")
        await sender.request("write", to="kai", message="only by request")
        notice = json.loads(await ws.recv())
        assert notice == {"type": "notice", "kind": "mail", "seq": 1}
        await ws.send(json.dumps({"type": "ack", "seq": 1}))
        poll = await client.post(
            "/commands/arrivals",
            content=Frames.encode(Request(id=1, method="arrivals")),
        )
        assert poll.json()["result"]["data"]["unread"] == 1
        read = await client.post(
            "/commands/read", content=Frames.encode(Request(id=2, method="read"))
        )
        assert read.json()["result"]["data"][0]["body"] == "only by request"
