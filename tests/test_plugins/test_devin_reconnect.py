"""Replay the installed launcher's routing declaration with fresh proxy tickets."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from httpx2 import AsyncClient
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from biff.claude_code.daemon_hooks import run_hook
from biff.client.connection import DaemonClient
from biff.daemon.app.interfaces import routes as interfaces
from biff.daemon.operations import session_hold
from biff.daemon.operations.relays import ResolvedSession
from biff.daemon.operations.sessions import Session
from biff.relay import LocalRelay
from biff.wire.frame_client import Hello
from biff.wire.run_dir import RunDir
from biff.wire.session_routing import SessionRouting
from tests.test_daemon.claude_seats import until
from tests.test_daemon.conftest import FakeResolver, Harness
from tests.test_daemon.test_proxy_auth import _ticket
from tests.test_devin_plugin import (
    TRACEPARENT,
    _enabled,
    _run_hook,
    _stdio,
    declare_agent,
)


@pytest.mark.skipif(shutil.which("mcp-proxy") is None, reason="requires mcp-proxy")
async def test_plugin_opens_its_own_session(
    tmp_path: Path, daemon_harness: Harness
) -> None:
    home = _private_home(tmp_path, daemon_harness)
    root = _enabled(tmp_path / "workspace")
    (root / ".punt-labs/ethos.yaml").write_text("agent: claude\n")
    payload = json.dumps({"session_id": "fresh", "user": "claude"})
    refused = await asyncio.to_thread(_run_hook, home, root, payload=payload)
    assert "unavailable" in refused.stdout
    assert not daemon_harness.daemon.status().sessions
    assert not (root / ".punt-labs/ethos/identities/devin.yaml").exists()
    declare_agent(root)
    sentinel = secrets.token_hex(16)
    mismatch = await asyncio.to_thread(
        _run_hook, home, root, payload=payload, relay_token=sentinel
    )
    assert "unavailable" in mismatch.stdout
    assert sentinel not in mismatch.stdout + mismatch.stderr
    assert not daemon_harness.daemon.status().sessions
    opened = await asyncio.to_thread(_run_hook, home, root, payload=payload)
    assert "/biff:status" in opened.stdout
    (session,) = daemon_harness.daemon.status().sessions
    assert session.user == "devin" and session.session_id == "fresh"
    assert session.run == str(int(TRACEPARENT.split("-")[2], 16))
    await asyncio.to_thread(
        _run_hook, home, root, session_id="fresh", event="SessionEnd"
    )
    assert not daemon_harness.daemon.status().sessions


@pytest.mark.skipif(shutil.which("mcp-proxy") is None, reason="requires mcp-proxy")
@pytest.mark.parametrize("failure", ["registration", "handle", "run", "interrupted"])
async def test_failed_registration_retires_new_attachment(
    tmp_path: Path,
    daemon_harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    home = _private_home(tmp_path, daemon_harness)
    root = _enabled(tmp_path / "workspace")
    declare_agent(root)
    handle = home / ".punt-labs/biff/sessions/test-session-id/handle"
    observed: list[str] = []

    async def refuse(event: str, payload: dict[str, object]) -> str:
        result = await run_hook(event, payload)
        observed.append(event)
        if event == "session-start" and failure == "registration":
            assert json.loads(result) == {"registered": True}
            return '{"registered":false}'
        return result

    if failure in {"handle", "run"}:
        handle.with_name(failure).mkdir(parents=True)
    elif failure == "interrupted":
        # The client exits after a successful hello but before the parent
        # can tell whether the daemon accepted it.
        wrapper = home / "python"
        wrapper.write_text(f'#!/bin/sh\n"{sys.executable}" "$@" && exit 1\n')
        wrapper.chmod(0o700)
        (home / "biff").touch(mode=0o700)
        monkeypatch.setenv("PATH", f"{home}:{os.environ['PATH']}")
    monkeypatch.setattr(interfaces, "run_hook", refuse)
    result = await asyncio.to_thread(_run_hook, home, root)
    assert "unavailable" in result.stdout
    assert not daemon_harness.daemon.status().sessions
    if failure in {"handle", "run"}:
        assert not observed
    else:
        assert observed[-1] == "session-end"
    assert not handle.is_file()
    assert not handle.with_name("run").is_file()


def _private_home(tmp_path: Path, daemon_harness: Harness) -> Path:
    home = tmp_path / "home"
    assert home == Path.home()
    for directory in (home, home / ".punt-labs", home / ".punt-labs/biff"):
        directory.mkdir(mode=0o700, exist_ok=True)
        directory.chmod(0o700)
    run = RunDir.default().path
    run.mkdir(mode=0o700)
    for source in (daemon_harness.run_dir.token_path, daemon_harness.run_dir.port_path):
        (run / source.name).hardlink_to(source)
    return home


async def test_start_cannot_confirm_a_session_already_ending(
    tmp_path: Path, daemon_harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    _private_home(tmp_path, daemon_harness)
    root = _enabled(tmp_path / "workspace")
    routing = SessionRouting("ending")
    owner = await daemon_harness.connect(
        routing.session_id, "devin", cwd=str(root), client="mcp", main_agent_id="11"
    )
    opened, ending, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    delete = LocalRelay.delete_session

    async def start(event: str, payload: dict[str, object]) -> str:
        result = await run_hook(event, payload)
        opened.set()
        await ending.wait()
        # Let cleanup finish only once the route has tried to confirm startup.
        asyncio.get_running_loop().call_soon(release.set)
        assert json.loads(result) == {"registered": True}
        return result

    async def pause_cleanup(relay: LocalRelay, key: str) -> None:
        ending.set()
        await release.wait()
        await delete(relay, key)

    monkeypatch.setattr(interfaces, "run_hook", start)
    monkeypatch.setattr(LocalRelay, "delete_session", pause_cleanup)
    url = f"http://127.0.0.1:{daemon_harness.daemon.port}"
    async with AsyncClient(base_url=url, trust_env=False) as client:
        headers = {
            "Authorization": f"Bearer {await _ticket(client, daemon_harness)}",
            "X-Request-ID": "start",
            "X-Biff-Session": routing.session_id,
            "X-Biff-Run": "11",
            "X-Biff-Cwd": str(root),
        }
        payload = {"expected_session_key": routing.session_key("devin")}
        async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
            started = tasks.create_task(
                client.post("/hooks/session-start", headers=headers, json=payload)
            )
            await opened.wait()
            tasks.create_task(owner.request("end"))
    assert not daemon_harness.daemon.status().sessions
    assert started.result().json() == {"registered": False}


def _end_during_resolution(
    monkeypatch: pytest.MonkeyPatch, owner: DaemonClient
) -> None:
    # The reference has resolved, but attachment still has to take the lock.
    resolve = FakeResolver.resolve

    async def end_first(resolver: FakeResolver, hello: Hello) -> ResolvedSession:
        await owner.request("end")
        return await resolve(resolver, hello)

    monkeypatch.setattr(FakeResolver, "resolve", end_first)


@pytest.mark.skipif(shutil.which("mcp-proxy") is None, reason="requires mcp-proxy")
@pytest.mark.parametrize(
    "change",
    ["end", "resume", "directory", "account", "bare", "repeat", "expiry", "inflight"],
)
async def test_proxy_reconnect_cannot_reopen_a_different_mailbox(
    tmp_path: Path,
    daemon_harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    home = _private_home(tmp_path, daemon_harness)
    root = _enabled(tmp_path / "workspace")
    declare_agent(root)
    sid = "test-session-id"
    owner = await daemon_harness.connect(
        sid, "devin", cwd=str(root), client="mcp", main_agent_id=""
    )
    started = await asyncio.to_thread(_run_hook, home, root)
    assert "/biff:status" in started.stdout and "unavailable" not in started.stdout

    # Capture only the proxy session field, not a token or the host environment.
    recorder = home / "mcp-proxy"
    recorder.write_text("#!/bin/sh\nprintf '%s' \"$CLAUDE_CODE_SESSION_ID\"\n")
    recorder.chmod(0o700)
    with monkeypatch.context() as env:
        env.setenv("PATH", f"{home}:/usr/bin:/bin")
        launch = await asyncio.to_thread(_stdio, home, root)
        assert launch.returncode == 0 and launch.stdout

    url = f"http://127.0.0.1:{daemon_harness.daemon.port}"
    async with AsyncClient(base_url=url, trust_env=False) as client:

        async def headers(cwd: Path, declaration: str) -> dict[str, str]:
            return {
                "Authorization": f"Bearer {await _ticket(client, daemon_harness)}",
                "X-Biff-Session": declaration,
                "X-Biff-Cwd": str(cwd),
                "Accept": "application/json, text/event-stream",
            }

        async def reconnect(cwd: Path, declaration: str = launch.stdout) -> int:
            result = await client.post(
                "/mcp",
                headers=await headers(cwd, declaration),
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            return result.status_code

        socket = f"ws://127.0.0.1:{daemon_harness.daemon.port}/mcp"
        async with connect(
            socket, additional_headers=await headers(root, launch.stdout), proxy=None
        ):
            assert daemon_harness.daemon.status().sessions[0].attached == 2
        await until(lambda: daemon_harness.daemon.status().sessions[0].attached == 1)
        assert await reconnect(root) == 200
        assert await reconnect(root) == 200
        # HTTP finishes its response before transferring the renewable lease.
        # Wait for just the owner and one lease before taking any snapshot.
        await until(lambda: daemon_harness.daemon.status().sessions[0].attached == 2)
        cwd = root
        declaration = launch.stdout
        if change == "inflight":
            _end_during_resolution(monkeypatch, owner)
            assert await reconnect(root) == 409
            assert not daemon_harness.daemon.status().sessions
            return
        if change == "bare":
            declaration = sid
        elif change == "expiry":
            monkeypatch.setattr(session_hold, "REGISTRATION_SECONDS", 0)
        elif change == "repeat":
            restarted = await asyncio.to_thread(_run_hook, home, root)
            assert "unavailable" not in restarted.stdout
        elif change == "resume":
            await daemon_harness.connect(
                sid, "devin", cwd=str(root), client="mcp", main_agent_id="23"
            )
        elif change == "directory":
            cwd = _enabled(tmp_path / "another" / root.name)
        else:
            await owner.request("end")
            if change == "account":
                await daemon_harness.connect(
                    sid,
                    "kai",
                    cwd=str(root),
                    client="mcp",
                    main_agent_id=str(int(TRACEPARENT.split("-")[2], 16)),
                )
        before = daemon_harness.daemon.status().sessions
        # Even an attachment released before the response would be a violation.
        with patch.object(Session, "attach", autospec=True) as attach:
            assert await reconnect(cwd, declaration) in (400, 409)
            with pytest.raises(InvalidStatus):
                async with connect(
                    socket,
                    additional_headers=await headers(cwd, declaration),
                    proxy=None,
                ):
                    pytest.fail("proxy reconnected with a stale declaration")
            attach.assert_not_called()
        assert daemon_harness.daemon.status().sessions == before
