"""Verify the Biff proxy bootstrap on the real loopback port."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from httpx2 import AsyncClient

from biff.daemon.app.interfaces import routes as interfaces
from biff.wire.frame_proof import Challenge, Handshake, Proof

# The header-script client Devin Cloud was designed to run. Devin CLI does
# not execute headerScript, so the plugin connects via mcp-proxy; this
# script stays as the fixture proving the daemon's binding handshake.
_HEADER_SCRIPT = (
    Path(__file__).resolve().parent.parent / "fixtures/devin-header-script.sh"
).read_text()


def session_headers(
    bindings: dict[str, str], port: int = 8424
) -> subprocess.CompletedProcess[str]:
    """Run the stored header script as a Devin headerScript would."""
    script = _HEADER_SCRIPT.replace("8424", str(port))
    return subprocess.run(  # noqa: S603
        ["/bin/bash", "-c", script],
        env={
            "PATH": os.environ["PATH"],
            "MCP_BIFF_DAEMON_TOKEN": "test-sensitive-daemon-value",
            **bindings,
        },
        timeout=10,
        capture_output=True,
        text=True,
        check=False,
    )


if TYPE_CHECKING:
    from tests.test_daemon.conftest import Harness


@pytest.mark.parametrize("run", ["", "run-42"])
async def test_session_headers_on_reconnect(harness: Harness, run: str) -> None:
    home = harness.run_dir.path / "devin"
    root = home / ".punt-labs/biff/run"
    root.mkdir(parents=True)
    token = harness.run_dir.read_token()
    (root / "serve.token").write_text(token)
    cwd = '/another "repo"'
    bindings = {"HOME": str(home), "MCP_BIFF_SESSION": "devin-42", "MCP_BIFF_CWD": cwd}
    expected = {"X-Biff-Session": "devin-42", "X-Biff-Cwd": cwd}
    if run:
        bindings["MCP_BIFF_RUN"] = run
        expected["X-Biff-Run"] = run
    port = harness.daemon.port
    async with AsyncClient(
        base_url=f"http://127.0.0.1:{port}", trust_env=False
    ) as client:
        for _ in range(2):
            result = await asyncio.to_thread(session_headers, bindings, port)
            assert result.returncode == 0 and result.stderr == ""
            assert token not in result.stdout
            headers = json.loads(result.stdout)
            assert headers.pop("Authorization").startswith("Bearer ")
            assert headers == expected
            call = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            reply = await client.post(
                "/mcp",
                headers={
                    **json.loads(result.stdout),
                    "Accept": "application/json, text/event-stream",
                },
                json=call,
            )
            assert reply.status_code == 200


async def test_proxy_proves_both_peers_and_rejects_replay(harness: Harness) -> None:
    token = harness.run_dir.read_token()
    url = f"http://127.0.0.1:{harness.daemon.port}"
    async with AsyncClient(base_url=url, trust_env=False) as client:
        challenge = Challenge.fresh()
        response = await client.post(
            "/auth/challenge", json={"client_nonce": challenge.client_nonce}
        )
        assert response.status_code == 200
        proof = Proof.model_validate_json(response.content)
        assert not proof.valid_for(challenge, token)
        assert proof.mac == Handshake.daemon_mac(
            token,
            f"127.0.0.1:{harness.daemon.port}:{challenge.client_nonce}",
            proof.daemon_nonce,
        )
        request = {
            "daemon_nonce": proof.daemon_nonce,
            "mac": Handshake.client_mac(
                token, proof.daemon_nonce, challenge.client_nonce
            ),
        }
        first = await client.post("/auth/bind", json=request)
        assert first.status_code == 200
        assert first.json()["binding"] and token not in first.text
        assert (await client.post("/auth/bind", json=request)).status_code == 401
        assert (await client.post("/auth/challenge", json={})).status_code == 400


async def test_proxy_cannot_bind_with_wrong_proof(harness: Harness) -> None:
    url = f"http://127.0.0.1:{harness.daemon.port}"
    async with AsyncClient(base_url=url, trust_env=False) as client:
        challenge = Challenge.fresh()
        proof = await client.post(
            "/auth/challenge", json={"client_nonce": challenge.client_nonce}
        )
        assert proof.status_code == 200
        # The daemon's own proof is never a valid client response.
        denied = await client.post("/auth/bind", json=proof.json())
        assert denied.status_code == 401


async def _ticket(client: AsyncClient, harness: Harness) -> str:
    token = harness.run_dir.read_token()
    c = Challenge.fresh()
    raw = await client.post("/auth/challenge", json={"client_nonce": c.client_nonce})
    p = Proof.model_validate_json(raw.content)
    assert Handshake.matches(
        p.mac,
        Handshake.daemon_mac(
            token, f"127.0.0.1:{harness.daemon.port}:{c.client_nonce}", p.daemon_nonce
        ),
    )
    reply = await client.post(
        "/auth/bind",
        json={
            "daemon_nonce": p.daemon_nonce,
            "mac": Handshake.client_mac(token, p.daemon_nonce, c.client_nonce),
        },
    )
    return str(reply.json()["binding"])


@pytest.mark.parametrize(
    ("claims", "body"),
    [
        ({"X-Biff-User": "other"}, "{}"),
        ({"X-Biff-User": ""}, "{}"),
        ({"X-Biff-Run": ""}, "{}"),
        ({"X-Biff-Run": "bad-run"}, "{}"),
        ({"X-Biff-Run": "1" * 129}, "{}"),
        ({"X-Biff-Session": "bad.session"}, "{}"),
        ({"X-Biff-Cwd": "relative"}, "{}"),
        ({"X-Biff-Session": ""}, '{"session_id":"another"}'),
        ({"X-Biff-Cwd": "/repo"}, '{"cwd":"/other"}'),
        ({}, '{"session_id":"another","session_id":"bound"}'),
        ({}, '{"cwd":"/other","cwd":"/repo"}'),
        ({}, '{"user":"other"}'),
    ],
)
async def test_ambiguous_hook_identity_never_reaches_dispatch(
    harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
    claims: dict[str, str],
    body: str,
) -> None:
    called: list[str] = []

    async def record(event: str, _payload: dict[str, object]) -> str:
        called.append(event)
        return "done"

    monkeypatch.setattr(interfaces, "run_hook", record)
    url = f"http://127.0.0.1:{harness.daemon.port}"
    async with AsyncClient(base_url=url, trust_env=False) as client:
        headers = {
            "Authorization": f"Bearer {await _ticket(client, harness)}",
            "X-Request-ID": "start",
            "X-Biff-Session": "bound",
            **claims,
        }
        path = "/hooks/session-start"
        refused = await client.post(path, headers=headers, content=body)
        assert (refused.status_code, called) == (400, [])
        retry = await client.post(path, headers=headers, json={})
        assert retry.status_code == 401


async def test_mcp_cannot_ignore_a_requested_mailbox(harness: Harness) -> None:
    url = f"http://127.0.0.1:{harness.daemon.port}"
    async with AsyncClient(base_url=url, trust_env=False) as client:
        headers = {
            "Authorization": f"Bearer {await _ticket(client, harness)}",
            "X-Biff-Session": "bound",
            "X-Biff-Cwd": "/work/repo",
            "X-Biff-User": "other",
            "Accept": "application/json, text/event-stream",
        }
        call = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "read_messages"},
        }
        refused = await client.post("/mcp", headers=headers, json=call)
        assert refused.status_code == 400
        assert not harness.daemon.status().sessions
        del headers["X-Biff-User"]
        replay = await client.post("/mcp", headers=headers, json=call)
        assert replay.status_code == 401


async def test_hook_retries_do_not_repeat_side_effects(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    called: list[str] = []

    async def count(event: str, _payload: dict[str, object]) -> str:
        called.append(event)
        await asyncio.sleep(0)
        return "done"

    monkeypatch.setattr(interfaces, "run_hook", count)
    url = f"http://127.0.0.1:{harness.daemon.port}"
    async with AsyncClient(base_url=url, trust_env=False) as client:

        async def attempt(key: str, body: str) -> int:
            ticket = await _ticket(client, harness)
            headers = {"Authorization": f"Bearer {ticket}", "X-Request-ID": key}
            reply = await client.post(
                "/hooks/session-start",
                headers=headers,
                json={"session_id": "kai1", "cwd": body},
            )
            return reply.status_code

        assert await attempt("", "/repo") == 400
        first, retry = await asyncio.gather(
            attempt("1", "/repo"), attempt("1", "/repo")
        )
        assert first == retry == 200
        assert await attempt("1", "/other") == 409
        assert called == ["session-start"]


async def test_hook_settings_only_come_from_proxy(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def capture(_event: str, payload: dict[str, object]) -> str:
        return json.dumps(payload.get("hook_env"))

    monkeypatch.setattr(interfaces, "run_hook", capture)
    url = f"http://127.0.0.1:{harness.daemon.port}"
    async with AsyncClient(base_url=url, trust_env=False) as client:
        headers = {
            "Authorization": f"Bearer {await _ticket(client, harness)}",
            "X-Request-ID": "start",
            "X-Biff-Channel-Flags": "CLAUDE_CODE_USE_VERTEX,HOME",
            "X-Biff-Plugin-Root": "/opt/plugins/biff%20dev",
        }
        reply = await client.post(
            "/hooks/session-start",
            headers=headers,
            json={"hook_env": {"CLAUDE_CODE_USE_BEDROCK": "1"}},
        )
        assert reply.json() == {
            "CLAUDE_CODE_USE_VERTEX": "1",
            "CLAUDE_PLUGIN_ROOT": "/opt/plugins/biff dev",
        }


async def test_hook_ticket_can_only_stamp_one_call(harness: Harness) -> None:
    url = f"http://127.0.0.1:{harness.daemon.port}"
    async with AsyncClient(base_url=url, trust_env=False) as client:
        ticket = await _ticket(client, harness)
        headers = {
            "Authorization": f"Bearer {ticket}",
            "X-Biff-Run": "123",
            "X-Biff-Session": "my-session",
            "X-Request-ID": "req1",
        }
        payload: dict[str, object] = {
            "session_id": "my-session",
            "tool_name": "mcp__plugin_biff_tty__who",
            "tool_input": {},
            "claude_pid": "456",
            "cwd": "/work/repo",
        }
        path = "/hooks/pre-tool-stamp"
        result = await client.post(path, headers=headers, json=payload)
        assert result.status_code == 200
        assert "123" in result.text and "456" not in result.text
        assert (
            await client.post(path, headers=headers, json=payload)
        ).status_code == 401


@pytest.mark.parametrize("session", ["one", "two"])
async def test_mcp_on_real_daemon_port(harness: Harness, session: str) -> None:
    url = f"http://127.0.0.1:{harness.daemon.port}"
    async with AsyncClient(base_url=url, trust_env=False) as client:
        headers = {
            "Authorization": f"Bearer {harness.run_dir.read_token()}",
            "X-Biff-Session": session,
            "X-Biff-Cwd": "/work/repo",
            "Accept": "application/json, text/event-stream",
        }
        call = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "who"},
        }
        assert (await client.post("/mcp", json=call)).status_code == 401
        assert (
            await client.post("/mcp", headers=headers, json=call)
        ).status_code == 401
        headers["Authorization"] = f"Bearer {await _ticket(client, harness)}"
        result = await client.post("/mcp", headers=headers, json=call)
        assert result.status_code == 200
        assert (
            await client.post("/mcp", headers=headers, json=call)
        ).status_code == 401
        assert "kai" in result.json()["result"]["content"][0]["text"]
