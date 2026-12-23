"""Exercise biffd's two MCP transports against its session table."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING

import httpx2
import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from biff.daemon.domain.session_key import SessionKey
from biff.daemon.mcp import http_lease
from biff.daemon.mcp.settings import RepositorySettings
from biff.daemon.mcp.transport import routes
from biff.daemon.stores.disk_resolver import DiskResolver
from biff.wire.frame_client import Hello
from biff.wire.process_run import ProcessRun
from tests._daemon_rig import DaemonRig, rig, running
from tests.test_daemon.talk_bus import TalkBus, TalkBusRelay

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from starlette.types import Message, Receive, Scope, Send

__all__ = ["rig"]

_HEADERS = {
    "Authorization": "Bearer test-secret",
    "X-Biff-Session": "test-session",
    "X-Biff-Cwd": "/test",
    "X-Biff-Run": "1234",
    "Accept": "application/json, text/event-stream",
}
_INIT = {
    "jsonrpc": "2.0",
    "method": "initialize",
    "id": 1,
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}
_WHO = {"jsonrpc": "2.0", "method": "tools/call", "id": 2, "params": {"name": "who"}}


@pytest.fixture
def client(rig: DaemonRig) -> Iterator[TestClient]:
    app = Starlette(routes=routes(rig.daemon._core, "test-secret"))
    with TestClient(app) as client:
        yield client


def test_denied_before_attach(client: TestClient, rig: DaemonRig) -> None:
    for route in routes(rig.daemon._core, "test-secret"):
        if isinstance(route, Route):
            assert "test-secret" not in repr(route.endpoint)
    assert client.post("/mcp", json=_INIT).status_code == 401
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/mcp"):
        pytest.fail("unauthenticated socket accepted")
    assert not rig.daemon.status().sessions


@pytest.mark.parametrize("account", ["", "kai", "other"])
def test_socket_refuses_unsupported_account_before_attach(
    client: TestClient, rig: DaemonRig, account: str
) -> None:
    headers = {**_HEADERS, "X-Biff-User": account}
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/mcp", headers=headers),
    ):
        pytest.fail("account declaration silently ignored")
    assert not rig.daemon.status().sessions


def test_http_with_an_explicitly_runless_attachment(
    client: TestClient, rig: DaemonRig
) -> None:
    headers = {**_HEADERS, "X-Biff-Run": ""}
    response = client.post("/mcp", json=_WHO, headers=headers)
    assert response.status_code == 200
    (session,) = rig.daemon.status().sessions
    assert session.run == ""


def test_http(client: TestClient) -> None:
    response = client.post("/mcp", json=_INIT, headers=_HEADERS)
    assert response.json()["result"]["serverInfo"]["name"] == "biff"
    response = client.post("/mcp", json=_WHO, headers=_HEADERS)
    assert "kai" in response.json()["result"]["content"][0]["text"]
    status = {**_WHO, "params": {"name": "status"}}
    response = client.post("/mcp", json=status, headers=_HEADERS)
    text = response.json()["result"]["content"][0]["text"]
    assert "not in a git repository" in text
    assert "Biff mailbox: kai:tty1" in text


async def _http_call(client: httpx2.AsyncClient, name: str, **arguments: object) -> str:
    params = {"name": name, "arguments": arguments}
    response = await client.post("/mcp", json={**_WHO, "params": params})
    response.raise_for_status()
    result = response.json()["result"]
    assert not result.get("isError"), result
    return str(result["content"][0]["text"])


async def test_http_talk_spans_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bus = TalkBus()
    async with running(
        tmp_path, monkeypatch, lambda resolved: TalkBusRelay(resolved.data_dir, bus)
    ) as env:
        eric = await env.client("eric")
        await eric.call("who")
        app = Starlette(routes=routes(env.daemon._core, "test-secret"))
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app),
            base_url="http://localhost",
            headers=_HEADERS,
        ) as kai:
            await _http_call(kai, "talk", to="eric:tty1")
            assert "kai" in await eric.call("talk_read")
            await eric.call("talk", to="kai:tty1")
            await _http_call(kai, "talk_read")
            await _http_call(kai, "talk", to="eric:tty1", message="across POSTs")
            assert "across POSTs" in await eric.call("talk_read")
            await eric.call("talk", to="kai:tty1", message="still here")
            assert "still here" in await _http_call(kai, "talk_read")
            await _http_call(kai, "talk_end")


async def test_silent_disconnect_during_http_read_preserves_mail(
    rig: DaemonRig,
) -> None:
    app = Starlette(routes=routes(rig.daemon._core, "test-secret"))
    sent = asyncio.Event()

    async def dropped(scope: Scope, receive: Receive, send: Send) -> None:
        # Like Uvicorn: once the peer leaves, send returns normally and only
        # receive tells the application its response was discarded.
        request_finished = False

        async def incoming() -> Message:
            nonlocal request_finished
            if request_finished:
                await sent.wait()
                return {"type": "http.disconnect"}
            message = await receive()
            request_finished = not message.get("more_body", False)
            return message

        async def outgoing(message: Message) -> None:
            if message["type"] == "http.response.start":
                await send(message)
            elif not sent.is_set():
                sent.set()
                await asyncio.sleep(0)
                await send({"type": "http.response.body", "body": b""})

        await app(scope, incoming, outgoing)

    async with (
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app),
            base_url="http://localhost",
            headers=_HEADERS,
        ) as kai,
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(dropped),
            base_url="http://localhost",
            headers=_HEADERS,
        ) as lost,
    ):
        await _http_call(kai, "who")
        eric = await rig.client("eric")
        await eric.call("write", to="kai", message="keep me")
        response = await lost.post(
            "/mcp", json={**_WHO, "params": {"name": "read_messages"}}
        )
        assert sent.is_set() and not response.content
        assert "keep me" in await _http_call(kai, "read_messages")
        assert "keep me" not in await _http_call(kai, "read_messages")


async def test_http_lease_renewal_capacity_and_end(
    rig: DaemonRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(http_lease, "_CAPACITY", 2)
    app = Starlette(routes=routes(rig.daemon._core, "test-secret"))
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app),
        base_url="http://localhost",
        headers=_HEADERS,
    ) as client:
        for session_id in ("a", "b", "a", "c"):
            client.headers["X-Biff-Session"] = session_id
            await _http_call(client, "who")
        assert {s.session_id: s.attached for s in rig.daemon.status().sessions} == {
            "a": 1,
            "b": 0,
            "c": 1,
        }
        client.headers["X-Biff-Run"] = "new-run"
        await _http_call(client, "who")
        sessions = rig.daemon._core.sessions
        key = SessionKey.for_agent("c")
        held = sessions.snapshot()[key]
        assert held.status.attached == 1 and held.run == "new-run"
        sessions.forget(key)
        assert held.status.attached == 0


async def test_idle_http_lease_expires_without_confirming_mail(
    rig: DaemonRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = Starlette(routes=routes(rig.daemon._core, "test-secret"))
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app),
        base_url="http://localhost",
        headers=_HEADERS,
    ) as kai:
        await _http_call(kai, "who")
        eric = await rig.client("eric")
        await eric.call("write", to="kai", message="unconfirmed")
        monkeypatch.setattr(http_lease, "_IDLE_SECONDS", 0.05)
        assert "unconfirmed" in await _http_call(kai, "read_messages")
        key = SessionKey.for_agent("test-session")
        held = rig.daemon._core.sessions.snapshot()[key]
        assert held.status.attached == 1
        async with asyncio.timeout(2):
            while not held.is_dormant:
                await asyncio.sleep(0.01)
        assert "unconfirmed" in await _http_call(kai, "read_messages")


async def test_replacement_cannot_confirm_another_runs_read(rig: DaemonRig) -> None:
    app = Starlette(routes=routes(rig.daemon._core, "test-secret"))
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app),
        base_url="http://localhost",
        headers=_HEADERS,
    ) as kai:
        await _http_call(kai, "who")
        eric = await rig.client("eric")
        await eric.call("write", to="kai", message="try again")
        assert "try again" in await _http_call(kai, "read_messages")
        kai.headers["X-Biff-Run"] = "replacement"
        assert "try again" in await _http_call(kai, "read_messages")
        assert "try again" not in await _http_call(kai, "read_messages")


def test_binary_frame_is_refused(client: TestClient) -> None:
    with client.websocket_connect("/mcp", headers=_HEADERS) as ws:
        ws.send_bytes(b"not a text frame")
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 1003


@pytest.mark.timeout(10)
def test_new_run_retires_the_old_channel(client: TestClient) -> None:
    with client.websocket_connect("/mcp", headers=_HEADERS) as ws:
        ws.send_json(_INIT)
        ws.receive_json()
        new = {**_HEADERS, "X-Biff-Run": "2345"}
        assert client.post("/mcp", json=_WHO, headers=new).status_code == 200
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 1008
    assert client.post("/mcp", json=_WHO, headers=_HEADERS).status_code == 409


def test_channel(client: TestClient, rig: DaemonRig) -> None:
    with client.websocket_connect("/mcp", headers=_HEADERS, subprotocols=["mcp"]) as ws:
        assert str(ws.accepted_subprotocol) == "mcp"
        ws.send_json(_INIT)
        capabilities = ws.receive_json()["result"]["capabilities"]
        assert "claude/channel" in capabilities["experimental"]
        ws.send_json({"jsonrpc": "2.0", "method": "notifications/initialized"})
        ws.send_json(_WHO)
        assert "kai" in ws.receive_json()["result"]["content"][0]["text"]
        (session,) = rig.daemon.status().sessions
        assert (session.session_id, session.run, session.attached) == (
            "test-session",
            "1234",
            1,
        )
        caller = {"session_id": "other", "agent_id": "main"}
        params = {"name": "who", "arguments": {"_caller": caller}}
        ws.send_json({**_WHO, "params": params})
        assert ws.receive_json()["result"]["isError"]
    (session,) = rig.daemon.status().sessions
    assert session.attached == 0


@pytest.mark.parametrize(
    "header,value", [("Session", "../session"), ("Cwd", "relative"), ("Run", "bad/run")]
)
def test_invalid_headers(
    client: TestClient, rig: DaemonRig, header: str, value: str
) -> None:
    headers = {**_HEADERS, f"X-Biff-{header}": value}
    assert client.post("/mcp", json=_INIT, headers=headers).status_code == 400
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/mcp", headers=headers),
    ):
        pytest.fail("invalid identity accepted")
    assert not rig.daemon.status().sessions


@pytest.mark.timeout(10)
def test_channel_arrival_keeps_tool_list_fixed(client: TestClient) -> None:
    listing = {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}
    with client.websocket_connect("/mcp", headers=_HEADERS) as ws:
        ws.send_json(_INIT)
        ws.receive_json()
        ws.send_json({"jsonrpc": "2.0", "method": "notifications/initialized"})
        ws.send_json(listing)
        before = ws.receive_json()["result"]["tools"]
        assert "channel_ack" in {tool["name"] for tool in before}
        params = {
            "name": "write",
            "arguments": {"to": "kai", "message": "private text"},
        }
        headers = {**_HEADERS, "X-Biff-Session": "sender"}
        response = client.post("/mcp", headers=headers, json={**_WHO, "params": params})
        assert not response.json()["result"].get("isError")
        notice = ws.receive_json()
        assert notice["method"] == "notifications/claude/channel"
        assert "private text" not in str(notice)
        ws.send_json(listing)
        assert ws.receive_json()["result"]["tools"] == before
        read = {**_WHO, "params": {"name": "read_messages"}}
        response = client.post("/mcp", headers=_HEADERS, json=read)
        assert "private text" in response.json()["result"]["content"][0]["text"]
        response = client.post("/mcp", headers=_HEADERS, json=read)
        assert "private text" not in response.json()["result"]["content"][0]["text"]


@pytest.fixture
def checkout(
    rig: DaemonRig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    monkeypatch.setenv("BIFF_USER", "kai")
    ProcessRun(
        ["git", "init", "-q", str(tmp_path)], timeout=5
    ).capture_bytes().check_returncode()
    core = replace(rig.daemon._core, resolver=DiskResolver())
    app = Starlette(routes=routes(core, "test-secret"))
    with TestClient(app, headers={**_HEADERS, "X-Biff-Cwd": str(tmp_path)}) as client:
        yield client


def _invoke(client: TestClient, name: str, **arguments: object) -> str:
    params = {"name": name, "arguments": arguments}
    response = client.post("/mcp", json={**_WHO, "params": params})
    assert response.status_code == 200, response.text
    return str(response.json()["result"]["content"][0]["text"])


def test_toggle_respects_scope(
    checkout: TestClient, tmp_path: Path, rig: DaemonRig
) -> None:
    local = tmp_path / ".punt-labs/local/biff/enabled"
    shared = tmp_path / ".punt-labs/biff/enabled"
    assert "enabled" in _invoke(checkout, "biff", action="enable")
    assert local.is_file() and not shared.exists()
    assert rig.daemon.status().sessions[0].attached == 1
    assert "disabled" in _invoke(checkout, "biff", action="disable")
    assert not local.exists()
    assert rig.daemon.status().sessions[0].attached == 0
    assert "disabled" in _invoke(
        checkout, "biff", action="disable", scope="project", opt_out=True
    )
    assert shared.with_name("opt-out").is_file()
    assert "opted out" in _invoke(checkout, "biff", action="enable")
    assert not local.exists()
    assert "enabled" in _invoke(
        checkout, "biff", action="enable", scope="project", opt_out=True
    )
    assert shared.is_file() and not shared.with_name("opt-out").exists()
    assert (tmp_path / ".github/workflows/biff-notify.yml").is_file()


def test_relay_and_poll_settings(checkout: TestClient, tmp_path: Path) -> None:
    local = tmp_path / ".punt-labs/biff/config.local.yaml"
    assert "credentials" in _invoke(
        checkout, "biff_relay", url="tls://example.org", auth="creds"
    )
    assert "credentials" in _invoke(
        checkout, "biff_relay", url="tls://user:secret@example.org"
    )
    assert not local.with_name("config.yaml").exists()
    assert "Relay set" in _invoke(
        checkout, "biff_relay", relay_type="local", local=True
    )
    assert "2m" in _invoke(checkout, "set_poll_interval", interval="2m")
    assert "type: local" in local.read_text()
    assert "poll_interval: 120" in local.read_text()
    assert "2m" in _invoke(checkout, "get_poll_status")
    assert "off" in _invoke(checkout, "set_poll_interval", interval="n")
    assert "disabled" in _invoke(checkout, "get_poll_status")


def test_reject_redirected_config(checkout: TestClient, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (tmp_path / ".punt-labs").symlink_to(elsewhere, target_is_directory=True)
    assert "refus" in _invoke(checkout, "set_poll_interval", interval="2m").lower()
    assert "refus" in _invoke(checkout, "biff", action="enable").lower()
    assert not list(elsewhere.iterdir())


def test_socket_tracks_checkout_and_polling(checkout: TestClient) -> None:
    with checkout.websocket_connect("/mcp", subprotocols=["mcp"]) as ws:
        ws.send_json(_INIT)
        ws.receive_json()
        ws.send_json({"jsonrpc": "2.0", "method": "notifications/initialized"})

        def call(name: str, /, **arguments: object) -> str:
            params = {"name": name, "arguments": arguments}
            ws.send_json({**_WHO, "params": params})
            return str(ws.receive_json()["result"]["content"][0]["text"])

        assert "disabled" in call("who")
        assert "Biff mailbox: not attached" in call("status")
        assert "3m" in call("set_poll_interval", interval="3m")
        assert "3m" in call("get_poll_status")
        assert "enabled" in call("biff", action="enable")
        assert "kai" in call("who")
        assert "Biff mailbox: kai:tty1" in call("status")
        call("tty", name="review")
        assert "Biff mailbox: kai:review" in call("status")
        assert "disabled" in call("biff", action="disable")
        assert "Biff mailbox: not attached" in call("status")
        assert "disabled" in call("who")


def test_project_hooks_stay_inside_checkout(
    checkout: TestClient, tmp_path: Path
) -> None:
    outside = tmp_path.parent / "unrelated-hooks"
    ProcessRun(
        ["git", "config", "core.hooksPath", str(outside)], cwd=tmp_path, timeout=5
    ).capture_bytes().check_returncode()
    assert "Refusing" in _invoke(checkout, "biff", action="enable", scope="project")
    assert not outside.exists()


def test_hardlinked_hook_is_not_modified(checkout: TestClient, tmp_path: Path) -> None:
    unrelated = tmp_path / "unrelated"
    unrelated.write_text("original")
    (tmp_path / ".git/hooks/post-commit").hardlink_to(unrelated)
    assert "Refusing" in _invoke(checkout, "biff", action="enable", scope="project")
    assert unrelated.read_text() == "original"


def test_project_enable_in_registered_worktree(
    checkout: TestClient, tmp_path: Path
) -> None:
    linked = tmp_path / "linked"
    for args in (
        [
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            "commit",
            "--allow-empty",
            "-qm",
            "init",
        ],
        ["worktree", "add", "--detach", str(linked)],
    ):
        ProcessRun(
            ["git", *args], cwd=tmp_path, timeout=5
        ).capture_bytes().check_returncode()
    checkout.headers["X-Biff-Cwd"] = str(linked)
    assert "enabled" in _invoke(checkout, "biff", action="enable", scope="project")
    assert (linked / ".punt-labs/biff/enabled").is_file()
    assert not (tmp_path / ".punt-labs/biff/enabled").exists()
    assert (tmp_path / ".git/hooks/post-commit").is_file()


def test_no_unregistered_git_redirect(checkout: TestClient, tmp_path: Path) -> None:
    other = tmp_path / "nested"
    other.mkdir()
    (other / ".git").write_text(f"gitdir: {tmp_path / '.git'}\n")
    checkout.headers["X-Biff-Cwd"] = str(other)
    assert "Refusing" in _invoke(checkout, "biff", action="enable")
    assert not (other / ".punt-labs/local/biff/enabled").exists()


def test_no_path_parameter(checkout: TestClient, tmp_path: Path) -> None:
    result = _invoke(checkout, "biff", action="enable", repo_root=str(tmp_path.parent))
    assert "enabled" not in result
    assert not (tmp_path / ".punt-labs/local/biff/enabled").exists()


@pytest.mark.usefixtures("checkout")
async def test_rest_settings_refuse_mismatched_root(tmp_path: Path) -> None:
    hello = Hello(client="mcp", mac="0" * 64, session_id="test", cwd=str(tmp_path))
    resolved = await DiskResolver().resolve(hello)
    settings = RepositorySettings(hello, replace(resolved, repo_root=tmp_path.parent))
    with pytest.raises(ValueError, match="Refusing"):
        await settings.biff("enable")
    with pytest.raises(ValueError, match="Refusing"):
        await settings.biff_relay(relay_type="local")
    with pytest.raises(ValueError, match="Refusing"):
        await settings.set_poll_interval("5m")
