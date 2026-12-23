"""A host credential, not the checkout's default, selects the agent."""

from __future__ import annotations

import asyncio
import hmac
import json
import secrets
import shutil
import time
from pathlib import Path

import pytest
from httpx2 import AsyncClient

from biff.claude_code.hook_daemon import HookDaemon
from biff.client.connection import DaemonClient
from biff.client.errors import DaemonError
from biff.client.identity import ClientIdentity
from biff.wire.frame_client import ClientType
from biff.wire.session_routing import SessionRouting
from tests.test_daemon.conftest import Harness
from tests.test_daemon.test_proxy_auth import _ticket
from tests.test_devin_plugin import _enabled, _run_hook, _stdio
from tests.test_plugins.test_devin_reconnect import _private_home

pytestmark = pytest.mark.usefixtures("account_key")


@pytest.mark.parametrize("client", ["hook", "plugin", "mcp", "cli"])
async def test_plain_hello_cannot_claim_an_enrolled_mailbox(
    daemon_harness: Harness, client: ClientType
) -> None:
    with pytest.raises(DaemonError):
        await daemon_harness.connect("untrusted", "devin", client=client)
    assert not daemon_harness.factory.built


def _proof(key: str, event: str, cwd: str) -> str:
    stamp = f"{int(time.time())}.{secrets.token_hex(16)}"
    fields = ["biff-account-v1", "devin", event, "abc", "11", cwd, stamp]
    mac = hmac.digest(bytes.fromhex(key), json.dumps(fields).encode(), "sha256")
    return f"{stamp}.{mac.hex()}"


@pytest.mark.parametrize("rollback", ["missing", "invalid", "wrong-operation"])
async def test_protected_start_requires_usable_rollback_before_presence(
    tmp_path: Path, daemon_harness: Harness, account_key: str, rollback: str
) -> None:
    _private_home(tmp_path, daemon_harness)
    cwd = str(_enabled(tmp_path / "workspace"))
    payload = {
        "user": "devin",
        "expected_session_key": SessionRouting("abc").session_key("devin"),
        "account_proof": _proof(account_key, "session-start", cwd),
    }
    if rollback == "invalid":
        payload["rollback_proof"] = _proof(secrets.token_hex(32), "session-end", cwd)
    elif rollback == "wrong-operation":
        payload["rollback_proof"] = _proof(account_key, "unread-nudge", cwd)
    url = f"http://127.0.0.1:{daemon_harness.daemon.port}"
    async with AsyncClient(base_url=url, trust_env=False) as client:
        response = await client.post(
            "/hooks/session-start",
            headers={
                "Authorization": f"Bearer {await _ticket(client, daemon_harness)}",
                "X-Request-ID": "open",
                "X-Biff-Session": "abc",
                "X-Biff-Run": "11",
                "X-Biff-Cwd": cwd,
            },
            json=payload,
        )
    assert not daemon_harness.daemon.status().sessions
    assert not daemon_harness.factory.built
    assert response.status_code == 400 or response.json() == {"registered": False}


async def test_start_proof_cannot_read_or_be_reused(
    daemon_harness: Harness, account_key: str
) -> None:
    identity = ClientIdentity(
        client="hook",
        session_id="abc",
        main_agent_id="11",
        cwd="/repo",
        user="devin",
        expected_session_key=SessionRouting("abc").session_key("devin"),
        account_proof=_proof(account_key, "session-start", "/repo"),
        rollback_proof=_proof(account_key, "session-end", "/repo"),
    )

    async def open_hook() -> DaemonClient:
        return await DaemonClient.connect(
            run_dir=daemon_harness.run_dir,
            port=daemon_harness.daemon.port,
            identity=identity,
        )

    hook = await open_hook()
    daemon_harness.clients.append(hook)
    assert "devin" in str(await hook.request("status"))
    with pytest.raises(DaemonError):
        await open_hook()
    with pytest.raises(DaemonError):
        await hook.request("read")


@pytest.mark.skipif(shutil.which("mcp-proxy") is None, reason="requires mcp-proxy")
async def test_signed_start_rolls_back_when_handle_write_fails(
    daemon_harness: Harness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    account_key: str,
) -> None:
    home = _private_home(tmp_path, daemon_harness)
    root = _enabled(tmp_path / "workspace")
    writing = False

    def fail(_daemon: HookDaemon, _routing: SessionRouting, _key: str) -> None:
        nonlocal writing
        writing = True
        raise OSError("cannot save session handle")

    monkeypatch.setattr(HookDaemon, "save_handle", fail)
    result = await asyncio.to_thread(_run_hook, home, root, account_key=account_key)
    assert writing and "unavailable" in result.stdout
    assert not daemon_harness.daemon.status().sessions


@pytest.mark.skipif(shutil.which("mcp-proxy") is None, reason="requires mcp-proxy")
@pytest.mark.parametrize("replaced", [False, True])
async def test_failed_rollback_removes_only_its_own_handle(
    daemon_harness: Harness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    account_key: str,
    *,
    replaced: bool,
) -> None:
    home = _private_home(tmp_path, daemon_harness)
    root = _enabled(tmp_path / "workspace")
    save = HookDaemon.save_handle

    def fail(daemon: HookDaemon, routing: SessionRouting, key: str) -> None:
        save(daemon, routing, key)
        if replaced:
            daemon.handles.write_run(routing, "999")
        monkeypatch.setattr("biff.daemon.operations.account_auth._LIFETIME", 0)
        raise OSError("partial write")

    monkeypatch.setattr(HookDaemon, "save_handle", fail)
    result = await asyncio.to_thread(_run_hook, home, root, account_key=account_key)
    assert "unavailable" in result.stdout
    (held,) = daemon_harness.daemon.status().sessions
    folder = home / ".punt-labs/biff/sessions" / held.session_id
    assert (folder / "handle").exists() is replaced
    assert (folder / "run").exists() is replaced


@pytest.mark.skipif(shutil.which("mcp-proxy") is None, reason="requires mcp-proxy")
async def test_devin_selects_own_account_without_a_fixture_attachment(
    daemon_harness: Harness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    account_key: str,
) -> None:
    home = _private_home(tmp_path, daemon_harness)
    root = _enabled(tmp_path / "workspace")
    for key in ("", secrets.token_hex(32)):
        refused = await asyncio.to_thread(_run_hook, home, root, account_key=key)
        assert "unavailable" in refused.stdout
        assert not daemon_harness.daemon.status().sessions
    started = await asyncio.to_thread(_run_hook, home, root, account_key=account_key)
    assert "Check /biff:status" in started.stdout
    (held,) = daemon_harness.daemon.status().sessions
    assert held.user == "devin"
    with pytest.raises(DaemonError):
        await daemon_harness.connect(held.session_id, "", client="hook", cwd=str(root))
    recorder = home / "mcp-proxy"
    recorder.write_text(
        '#!/bin/sh\ntest -z "$BIFF_ACCOUNT_KEY" || exit 1\n'
        'printf %s "$CLAUDE_CODE_SESSION_ID"\n'
    )
    recorder.chmod(0o700)
    with monkeypatch.context() as env:
        env.setenv("PATH", f"{home}:/usr/bin:/bin")
        launch = await asyncio.to_thread(_stdio, home, root, account_key=account_key)
        assert launch.returncode == 0
    url = f"http://127.0.0.1:{daemon_harness.daemon.port}"
    async with AsyncClient(base_url=url, trust_env=False) as client:
        reference, _, proof = launch.stdout.rpartition(".")
        assert len(proof) == 64
        for value in (reference, reference + "." + "0" * 64, launch.stdout):
            response = await client.post(
                "/mcp",
                headers={
                    "Authorization": f"Bearer {await _ticket(client, daemon_harness)}",
                    "X-Biff-Session": value,
                    "X-Biff-Cwd": str(root),
                    "Accept": "application/json, text/event-stream",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert response.status_code == (200 if value == launch.stdout else 409)
    await asyncio.to_thread(
        _run_hook, home, root, event="SessionEnd", account_key=account_key
    )
    assert not daemon_harness.daemon.status().sessions
